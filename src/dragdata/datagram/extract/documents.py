"""PDF (text layer), DOCX, TXT and Markdown extraction with page/paragraph locations."""
from __future__ import annotations

import io
import re
import time

from . import MAX_TEXT_CHARS, Block, Extraction, ExtractionError, Table, check_zip_safety, unique_headers
from ..profiling import is_null, parse_number
from .tabular import _header_index, _names, decode_text, leave_out_totals

MAX_PAGES = 500
MAX_TABLE_SECONDS = 60  # looking for tables is much slower than reading text
MAX_WORD_COLUMNS = 1000


def _paragraphs(text: str) -> list[str]:
    parts = re.split(r"\n\s*\n", text)
    return [re.sub(r"[ \t]+", " ", p).strip() for p in parts if p.strip()]


def classify(text: str, filename: str) -> str:
    probe = (filename + " " + text[:6000]).lower()
    rules = [
        ("invoice", ("invoice", "amount due", "bill to")),
        ("contract", ("agreement", "hereinafter", "party", "terms and conditions")),
        ("purchase_order", ("purchase order",)),
        ("report", ("report", "summary", "findings")),
        ("statement", ("statement", "balance")),
        ("policy", ("policy", "procedure")),
        ("correspondence", ("dear ", "regards", "sincerely")),
    ]
    best, score = "document", 0
    for label, words in rules:
        s = sum(probe.count(w) for w in words)
        if s > score:
            best, score = label, s
    return best


def extract_pdf(data: bytes, filename: str, max_rows: int, tables: bool = True) -> Extraction:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    if not data.startswith(b"%PDF"):
        raise ExtractionError("CORRUPT_FILE", "The file does not start with a PDF header")
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ExtractionError("ENCRYPTED", "Encrypted PDFs are not supported")
        pages = reader.pages
        n = len(pages)
    except ExtractionError:
        raise
    except (PdfReadError, Exception) as exc:
        raise ExtractionError("CORRUPT_FILE", f"Could not read PDF: {type(exc).__name__}") from exc
    if n > MAX_PAGES:
        raise ExtractionError("RESOURCE_LIMIT", f"PDF has more than {MAX_PAGES} pages")
    out = Extraction(metadata={"pages": n})
    total = 0
    empty_pages = []
    for i, page in enumerate(pages, start=1):
        try:
            text = page.extract_text() or ""
        except Exception:
            text = ""
            out.warnings.append(f"Page {i}: text could not be extracted")
        total += len(text)
        if total > MAX_TEXT_CHARS:
            raise ExtractionError("RESOURCE_LIMIT", "Too much text")
        paras = _paragraphs(text) or ([text.strip()] if text.strip() else [])
        if not paras:
            empty_pages.append(i)
        for j, para in enumerate(paras, start=1):
            out.blocks.append(Block({"page": i, "paragraph": j}, para))
    try:
        info = reader.metadata or {}
        out.metadata["title"] = str(info.get("/Title") or "") or None
        out.metadata["author"] = str(info.get("/Author") or "") or None
    except Exception:
        pass
    if n and len(empty_pages) == n:
        out.needs_review = "No text layer found: this looks like a scanned PDF. OCR is not configured."
    elif empty_pages:
        out.warnings.append(f"Pages without text (possibly scanned): {', '.join(map(str, empty_pages[:30]))}")
    if tables and len(empty_pages) < n:
        try:
            _pdf_tables(data, filename.rsplit(".", 1)[0], max_rows, out)
        except Exception:
            out.warnings.append("The tables in this PDF could not be read. Its text was")
    out.metadata["tables"] = len(out.tables)
    out.metadata["classification"] = classify(" ".join(b.text for b in out.blocks[:50]), filename)
    return out


def _in_one_line(text: str | None) -> str | None:
    """A cell whose words, or whose number, were broken over several lines."""
    joined = "".join((text or "").split())
    return (joined if parse_number(joined) is not None else " ".join((text or "").split())) or None


def _is_table(rows: list[list[str | None]]) -> bool:
    """Whether a grid is a list with names above it. Boxes around an address or a form are not."""
    if len(rows) < 2 or not _names(rows[0]) or any(is_null(c) for c in rows[0]):
        return False
    if len(rows[0]) == 2:  # "Invoice no | INV-7" looks like a table, so the second column has to hold only numbers
        return len(rows) > 2 and all(r[1] is None or parse_number(r[1]) is not None for r in rows[1:])
    return len(rows[0]) > 2 and sum(c is not None for r in rows[1:] for c in r) * 2 >= len(rows[0]) * (len(rows) - 1)


class _PdfTables:
    """The tables found so far. One that goes on over several pages is one table, with or without its names repeated."""

    def __init__(self) -> None:
        self.found: list[tuple[Table, list, int, list[int]]] = []  # with its names as written, its last page, and its edges

    def add(self, number: int, at: int, grid) -> bool:
        """Whether a grid on page ``number`` is a table, or the rest of the last one."""
        rows = [(n, [_in_one_line(c) for c in r]) for n, r in enumerate(grid.rows, start=1)]
        rows = [(n, r) for n, r in rows if any(r)]
        if not rows:
            return False
        last = self.found[-1] if self.found else None
        first = rows[0][1]
        if last and last[2] == number - 1 and len(last[1]) == len(first) and (
                first == last[1] or (len(grid.edges) == len(last[3]) and not (_names(first) and all(first))
                                     and all(abs(a - b) <= 3 for a, b in zip(grid.edges, last[3])))):
            table, names = last[0], last[1]
            rows = rows[1:] if first == names else rows
            if rows and table.rows and rows[0][1][0] is None and _names(rows[0][1]):  # the rest of a row cut in two
                for name, more in zip(table.columns, rows.pop(0)[1]):
                    table.rows[-1][name] = " ".join(x for x in (table.rows[-1][name], more) if x) or None
            self.found[-1] = (table, names, number, last[3])
        else:
            h = _header_index([tuple(r) for _, r in rows])
            rows = rows[h:]
            if not _is_table([r for _, r in rows]):
                return False
            names = rows[0][1]
            table = Table(name="", part="", columns=unique_headers(names), rows=[], locations=[])
            self.found.append((table, names, number, grid.edges))
            rows = rows[1:]
        table.rows += [dict(zip(table.columns, r)) for _, r in rows]
        table.locations += [{"page": number, "table": at, "row": n} for n, _ in rows]
        return True


def _pdf_tables(data: bytes, stem: str, max_rows: int, out: Extraction) -> None:
    """Tables drawn with lines, and on a page without any, tables whose values are lined up under their names."""
    from .pdf_columns import columns
    from .pdf_grids import grids, pages

    began = time.monotonic()
    tables = _PdfTables()
    skipped = 0
    doubtful: list[int] = []
    lined_up: Table | None = None  # the last table without lines
    for number, read in enumerate(pages(data), start=1):
        if time.monotonic() - began > MAX_TABLE_SECONDS or sum(len(t.rows) for t, *_ in tables.found) > max_rows:
            out.warnings.append(f"Tables were read up to page {number - 1} only. Later pages were read as text")
            break
        try:
            layout = read()
            if any([tables.add(number, at, grid) for at, grid in enumerate(grids(layout), start=1)]):
                continue
            last = tables.found[-1] if tables.found else None
            goes_on = last if last and last[0] is lined_up and last[2] == number - 1 else None
            there = columns(layout, goes_on[3], goes_on[1]) if goes_on else columns(layout)
            if there.doubtful:
                doubtful.append(number)
            if any([tables.add(number, at, grid) for at, grid in enumerate(there.grids, start=1)]):
                lined_up = tables.found[-1][0]
        except Exception:  # a drawing with too many lines, or a damaged page. It still has its text
            skipped += 1
    if skipped:
        out.warnings.append(f"Tables could not be read on {skipped} page(s)")
    if doubtful:
        out.warnings.append("What looks like a table without lines was read as text only, since its columns are not clear: page "
                            + ", ".join(map(str, doubtful[:30])))
    for i, (table, *_) in enumerate(tables.found, start=1):
        table.name, table.part = f"{stem} / table {i}", f"table {i}"
        out.tables.append(leave_out_totals(table))


def _word_rows(table) -> tuple[list[tuple[int, list[str]]], int]:
    """Rows with their numbers, and how many cells go on over several rows. As in Excel, a merged cell is in its first column,
    its words stand for all its rows, and a number for the first only, or it would count twice. The cells are read from the
    file's own marks, since python-docx looks for the top of a merged cell again in every row."""
    from docx.table import _Cell

    rows: list[tuple[int, list[str]]] = []
    top: dict[int, str] = {}  # what a cell that goes on below says, by its column
    merged = 0
    for n, tr in enumerate(table._tbl.tr_lst, start=1):
        read = [""] * min(tr.grid_before, MAX_WORD_COLUMNS)
        for tc in tr.tc_lst:
            i, wide = len(read), max(min(tc.grid_span, MAX_WORD_COLUMNS), 1)
            if i + wide > MAX_WORD_COLUMNS:
                raise ExtractionError("RESOURCE_LIMIT", f"A table has more than {MAX_WORD_COLUMNS} columns")
            if tc.vMerge == "continue" and i in top:
                text = "" if parse_number(top[i]) is not None else top[i]
            else:
                text = _Cell(tc, table).text.strip()
                top.pop(i, None)
                if tc.vMerge == "restart":
                    top[i] = text
                    merged += 1
            read += [text] + [text if not rows else ""] * (wide - 1)  # a name over two columns stays on both
        if any(read):
            rows.append((n, read))
    return rows, merged


def extract_docx(data: bytes, filename: str, max_rows: int, every_row: bool = False) -> Extraction:
    """``every_row`` keeps a table of one row and rows that add up others, for who looks for words and adds nothing up."""
    check_zip_safety(data)
    import docx

    try:
        document = docx.Document(io.BytesIO(data))
    except Exception as exc:
        raise ExtractionError("CORRUPT_FILE", f"Could not read DOCX: {type(exc).__name__}") from exc
    out = Extraction()
    total = 0
    for i, para in enumerate(document.paragraphs, start=1):
        text = para.text.strip()
        if text:
            total += len(text)
            if total > MAX_TEXT_CHARS:
                raise ExtractionError("RESOURCE_LIMIT", "Too much text")
            out.blocks.append(Block({"paragraph": i, "style": para.style.name if para.style else None}, text))
    stem = filename.rsplit(".", 1)[0]
    for t_index, table in enumerate(document.tables, start=1):
        numbered, merged = _word_rows(table)
        if every_row:
            out.blocks += [Block({"table": t_index, "row": n}, said) for n, r in numbered if (said := " | ".join(x for x in r if x))]
            continue
        if len(numbered) < 2:
            continue
        cells = [r for _, r in numbered]
        header = unique_headers(cells[0])
        rows = [{header[i]: (r[i] if i < len(r) and r[i] != "" else None) for i in range(len(header))} for r in cells[1:]]
        out.tables.append(leave_out_totals(Table(
            name=f"{stem} / table {t_index}", part=f"table {t_index}", columns=header, rows=rows,
            locations=[{"table": t_index, "row": n} for n, _ in numbered[1:]],
            notes=[f"{merged} cell(s) merged over several rows: words stand for every row of the cell, numbers only for its first"] if merged else [])))
    props = document.core_properties
    out.metadata.update({"title": props.title or None, "author": props.author or None,
                         "paragraphs": len(out.blocks), "tables": len(out.tables)})
    out.metadata["classification"] = classify(" ".join(b.text for b in out.blocks[:80]), filename)
    if not out.blocks and not out.tables:
        raise ExtractionError("EMPTY_FILE", "The document has no text")
    return out


_MD_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")


def _markdown_tables(lines: list[str], stem: str, every_row: bool = False) -> tuple[list[Table], set[int]]:
    tables, used = [], set()
    i = 0
    while i < len(lines) - 1:
        if "|" in lines[i] and _MD_TABLE_SEP.match(lines[i + 1]):
            header = unique_headers([c.strip() for c in lines[i].strip().strip("|").split("|")])
            rows, locs = [], []
            j = i + 2
            while j < len(lines) and "|" in lines[j] and lines[j].strip():
                vals = [c.strip() for c in lines[j].strip().strip("|").split("|")]
                rows.append({header[k]: (vals[k] if k < len(vals) and vals[k] != "" else None) for k in range(len(header))})
                locs.append({"line": j + 1})
                j += 1
            used.update(range(i, j))
            table = Table(name=f"{stem} / table {len(tables) + 1}", part=f"table {len(tables) + 1}", columns=header, rows=rows, locations=locs)
            tables.append(table if every_row else leave_out_totals(table))
            i = j
        else:
            i += 1
    return tables, used


def extract_text(data: bytes, filename: str, max_rows: int, every_row: bool = False) -> Extraction:
    text, encoding = decode_text(data)
    if "\x00" in text:
        raise ExtractionError("CORRUPT_FILE", "The file contains binary data")
    if len(text) > MAX_TEXT_CHARS:
        raise ExtractionError("RESOURCE_LIMIT", "Too much text")
    out = Extraction(metadata={"encoding": encoding})
    lines = text.splitlines()
    stem = filename.rsplit(".", 1)[0]
    tables, used = _markdown_tables(lines, stem, every_row)
    out.tables = tables
    para: list[str] = []
    start = 1
    for n, line in enumerate(lines, start=1):
        if (n - 1) in used:
            continue
        if line.strip():
            if not para:
                start = n
            para.append(line.strip())
        elif para:
            out.blocks.append(Block({"line": start}, " ".join(para)))
            para = []
    if para:
        out.blocks.append(Block({"line": start}, " ".join(para)))
    out.metadata["classification"] = classify(text, filename)
    out.metadata["lines"] = len(lines)
    if not out.blocks and not out.tables:
        raise ExtractionError("EMPTY_FILE", "The file has no text")
    return out

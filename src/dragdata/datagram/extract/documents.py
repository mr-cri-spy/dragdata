"""PDF (text layer), DOCX, TXT and Markdown extraction with page/paragraph locations."""
from __future__ import annotations

import io
import re

from . import MAX_TEXT_CHARS, Block, Extraction, ExtractionError, Table, check_zip_safety, unique_headers
from .tabular import decode_text, leave_out_totals

MAX_PAGES = 500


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


def extract_pdf(data: bytes, filename: str, max_rows: int) -> Extraction:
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
    out.metadata["classification"] = classify(" ".join(b.text for b in out.blocks[:50]), filename)
    return out


def extract_docx(data: bytes, filename: str, max_rows: int) -> Extraction:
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
        numbered = [(n, r) for n, row in enumerate(table.rows, start=1) if any(r := [c.text.strip() for c in row.cells])]
        if len(numbered) < 2:
            continue
        cells = [r for _, r in numbered]
        header = unique_headers(cells[0])
        rows = [{header[i]: (r[i] if i < len(r) and r[i] != "" else None) for i in range(len(header))} for r in cells[1:]]
        out.tables.append(leave_out_totals(Table(
            name=f"{stem} / table {t_index}", part=f"table {t_index}", columns=header, rows=rows,
            locations=[{"table": t_index, "row": n} for n, _ in numbered[1:]])))
    props = document.core_properties
    out.metadata.update({"title": props.title or None, "author": props.author or None,
                         "paragraphs": len(out.blocks), "tables": len(out.tables)})
    out.metadata["classification"] = classify(" ".join(b.text for b in out.blocks[:80]), filename)
    if not out.blocks and not out.tables:
        raise ExtractionError("EMPTY_FILE", "The document has no text")
    return out


_MD_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")


def _markdown_tables(lines: list[str], stem: str) -> tuple[list[Table], set[int]]:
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
            tables.append(leave_out_totals(Table(name=f"{stem} / table {len(tables) + 1}", part=f"table {len(tables) + 1}",
                                                 columns=header, rows=rows, locations=locs)))
            i = j
        else:
            i += 1
    return tables, used


def extract_text(data: bytes, filename: str, max_rows: int) -> Extraction:
    text, encoding = decode_text(data)
    if "\x00" in text:
        raise ExtractionError("CORRUPT_FILE", "The file contains binary data")
    if len(text) > MAX_TEXT_CHARS:
        raise ExtractionError("RESOURCE_LIMIT", "Too much text")
    out = Extraction(metadata={"encoding": encoding})
    lines = text.splitlines()
    stem = filename.rsplit(".", 1)[0]
    tables, used = _markdown_tables(lines, stem)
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

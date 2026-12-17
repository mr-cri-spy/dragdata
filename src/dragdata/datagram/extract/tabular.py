"""CSV, Excel and Parquet extraction."""
from __future__ import annotations

import csv
import datetime as dt
import io
import warnings

from . import Extraction, ExtractionError, Table, check_zip_safety, unique_headers

ENCODINGS = ("utf-8-sig", "utf-16", "cp1252", "latin-1")


def decode_text(data: bytes) -> tuple[str, str]:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16"), "utf-16"
    for enc in ENCODINGS:
        if enc == "utf-16":
            continue
        try:
            return data.decode(enc), enc
        except UnicodeDecodeError:
            continue
    raise ExtractionError("ENCODING", "Could not decode the text")


def extract_csv(data: bytes, filename: str, max_rows: int) -> Extraction:
    text, encoding = decode_text(data)
    if "\x00" in text:
        raise ExtractionError("CORRUPT_FILE", "The file contains binary data, not delimited text")
    sample = text[:20000]
    delimiter = "\t" if filename.lower().endswith(".tsv") else ","
    try:
        delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        pass
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    rows_raw = []
    for i, row in enumerate(reader):
        if i > max_rows + 1:
            raise ExtractionError("RESOURCE_LIMIT", f"More than {max_rows} rows")
        rows_raw.append(row)
    rows_raw = [r for r in rows_raw if any(c.strip() for c in r)]
    if not rows_raw:
        raise ExtractionError("EMPTY_FILE", "No rows found")
    header = unique_headers(rows_raw[0])
    out = Extraction(metadata={"encoding": encoding, "delimiter": delimiter})
    rows, locs = [], []
    ragged = 0
    for line_no, raw in enumerate(rows_raw[1:], start=2):
        if len(raw) != len(header):
            ragged += 1
        if len(raw) > len(header):
            extra = raw[len(header):]
            raw = raw[:len(header)]
            if any(e.strip() for e in extra):
                out.warnings.append(f"Line {line_no}: {len(extra)} extra value(s) kept as _overflow")
                over: dict[str, str | None] = dict(zip(header, raw))
                over["_overflow"] = "|".join(extra)
                rows.append(over)
                locs.append({"line": line_no})
                continue
        rows.append({h: (raw[i] if i < len(raw) else None) for i, h in enumerate(header)})
        locs.append({"line": line_no})
    if ragged:
        out.warnings.append(f"{ragged} row(s) had a different number of fields than the header")
    columns = header + (["_overflow"] if any("_overflow" in r for r in rows) else [])
    name = filename.rsplit(".", 1)[0]
    out.tables.append(Table(name=name, part="", columns=columns, rows=rows, locations=locs))
    return out


def _cell(value):
    if isinstance(value, dt.datetime):
        return value.isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, dt.time):
        return value.isoformat()
    return value


def _header_index(rows: list[tuple]) -> int:
    for i, row in enumerate(rows[:15]):
        filled = [c for c in row if c is not None and str(c).strip() != ""]
        if len(filled) >= 2 and all(isinstance(c, str) for c in filled):
            return i
    for i, row in enumerate(rows[:15]):
        if any(c is not None and str(c).strip() != "" for c in row):
            return i
    return 0


def extract_xlsx(data: bytes, filename: str, max_rows: int) -> Extraction:
    check_zip_safety(data)
    import openpyxl

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            values_wb = openpyxl.load_workbook(io.BytesIO(data), read_only=False, data_only=True)
            formula_wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=False)
        except Exception as exc:  # openpyxl raises many types for malformed packages
            raise ExtractionError("CORRUPT_FILE", f"Could not read workbook: {type(exc).__name__}") from exc
    out = Extraction(metadata={"sheets": values_wb.sheetnames})
    if filename.lower().endswith(".xlsm"):
        out.warnings.append("Macro-enabled workbook: macros were not executed or extracted")
    stem = filename.rsplit(".", 1)[0]
    for ws in values_wb.worksheets:
        if ws.sheet_state != "visible":
            out.warnings.append(f"Sheet {ws.title!r} is hidden; extracted anyway")
        formulas = 0
        fws = formula_wb[ws.title]
        for row in fws.iter_rows(values_only=True):
            formulas += sum(1 for c in row if isinstance(c, str) and c.startswith("="))
            if formulas > 100000:
                break
        merged = [str(r) for r in ws.merged_cells.ranges]
        numbered = []
        for excel_row, row in enumerate(ws.iter_rows(values_only=True), start=1):
            if excel_row > max_rows + 20:
                raise ExtractionError("RESOURCE_LIMIT", f"Sheet {ws.title!r} has more than {max_rows} rows")
            if any(c is not None and str(c).strip() != "" for c in row):
                numbered.append((excel_row, row))
        if not numbered:
            continue
        h = _header_index([r for _, r in numbered])
        header = unique_headers(list(numbered[h][1]))
        table_rows = [{header[i]: _cell(r[i]) if i < len(r) else None for i in range(len(header))}
                      for _, r in numbered[h + 1:]]
        locs = [{"sheet": ws.title, "row": n} for n, _ in numbered[h + 1:]]
        notes = []
        if h:
            notes.append(f"{h} line(s) above the header were treated as titles")
        if formulas:
            notes.append(f"{formulas} formula cell(s): cached values used, formulas not executed")
        if merged:
            notes.append(f"{len(merged)} merged range(s): value kept in the top-left cell")
        out.tables.append(Table(name=f"{stem} / {ws.title}" if len(values_wb.worksheets) > 1 else stem,
                                part=ws.title, columns=header, rows=table_rows, locations=locs, notes=notes))
    if not out.tables:
        raise ExtractionError("EMPTY_FILE", "The workbook has no data")
    return out


def extract_xls(data: bytes, filename: str, max_rows: int) -> Extraction:
    import xlrd

    try:
        book = xlrd.open_workbook(file_contents=data, on_demand=True)
    except Exception as exc:
        raise ExtractionError("CORRUPT_FILE", f"Could not read .xls workbook: {type(exc).__name__}") from exc
    out = Extraction(metadata={"sheets": book.sheet_names()})
    stem = filename.rsplit(".", 1)[0]
    for sheet in book.sheets():
        if sheet.nrows > max_rows + 20:
            raise ExtractionError("RESOURCE_LIMIT", f"Sheet {sheet.name!r} has more than {max_rows} rows")
        rows = []
        for r in range(sheet.nrows):
            vals = []
            for c in range(sheet.ncols):
                cell = sheet.cell(r, c)
                if cell.ctype == xlrd.XL_CELL_DATE:
                    try:
                        vals.append(xlrd.xldate.xldate_as_datetime(cell.value, book.datemode).isoformat())
                    except Exception:
                        vals.append(cell.value)
                elif cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                    vals.append(None)
                else:
                    vals.append(cell.value)
            rows.append((r + 1, tuple(vals)))
        rows = [(n, r) for n, r in rows if any(c is not None and str(c).strip() != "" for c in r)]
        if not rows:
            continue
        h = _header_index([r for _, r in rows])
        header = unique_headers(list(rows[h][1]))
        table_rows = [{header[i]: r[i] if i < len(r) else None for i in range(len(header))} for _, r in rows[h + 1:]]
        locs = [{"sheet": sheet.name, "row": n} for n, _ in rows[h + 1:]]
        out.tables.append(Table(name=f"{stem} / {sheet.name}" if book.nsheets > 1 else stem, part=sheet.name,
                                columns=header, rows=table_rows, locations=locs))
    if not out.tables:
        raise ExtractionError("EMPTY_FILE", "The workbook has no data")
    return out


def extract_parquet(data: bytes, filename: str, max_rows: int) -> Extraction:
    try:
        import pyarrow.parquet as pq  # optional dependency: pip install dragdata[parquet]
    except ImportError as exc:
        raise ExtractionError("UNSUPPORTED_FORMAT",
                              "Parquet support is not installed on this server (optional 'parquet' extra)") from exc
    try:
        table = pq.read_table(io.BytesIO(data))
    except Exception as exc:
        raise ExtractionError("CORRUPT_FILE", f"Could not read Parquet: {type(exc).__name__}") from exc
    if table.num_rows > max_rows:
        raise ExtractionError("RESOURCE_LIMIT", f"More than {max_rows} rows")
    columns = unique_headers(table.column_names)
    rows = [{columns[i]: _cell(v) for i, v in enumerate(r.values())} for r in table.to_pylist()]
    out = Extraction(metadata={"schema": str(table.schema)})
    out.tables.append(Table(name=filename.rsplit(".", 1)[0], part="", columns=columns, rows=rows,
                            locations=[{"row": i + 1} for i in range(len(rows))]))
    return out

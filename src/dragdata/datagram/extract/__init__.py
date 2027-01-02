"""Format-specific extractors. Each returns an :class:`Extraction` that keeps every record's
source location (sheet/row, JSON path, page/paragraph). Nothing is executed: no macros,
formulas or embedded scripts; formula cells contribute only their cached values and are
reported."""
from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass, field
from functools import partial

FORMATS = {
    "csv": {"label": "CSV", "extensions": [".csv", ".tsv"], "status": "supported"},
    "xlsx": {"label": "Excel workbook", "extensions": [".xlsx", ".xlsm"], "status": "supported"},
    "xls": {"label": "Excel 97-2003", "extensions": [".xls"], "status": "supported"},
    "json": {"label": "JSON", "extensions": [".json"], "status": "supported"},
    "jsonl": {"label": "JSON Lines", "extensions": [".jsonl", ".ndjson"], "status": "supported"},
    "pdf": {"label": "PDF (text layer)", "extensions": [".pdf"], "status": "supported"},
    "docx": {"label": "Word document", "extensions": [".docx"], "status": "supported"},
    "txt": {"label": "Plain text", "extensions": [".txt", ".log"], "status": "supported"},
    "md": {"label": "Markdown", "extensions": [".md", ".markdown"], "status": "supported"},
    "parquet": {"label": "Parquet", "extensions": [".parquet"], "status": "optional"},
}
EXTENSION_FORMAT = {ext: fmt for fmt, meta in FORMATS.items() for ext in meta["extensions"]}

MAX_UNCOMPRESSED_BYTES = 200 * 1024 * 1024
MAX_COMPRESSION_RATIO = 100
MAX_TEXT_CHARS = 5_000_000


class ExtractionError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class Table:
    name: str
    part: str
    columns: list[str]
    rows: list[dict]
    locations: list[dict]
    notes: list[str] = field(default_factory=list)
    as_on: str | None = None  # the day on which everything in it was so, if it says that
    series: str = ""  # the same for lists that differ only in their day
    about: str | None = None  # what each row is, where the name of the table would say something else


@dataclass
class Block:
    location: dict
    text: str


@dataclass
class Extraction:
    tables: list[Table] = field(default_factory=list)
    blocks: list[Block] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    needs_review: str | None = None


def detect_format(filename: str) -> str | None:
    lower = filename.lower()
    for ext, fmt in sorted(EXTENSION_FORMAT.items(), key=lambda kv: -len(kv[0])):
        if lower.endswith(ext):
            return fmt
    return None


def check_zip_safety(data: bytes) -> None:
    """Refuse zip bombs and non-zip content before an OOXML parser sees it."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            total = sum(i.file_size for i in zf.infolist())
            names = {i.filename for i in zf.infolist()}
    except zipfile.BadZipFile as exc:
        raise ExtractionError("CORRUPT_FILE", "The file is not a valid Office Open XML package") from exc
    if total > MAX_UNCOMPRESSED_BYTES or (data and total / max(len(data), 1) > MAX_COMPRESSION_RATIO):
        raise ExtractionError("RESOURCE_LIMIT", "The package expands beyond the allowed size")
    if "EncryptedPackage" in names:
        raise ExtractionError("ENCRYPTED", "Password-protected Office files are not supported")


def extract(fmt: str, data: bytes, filename: str, max_rows: int, as_is: bool = False) -> Extraction:
    """``as_is`` keeps a column for each month as it is. So a pull can work with the columns that its steps and checks name, and a table
    that was made here keeps the columns of which it is known what they were worked out from, and so who may see them."""
    from . import documents, structured, tabular

    if not data:
        raise ExtractionError("EMPTY_FILE", "The file is empty")
    handlers = {
        "csv": partial(tabular.extract_csv, as_is=as_is), "xlsx": partial(tabular.extract_xlsx, as_is=as_is),
        "xls": partial(tabular.extract_xls, as_is=as_is),
        "parquet": tabular.extract_parquet, "json": structured.extract_json,
        "jsonl": structured.extract_jsonl, "pdf": documents.extract_pdf,
        "docx": documents.extract_docx, "txt": documents.extract_text, "md": documents.extract_text,
    }
    if fmt not in handlers:
        raise ExtractionError("UNSUPPORTED_FORMAT", f"Format {fmt!r} is not supported")
    result = handlers[fmt](data, filename, max_rows)
    for table in result.tables:
        if len(table.rows) > max_rows:
            raise ExtractionError("RESOURCE_LIMIT", f"{table.name} has more than {max_rows} rows")
    return result


def unique_headers(raw: list) -> list[str]:
    seen: dict[str, int] = {}
    out = []
    for i, value in enumerate(raw):
        name = str(value).strip() if value is not None and str(value).strip() else f"column_{i + 1}"
        name = name[:120]
        if name in seen:
            seen[name] += 1
            name = f"{name}_{seen[name]}"
        else:
            seen[name] = 1
        out.append(name)
    return out

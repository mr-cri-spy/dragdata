"""JSON and JSON Lines: nested structure discovery and normalisation into tables."""
from __future__ import annotations

import json

from . import Extraction, ExtractionError, Table, unique_headers
from .tabular import decode_text

MAX_DEPTH = 4


def _flatten(obj: dict, prefix: str = "", depth: int = 0) -> tuple[dict, dict[str, list]]:
    """Flatten nested objects with dotted names; return child arrays of objects separately."""
    flat: dict = {}
    children: dict[str, list] = {}
    for key, value in obj.items():
        name = f"{prefix}{key}"
        if isinstance(value, dict) and depth < MAX_DEPTH:
            sub, sub_children = _flatten(value, f"{name}.", depth + 1)
            flat.update(sub)
            children.update(sub_children)
        elif isinstance(value, list) and value and all(isinstance(v, dict) for v in value):
            children[name] = value
        elif isinstance(value, list):
            flat[name] = ", ".join("" if v is None else str(v) for v in value)
        elif isinstance(value, dict):
            flat[name] = json.dumps(value, sort_keys=True)[:2000]
        else:
            flat[name] = value
    return flat, children


def _id_columns(row: dict) -> dict:
    return {k: v for k, v in row.items()
            if v not in (None, "") and k.replace(".", "_").lower().rstrip("_").endswith(("id", "number", "code"))}


def _records_to_tables(records: list[dict], name: str, path: str, max_rows: int,
                       out: dict[str, Table]) -> None:
    for i, rec in enumerate(records):
        flat, children = _flatten(rec)
        loc_path = f"{path}[{i}]"
        table = out.setdefault(name, Table(name=name, part=path, columns=[], rows=[], locations=[]))
        table.rows.append(flat)
        table.locations.append({"path": loc_path})
        if len(table.rows) > max_rows:
            raise ExtractionError("RESOURCE_LIMIT", f"{name} has more than {max_rows} records")
        parent_keys = _id_columns(flat)
        for child_name, items in children.items():
            enriched = [{**{k: v for k, v in parent_keys.items() if k not in item}, **item} for item in items]
            _records_to_tables(enriched, f"{name}.{child_name}", f"{loc_path}.{child_name}", max_rows, out)


def _finish(tables: dict[str, Table]) -> list[Table]:
    result = []
    for t in tables.values():
        cols: list[str] = []
        for row in t.rows:
            for k in row:
                if k not in cols:
                    cols.append(k)
        t.columns = unique_headers(cols)
        t.rows = [{c: r.get(c) for c in t.columns} for r in t.rows]
        result.append(t)
    return result


def extract_json(data: bytes, filename: str, max_rows: int) -> Extraction:
    text, _ = decode_text(data)
    try:
        doc = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ExtractionError("MALFORMED", f"Invalid JSON at line {exc.lineno}, column {exc.colno}") from exc
    stem = filename.rsplit(".", 1)[0]
    tables: dict[str, Table] = {}
    out = Extraction(metadata={"root_type": type(doc).__name__})
    if isinstance(doc, list):
        objs = [d for d in doc if isinstance(d, dict)]
        if len(objs) != len(doc):
            out.warnings.append(f"{len(doc) - len(objs)} top-level item(s) were not objects; kept as values")
            objs = [d if isinstance(d, dict) else {"value": d} for d in doc]
        _records_to_tables(objs, stem, "$", max_rows, tables)
    elif isinstance(doc, dict):
        arrays = {k: v for k, v in doc.items() if isinstance(v, list) and v and all(isinstance(i, dict) for i in v)}
        if arrays:
            for key, items in arrays.items():
                _records_to_tables(items, key if len(arrays) > 1 else stem, f"$.{key}", max_rows, tables)
            rest = {k: v for k, v in doc.items() if k not in arrays}
            if rest:
                out.metadata["document_fields"] = {k: v for k, v in _flatten(rest)[0].items()}
        else:
            _records_to_tables([doc], stem, "$", max_rows, tables)
    else:
        raise ExtractionError("MALFORMED", "JSON root must be an object or an array")
    out.tables = _finish(tables)
    return out


def extract_jsonl(data: bytes, filename: str, max_rows: int) -> Extraction:
    text, _ = decode_text(data)
    stem = filename.rsplit(".", 1)[0]
    tables: dict[str, Table] = {}
    out = Extraction()
    bad = []
    count = 0
    for line_no, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            bad.append(line_no)
            continue
        if not isinstance(obj, dict):
            obj = {"value": obj}
        count += 1
        flat, children = _flatten(obj)
        table = tables.setdefault(stem, Table(name=stem, part="", columns=[], rows=[], locations=[]))
        table.rows.append(flat)
        table.locations.append({"line": line_no})
        if count > max_rows:
            raise ExtractionError("RESOURCE_LIMIT", f"More than {max_rows} records")
        for child_name, items in children.items():
            pk = _id_columns(flat)
            enriched = [{**{k: v for k, v in pk.items() if k not in item}, **item} for item in items]
            _records_to_tables(enriched, f"{stem}.{child_name}", f"line {line_no}.{child_name}", max_rows, tables)
    if bad:
        out.warnings.append(f"{len(bad)} line(s) were not valid JSON: lines {', '.join(map(str, bad[:20]))}")
        out.needs_review = "Some lines could not be parsed"
    if not tables:
        raise ExtractionError("MALFORMED", "No valid JSON records found")
    out.tables = _finish(tables)
    return out

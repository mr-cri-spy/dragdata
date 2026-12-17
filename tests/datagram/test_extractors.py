import io
import json

import pytest

from dragdata.datagram.extract import ExtractionError, detect_format, extract
from pathlib import Path


def _examples() -> Path:
    import tempfile

    from dragdata.datagram.samples import generate
    if not _CACHE:
        _CACHE.append(generate(Path(tempfile.mkdtemp(prefix="dg-x-"))))
    return _CACHE[0]


_CACHE: list[Path] = []


def ex(fmt, data, name="f"):
    return extract(fmt, data, name, 1000)


def test_format_detection():
    assert detect_format("a.CSV") == "csv" and detect_format("b.xlsx") == "xlsx" and detect_format("c.ndjson") == "jsonl"
    assert detect_format("evil.exe") is None


def test_csv_semicolon_encoding_and_locations():
    data = "id;name;amount\n1;Åsa;1.200,50\n2;Bo;\n".encode("cp1252")
    out = ex("csv", data, "people.csv")
    t = out.tables[0]
    assert t.columns == ["id", "name", "amount"]
    assert t.rows[0]["name"] == "Åsa" and t.rows[1]["amount"] == ""
    assert t.locations[0] == {"line": 2}
    assert out.metadata["delimiter"] == ";"


def test_csv_ragged_rows_are_reported_not_dropped():
    out = ex("csv", b"a,b\n1,2,3\n4\n", "r.csv")
    assert len(out.tables[0].rows) == 2
    assert any("extra" in w for w in out.warnings)


def test_xlsx_sheets_title_rows_formulas():
    out = ex("xlsx", (_examples() / "batch1" / "orders.xlsx").read_bytes(), "orders.xlsx")
    names = [t.part for t in out.tables]
    assert names == ["Orders", "Returns"]
    orders = out.tables[0]
    assert orders.columns[:2] == ["Order_ID", "Customer_ID"]
    assert orders.locations[0] == {"sheet": "Orders", "row": 4}
    assert any("formula" in n for n in orders.notes)


def test_json_nested_and_jsonl_bad_lines():
    doc = {"orders": [{"Order_ID": "O1", "customer": {"id": "C1"}, "items": [{"sku": "A"}, {"sku": "B"}]}]}
    out = ex("json", json.dumps(doc).encode(), "o.json")
    tables = {t.name: t for t in out.tables}
    assert tables["o"].rows[0]["customer.id"] == "C1"
    child = tables["o.items"]
    assert [r["sku"] for r in child.rows] == ["A", "B"] and child.rows[0]["Order_ID"] == "O1"
    assert child.locations[0]["path"] == "$.orders[0].items[0]"
    out = ex("jsonl", b'{"a":1}\nnot json\n{"a":2}\n', "x.jsonl")
    assert len(out.tables[0].rows) == 2 and out.needs_review


def test_pdf_text_with_pages_and_docx_tables():
    out = ex("pdf", (_examples() / "batch1" / "service_agreement.pdf").read_bytes(), "a.pdf")
    assert out.blocks[0].location["page"] == 1 and "Acme Corporation" in " ".join(b.text for b in out.blocks)
    assert out.metadata["classification"] == "contract"
    out = ex("docx", (_examples() / "batch2" / "account_review_notes.docx").read_bytes(), "n.docx")
    assert out.tables and out.tables[0].columns == ["Customer_ID", "Risk", "Owner"]
    assert any("Vertex Robotics" in b.text for b in out.blocks)


def test_markdown_tables():
    out = ex("md", b"# T\n\n| id | name |\n|---|---|\n| 1 | a |\n\ntext here\n", "n.md")
    assert out.tables[0].rows == [{"id": "1", "name": "a"}]
    assert out.blocks[-1].text == "text here"


@pytest.mark.parametrize("fmt,data,code", [
    ("csv", b"", "EMPTY_FILE"),
    ("pdf", b"not a pdf", "CORRUPT_FILE"),
    ("xlsx", b"PK\x03\x04garbage", "CORRUPT_FILE"),
    ("docx", b"plain text", "CORRUPT_FILE"),
    ("json", b"{bad", "MALFORMED"),
    ("csv", b"a,b\x00\x01", "CORRUPT_FILE"),
])
def test_explicit_errors(fmt, data, code):
    with pytest.raises(ExtractionError) as exc:
        ex(fmt, data)
    assert exc.value.code == code


def test_zip_bomb_refused():
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/big.xml", b"0" * (210 * 1024 * 1024))
    with pytest.raises(ExtractionError) as exc:
        ex("xlsx", buf.getvalue())
    assert exc.value.code == "RESOURCE_LIMIT"


def _minimal_pdf():
    from dragdata.datagram.samples import minimal_pdf
    return minimal_pdf


def test_scanned_pdf_needs_review():
    out = ex("pdf", _minimal_pdf()([]), "scan.pdf")
    assert out.needs_review and "scanned" in out.needs_review


def test_row_limit_enforced():
    data = ("id\n" + "\n".join(str(i) for i in range(30))).encode()
    with pytest.raises(ExtractionError) as exc:
        extract("csv", data, "big.csv", 10)
    assert exc.value.code == "RESOURCE_LIMIT"

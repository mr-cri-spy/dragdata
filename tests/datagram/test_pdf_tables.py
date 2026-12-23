"""Tables drawn in PDF files, as in bank statements and invoices, are rows and not only text."""
from __future__ import annotations

import io

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from reportlab.lib.styles import getSampleStyleSheet

from dragdata.datagram.extract import extract

from .test_written_values import invoice, total, w  # noqa: F401

GRID = TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black)])
TEXT = getSampleStyleSheet()["Normal"]


def pdf(*parts) -> bytes:
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4).build(
        [Table(p[0], style=GRID, **p[1]) if isinstance(p, tuple) else Table(p, style=GRID) if isinstance(p, list)
         else Paragraph(p, TEXT) if isinstance(p, str) else p for p in parts])
    return buf.getvalue()


def tables(*parts):
    return extract("pdf", pdf(*parts), "statement.pdf", max_rows=1000).tables


def test_a_table_is_read_with_its_page_and_its_total_left_out():
    t, = tables("Statement for Asha Traders", [["Date", "Narration", "Amount"], ["03/04/2026", "NEFT\nfrom Ravi", "1,25,\n000.00"],
                                               ["05/04/2026", "Cash", "500.00"], ["Total", "", "1,25,500.00"]])
    assert t.columns == ["Date", "Narration", "Amount"]
    assert t.rows[0] == {"Date": "03/04/2026", "Narration": "NEFT from Ravi", "Amount": "1,25,000.00"} and len(t.rows) == 2
    assert t.locations[0] == {"page": 1, "table": 1, "row": 2}
    assert t.notes == ["Row 4 of a table on page 1 holds totals and was left out, so that nothing is counted twice"]


def test_a_table_over_several_pages_is_one_table():
    rows = [["Date", "Narration", "Amount"]] + [[f"{1 + i % 28:02}/04/2026", f"Entry {i}", f"{i}.00"] for i in range(1, 121)]
    for repeat in (0, 1):  # the names stand on the first page only, or on each
        t, = tables((rows, {"repeatRows": repeat}))
        assert [r["Narration"] for r in t.rows] == [f"Entry {i}" for i in range(1, 121)]
        assert {x["page"] for x in t.locations} == {1, 2, 3, 4}


def test_another_table_on_the_next_page_stays_apart():
    a = [["Item", "Qty", "Rate"], ["Bolt", "2", "5"], ["Nut", "3", "6"]]
    b = [["City", "Orders", "Value"], ["Pune", "2", "10"], ["Delhi", "3", "18"]]
    assert [t.columns[0] for t in tables(a, PageBreak(), b)] == ["Item", "City"]


def test_boxes_and_forms_are_not_tables():
    assert tables([["Bill to: Asha Traders, Pune"]], Spacer(1, 10), [["Invoice no", "INV-7"], ["Date", "03/04/2026"], ["City", "Pune"]],
                  Spacer(1, 10), [["Name", "", ""], ["", "", "Asha"], ["", "x", ""]]) == []
    t, = tables([["City", "Sales"], ["Pune", "10"], ["Delhi", "20"]])
    assert len(t.rows) == 2


def test_the_rows_of_an_uploaded_pdf_can_be_added_up(w, dg):  # noqa: F811
    dg.upload(w.ws, [("invoices.pdf", pdf("Invoices raised", [["Invoice ID", "Customer ID", "Amount"], ["I1", "C1", "1,25,000"],
                                                       ["I2", "C2", "500"], ["Total", "", "1,25,500"]]))])
    assert invoice(w)["key_property"] == "invoiceId" and total(w) == 125500


def test_a_page_full_of_lines_is_not_searched():
    grid = [["x"] * 70 for _ in range(70)]
    found = extract("pdf", pdf((grid, {"colWidths": 6, "rowHeights": 9})), "map.pdf", max_rows=1000)
    assert found.tables == [] and "Tables could not be read on 1 page(s)" in found.warnings


def test_cashflow_takes_a_statement_as_a_pdf(dg):
    ws = dg.workspace("CashFlow PDF")

    def preview(data):
        return dg.client.post(f"/api/dg/workspaces/{ws}/cashflow/files/preview?filename=bank.pdf", content=data,
                              headers={"x-datagram-client": "web"})
    t, = preview(pdf([["UTR", "Date", "Deposit"], ["U1", "03/04/2026", "5,000.00"], ["U2", "04/04/2026", "700.00"]])).json()["tables"]
    assert t["columns"] == ["UTR", "Date", "Deposit"] and t["row_count"] == 2 and t["locations"][1]["page"] == 1
    refused = preview(pdf("Dear customer, nothing to see"))
    assert refused.status_code == 422 and "No table" in refused.json()["detail"]

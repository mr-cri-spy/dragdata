"""Tables drawn in PDF files, as in bank statements and invoices, are rows and not only text."""
from __future__ import annotations

from dragdata.datagram.extract import extract

from .test_written_values import invoice, total, w  # noqa: F401

PAGE = "\f"


def pdf(*parts, width=90, height=20, repeat=False, ruled=True) -> bytes:
    """A PDF with texts, and lists of rows as ruled tables. The common makers of PDF files need an image library."""
    pages, y = [[]], 800

    def write(x, y, text):
        said = text.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
        pages[-1].append(f"BT /F1 9 Tf {x} {y} Td ({said}) Tj ET")
    for part in parts:
        if part == PAGE:
            pages.append([])
            y = 800
        elif isinstance(part, str):
            write(40, y - 12, part)
            y -= 40
        else:
            rows = list(part)
            while rows:
                row = rows.pop(0)
                deep = height + 10 * max(c.count("\n") for c in row)
                if y - deep < 40:
                    pages.append([])
                    y = 800
                    if repeat:
                        rows.insert(0, row)
                        row, deep = part[0], height
                for i, cell in enumerate(row):
                    if ruled:
                        pages[-1].append(f"{40 + i * width} {y - deep} {width} {deep} re S")
                    for n, line in enumerate(cell.split("\n")):
                        write(43 + i * width, y - 12 - 10 * n, line)
                y -= deep
            y -= 20
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(len(pages)))
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>",
               "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for i, page in enumerate(pages):
        drawn = "\n".join(page)
        objects += [f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents {5 + 2 * i} 0 R "
                    "/Resources << /Font << /F1 3 0 R >> >> >>", f"<< /Length {len(drawn)} >>\nstream\n{drawn}\nendstream"]
    out, at = "%PDF-1.4\n", []
    for i, body in enumerate(objects, start=1):
        at.append(len(out))
        out += f"{i} 0 obj\n{body}\nendobj\n"
    table = "".join(f"{n:010} 00000 n \n" for n in at)
    return (out + f"xref\n0 {len(at) + 1}\n0000000000 65535 f \n{table}trailer\n<< /Size {len(at) + 1} /Root 1 0 R >>\n"
            f"startxref\n{len(out)}\n%%EOF").encode("latin-1")


def tables(*parts, **how):
    return extract("pdf", pdf(*parts, **how), "statement.pdf", max_rows=1000).tables


def test_a_table_is_read_with_its_page_and_its_total_left_out():
    t, = tables("Statement for Asha Traders", [["Date", "Narration", "Amount"], ["03/04/2026", "NEFT\nfrom Ravi", "1,25,\n000.00"],
                                               ["05/04/2026", "Cash", "500.00"], ["Total", "", "1,25,500.00"]])
    assert t.columns == ["Date", "Narration", "Amount"]
    assert t.rows[0] == {"Date": "03/04/2026", "Narration": "NEFT from Ravi", "Amount": "1,25,000.00"} and len(t.rows) == 2
    assert t.locations[0] == {"page": 1, "table": 1, "row": 2}
    assert t.notes == ["Row 4 of a table on page 1 holds totals and was left out, so that nothing is counted twice"]


def test_a_table_over_several_pages_is_one_table():
    rows = [["Date", "Narration", "Amount"]] + [[f"{1 + i % 28:02}/04/2026", f"Entry {i}", f"{i}.00"] for i in range(1, 121)]
    for repeat in (False, True):  # the names stand on the first page only, or on each
        t, = tables(rows, repeat=repeat)
        assert [r["Narration"] for r in t.rows] == [f"Entry {i}" for i in range(1, 121)]
        assert {x["page"] for x in t.locations} == {1, 2, 3, 4}


def test_another_table_on_the_next_page_stays_apart():
    a = [["Item", "Qty", "Rate"], ["Bolt", "2", "5"], ["Nut", "3", "6"]]
    b = [["City", "Orders", "Value"], ["Pune", "2", "10"], ["Delhi", "3", "18"]]
    assert [t.columns[0] for t in tables(a, PAGE, b)] == ["Item", "City"]


def test_boxes_and_forms_are_not_tables():
    assert tables([["Bill to: Asha Traders, Pune"]], [["Invoice no", "INV-7"], ["Date", "03/04/2026"], ["City", "Pune"]],
                  [["Name", "", ""], ["", "", "Asha"], ["", "x", ""]]) == []
    t, = tables([["City", "Sales"], ["Pune", "10"], ["Delhi", "20"]])
    assert len(t.rows) == 2


def test_the_rows_of_an_uploaded_pdf_can_be_added_up(w, dg):  # noqa: F811
    dg.upload(w.ws, [("invoices.pdf", pdf("Invoices raised", [["Invoice ID", "Customer ID", "Amount"], ["I1", "C1", "1,25,000"],
                                                       ["I2", "C2", "500"], ["Total", "", "1,25,500"]]))])
    assert invoice(w)["key_property"] == "invoiceId" and total(w) == 125500


def test_a_page_full_of_lines_is_not_searched():
    grid = [["x"] * 70 for _ in range(70)]
    found = extract("pdf", pdf(grid, width=7, height=10), "map.pdf", max_rows=1000)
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


def test_cells_merged_in_a_grid_and_lines_drawn_in_pieces():
    box = "{} {} {} {} re S"
    lines = [box.format(40, 700, 90, 20), box.format(130, 700, 90, 20), box.format(220, 700, 90, 20),  # names
             box.format(40, 660, 90, 40), box.format(130, 680, 90, 20), box.format(130, 660, 90, 20),  # one region, two items
             "220 660 m 265 660 l S 265 660 m 310 660 l S 310 660 m 310 700 l S 220 680 m 310 680 l S",
             "0.9 g 40 640 270 20 re f 0 g"]  # a coloured band without lines in it
    words = [(43, 706, "Region"), (133, 706, "Item"), (223, 706, "Amount"), (43, 676, "North"), (133, 686, "Bolt"), (223, 686, "100"),
             (133, 666, "Nut"), (223, 666, "50"), (43, 646, "End of list")]
    drawn = "\n".join(lines + [f"BT /F1 9 Tf {x} {y} Td ({t}) Tj ET" for x, y, t in words])
    page = pdf("x")
    old = page[page.index(b"stream\n") + 7:page.index(b"\nendstream")]
    page = page.replace(old, drawn.encode()).replace(b"/Length %d" % len(old), b"/Length %d" % len(drawn))
    t, = extract("pdf", page, "stock.pdf", max_rows=100).tables
    assert [list(r.values()) for r in t.rows][:2] == [["North", "Bolt", "100"], [None, "Nut", "50"]]


def test_a_row_cut_in_two_by_the_end_of_a_page_is_one_row():
    head = [["Date", "Narration", "Amount"], ["03/04/2026", "Paid to shop", "500.00"]]
    t, = tables(head, PAGE, [["", "number 7 in Pune", ""], ["04/04/2026", "Cash", "70.00"], ["", "Fee", "2.00"]])
    assert [list(r.values()) for r in t.rows] == [
        ["03/04/2026", "Paid to shop number 7 in Pune", "500.00"], ["04/04/2026", "Cash", "70.00"], [None, "Fee", "2.00"]]
    assert [x["page"] for x in t.locations] == [1, 2, 2]


def test_text_wider_than_its_cell_does_not_run_into_the_next():
    t, = tables([["Invoice", "Customer", "Amount"], ["INV-1", "Asha Traders and Sons, Pune", "46023.50"], ["INV-2", "Ravi", "20"]], width=60)
    assert t.rows[0] == {"Invoice": "INV-1", "Customer": "Asha Traders and Sons, Pune", "Amount": "46023.50"}


def test_a_statement_without_lines_over_several_pages():
    rows = [["Date", "Narration", "Withdrawal", "Balance"]] + [
        [f"{1 + i % 28:02}/04/2026", f"Paid to\nshop {i}" if i % 3 else f"Fee {i}", "" if i % 2 else "10.00", f"{i},000.00 Cr"]
        for i in range(1, 91)]
    for repeat in (False, True):
        t, = tables("State Bank, Pune", "Name: Asha Traders", rows, "This needs no signature", repeat=repeat, ruled=False)
        assert [list(r.values()) for r in t.rows] == [[c.replace("\n", " ") or None for c in r] for r in rows[1:]]
        assert t.locations[0]["page"] == 1 and t.locations[-1]["page"] > 2


def test_text_that_only_looks_lined_up_is_not_a_table():
    letter = ["Dear Asha,", "your order of 3 April 2026 has 2 parts. We sent", "the first on 5 April and ask for 500.00 by May."]
    assert tables(*letter, [["Date", "03/04/2026", "No.", "7"], ["Place", "Pune", "Page", "1"]], ruled=False) == []
    assert tables([["Name", "City", "Phone"], ["Asha", "Pune", "on request"], ["Ravi", "Delhi", "none"]], ruled=False) == []


def test_columns_that_are_not_clear_are_reported_and_not_guessed():
    page = pdf([["Date", "Entry", "Out", "In"], ["03/04/2026", "Paid", "1,25,00,000.00", "25,000.00"],
                ["04/04/2026", "Paid", "1,25,00,000.00", "25,000.00"], ["05/04/2026", "Paid", "5.00", "2.00"]], width=60, ruled=False)
    found = extract("pdf", page, "bank.pdf", max_rows=100)
    assert found.tables == [] and "its columns are not clear: page 1" in found.warnings[0]


def test_a_row_without_lines_cut_in_two_by_the_end_of_a_page():
    head = [["Date", "Narration", "Amount"], ["03/04/2026", "Paid to shop", "500.00"], ["04/04/2026", "Paid to shop", "600.00"]]
    t, = tables(head, PAGE, [["", "number 7 in Pune", ""], ["05/04/2026", "Cash", "70.00"]], ruled=False)
    assert [list(r.values()) for r in t.rows] == [["03/04/2026", "Paid to shop", "500.00"],
                                                  ["04/04/2026", "Paid to shop number 7 in Pune", "600.00"], ["05/04/2026", "Cash", "70.00"]]


def test_a_narration_that_goes_on_with_only_a_number_or_a_date_is_one_row():
    table, = tables([["Date", "Narration", "Ref No", "Credit", "Balance"],
                     ["01/11/2026", "UPI BILL 26-27\n1044", "AX1", "400.00", "900.00"], ["02/11/2026", "INT TO\n31-10-2026", "", "10.00", "910.00"],
                     ["03/11/2026", "CASH", "", "5.00", "915.00"]], ruled=False)
    assert [r["Narration"] for r in table.rows] == ["UPI BILL 26-27 1044", "INT TO 31-10-2026", "CASH"]
    assert [r["Balance"] for r in table.rows] == ["900.00", "910.00", "915.00"]
    table, = tables([["Date", "Narration", "Debit", "Credit"], ["01/11/2026", "UPI", "-", "400"], ["", "FEE", "10", ""],
                     ["02/11/2026", "CASH", "-", "5"]], ruled=False)
    assert [r["Narration"] for r in table.rows] == ["UPI", "FEE", "CASH"], "a line with an amount of its own is a row"

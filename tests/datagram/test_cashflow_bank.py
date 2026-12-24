"""Bank statement lines as receipts: which invoice they pay, and what is never counted twice."""
from datetime import date

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T
from dragdata.datagram.cashflow import analyse_records
from dragdata.datagram.cashflow_bank import as_receipts, not_in_bank
from dragdata.datagram.cashflow_checks import draft
from dragdata.datagram.cashflow_feed import Feed, read_records, read_rows

DAY = date(2026, 12, 20)


def invoice(number, amount=1000, **more):
    return {"id": number, "record_type": "invoice", "external_id": number, "source_file": "s.csv",
            "attributes": {"invoice_number": number, "invoice_amount": amount, "due_date": "2026-11-01", **more}}


def line(narration, amount=1000, **more):
    return {"id": narration, "record_type": "bank", "external_id": narration, "source_file": "bank.pdf",
            "attributes": {"narration": narration, "payment_amount": amount, "payment_date": "2026-12-10", **more}}


def receipt(amount=1000, **more):
    return {"id": "r", "record_type": "payment", "external_id": "R1", "source_file": "t.xml",
            "attributes": {"payment_ref": "R1", "payment_amount": amount, **more}}


def paid(narration, *numbers):
    found, _ = as_receipts([*map(invoice, numbers), line(narration)])
    return found[-1]["attributes"].get("invoice_ref")


@pytest.mark.parametrize("narration, number", [
    ("NEFT-AXIS0001-ASHA TRADERS-INV2201", "INV-2201"), ("UPI/inv 2201/ravi", "INV-2201"), ("INV-22015 ASHA", None), ("INV/2201-A", "INV/2201-A"),
    ("RTGS 2026 27 45", None), ("RTGS INVOICE NO 2026-27/45", "2026-27/45"), ("INV-2201 AND INV-2202", None), ("RENT", None)])
def test_a_line_pays_the_one_invoice_it_names(narration, number):
    assert paid(narration, "INV-2201", "INV/2201-A", "INV-2202", "2026-27/45") == number


def test_two_invoice_numbers_that_a_bank_would_write_alike_are_not_told_apart():
    assert paid("NEFT INV2201", "INV-2201", "INV/2201") is None


def test_an_invoice_number_that_the_statement_cut_in_two_is_found_but_never_guessed():
    assert paid("RTGS/EVERLINE TOOLS/SSI/26-2 7/1055/PAYMENT", "SSI/26-27/1055", "SSI/26-27/1056") == "SSI/26-27/1055"
    assert paid("NEFT ASHA SS I/26-27/1055", "SSI/26-27/1055") == "SSI/26-27/1055"
    assert paid("NEFT INV-2201 5 BAGS", "INV-2201", "INV-22015") is None
    assert paid("NEFT INV-2201 5 BAGS", "INV-2201") == "INV-2201"
    unclear = [invoice("INV-2201"), invoice("INV-22015"), line("NEFT INV-2201 5 BAGS", 2000)]
    assert "_shares" not in as_receipts(unclear)[0][-1]["attributes"], "one number read in two ways is not two invoices"
    assert ("unmatched_payment", 2000) in {(c["kind"], c["exposure"]) for c in analyse_records(unclear, DAY)}
    booked = receipt(1000, invoice_ref="INV-22015", payment_date="2026-12-01")
    around = [booked, line("A", 5, payment_date="2026-11-28"), line("B", 5, payment_date="2026-12-04"), line("NEFT INV-2201 5 BAGS", 70)]
    assert not not_in_bank(around, 5), "the only way to read it"
    assert not_in_bank([*around, *unclear[:2]], 5) == [[booked]], "it may as well be INV-2201"


def test_money_in_the_books_and_in_the_bank_counts_once():
    kinds = lambda *r: {(c["kind"], c["exposure"]) for c in analyse_records(list(r), DAY)}  # noqa: E731
    assert kinds(invoice("INV-2201"), line("NEFT INV2201", 400)) == {("short_payment", 600)}
    assert kinds(invoice("INV-2201"), line("NEFT INV2201", 400), receipt(400, invoice_ref="INV-2201")) == {("short_payment", 600)}
    booked = receipt(400, invoice_ref="INV-2201", bank_ref="UTR-AX-882901")
    assert kinds(invoice("INV-2201"), line("NEFT UTRAX882901 ASHA", 400), booked) == {("short_payment", 600)}
    assert ("unmatched_payment", 390) in kinds(invoice("INV-2201"), line("NEFT UTRAX882901 ASHA", 390), booked)


def test_a_line_without_an_invoice_stays_open_and_says_what_it_equals():
    case, = [c for c in analyse_records([invoice("INV-2201"), line("CASH DEP")], DAY) if c["kind"] == "unmatched_payment"]
    assert "names no invoice" in case["explanation"] and "open balance of invoice INV-2201" in case["recommendation"]


def rows(*lines):
    return [{"record_type": "bank", "external_id": "x", "source_file": "b.csv", "attributes": a} for a in lines]


def test_money_paid_out_is_left_out_without_refusing_the_file():
    ok = {"payment_date": "03/04/2026", "narration": "NEFT"}
    found, left, wrong, _ = read_records(rows(
        {**ok, "payment_amount": "1,25,000.00"}, {**ok}, {**ok, "payment_amount": "0.00"}, {**ok, "payment_amount": "-5"},
        {**ok, "payment_amount": "70", "side": "Dr."}, {**ok, "payment_amount": "80", "side": "CR"}))
    assert [r["attributes"]["payment_amount"] for r in found] == ["125000.00", "80"]
    assert left == {"money paid out": 4} and wrong is None
    for bad in ({**ok, "payment_amount": "abc"}, {**ok, "payment_amount": "5", "side": "NEFT"}, {"narration": "Total", "payment_amount": "9"}):
        assert read_records(rows(bad))[2]


def test_a_line_in_two_statements_is_one_and_two_equal_lines_are_two():
    a = {"payment_date": "03/04/2026", "narration": "UPI  Ravi", "payment_amount": "500"}
    b = {"payment_date": "2026-04-03", "narration": "UPI Ravi", "payment_amount": "500.00"}
    ids = lambda *x: [r["external_id"] for r in read_records(rows(*x))[0]]  # noqa: E731
    assert ids(a) == ids(b) and len(set(ids(a, a))) == 2 and ids(a, a)[0] == ids(a)[0]
    feed = Feed(record_type="bank", mapping={k: k for k in a})
    pulled, skipped = read_rows("s", "bank", feed, list(a), [a, {**a, "payment_amount": None}], [{}, {}])
    assert [r["external_id"] for r in pulled] == ids(a) and skipped == {"money paid out": 1}


def test_a_statement_with_only_payments_out_shows_no_money_received():
    found, left, wrong, _ = read_records(rows({"payment_date": "03/04/2026", "narration": "RENT", "payment_amount": "5,000.00 Dr"}))
    assert not found and not wrong and left == {"money paid out": 1}


def test_a_statement_closes_an_invoice_and_its_receipt_leaves_the_graph_once_the_books_have_it(dg):
    ws = dg.workspace("Bank statement")
    url = f"/api/dg/workspaces/{ws}"

    def load(*records, status=200):
        r = dg.client.post(f"{url}/cashflow/records/import", headers={"x-datagram-client": "web"}, json={"records": list(records)})
        assert r.status_code == status, r.text
        return r.json()

    def cases():
        return {c["kind"] for c in dg.client.get(f"{url}/cashflow/exceptions?status=active").json()["items"]}

    def receipts():
        o, t = T.objects.c, T.object_types.c
        with dg.rt.engine.connect() as conn:
            return conn.execute(sa.select(sa.func.count()).select_from(T.objects.join(T.object_types, t.id == o.object_type_id)).where(
                o.workspace_id == ws, t.concept == "payment_receipt", o.status == "active")).scalar()

    lines = [{"payment_date": "03/04/2026", "narration": "NEFT UTR AX882901 INV2201", "payment_amount": "1,000.00"},
             {"payment_date": "04/04/2026", "narration": "RENT"}]
    bank = [{k: v for k, v in r.items() if k != "id"} for r in rows(*lines)]
    done = load(*bank)
    assert (done["records_inserted"], done["records_skipped"], done["skipped_because"]) == (1, 1, "1 with money paid out")
    assert cases() == {"unmatched_payment"}
    assert load(*bank)["records_inserted"] == 0
    load({k: v for k, v in invoice("INV-2201").items() if k != "id"})
    assert cases() == set() and receipts() == 1
    load({k: v for k, v in receipt(invoice_ref="INV-2201", bank_ref="AX-882901").items() if k != "id"})
    assert cases() == set() and receipts() == 1
    load(*bank[1:], status=422)


def missing(*records, wait=5):
    return [sorted(r["external_id"] for r in g) for g in not_in_bank(list(records), wait)]


def booked(ref, day, amount=1000, **more):
    return {**receipt(amount, payment_ref=ref, payment_date=day, **more), "external_id": ref + str(more.get("invoice_ref", ""))}


def test_a_receipt_that_the_statement_does_not_show_is_reported():
    span = [line("A", 1, payment_date="2026-12-01"), line("B", 2, payment_date="2026-12-08"), line("C", 3, payment_date="2026-12-15")]
    assert missing(*span, booked("R1", "2026-12-04")) == [["R1"]]
    # Not covered, or too fresh to have reached the bank.
    assert not missing(*span, booked("R1", "2026-11-28"), booked("R2", "2026-12-12"), booked("R3", None)) and not missing(booked("R1", "2026-12-04"))
    # Shown by its amount around the day, by its reference, or by the invoice, less the bank's charges.
    assert not missing(*span, booked("R1", "2026-12-04"), line("CASH", payment_date="2026-12-06"))
    assert not missing(*span, booked("R1", "2026-12-04", bank_ref="UTR-7788123"), line("UTR7788123", 990, payment_date="2026-12-14"))
    assert not missing(*span, booked("R1", "2026-12-04", invoice_ref="INV-2201"), line("INV2201", 990, payment_date="2026-12-14"))
    # The same amount long after is another payment, and one line stands for one receipt.
    assert missing(*span, booked("R1", "2026-12-02"), line("CASH", payment_date="2026-12-14")) == [["R1"]]
    assert missing(*span, booked("R1", "2026-12-04"), booked("R2", "2026-12-04"), line("CASH", payment_date="2026-12-06")) == [["R2"]]
    # One receipt for two invoices is one transfer.
    parts = [booked("R1", "2026-12-04", 400, invoice_ref="INV-1"), booked("R1", "2026-12-04", 600, invoice_ref="INV-2")]
    assert not missing(*span, *parts, line("CASH", 1000, payment_date="2026-12-06"))
    case, = [c for c in analyse_records([*span, *parts], DAY) if c["exposure"] > 3]  # and no unmatched receipt for the same money
    assert case["kind"] == "receipt_not_in_bank"
    assert case["exposure"] == 1000 and len(case["evidence"]) == 2 and draft(case)["subject"] == "Payment R1 has not reached our bank"


def test_one_transfer_for_several_invoices_is_divided_only_if_it_pays_them_all():
    two = [invoice("INV-2201", 1000), invoice("INV-2202", 500, paid_amount=200)]
    kinds = lambda *r: {(c["kind"], c["exposure"]) for c in analyse_records(list(r), DAY)}  # noqa: E731
    assert kinds(*two, line("NEFT INV2201 INV2202", 1500)) == set()
    assert kinds(*two, line("NEFT INV2201 INV2202", 1300)) == set()  # 200 was paid before
    assert ("unmatched_payment", 1400) in kinds(*two, line("NEFT INV2201 INV2202", 1400))
    twice = {**two[1], "external_id": "COPY"}
    assert ("unmatched_payment", 1500) in kinds(*two, twice, line("NEFT INV2201 INV2202", 1500))
    span = [line("A", 1, payment_date="2026-12-01"), line("B", 2, payment_date="2026-12-08"), line("C", 3, payment_date="2026-12-15")]
    parts = [booked("R1", "2026-12-04", 1000, invoice_ref="INV-2201"), booked("R2", "2026-12-04", 500, invoice_ref="INV-2202")]
    assert not missing(*span, *parts, line("NEFT INV2201 INV2202", 1500, payment_date="2026-12-06"))


def test_a_divided_transfer_is_linked_to_each_invoice(dg):
    ws = dg.workspace("One transfer")
    records = [{k: v for k, v in r.items() if k != "id"} for r in (
        invoice("INV-2201", 1000), invoice("INV-2202", 500), line("NEFT INV2201 INV2202", 1500))]
    done = dg.client.post(f"/api/dg/workspaces/{ws}/cashflow/records/import", headers={"x-datagram-client": "web"}, json={"records": records})
    assert done.status_code == 200, done.text
    with dg.rt.engine.connect() as conn:
        links = conn.execute(sa.select(sa.func.count()).select_from(T.links.join(T.link_types, T.link_types.c.id == T.links.c.link_type_id)).where(
            T.links.c.workspace_id == ws, T.link_types.c.name.ilike("allocated%invoice"))).scalar()
    assert links == 2


@pytest.mark.parametrize("kept, said", [(2000, "2% TDS on the amount before 18% GST"), (2360, "2% TDS on the whole amount"),
                                        (10000, "10% TDS on the amount before 18% GST"), (2100, None), (59000, None)])
def test_a_short_payment_says_which_tds_it_equals_and_asks_for_the_certificate(kept, said):
    case, = analyse_records([invoice("INV-2201", 118000), line("NEFT INV2201", 118000 - kept)], DAY)
    assert (case["kind"], case["exposure"]) == ("short_payment", kept)
    asks = [case["explanation"], case["recommendation"], draft(case)["subject"], draft(case)["message"]]
    if said:
        assert f"equals {said}." in asks[0] and f"equals {said}." in asks[3] and all("certificate" in a for a in asks[1:])
    else:
        assert not any("TDS" in a for a in asks)


def test_a_small_open_amount_is_not_taken_for_tds():
    case, = analyse_records([invoice("INV-2201", 1000), line("NEFT INV2201", 980)], DAY)
    assert "TDS" not in case["explanation"]


def test_one_transfer_for_several_invoices_less_tds_is_divided():
    three = [invoice("INV-2201", 118000), invoice("INV-2202", 59001), invoice("INV-2203", 23600)]
    found = {(c["kind"], c["reference"], c["exposure"]) for c in analyse_records([*three, line("INV2201 INV2202 INV2203", 200601 - 3400)], DAY)}
    assert found == {("short_payment", "INV-2201", 2000), ("short_payment", "INV-2202", 1000), ("short_payment", "INV-2203", 400)}
    other = analyse_records([*three, line("INV2201 INV2202 INV2203", 200601 - 3300)], DAY)
    assert "unmatched_payment" in {c["kind"] for c in other}

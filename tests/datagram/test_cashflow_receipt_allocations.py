from datetime import date

from dragdata.datagram.cashflow import analyse_records


AS_OF = date(2026, 12, 20)


def _invoice(*, paid_amount=0):
    return {
        "record_type": "invoice",
        "external_id": "TALLY-INV-001",
        "source_file": "sales.xml",
        "attributes": {
            "invoice_number": "SI-001",
            "customer": "Acme Components",
            "invoice_amount": 100000,
            "paid_amount": paid_amount,
            "invoice_date": "2026-10-01",
            "due_date": "2026-11-01",
        },
    }


def _receipt(amount):
    return {
        "record_type": "payment",
        "external_id": "TALLY-REC-001:1",
        "source_file": "receipts.xml",
        "attributes": {
            "payment_ref": "RC-001",
            "invoice_ref": "si-001",
            "payment_amount": amount,
            "payment_date": "2026-12-10",
            "bank_ref": "UTR-7788",
            "_source_location": {"sheet": "Tally Vouchers", "row": 3},
        },
    }


def test_linked_receipt_allocation_reduces_invoice_balance_and_is_evidence():
    cases = analyse_records([_invoice(), _receipt(35000)], AS_OF)

    assert not any(case["kind"] == "overdue_invoice" for case in cases)
    short_payment = next(case for case in cases if case["kind"] == "short_payment")
    assert short_payment["exposure"] == 65000
    assert len(short_payment["evidence"]) == 2
    receipt_evidence = short_payment["evidence"][1]
    assert receipt_evidence["source_file"] == "receipts.xml"
    assert receipt_evidence["source_location"] == {"sheet": "Tally Vouchers", "row": 3}


def test_linked_receipt_is_not_added_twice_to_invoice_paid_amount():
    # Some accounting exports include both an invoice paid figure and the receipt
    # allocation. The linked receipt rows are the authoritative source for this
    # analysis, so the same collection is not summed twice.
    cases = analyse_records([_invoice(paid_amount=35000), _receipt(35000)], AS_OF)
    short_payment = next(case for case in cases if case["kind"] == "short_payment")
    assert short_payment["exposure"] == 65000


def test_fully_allocated_receipt_prevents_false_overdue_invoice_case():
    cases = analyse_records([_invoice(), _receipt(100000)], AS_OF)
    assert not any(case["kind"] in {"overdue_invoice", "short_payment"} for case in cases)


def test_partial_receipt_export_does_not_understate_invoice_cumulative_paid_amount():
    # The invoice snapshot contains cumulative receipts, while this file contains
    # only one of several receipts. Use the larger total, never their sum.
    cases = analyse_records([_invoice(paid_amount=50000), _receipt(20000)], AS_OF)
    short_payment = next(case for case in cases if case["kind"] == "short_payment")
    assert short_payment["exposure"] == 50000
    assert len(short_payment["evidence"]) == 2

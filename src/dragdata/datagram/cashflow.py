"""Deterministic order-to-cash exception detection and prioritisation.

This module deliberately contains no LLM calls. Every case is derived from normalised source
records, carries source-document evidence, and exposes the scoring factors used to prioritise it.
"""
from __future__ import annotations

import hashlib
import math
import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any

from .cashflow_bank import as_receipts, looks_like_tds, not_in_bank
from .profiling import parse_date, parse_number

if TYPE_CHECKING:
    from .cashflow_settings import Checks


def rupees(n: float, places: int = 0) -> str:
    """₹12,34,567: a comma after the thousands and then after every two digits, as the pages show it."""
    whole, _, part = f"{abs(n):.{places}f}".partition(".")
    head, tail = whole[:-3], whole[-3:]
    grouped = re.sub(r"(?<=\d)(?=(\d\d)+$)", ",", head) + "," + tail if head else tail
    return ("-" if n < 0 and whole.strip("0") + part.strip("0") else "") + "₹" + grouped + ("." + part if part else "")


def _day(value: Any) -> date | None:
    """A date as spreadsheets and Tally write it. 03/04/2026 is 3 April, as elsewhere in DataGram."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    found = parse_date(value)
    try:
        return date.fromisoformat((found or str(value or ""))[:10])
    except ValueError:
        return None


def amount(value: Any) -> Decimal | None:
    """A sum of money, or None if it cannot be read. Takes 4,85,000 and 485,000, a currency, (500) and 5,000/-.

    1.234,56 and 1,2 are not read, since dropping their commas would make another number.
    """
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    found = parse_number(text)
    if found is None and "," not in text:
        try:
            found = Decimal(text)  # 4.85E+5, as a spreadsheet may write it
        except InvalidOperation:
            return None
    return found if found is not None and math.isfinite(float(found)) else None  # 1e400 is a Decimal, but not a float


def _number(value: Any) -> float:
    return max(0.0, float(amount(value) or 0))


def _age(start: Any, as_of: date) -> int:
    day = _day(start)
    return max(0, (as_of - day).days) if day else 0


def _evidence(record: dict[str, Any], *fields: str) -> dict[str, Any]:
    attrs = record.get("attributes") or {}
    return {
        "source_file": record.get("source_file", "Unknown source"),
        "source_location": attrs.get("_source_location"),
        "record_type": record.get("record_type", "record"),
        "record_id": record.get("external_id", ""),
        "fields": {field: attrs.get(field) for field in fields if field in attrs},
    }


def _priority(checks: Checks, kind: str, exposure: float, age_days: int, evidence_count: int) -> tuple[int, str, dict[str, int]]:
    value_points = (5, 10, 20, 30)[sum(exposure >= step for step in checks.ranking.value_steps)]
    age_points = min(25, age_days // 3)
    risk_points = getattr(checks, kind).risk_points
    evidence_points = min(20, evidence_count * 7)
    score = min(100, value_points + age_points + risk_points + evidence_points)
    band = "high" if score >= checks.ranking.high_from else "medium" if score >= checks.ranking.medium_from else "low"
    factors = {
        "value": value_points,
        "age": age_points,
        "exception_risk": risk_points,
        "evidence": evidence_points,
    }
    return score, band, factors


def analyse_records(records: list[dict[str, Any]], as_of: date | None = None,
                    checks: Checks | None = None) -> list[dict[str, Any]]:
    """Return explainable cash-flow cases from normalised source records."""
    as_of = as_of or date.today()
    if checks is None:
        from .cashflow_settings import Checks  # not at the top: the check in the browser has no pydantic
        checks = Checks()
    missing = not_in_bank(records, checks.receipt_not_in_bank.wait_days) if checks.receipt_not_in_bank.enabled else []
    absent = {str(r.get("external_id")) for group in missing for r in group}
    records, _ = as_receipts(records)
    orders = {
        (r.get("attributes") or {}).get("order_ref", r.get("external_id")): r
        for r in records if r.get("record_type") == "order"
    }
    deliveries = [r for r in records if r.get("record_type") == "delivery"]
    invoices = [r for r in records if r.get("record_type") == "invoice"]
    payments = [r for r in records if r.get("record_type") == "payment"]

    by_invoice_number: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for invoice in invoices:
        attrs = invoice.get("attributes") or {}
        number = str(attrs.get("invoice_number") or invoice.get("external_id") or "").strip().casefold()
        if number:
            by_invoice_number[number].append(invoice)
    duplicate_numbers = {number for number, group in by_invoice_number.items() if len(group) > 1}
    valid_invoice_refs = set(by_invoice_number)
    payments_by_invoice: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for payment in payments:
        payment_attrs = payment.get("attributes") or {}
        invoice_ref = str(payment_attrs.get("invoice_ref") or "").strip().casefold()
        for ref in payment_attrs.get("_shares") or ([invoice_ref] if invoice_ref else []):
            payments_by_invoice[ref].append(payment)
    invoice_order_refs = {
        str((r.get("attributes") or {}).get("order_ref") or "").strip().casefold()
        for r in invoices
    }

    cases: list[dict[str, Any]] = []
    open_balances: dict[float, list[str]] = defaultdict(list)

    def add_case(
        kind: str,
        title: str,
        customer: str,
        reference: str,
        order_ref: str,
        exposure: float,
        age_days: int,
        evidence: list[dict[str, Any]],
        explanation: str,
        recommendation: str,
        fingerprint_refs: list[str],
    ) -> None:
        exposure = round(max(0.0, exposure), 2)
        if exposure <= 0 or not getattr(checks, kind).enabled:
            return
        score, band, factors = _priority(checks, kind, exposure, max(0, age_days), len(evidence))
        fingerprint_source = "|".join([kind, *sorted(fingerprint_refs)])
        fingerprint = hashlib.sha256(fingerprint_source.encode("utf-8")).hexdigest()
        cases.append({
            "fingerprint": fingerprint,
            "kind": kind,
            "title": title,
            "customer": customer or "Unknown customer",
            "reference": reference,
            "order_ref": order_ref,
            "exposure": exposure,
            "age_days": max(0, age_days),
            "priority_score": score,
            "priority": band,
            "score_factors": factors,
            "evidence": evidence,
            "explanation": explanation,
            "recommendation": recommendation,
        })

    # A delivery with proof of delivery but no invoice linked to its order is billable exposure.
    for delivery in deliveries:
        attrs = delivery.get("attributes") or {}
        order_ref = str(attrs.get("order_ref") or "").strip()
        if not order_ref or not attrs.get("pod_ref") or order_ref.casefold() in invoice_order_refs:
            continue
        # A delivery without a readable date is still shown, because its age is unknown rather than zero.
        if _day(attrs.get("delivery_date")) and _age(attrs.get("delivery_date"), as_of) < checks.delivered_not_invoiced.wait_days:
            continue
        order = orders.get(order_ref)
        amount = _number(attrs.get("delivered_amount"))
        customer = str(attrs.get("customer") or (order or {}).get("attributes", {}).get("customer") or "")
        evidence = [_evidence(delivery, "delivery_ref", "order_ref", "delivered_amount", "delivery_date", "pod_ref")]
        if order:
            evidence.append(_evidence(order, "po_ref", "po_amount", "customer"))
        add_case(
            "delivered_not_invoiced",
            f"Delivered value not invoiced · {order_ref}",
            customer, str(attrs.get("delivery_ref") or delivery.get("external_id") or ""),
            order_ref, amount, _age(attrs.get("delivery_date"), as_of), evidence,
            "Delivery evidence exists, but no invoice is linked to this sales order in the records analysed.",
            "Confirm the delivery and purchase-order match, then prepare the customer invoice for review.",
            [str(delivery.get("external_id")), order_ref],
        )

    # Duplicate invoice numbers are treated as one control exception, not two recoverable amounts.
    for number, group in by_invoice_number.items():
        if number not in duplicate_numbers:
            continue
        first = group[0]
        attrs = first.get("attributes") or {}
        amount = max(_number((row.get("attributes") or {}).get("invoice_amount")) for row in group)
        evidence = [_evidence(row, "invoice_number", "invoice_amount", "order_ref", "invoice_date")
                    for row in group]
        add_case(
            "duplicate_invoice",
            f"Possible duplicate invoice · {attrs.get('invoice_number') or number}",
            str(attrs.get("customer") or ""), str(attrs.get("invoice_number") or number),
            str(attrs.get("order_ref") or ""), amount,
            max((_age((row.get("attributes") or {}).get("invoice_date"), as_of) for row in group), default=0),
            evidence,
            f"The same invoice number appears in {len(group)} source records. The amount is shown once to avoid double-counting exposure.",
            "Compare the source documents and ledger posting; retain one valid invoice record and document the duplicate decision.",
            [str(row.get("external_id")) for row in group],
        )

    for invoice in invoices:
        attrs = invoice.get("attributes") or {}
        number = str(attrs.get("invoice_number") or invoice.get("external_id") or "")
        normal_number = number.strip().casefold()
        if normal_number in duplicate_numbers:
            continue
        order_ref = str(attrs.get("order_ref") or "").strip()
        order = orders.get(order_ref)
        amount = _number(attrs.get("invoice_amount"))
        linked_receipts = payments_by_invoice.get(normal_number, [])
        # A bank line and a receipt in the books may be the same money, so the two are not added either.
        receipt_paid = max(sum(
            _number((attributes.get("_shares") or {}).get(normal_number, attributes.get("payment_amount")))
            for payment in linked_receipts if bool((attributes := payment.get("attributes") or {}).get("_bank_line")) is from_bank
        ) for from_bank in (False, True))
        invoice_paid = _number(attrs.get("paid_amount"))
        # Both sources may overlap: invoice paid_amount is usually cumulative,
        # while the uploaded receipt export may be a full history or a subset.
        # Use the larger aggregate rather than adding them, which avoids
        # double-counting but does not understate an invoice when only some
        # receipt vouchers were included in the export.
        paid = max(invoice_paid, receipt_paid)
        balance = max(0.0, amount - paid)
        if balance:
            open_balances[round(balance, 2)].append(number)
        due = _day(attrs.get("due_date"))
        invoice_date = attrs.get("invoice_date")
        customer = str(attrs.get("customer") or "")

        if order:
            order_attrs = order.get("attributes") or {}
            po_amount = _number(order_attrs.get("po_amount"))
            difference = abs(amount - po_amount)
            tolerance = max(checks.po_mismatch.tolerance_amount, po_amount * checks.po_mismatch.tolerance_percent / 100)
            if po_amount > 0 and difference > tolerance:
                evidence = [
                    _evidence(invoice, "invoice_number", "invoice_amount", "order_ref", "po_ref"),
                    _evidence(order, "po_ref", "po_amount", "customer"),
                ]
                add_case(
                    "po_mismatch",
                    f"Purchase-order mismatch · {number}",
                    customer, number, order_ref, difference, _age(invoice_date, as_of), evidence,
                    f"Invoice amount {rupees(amount)} differs from the linked PO amount {rupees(po_amount)} by {rupees(difference)}.",
                    "Check approved PO changes, tax/freight treatment and invoice lines before requesting payment.",
                    [str(invoice.get("external_id")), str(order.get("external_id"))],
                )

        if balance > checks.short_payment.minimum_balance and paid > 0:
            evidence = [_evidence(invoice, "invoice_number", "invoice_amount", "paid_amount", "due_date", "order_ref")]
            evidence.extend(
                _evidence(payment, "payment_ref", "invoice_ref", "payment_amount", "payment_date", "bank_ref", "narration")
                for payment in linked_receipts
            )
            payment_basis = "the larger of invoice-reported paid amount and linked receipt allocations (not their sum)"
            tds = looks_like_tds(amount, balance)
            add_case(
                "short_payment",
                f"Short payment · {number}",
                customer, number, order_ref, balance, _age(due, as_of), evidence,
                f"{rupees(paid)} is recorded against {rupees(amount)} using {payment_basis}; {rupees(balance)} remains open."
                + (f" The open amount equals {tds}." if tds else ""),
                "Ask for the TDS certificate or find the deduction in your tax credit statement. Once it is there, book it as tax paid and do not chase the customer for it."
                if tds else
                "Match the remittance advice and deductions, then route any unsupported short-pay reason to the account owner.",
                [str(invoice.get("external_id"))],
            )
        elif (balance > checks.overdue_invoice.minimum_balance and paid <= 0 and due
              and due + timedelta(days=checks.overdue_invoice.grace_days) < as_of):
            evidence = [_evidence(invoice, "invoice_number", "invoice_amount", "due_date", "invoice_date", "order_ref")]
            if order:
                evidence.append(_evidence(order, "po_ref", "po_amount", "customer"))
            add_case(
                "overdue_invoice",
                f"Overdue invoice · {number}",
                customer, number, order_ref, balance, _age(due, as_of), evidence,
                f"Invoice {rupees(amount)} has no allocated payment and passed its due date.",
                "Verify delivery acceptance and open disputes, then prepare an evidence-backed collection follow-up.",
                [str(invoice.get("external_id"))],
            )

    for payment in payments:
        attrs = payment.get("attributes") or {}
        invoice_ref = str(attrs.get("invoice_ref") or "").strip()
        if attrs.get("_shares") or (invoice_ref and invoice_ref.casefold() in valid_invoice_refs):
            continue
        if not attrs.get("_bank_line") and str(payment.get("external_id")) in absent:
            continue  # one case for one sum: whether the money came at all is the first question
        amount = _number(attrs.get("payment_amount"))
        evidence = [_evidence(payment, "payment_ref", "invoice_ref", "payment_amount", "payment_date", "bank_ref", "narration")]
        explanation = "A bank receipt is present, but its invoice reference does not match an invoice number in the analysed records."
        if attrs.get("_bank_line"):
            explanation = ("The bank statement shows this money, but its narration can be read as more than one invoice number."
                           if attrs.get("_unsure_invoice") else
                           "The bank statement shows this money, but its narration names several invoices and it is not their exact sum, so it is not divided."
                           if attrs.get("_names_invoices") else
                           "The bank statement shows this money, but its narration names no invoice number in the analysed records.")
        same = open_balances.get(round(amount, 2), [])
        hint = f" The amount equals the open balance of invoice {same[0]}, which may be a coincidence." if len(same) == 1 else ""
        add_case(
            "unmatched_payment",
            f"Unmatched receipt · {attrs.get('payment_ref') or payment.get('external_id')}",
            str(attrs.get("customer") or ""), invoice_ref or str(attrs.get("payment_ref") or ""),
            str(attrs.get("order_ref") or ""), amount, _age(attrs.get("payment_date"), as_of), evidence,
            explanation,
            "Match the bank narration, customer remittance and open receivables before allocating the receipt." + hint,
            [str(payment.get("external_id"))],
        )

    for group in missing:
        attrs = group[0].get("attributes") or {}
        reference = str(attrs.get("payment_ref") or group[0].get("external_id") or "")
        add_case(
            "receipt_not_in_bank",
            f"Receipt not in the bank statement · {reference}",
            str(attrs.get("customer") or ""), reference, str(attrs.get("order_ref") or ""),
            sum(_number((r.get("attributes") or {}).get("payment_amount")) for r in group),
            max(_age((r.get("attributes") or {}).get("payment_date"), as_of) for r in group),
            [_evidence(r, "payment_ref", "invoice_ref", "payment_amount", "payment_date", "bank_ref") for r in group],
            "The books show this receipt, but the bank statements that cover its date and the days after it do not.",
            "Check whether it was cash, went to another bank account, or did not clear. Until then, do not count it as collected.",
            [str(r.get("external_id")) for r in group],
        )

    return sorted(cases, key=lambda item: (-item["priority_score"], -item["exposure"], item["kind"]))


def sample_records(as_of: date | None = None) -> list[dict[str, Any]]:
    """Small, clearly synthetic Indian B2B order-to-cash scenario for product demonstrations."""
    today = as_of or date.today()

    def ago(days: int) -> str:
        return (today - timedelta(days=days)).isoformat()

    def ahead(days: int) -> str:
        return (today + timedelta(days=days)).isoformat()

    return [
        {"record_type": "order", "external_id": "SO-4001", "source_file": "sales_orders.xlsx", "origin": "synthetic",
         "attributes": {"order_ref": "SO-4001", "customer": "Meridian Components", "po_ref": "PO-8841",
                        "po_amount": 485000, "order_date": ago(60)}},
        {"record_type": "order", "external_id": "SO-4002", "source_file": "sales_orders.xlsx", "origin": "synthetic",
         "attributes": {"order_ref": "SO-4002", "customer": "Northstar Pumps", "po_ref": "PO-8842",
                        "po_amount": 235000, "order_date": ago(24)}},
        {"record_type": "order", "external_id": "SO-4003", "source_file": "sales_orders.xlsx", "origin": "synthetic",
         "attributes": {"order_ref": "SO-4003", "customer": "Veda Industrial", "po_ref": "PO-8843",
                        "po_amount": 98000, "order_date": ago(16)}},
        {"record_type": "order", "external_id": "SO-4004", "source_file": "sales_orders.xlsx", "origin": "synthetic",
         "attributes": {"order_ref": "SO-4004", "customer": "Apex Motion", "po_ref": "PO-8844",
                        "po_amount": 74000, "order_date": ago(12)}},
        {"record_type": "order", "external_id": "SO-4005", "source_file": "sales_orders.xlsx", "origin": "synthetic",
         "attributes": {"order_ref": "SO-4005", "customer": "Orion Industrial", "po_ref": "PO-8845",
                        "po_amount": 360000, "order_date": ago(18)}},
        {"record_type": "delivery", "external_id": "DN-4005", "source_file": "delivery_challans.pdf", "origin": "synthetic",
         "attributes": {"delivery_ref": "DN-4005", "order_ref": "SO-4005", "customer": "Orion Industrial",
                        "delivered_amount": 360000, "delivery_date": ago(16), "pod_ref": "POD-4005"}},
        {"record_type": "invoice", "external_id": "INV-2201", "source_file": "sales_invoices.csv", "origin": "synthetic",
         "attributes": {"invoice_number": "INV-2201", "order_ref": "SO-4001", "customer": "Meridian Components",
                        "po_ref": "PO-8841", "invoice_amount": 485000, "paid_amount": 0,
                        "invoice_date": ago(90), "due_date": ago(54)}},
        {"record_type": "invoice", "external_id": "INV-2202", "source_file": "sales_invoices.csv", "origin": "synthetic",
         "attributes": {"invoice_number": "INV-2202", "order_ref": "SO-4002", "customer": "Northstar Pumps",
                        "po_ref": "PO-8842", "invoice_amount": 235000, "paid_amount": 165000,
                        "invoice_date": ago(18), "due_date": ahead(8)}},
        {"record_type": "invoice", "external_id": "INV-2203", "source_file": "sales_invoices.csv", "origin": "synthetic",
         "attributes": {"invoice_number": "INV-2203", "order_ref": "SO-4003", "customer": "Veda Industrial",
                        "po_ref": "PO-8843", "invoice_amount": 128000, "paid_amount": 0,
                        "invoice_date": ago(9), "due_date": ahead(25)}},
        {"record_type": "invoice", "external_id": "INV-2204-A", "source_file": "sales_invoices.csv", "origin": "synthetic",
         "attributes": {"invoice_number": "INV-2204", "order_ref": "SO-4004", "customer": "Apex Motion",
                        "po_ref": "PO-8844", "invoice_amount": 74000, "paid_amount": 0,
                        "invoice_date": ago(8), "due_date": ahead(20)}},
        {"record_type": "invoice", "external_id": "INV-2204-B", "source_file": "invoice_archive.pdf", "origin": "synthetic",
         "attributes": {"invoice_number": "INV-2204", "order_ref": "SO-4004", "customer": "Apex Motion",
                        "po_ref": "PO-8844", "invoice_amount": 74000, "paid_amount": 0,
                        "invoice_date": ago(8), "due_date": ahead(20)}},
        {"record_type": "payment", "external_id": "PAY-9001", "source_file": "bank_statement.xlsx", "origin": "synthetic",
         "attributes": {"payment_ref": "PAY-9001", "invoice_ref": "INV-UNKNOWN-77", "customer": "Apex Motion",
                        "payment_amount": 89000, "payment_date": ago(5), "bank_ref": "UTR-AX-882901"}},
    ]

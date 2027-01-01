"""Read-only ingestion of TallyPrime XML voucher exports.

This parser never sends data to Tally and never creates or alters accounting vouchers.
It converts only recognisable sales orders, sales vouchers and receipt vouchers into
DataGram's canonical CashFlow import preview.
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from xml.etree.ElementTree import Element

from defusedxml import ElementTree as ET


class TallyXmlError(ValueError):
    """Raised when an XML file is not a usable TallyPrime voucher export."""


def _tag(element: Element) -> str:
    return str(element.tag).rsplit("}", 1)[-1].upper()


def _direct_text(element: Element, names: set[str]) -> str:
    for child in list(element):
        if _tag(child) in names and child.text:
            value = child.text.strip()
            if value:
                return value
    return ""


def _text(element: Element, *names: str) -> str:
    wanted = {name.upper() for name in names}
    direct = _direct_text(element, wanted)
    if direct:
        return direct
    for child in element.iter():
        if child is element or _tag(child) not in wanted or not child.text:
            continue
        value = child.text.strip()
        if value:
            return value
    return ""


def _decimal(value: str) -> Decimal:
    try:
        return Decimal(value.replace(",", "").replace("₹", "").strip())
    except (InvalidOperation, AttributeError):
        return Decimal("0")


def _money(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.01")), "f")


def _iso_date(value: str) -> str:
    raw = value.strip()
    if not raw:
        return ""
    for pattern in ("%Y%m%d", "%Y-%m-%d", "%d-%b-%Y", "%d-%B-%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(raw, pattern).date().isoformat()
        except ValueError:
            continue
    try:
        return date.fromisoformat(raw[:10]).isoformat()
    except ValueError:
        return ""


def _voucher_type(voucher: Element) -> str:
    return (_text(voucher, "VOUCHERTYPENAME") or voucher.attrib.get("VCHTYPE", "")).strip()


def _ledger_entries(voucher: Element) -> list[Element]:
    # Tally exports use one of these list names depending on the export shape.
    return [
        child for child in list(voucher)
        if _tag(child) in {"ALLLEDGERENTRIES.LIST", "LEDGERENTRIES.LIST"}
    ]


def _party_name(voucher: Element, entries: list[Element]) -> str:
    party = _text(voucher, "PARTYLEDGERNAME", "PARTYNAME", "BASICBUYERNAME")
    if party:
        return party
    for entry in entries:
        if _text(entry, "ISPARTYLEDGER").casefold() in {"yes", "true", "1"}:
            name = _text(entry, "LEDGERNAME")
            if name:
                return name
    return ""


def _party_entries(party: str, entries: list[Element]) -> list[Element]:
    matched = [
        entry for entry in entries
        if _text(entry, "ISPARTYLEDGER").casefold() in {"yes", "true", "1"}
        or (party and _text(entry, "LEDGERNAME").casefold() == party.casefold())
    ]
    return matched


def _who_paid(voucher: Element, party: str, entries: list[Element]) -> list[tuple[str, Decimal, list[Element]]]:
    """Each customer of a receipt with the amount and the entries.

    Tally can mark the bank or cash as a party too, and name it as the party of the voucher. The money came from whoever is credited,
    so the debited side is left out.
    """
    def debited(entry: Element) -> bool:
        said = _direct_text(entry, {"ISDEEMEDPOSITIVE"}).casefold()
        # Without that mark the sign tells, where there are both: Tally writes a debit with a minus.
        return said in {"yes", "true", "1"} if said else both and _decimal(_text(entry, "AMOUNT")) < 0

    amounts = [_decimal(_text(entry, "AMOUNT")) for entry in entries]
    both = min(amounts, default=Decimal(0)) < 0 < max(amounts, default=Decimal(0))
    bank = {_text(entry, "LEDGERNAME").casefold() for entry in entries if debited(entry)}
    paid: dict[str, list[Element]] = {}
    for entry in _party_entries(party, entries):
        if not debited(entry):
            paid.setdefault(_text(entry, "LEDGERNAME") or party, []).append(entry)
    found = [(name, abs(sum((_decimal(_text(e, "AMOUNT")) for e in its), Decimal(0))), its) for name, its in paid.items()]
    if found := [x for x in found if x[1]]:
        return found
    direct = abs(_decimal(_direct_text(voucher, {"AMOUNT"})))
    return [("" if party.casefold() in bank else party, direct, [])] if direct else []


def _voucher_amount(voucher: Element, party_entries: list[Element]) -> Decimal:
    amounts = [_decimal(_text(entry, "AMOUNT")) for entry in party_entries]
    total = sum(amounts, Decimal("0"))
    if total:
        return abs(total)
    direct = _decimal(_direct_text(voucher, {"AMOUNT"}))
    if direct:
        return abs(direct)
    # Sales-order exports can carry the value on inventory entries rather than
    # a party ledger posting. Use the signed total of those item lines as a
    # best-effort amount; never sum all ledger entries, which would double count
    # the debit and credit sides of a voucher.
    inventory_amounts = [
        _decimal(_text(entry, "AMOUNT"))
        for entry in list(voucher)
        if _tag(entry) == "ALLINVENTORYENTRIES.LIST"
    ]
    return abs(sum(inventory_amounts, Decimal("0")))


def _identity(voucher: Element, voucher_type: str, number: str, day: str, index: int) -> str:
    # TallyPrime commonly emits stable voucher identifiers as XML attributes
    # (REMOTEID / VCHKEY / MASTERID), but some export shapes use child elements.
    stable = next(
        (value.strip() for key, value in voucher.attrib.items()
         if key.upper() in {"REMOTEID", "GUID", "VCHKEY", "MASTERID", "ALTERID"} and value.strip()),
        "",
    ) or _text(voucher, "GUID", "REMOTEID", "VCHKEY", "MASTERID", "ALTERID")
    if stable:
        return stable[:120]
    reference = number or f"row-{index}"
    return f"{voucher_type}:{reference}:{day or 'undated'}:{index}"[:120]


def _voucher_rows(
    vouchers: list[Element], max_rows: int
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    invoice_rows: list[dict[str, Any]] = []
    order_rows: list[dict[str, Any]] = []
    payment_rows: list[dict[str, Any]] = []
    warnings: list[str] = []
    skipped_cancelled = 0
    skipped_unmapped = 0

    for index, voucher in enumerate(vouchers, start=1):
        if index > max_rows:
            raise TallyXmlError(f"The export contains more than {max_rows} vouchers")
        action = voucher.attrib.get("ACTION", "").strip().casefold()
        if action in {"cancel", "delete"} or any(
            _text(voucher, flag).casefold() in {"yes", "true", "1"}
            for flag in ("ISCANCELLED", "ISDELETED")
        ):
            skipped_cancelled += 1
            continue

        kind = _voucher_type(voucher)
        kind_fold = kind.casefold().strip()
        number = _text(voucher, "VOUCHERNUMBER", "REFERENCE")
        day = _iso_date(_text(voucher, "DATE", "VOUCHERDATE"))
        entries = _ledger_entries(voucher)
        party = _party_name(voucher, entries)
        party_entries = _party_entries(party, entries)
        amount = _voucher_amount(voucher, party_entries)
        identity = _identity(voucher, kind or "Voucher", number, day, index)
        customer_order = {
            "Customer": party,
            "Tally Voucher ID": identity,
            "_source_voucher_row": index,
        }

        if "sales order" in kind_fold:
            if not number or amount <= 0:
                skipped_unmapped += 1
                continue
            po_ref = _text(voucher, "BUYERORDERNO", "ORDERNO", "POREF")
            order_rows.append({
                "Order ID": identity,
                "Order Reference": number,
                **customer_order,
                "PO Reference": po_ref,
                "PO Amount": _money(amount),
                "Order Date": day,
            })
            continue

        if kind_fold in {"sales", "sales invoice"} or kind_fold.endswith(" sales invoice"):
            if not number or amount <= 0:
                skipped_unmapped += 1
                continue
            invoice_rows.append({
                "Invoice Number": number,
                **customer_order,
                "Invoice Amount": _money(amount),
                "Invoice Date": day,
                "Due Date": _iso_date(_text(voucher, "DUEDATE", "BILLDUEDATE")),
                "Order Reference": _text(voucher, "ORDERNO", "ORDERREF"),
                "PO Reference": _text(voucher, "BUYERORDERNO", "POREF"),
            })
            continue

        # Only receipt vouchers are cash inflows. Payment vouchers are disbursements
        # and must not be mistaken for customer collections.
        # A receipt note says that goods came in, and not money.
        if "receipt" in kind_fold and "receipt note" not in kind_fold:
            paid = _who_paid(voucher, party, entries)
            if not paid:
                skipped_unmapped += 1
                continue

            def payment(end: str, customer: str, value: Decimal, invoice: str = "") -> dict[str, Any]:
                return {
                    "Payment ID": f"{identity}{end}"[:120],
                    "Payment Reference": number or identity,
                    "Invoice Reference": invoice,
                    **customer_order,
                    "Customer": customer,
                    "Payment Amount": _money(value),
                    "Payment Date": day,
                    "Bank Reference": _text(voucher, "UTRNUMBER", "BANKREFERENCENO"),
                }

            bill = 0
            for nth, (customer, value, its) in enumerate(paid, start=1):
                more = f":{nth}" if nth > 1 else ""  # the first customer keeps the plain ID
                left = value
                allocations = [
                    child for entry in its for child in entry.iter()
                    if child is not entry and _tag(child) == "BILLALLOCATIONS.LIST"
                    and _text(child, "NAME") and _decimal(_text(child, "AMOUNT"))
                ]
                for allocation in allocations:
                    bill += 1
                    allocated = abs(_decimal(_text(allocation, "AMOUNT")))
                    left -= allocated
                    payment_rows.append(payment(f":{bill}", customer, allocated, _text(allocation, "NAME")))
                if not allocations:
                    payment_rows.append(payment(f":customer{more}" if more else "", customer, value))
                elif left > Decimal("0.01"):
                    payment_rows.append(payment(f":unallocated{more}", customer, left))
                    warnings.append(f"Receipt {number or identity} has {_money(left)} not allocated to an invoice")
            continue

        skipped_unmapped += 1

    if skipped_cancelled:
        warnings.append(f"{skipped_cancelled} cancelled or deleted voucher(s) were excluded")
    if skipped_unmapped:
        warnings.append(f"{skipped_unmapped} voucher(s) were not mapped to supported CashFlow records")
    return invoice_rows, order_rows, payment_rows, warnings


def preview_tally_xml(data: bytes, filename: str, max_rows: int = 5000) -> dict[str, Any]:
    """Convert a TallyPrime voucher export into preview tables for the CashFlow wizard."""
    if not data:
        raise TallyXmlError("The selected Tally XML file is empty")
    try:
        root = ET.fromstring(data)
    except Exception as exc:
        raise TallyXmlError("The file is not valid, safe XML") from exc
    if _tag(root) != "ENVELOPE":
        raise TallyXmlError("Expected a TallyPrime ENVELOPE export")
    line_error = next((node for node in root.iter() if _tag(node) == "LINEERROR" and (node.text or "").strip()), None)
    if line_error is not None:
        raise TallyXmlError("TallyPrime reported an error in this export")
    status = _text(root, "STATUS")
    if status == "0":
        raise TallyXmlError("TallyPrime returned a failed export status")

    vouchers = [node for node in root.iter() if _tag(node) == "VOUCHER"]
    if not vouchers:
        raise TallyXmlError("No voucher records were found. Export vouchers from TallyPrime as XML.")
    invoices, orders, payments, warnings = _voucher_rows(vouchers, max_rows)
    if max(len(invoices), len(orders), len(payments)) > max_rows:
        raise TallyXmlError(f"The export produces more than {max_rows} normalized records in one voucher type")
    tables: list[dict[str, Any]] = []

    specs = [
        ("Sales invoices", "invoice", ["Invoice Number", "Tally Voucher ID", "Customer", "Invoice Amount",
                                       "Invoice Date", "Due Date", "Order Reference", "PO Reference"], invoices),
        ("Sales orders", "order", ["Order ID", "Order Reference", "Tally Voucher ID", "Customer",
                                   "PO Reference", "PO Amount", "Order Date"], orders),
        ("Receipts", "payment", ["Payment ID", "Payment Reference", "Invoice Reference", "Tally Voucher ID",
                                 "Customer", "Payment Amount", "Payment Date", "Bank Reference"], payments),
    ]
    for name, record_type, columns, rows in specs:
        if rows:
            locations = []
            preview_rows = []
            for row_index, row in enumerate(rows, start=1):
                source_row = int(row.pop("_source_voucher_row", row_index))
                locations.append({"sheet": "Tally Vouchers", "row": source_row})
                preview_rows.append(row)
            tables.append({
                "name": f"{filename.rsplit('.', 1)[0]} / {name}",
                "part": name,
                "record_type_hint": record_type,
                "columns": columns,
                "row_count": len(preview_rows),
                "rows": preview_rows,
                "locations": locations,
                "notes": ["Read-only TallyPrime voucher export. DataGram will not alter Tally records."],
            })
    if not tables:
        raise TallyXmlError("No supported sales orders, sales invoices or receipt vouchers were found")
    return {
        "filename": filename,
        "format": "tally-xml",
        "row_limit": max_rows,
        "warnings": warnings,
        "tables": tables,
    }

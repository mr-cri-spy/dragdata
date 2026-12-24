"""Money received in a bank statement, and which invoice each line pays.

A line pays an invoice only if its narration names exactly one invoice number we know. This is worked out each time
the checks run, so an invoice that is imported after the statement is found too.

* A line with the reference and the amount of a receipt in the books is that receipt, and is not counted again.
* A line that names several invoices is divided only if it pays them all exactly, or all of them less one rate of TDS.
  Otherwise, and if it names none, it stays open for a person.
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict
from datetime import date, timedelta
from typing import Any

from .profiling import parse_date, parse_number

BANK = "bank"
PAID_OUT = "money paid out"
# How statements mark the side of a line where there is one column of amounts.
IN = {"cr", "c", "credit", "deposit", "+"}
OUT = {"dr", "d", "debit", "withdrawal", "-"}
_PIECE = re.compile(r"[^\W\d_]+|\d+")
_INVOICE_WORDS = {"inv", "invoice", "invoices", "bill", "bills"}
_FILLERS = {"no", "nos", "number", "num"}


# TDS that Indian businesses keep back when they pay each other: goods, contractors, services and rent, professional fees.
# It is taken on the amount before GST where the invoice shows GST apart.
TDS_RATES = (0.1, 1, 2, 10)
GST_RATES = (18, 5, 0)
TDS_FROM = 10_000  # on a small invoice too many sums would look like TDS


def _money(attrs: dict[str, Any], field: str = "payment_amount") -> float:
    return float(parse_number(str(attrs.get(field) or "")) or 0)


def _pieces(text: Any) -> list[str]:
    """The words and numbers of a text. Banks drop the marks between them: INV-2201 becomes INV2201 or INV 2201."""
    return _PIECE.findall(str(text or "").casefold())


def line_ids(lines: list[dict[str, Any]]) -> list[str]:
    """An ID for each line, the same in every statement that holds it, so that months may overlap.

    Two lines that say the same on one day are two payments: the second in a file has another ID than the first.
    """
    seen: Counter = Counter()
    out = []
    for line in lines:
        said = "|".join((str(line.get("payment_date") or "")[:10], f"{_money(line):.2f}",
                         " ".join(_pieces(line.get("narration")))))
        seen[said] += 1
        out.append(f"bank:{str(line.get('payment_date') or '')[:10]}:"
                   + hashlib.sha256(f"{said}|{seen[said]}".encode()).hexdigest()[:16])
    return out


class _Names:
    """Finds known names in a text by whole pieces, so INV-22 is not found in INV-220.

    Statements cut a narration after so many letters, also inside a number, so a name may have one piece more than it
    should. Such a name does not win over a shorter one inside it: "INV-2201 5" may be either.
    """

    def __init__(self, names: dict[str, set[str]]):
        self.names = names
        self.size = {key: max(len(_pieces(n)) for n in group) for key, group in names.items()}
        self.longest = max(self.size.values(), default=0) + 1

    def find(self, text: Any) -> tuple[set[str], set[str]]:
        """The names in a text, and those of them that are only one of several ways to read the same words."""
        pieces = _pieces(text)
        hits = []
        for i in range(len(pieces)):
            key = ""
            for j in range(i, min(len(pieces), i + self.longest)):
                key += pieces[j]
                if key not in self.names or (key.isdigit() and not _after_invoice(pieces, i)):
                    continue
                hits.append((i, j, key))
        inner = {h for h in hits for o in hits if o != h and o[0] <= h[0] and h[1] <= o[1]
                 and o[1] - o[0] < self.size[o[2]]}
        hits = [h for h in hits if h not in inner]
        unsure = {h for h in hits if len(self.names[h[2]]) > 1 or any(
            o != h and o[0] <= h[1] and h[0] <= o[1] for o in hits)}
        return {n for h in hits for n in self.names[h[2]]}, {n for h in unsure for n in self.names[h[2]]}


def _after_invoice(pieces: list[str], i: int) -> bool:
    """Whether a number stands after the word invoice. A bare number may be anything, such as a date or an account."""
    while i and pieces[i - 1] in _FILLERS:
        i -= 1
    return i > 0 and pieces[i - 1] in _INVOICE_WORDS


def as_receipts(records: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], set[str]]:
    """The records with each bank line as a receipt, and the IDs of lines that a receipt in the books already covers."""
    lines = [r for r in records if r.get("record_type") == BANK]
    if not lines:
        return records, set()
    others = [r for r in records if r.get("record_type") != BANK]
    numbers: dict[str, set[str]] = defaultdict(set)
    written: dict[str, str] = {}
    owed: dict[str, list[tuple[float, float]]] = defaultdict(list)  # per invoice number, all of it and what is open
    booked: dict[str, float] = defaultdict(float)
    for r in others:
        attrs = r.get("attributes") or {}
        if r.get("record_type") == "invoice":
            number = str(attrs.get("invoice_number") or r.get("external_id") or "").strip()
            whole = _money(attrs, "invoice_amount")
            owed[number.casefold()].append((whole, whole - _money(attrs, "paid_amount")))
            key = "".join(_pieces(number))
            if len(key) >= 4:
                numbers[key].add(number.casefold())
                written.setdefault(number.casefold(), number)
        elif r.get("record_type") == "payment":
            for key in {"".join(_pieces(attrs.get(f))) for f in ("bank_ref", "payment_ref")}:
                if len(key) >= 8 and any(c.isdigit() for c in key):
                    booked[key] += _money(attrs)
    find = _Names(numbers)
    out, covered = list(others), set()
    for line in lines:
        attrs = dict(line.get("attributes") or {})
        money = _money(attrs)
        said = [_pieces(attrs.get("bank_ref")), _pieces(attrs.get("narration"))]
        if any(abs(booked[key] - money) < 1 for key in _joined(said, booked)):
            covered.add(str(line.get("id") or ""))
            continue
        (named, unsure), (more, doubt) = find.find(attrs.get("narration")), find.find(attrs.get("bank_ref"))
        named, unsure = named | more, unsure | doubt
        attrs["_bank_line"] = True
        attrs["_names_invoices"] = len(named)
        if unsure:
            attrs["_unsure_invoice"] = True  # a person decides which invoice is meant
        elif len(named) == 1:
            attrs["invoice_ref"] = written[next(iter(named))]
        elif shares := _shares(money, {n: owed[n] for n in sorted(named)}):
            attrs["_shares"] = shares
            attrs["_invoice_refs"] = [written[n] for n in shares]
        attrs.setdefault("payment_ref", attrs.get("bank_ref") or f"Bank line of {str(attrs.get('payment_date') or '')[:10]}")
        out.append({**line, "record_type": "payment", "attributes": attrs})
    return out, covered


def _shares(money: float, owed: dict[str, list[tuple[float, float]]]) -> dict[str, float]:
    """What is paid of each invoice that a line names, once the line has paid all of them, or all that was open on them."""
    if owed and all(len(same) == 1 for same in owed.values()):
        for part in (0, 1):
            paid = [same[0][part] for same in owed.values()]
            if all(v > 0 for v in paid) and abs(sum(paid) - money) < 1:
                return {n: same[0][0] for n, same in owed.items()}
        wholes = {n: same[0][0] for n, same in owed.items()}
        if min(wholes.values()) >= TDS_FROM:
            for rate, gst in ((r, g) for r in TDS_RATES for g in GST_RATES):
                shares = {n: whole - round(_tds(whole, rate, gst)) for n, whole in wholes.items()}
                if abs(sum(shares.values()) - money) < 1:
                    return shares
    return {}


def _tds(whole: float, rate: float, gst: float) -> float:
    return whole / (100 + gst) * rate


def looks_like_tds(whole: float, still_open: float) -> str:
    """What TDS the open part of an invoice equals, in words, or nothing. Equal sums are a sign and not a proof."""
    if whole < TDS_FROM or still_open <= 0:
        return ""
    off, rate, gst = min((abs(_tds(whole, r, g) - still_open), r, g) for r in TDS_RATES for g in GST_RATES)
    if off >= 1:
        return ""
    return f"{rate:g}% TDS on " + (f"the amount before {gst}% GST" if gst else "the whole amount")


def _joined(texts: list[list[str]], known: dict[str, float]) -> set[str]:
    """Which of the known references stand in the texts, in whole pieces."""
    found = set()
    for pieces in texts:
        for i in range(len(pieces)):
            key = ""
            for piece in pieces[i:i + 8]:
                key += piece
                if key in known:
                    found.add(key)
    return found


def _on(attrs: dict[str, Any]) -> date | None:
    text = str(attrs.get("payment_date") or "")
    try:
        return date.fromisoformat((parse_date(text) or text)[:10])
    except ValueError:
        return None


def _periods(days: set[date]) -> list[tuple[date, date]]:
    """The days that the statements cover, as far as their lines show. A week without a line is still covered."""
    out: list[tuple[date, date]] = []
    for day in sorted(days):
        if out and (day - out[-1][1]).days <= 8:
            out[-1] = (out[-1][0], day)
        else:
            out.append((day, day))
    return out


def not_in_bank(records: list[dict[str, Any]], wait_days: int) -> list[list[dict[str, Any]]]:
    """Receipts in the books that no bank line shows, although the statements cover their day and ``wait_days`` more.

    The parts of one receipt, each for another invoice, are looked at together. A line stands for one receipt only. It
    fits by its reference, by an invoice that it names, or by the same amount around the same day.
    """
    lines = [r.get("attributes") or {} for r in records if r.get("record_type") == BANK]
    periods = _periods({on for a in lines if (on := _on(a))})
    if not periods:
        return []
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in records:
        if r.get("record_type") == "payment":
            attrs = r.get("attributes") or {}
            groups[str(attrs.get("payment_ref") or attrs.get("bank_ref") or r.get("external_id")).strip().casefold()].append(r)

    def day(group: list[dict[str, Any]]) -> date | None:
        return max((d for r in group if (d := _on(r.get("attributes") or {}))), default=None)

    waiting = [g for _, g in sorted(((day(g) or date.min).isoformat() + k, g) for k, g in groups.items())]
    by_reference: dict[str, list[int]] = defaultdict(list)
    by_invoice: dict[str, set[str]] = defaultdict(set)
    for i, group in enumerate(waiting):
        for attrs in (r.get("attributes") or {} for r in group):
            for f in ("bank_ref", "payment_ref"):
                key = "".join(_pieces(attrs.get(f)))
                if len(key) >= 8 and any(c.isdigit() for c in key) and i not in by_reference[key]:
                    by_reference[key].append(i)
            number = str(attrs.get("invoice_ref") or "").strip().casefold()
            if len(key := "".join(_pieces(number))) >= 4:
                by_invoice[key].add(number)
    for r in records:  # so that a line is not taken for this receipt if it may name another invoice
        if r.get("record_type") == "invoice":
            number = str((r.get("attributes") or {}).get("invoice_number") or r.get("external_id") or "").strip().casefold()
            if len(key := "".join(_pieces(number))) >= 4:
                by_invoice[key].add(number)
    find = _Names(by_invoice)
    known = {k: 0.0 for k in by_reference}
    days = [day(g) for g in waiting]
    totals = [sum(_money(r.get("attributes") or {}) for r in g) for g in waiting]
    of_amount: dict[int, list[int]] = defaultdict(list)
    of_invoice: dict[str, list[int]] = defaultdict(list)
    for i, group in enumerate(waiting):
        of_amount[round(totals[i])].append(i)
        for number in {str((r.get("attributes") or {}).get("invoice_ref") or "").strip().casefold() for r in group}:
            of_invoice[number].append(i)
    shown: set[int] = set()
    left = []
    for a in lines:
        hits = {i for key in _joined([_pieces(a.get("bank_ref")), _pieces(a.get("narration"))], known) for i in by_reference[key]}
        shown |= hits
        if not hits:
            named, unsure = find.find(a.get("narration"))
            left.append((a, named - unsure))
    for with_invoice in (True, False):
        rest = []
        for a, named in left:
            on, money = _on(a), _money(a)
            if with_invoice:
                fits = [i for number in sorted(named) for i in of_invoice[number] if i not in shown]
            else:
                near = [i for whole in (-1, 0, 1) for i in of_amount.get(round(money) + whole, ()) if i not in shown]
                fits = [i for i in near if abs(totals[i] - money) < 1 and on and (own := days[i])
                        and -3 <= (on - own).days <= max(wait_days, 3)]
            if with_invoice and abs(sum(totals[i] for i in set(fits)) - money) < 1:
                shown |= set(fits)  # one transfer for several receipts
            elif fits:
                shown.add(min(fits, key=lambda i: abs(totals[i] - money)))
            else:
                rest.append((a, named))
        left = rest
    return [g for i, g in enumerate(waiting) if i not in shown and (own := days[i]) and any(
        start <= own and own + timedelta(days=wait_days) <= end for start, end in periods)]

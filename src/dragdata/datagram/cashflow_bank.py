"""Money received in a bank statement, and which invoice each line pays.

A line pays an invoice only if its narration names exactly one invoice number we know. This is worked out each time
the checks run, so an invoice that is imported after the statement is found too.

* A line with the reference and the amount of a receipt in the books is that receipt, and is not counted again.
* A line that names no invoice, or several, is not divided by guesswork: it stays open for a person.
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict
from typing import Any

from .profiling import parse_number

BANK = "bank"
PAID_OUT = "money paid out"
# How statements mark the side of a line where there is one column of amounts.
IN = {"cr", "c", "credit", "deposit", "+"}
OUT = {"dr", "d", "debit", "withdrawal", "-"}
_PIECE = re.compile(r"[^\W\d_]+|\d+")
_INVOICE_WORDS = {"inv", "invoice", "invoices", "bill", "bills"}
_FILLERS = {"no", "nos", "number", "num"}


def _money(attrs: dict[str, Any]) -> float:
    return float(parse_number(str(attrs.get("payment_amount") or "")) or 0)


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
    """Finds known names in a text by whole pieces, so INV-22 is not found in INV-220."""

    def __init__(self, names: dict[str, set[str]]):
        self.names = names
        self.longest = max((len(_pieces(n)) for group in names.values() for n in group), default=0)

    def find(self, text: Any) -> set[str]:
        pieces = _pieces(text)
        hits = []
        for i in range(len(pieces)):
            key = ""
            for j in range(i, min(len(pieces), i + self.longest)):
                key += pieces[j]
                if key not in self.names or (key.isdigit() and not _after_invoice(pieces, i)):
                    continue
                hits.append((i, j, key))
        inner = {h for h in hits for o in hits if o != h and o[0] <= h[0] and h[1] <= o[1]}
        return {n for h in hits if h not in inner for n in self.names[h[2]]}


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
    booked: dict[str, float] = defaultdict(float)
    for r in others:
        attrs = r.get("attributes") or {}
        if r.get("record_type") == "invoice":
            number = str(attrs.get("invoice_number") or r.get("external_id") or "").strip()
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
        named = find.find(attrs.get("narration")) | find.find(attrs.get("bank_ref"))
        attrs["_bank_line"] = True
        attrs["_names_invoices"] = len(named)
        if len(named) == 1:
            attrs["invoice_ref"] = written[next(iter(named))]
        attrs.setdefault("payment_ref", attrs.get("bank_ref") or f"Bank line of {str(attrs.get('payment_date') or '')[:10]}")
        out.append({**line, "record_type": "payment", "attributes": attrs})
    return out, covered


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

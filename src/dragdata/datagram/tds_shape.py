"""The layout of a file without its contents, so that a reader can be repaired for a file that nobody may see.

Words that a tax statement or a ledger uses for its headings stay. Every other word becomes ``Aaa``, and every digit ``9``.
What is left shows where the columns, the dates and the parts are, and not whose they are. A person reads it before it goes anywhere.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

from .extract import ExtractionError
from .tds_files import MAX_ROWS, PAN, TAN, _rows, open_file, unzip

MAX_SHAPES = 150
MAX_CELLS = 40
_WORDS = frozenset("""
    a above account across add address against aggregate all amount amounts an and annual any are as assessee assessment asset at balance bank bill book booked
    booking books but buyer by carried category certificate challan closing code collected collection collector column company corporate cr
    created creation credit credited creditor current data date dates day debit debited deducted deductee deduction deductor default
    demand deposit deposited detail details digital dr due earlier excel file filed financial for form from gross gst head immovable in income
    information inr interest invoice invoices is landlord ledger legend limit line lines lower made month name narration nature net no not note number of on
    opening or other paid part particulars party payment payments pan permanent person present previous processing property proviso
    purchase quarter rate received receipt receivable reference refund remark remarks report resident row rs rupees sale sales section seller serial
    short sl source sr st statement status sub sum summary supplier surcharge table tan tax taxable taxpayer tds tcs text the till to total
    totals traces transaction transactions txn type under unique up update updated valid value vch virtual voucher vouchers was with year years
    i ii iii iv v vi vii viii ix x xi xii f u p o g h
""".split())
_MONTHS = frozenset("jan feb mar apr may jun jul aug sep sept oct nov dec january february march april june july august september october november december".split())
_SECTION = re.compile(r"\b(?:15[GH]|19\d[A-Z]{1,3}|206C[A-Z]*)\b")  # what a payment is for, or which part
_PIECE = re.compile(r"[^\W\d_]+|\d+")


def _hidden(m: re.Match) -> str:
    said = m[0]
    if said[0].isdigit():
        return "9" * min(len(said), 4) + ("+" if len(said) > 4 else "")
    low = said.casefold()
    if low in _WORDS:
        return said
    return "Mon" if low in _MONTHS else "Aaa"


def hide(text: str) -> str:
    """'Asha Traders, 02-May-2025, 1,250.00' -> 'Aaa Aaa, 99-Mon-9999, 9,999.99'."""
    out, at = [], 0
    for m in re.finditer(f"(?P<pan>{PAN.pattern})|(?P<tan>{TAN.pattern})|(?P<section>(?-i:{_SECTION.pattern}))", text.strip(), re.I):
        out += [_PIECE.sub(_hidden, text.strip()[at:m.start()]), "<PAN>" if m["pan"] else "<TAN>" if m["tan"] else m[0]]
        at = m.end()
    return "".join([*out, _PIECE.sub(_hidden, text.strip()[at:])])[:120]


def _cell(value: Any) -> str:
    if isinstance(value, date):
        return "<a date>"
    if isinstance(value, int | float) and not isinstance(value, bool):
        return "<a number>"
    return hide(str(value)) if value is not None else ""


def layout(kind: str, filename: str, data: bytes, password: str = "") -> str:
    """The report that a person can read, copy and send."""
    if filename.lower().endswith(".zip"):
        filename, data = unzip(filename, data, password)
        zipped = "zip, then "
    else:
        zipped = ""
    ending = re.search(r"\.[a-z]{1,5}$", filename.lower())
    text = ["Layout of a file for TDS Recovery. Names and numbers are hidden.",
            f"File: {'tax credit statement' if kind == 'statement' else 'TDS in the books'}, {zipped}{ending[0] if ending else 'no ending'}"]
    try:
        _, got = open_file(kind, filename, data)
        text.append(f"Read: {len(got.lines):,} lines, {len(got.unread):,} not read, day of the statement {'known' if got.made_on else 'not known'}, "
                    f"tax years {', '.join(got.years) or 'not known'}")
        text += sorted({f"Not read: {hide(re.sub(r'^.*?: ', '', u))}" for u in got.unread})[:10]
        text += [f"Note: {hide(n)}" for n in got.notes]
    except ExtractionError as exc:
        text.append(f"Not read: {exc.message}")
    shapes: dict[str, list[int]] = {}
    rows = 0
    try:
        for rows, (_, row) in enumerate(_rows(filename, data), start=1):
            if rows > MAX_ROWS:
                break
            cells = [_cell(c) for c in row[:MAX_CELLS]]
            while cells and not cells[-1]:
                cells.pop()
            shape = " | ".join(cells) + (f" | and {len(row) - MAX_CELLS} more" if len(row) > MAX_CELLS else "")
            if shape in shapes:
                shapes[shape][1] += 1
            elif len(shapes) < MAX_SHAPES and cells:
                shapes[shape] = [rows, 1]
    except ExtractionError:
        text.append("The rows of the file could not be opened")
        return "\n".join(text)
    text += [f"Rows: {rows:,}, of {len(shapes)} shapes{' or more' if len(shapes) == MAX_SHAPES else ''}. Each shape once, with its first row and how often it comes:", ""]
    text += [f"{first} (x{often}): {shape}" for shape, (first, often) in shapes.items()]
    return "\n".join(text)

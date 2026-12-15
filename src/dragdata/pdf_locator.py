"""Template-independent PDF value locators for local, private reconciliation.

IRS fillable PDFs rename their AcroForm fields between template revisions
(``f1_47`` may be line 1a one year and a different line the next). Instead of
binding reconciliation to field names, this module binds to the *printed line
label* that sits beside a field, which is what the IRS instructions reference.

This keeps the temporal model honest: a mapping is keyed by
(form, tax_year, printed line), and the template is discovered at run time.

Nothing here prints or persists values. Callers receive Decimals in memory.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from pathlib import Path

try:
    import pymupdf
except ImportError as exc:  # pragma: no cover - exercised in a subprocess test
    raise ImportError(
        "The private PDF locator needs PyMuPDF, which is licensed AGPL-3.0 or commercially. "
        "It is an optional extra: install it with `pip install -e \".[pdf]\"` once the licence "
        "decision in docs/SECURITY_PRIVACY.md has been made."
    ) from exc

LINE_LABEL = re.compile(r"^([0-9]{1,2}[a-z]?)$")
MONEY = re.compile(r"^\$?-?\(?[\d,]+(?:\.\d{1,2})?\)?\*?$")
_MAX_LABEL_GAP_PT = 40
_ROW_TOLERANCE_PT = 5


def to_decimal(raw: object) -> Decimal | None:
    text = str(raw).strip().replace("$", "").replace(",", "").rstrip("*")
    negative = text.startswith("(") and text.endswith(")")
    text = text.strip("()")
    if not text:
        return None
    try:
        value = Decimal(text)
    except InvalidOperation:
        return None
    return -value if negative else value


def line_values(path: Path) -> dict[str, list[Decimal]]:
    """Return {printed line label: [numeric values]} for populated text widgets.

    A widget is associated with the nearest line-number token immediately to its
    left on the same row. Unlabelled widgets (name, SSN, checkboxes) are ignored.
    """
    found: dict[str, list[Decimal]] = {}
    with pymupdf.open(str(path)) as doc:
        for page in doc:
            words = page.get_text("words")
            for widget in page.widgets() or []:
                value = to_decimal(widget.field_value) if widget.field_value not in (None, "", "Off") else None
                if value is None:
                    continue
                rect = widget.rect
                row = (rect.y0 + rect.y1) / 2
                candidates = [
                    (rect.x0 - x1, token)
                    for x0, y0, x1, y1, token, *_ in words
                    if LINE_LABEL.match(token)
                    and abs((y0 + y1) / 2 - row) < _ROW_TOLERANCE_PT
                    and x1 <= rect.x0 + 2
                    and rect.x0 - x1 < _MAX_LABEL_GAP_PT
                ]
                if candidates:
                    label = min(candidates)[1]
                    found.setdefault(label, []).append(value)
    return found


_BOX_NUMBER = re.compile(r"^\d{1,2}[a-z]?$")
_YEAR = re.compile(r"^(19|20)\d{2}$")


def _is_whole_dollar_amount(token: str) -> bool:
    """A cents-less amount, excluding box numbers ("1", "12") and tax-year labels ("2025")."""
    bare = token.replace("$", "").replace("*", "")
    if "," in bare or token.startswith("$"):
        return True
    digits = bare.strip("()-")
    return digits.isdigit() and not _BOX_NUMBER.match(digits) and not _YEAR.match(digits)


def box_value(path: Path, label_patterns: list[str]) -> Decimal | None:
    """Locate the amount printed in an information-return box (1099/1098 style).

    Tries each label pattern in order; for each matching label occurrence, picks
    the nearest money token below/right of it inside the same box region.
    """
    with pymupdf.open(str(path)) as doc:
        page = doc[0]
        words = page.get_text("words")
        for pattern in label_patterns:
            for hit in page.search_for(pattern):
                cents: list[tuple[float, str]] = []
                whole: list[tuple[float, str]] = []
                for x0, y0, _x1, _y1, token, *_ in words:
                    if not MONEY.match(token):
                        continue
                    if not (y0 >= hit.y0 - 2 and y0 - hit.y1 < 40 and hit.x0 - 15 <= x0 < hit.x0 + 170):
                        continue
                    dist = (y0 - hit.y1) ** 2 + (x0 - hit.x0) ** 2
                    if "." in token:
                        cents.append((dist, token))
                    elif _is_whole_dollar_amount(token):
                        whole.append((dist, token))
                # Amounts printed with cents are preferred; whole-dollar amounts are the fallback.
                for candidates in (cents, whole):
                    if candidates:
                        return to_decimal(min(candidates)[1])
    return None


class ConflictingSourceValues(ValueError):
    """Repeated copies of the same source field carry different amounts."""


def acroform_value(path: Path, field_suffix: str) -> Decimal | None:
    """Read a populated AcroForm field whose full name ends with ``field_suffix``."""
    values = set()
    with pymupdf.open(str(path)) as doc:
        for page in doc:
            for widget in page.widgets() or []:
                if widget.field_name.endswith(field_suffix):
                    value = to_decimal(widget.field_value) if widget.field_value not in (None, "", "Off") else None
                    if value is not None:
                        values.add(value)
    if len(values) > 1:
        raise ConflictingSourceValues("Repeated copies of a source field conflict")
    return next(iter(values), None)

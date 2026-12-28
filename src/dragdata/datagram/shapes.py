"""What a text looks like: "AAAAA9999A" for a PAN, "INV-*" for an invoice number.

A shape is written the way people write an example, not as a regular expression. Those are hard to read, and a wrong one
can keep a server busy for hours on a short text. A shape is read once from left to right, so it always ends soon.
"""
from __future__ import annotations

from typing import Any

SAY = "AAAAA9999A, where A is a letter and 9 a digit"
MAX = 200  # signs in a shape
LONGEST = 5_000  # signs in a text that is looked at
_ANY = "*"


def _parts(shape: str) -> list[tuple[bool, str]]:
    """Each sign, and whether it stands for itself."""
    out, i = [], 0
    while i < len(shape):
        if shape[i] == "\\" and i + 1 < len(shape):
            i += 1
            out.append((True, shape[i].casefold()))
        else:
            out.append((shape[i] not in "A9X?*", shape[i] if shape[i] in "A9X?*" else shape[i].casefold()))
        i += 1
    return out


def check(value: Any) -> None:
    """Refuse a shape that says nothing."""
    if isinstance(value, bool) or not isinstance(value, str | int) or not str(value).strip() or len(str(value)) > MAX:
        raise ValueError(f"write what it looks like in at most {MAX} signs, as in {SAY}")


def _fits(sign: str, itself: bool, wanted: str) -> bool:
    if itself:
        return sign.casefold() == wanted
    if wanted == "A":
        return sign.isalpha()
    if wanted == "9":
        return sign.isascii() and sign.isdigit()
    return wanted == "?" or sign.isalpha() or sign.isascii() and sign.isdigit()


def like(v: Any, shape: Any) -> bool:
    """Whether the whole of ``v`` looks like it. Capitals and spaces around it make no difference, as elsewhere."""
    if v is None or isinstance(v, bool) or shape is None:
        return False
    text, parts = str(v).strip(), _parts(str(shape).strip())
    if not text or len(text) > LONGEST:
        return False
    at = i = 0
    star = -1  # the last "*", and how far the text was read when it came
    taken = 0
    while i < len(text):
        if at < len(parts) and parts[at] == (False, _ANY):
            star, taken = at, i
            at += 1
        elif at < len(parts) and _fits(text[i], *parts[at]):
            at += 1
            i += 1
        elif star >= 0:  # let the last "*" take one sign more. An earlier one never has to: what follows it was found already
            taken += 1
            at, i = star + 1, taken
        else:
            return False
    return all(p == (False, _ANY) for p in parts[at:])

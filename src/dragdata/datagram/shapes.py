"""What a text looks like: "AAAAA9999A" for a PAN, "INV-*" for an invoice number.

A shape is written the way people write an example, not as a regular expression. Those are hard to read, and a wrong one
can keep a server busy for hours on a short text. A shape is read once from left to right, so it always ends soon.
"""
from __future__ import annotations

from functools import lru_cache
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


def like(v: Any, shape: Any) -> bool:
    """Whether the whole of ``v`` looks like it. Capitals and spaces around it make no difference, as elsewhere."""
    if v is None or isinstance(v, bool) or shape is None:
        return False
    text, (signs, stars, end) = str(v).strip(), _read(str(shape).strip())
    if not text or len(text) > LONGEST:
        return False
    # Bit i of ``at`` says that the text so far can be the first i signs of the shape. Every sign of the text is looked at
    # once, for all of them together, so no shape makes this slow.
    at, fits = 1, {}
    for c in text:
        if c not in fits:
            fits[c] = signs.get((True, c.casefold()), 0) | signs[False, "?"] | (signs[False, "A"] | signs[False, "X"] if c.isalpha() else 0) | (
                signs[False, "9"] | signs[False, "X"] if c.isascii() and c.isdigit() else 0)
        at = (at & fits[c]) << 1 | at & stars
        if not at:
            return False
    return bool(at & end)


@lru_cache(maxsize=256)
def _read(shape: str) -> tuple[dict[tuple[bool, str], int], int, int]:
    """For each sign of a shape the places where it stands, as bits, the places with a "*", and the bit of the end."""
    signs, stars, i = {(False, x): 0 for x in "A9X?"}, 0, 0
    for itself, sign in _parts(shape):
        if not itself and sign == _ANY:
            stars |= 1 << i
        else:
            signs[itself, sign] = signs.get((itself, sign), 0) | 1 << i
            i += 1
    return signs, stars, 1 << i

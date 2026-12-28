"""Properties that hold a place: where a shop, a pump or a customer is.

A place is kept as the text ``19.076, 72.8777``, latitude first, so everything that reads a text can read it. Files and other
systems write a place in several ways, and each is read as that one text. A condition can ask for the places within a
distance (``5 km of 19.076, 72.8777``) or between two corners (``18.9, 72.7 to 19.3, 73.1``). Distances are along a round
earth, so they can be half a percent off.
"""
from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable
from typing import Any

KIND = "place"
Point = tuple[float, float]  # latitude, longitude
MAX_CELLS = 250  # marks on one map
EARTH_KM = 6371.0088
_STEP = 1e-6  # about 11 cm, the last digit that is kept
# These read a text whose spaces are single ones (``_even``), so that no text can keep them busy.
_N = r"([-+]?\d{1,3}(?:\.\d+)?) ?°? ?"
_PAIR = re.compile(rf"^(?:geo:|\()? ?{_N}([NS]?) ?[,;]? ?(?<=[,; ]){_N}([EW]?) ?\)?$", re.I)
_WKT = re.compile(r"^(?:SRID=4326;)? ?POINT ?\( ?([-+]?\d+(?:\.\d+)?) ([-+]?\d+(?:\.\d+)?) ?\)$", re.I)
_NEAR = re.compile(r"^(\d+(?:\.\d+)?) ?(km|m) of (.+)$", re.I)
SAY_NEAR, SAY_INSIDE = "5 km of 19.076, 72.8777", "18.9, 72.7 to 19.3, 73.1"


def _even(s: str) -> str:
    return " ".join(s.split())


def point(v: Any) -> Point | None:
    """The place that a value says, or None. Latitude comes first, but for WKT and GeoJSON, which put it last."""
    if isinstance(v, str):
        if v.lstrip()[:1] == "{":
            try:
                v = json.loads(v)
            except (ValueError, RecursionError):
                return None
        elif m := _WKT.match(v := _even(v)):
            return _on_earth(float(m[2]), float(m[1]))
        elif m := _PAIR.match(v):
            return _on_earth(float(m[1]) * (-1 if m[2] in "Ss" and m[2] else 1), float(m[3]) * (-1 if m[4] in "Ww" and m[4] else 1))
    if isinstance(v, dict):
        at = {str(k).lower(): x for k, x in v.items()}
        c = at.get("coordinates")
        if at.get("type") == "Point" and isinstance(c, list) and len(c) >= 2:
            return _on_earth(c[1], c[0])
        return _on_earth(at.get("lat", at.get("latitude")), at.get("lng", at.get("lon", at.get("longitude"))))
    return None


def _on_earth(lat: Any, lon: Any) -> Point | None:
    try:
        lat, lon = round(float(lat), 6), round(float(lon), 6)
    except (TypeError, ValueError, OverflowError):  # a whole number can be too long for a float
        return None
    return (lat + 0.0, lon + 0.0) if abs(lat) <= 90 and abs(lon) <= 180 else None  # not for nan either


def text(p: Point) -> str:
    return ", ".join(f"{x + 0.0:.6f}".rstrip("0").rstrip(".") for x in p)


def read(v: Any) -> Any:
    """A value for a place, as it is stored. What is no place stays as it was written."""
    p = point(v)
    return text(p) if p else _even(v) if isinstance(v, str) else v


def km(a: Point, b: Point) -> float:
    la, lb = math.radians(a[0]), math.radians(b[0])
    h = math.sin((lb - la) / 2) ** 2 + math.cos(la) * math.cos(lb) * math.sin(math.radians(b[1] - a[1]) / 2) ** 2
    return 2 * EARTH_KM * math.asin(min(1.0, math.sqrt(h)))


# --------------------------------------------------------------------------- conditions
def _near(v: Any) -> tuple[float, Point] | None:
    m = _NEAR.match(_even(v)) if isinstance(v, str) else None
    p = point(m[3]) if m else None
    return (float(m[1]) / (1000 if m[2].lower() == "m" else 1), p) if m and p else None


def _corners(v: Any) -> tuple[Point, Point] | None:
    a, to, b = v.partition(" to ") if isinstance(v, str) else ("", "", "")
    p, q = point(a), point(b) if to else None
    return (p, q) if p and q and p[0] <= q[0] else None


def check(op: str, value: Any) -> None:
    """Refuse a condition that could never be answered."""
    if op == "near" and _near(value) is None:
        raise ValueError(f"write a distance and a place, as in {SAY_NEAR}")
    if op == "inside" and _corners(value) is None:
        raise ValueError(f"write the south-west and the north-east corner, as in {SAY_INSIDE}")


def holds(v: Any, op: str, value: Any) -> bool:
    if (p := point(v)) is None:
        return False
    if op == "near":
        return (asked := _near(value)) is not None and km(p, asked[1]) <= asked[0] + 1e-9
    return (box := _corners(value)) is not None and _in(p, *box)


def _in(p: Point, sw: Point, ne: Point) -> bool:
    if not sw[0] <= p[0] <= ne[0]:
        return False
    return sw[1] <= p[1] <= ne[1] if sw[1] <= ne[1] else p[1] >= sw[1] or p[1] <= ne[1]  # over the 180th meridian


# --------------------------------------------------------------------------- on a map
def all_places(values: Iterable[Any]) -> bool:
    """Whether every value is two numbers that can be a place, as a formula puts them together. ``12, 5`` can be anything, so
    one of them has a decimal point."""
    some = False
    for v in values:
        if not isinstance(v, str) or v.count(",") != 1 or point(v) is None:
            return False
        some = some or "." in v
    return some


def marks(values: list[Any]) -> list[dict]:
    """Places to draw, each with how many there are and the condition that finds exactly those. Many places close to each
    other become one mark in the middle of them."""
    points = [p for v in values if (p := point(v))]
    if len({*points}) <= MAX_CELLS:
        found: dict[Any, list[Point]] = {}
        for p in points:
            found.setdefault(p, []).append(p)
        as_kept = {v for v in values if isinstance(v, str)} <= {text(p) for p in found}  # a formula can write one place in two ways
        return [{"label": text(p), "count": len(ps), "only": [{"op": "eq", "value": text(p)} if as_kept else
                 {"op": "inside", "value": f"{text(p)} to {text(p)}"}]} for p, ps in _most(found)]
    for size in (0.001, 0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 45):
        cells: dict[Any, list[Point]] = {}
        for p in points:
            cells.setdefault((math.floor(p[0] / size + _STEP), math.floor(p[1] / size + _STEP)), []).append(p)
        if len(cells) <= MAX_CELLS:
            break
    out = []
    for _, ps in _most(cells):
        lat, lon = [p[0] for p in ps], [p[1] for p in ps]
        box = f"{text((min(lat), min(lon)))} to {text((max(lat), max(lon)))}"
        out.append({"label": text((round(sum(lat) / len(ps), 6), round(sum(lon) / len(ps), 6))), "count": len(ps), "only": [{"op": "inside", "value": box}]})
    return out


def _most(found: dict[Any, list[Point]]) -> list[tuple[Any, list[Point]]]:
    return sorted(found.items(), key=lambda x: (-len(x[1]), x[0]))

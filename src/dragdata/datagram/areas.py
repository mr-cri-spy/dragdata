"""Properties that hold an area or a line: a sales zone, a plot of land, the route of a pipe.

One is kept as the text that maps exchange (WKT), such as ``POLYGON ((72.8 18.9, 72.9 18.9, 72.9 19, 72.8 18.9))``, with the
longitude first. That is the other way round than in a place, but every map program reads it. GeoJSON, and corners written as
places (``18.9, 72.8; 18.9, 72.9; 19, 72.9``), are read as that one text. An area can have holes and several parts.

A condition can ask what is inside an area, what touches one, and what is within a distance. Borders belong to an area, and
two borders closer than about 10 cm are one. Sides are straight on a flat map of degrees, as in GeoJSON. So what crosses the
line where the day changes has to be written in two parts, and a side of a thousand kilometres is not the shortest way.
"""
from __future__ import annotations

import json
import math
import re
from collections.abc import Iterator
from functools import lru_cache
from typing import Any, NamedTuple

from . import places
from .places import Point

KIND = "area"
OPS = ("near", "inside", "touches")
MAX_POINTS = 1_000  # corners of one area
MAX_ASKED = 200  # corners of the one in a condition, which is compared with every record
MAX_SHAPES, MAX_DRAWN = 250, 20_000  # on one map: how many, and the corners of all
_NEAR = 1e-6  # degrees: the last digit that a place keeps
_LONGEST = 100_000  # characters. A text for the largest one is less than half of it
# It reads a text whose spaces are single ones, so that no text can keep it busy.
_WKT = re.compile(r"(?:SRID=4326;)? ?(MULTI)?(POLYGON|LINESTRING) ?(?:Z ?)?(\([-+.\deE,() ]*\))", re.I)
_AT = re.compile(r"[^,()\[\]]+")
Line = list[Point]


class Shape(NamedTuple):
    filled: bool
    parts: tuple[tuple[tuple[Point, ...], ...], ...]  # each area is its outline and then its holes; a line is one part of one
    box: tuple[float, float, float, float]  # south, west, north, east

    def sides(self) -> Iterator[tuple[Point, Point]]:
        for part in self.parts:
            for ring in part:
                yield from zip(ring, ring[1:], strict=False)


# --------------------------------------------------------------------------- reading one
def shape(v: Any) -> Shape | None:
    """The area or line that a value says, or None."""
    if isinstance(v, dict):
        try:
            v = json.dumps(v)
        except (TypeError, ValueError, RecursionError):
            return None
    return _shape(v) if isinstance(v, str) and len(v) <= _LONGEST else None


@lru_cache(maxsize=64)
def _shape(s: str) -> Shape | None:
    s = " ".join(s.split())
    if s[:1] == "{":
        try:
            v = json.loads(s)
        except (ValueError, RecursionError):
            return None
        if isinstance(v, dict) and v.get("type") == "Feature":
            v = v.get("geometry")
        name, at = (str(v.get("type") or "").upper(), v.get("coordinates")) if isinstance(v, dict) else ("", None)
    elif m := _WKT.fullmatch(s):
        name = ((m[1] or "") + m[2]).upper()
        try:  # the brackets of WKT are those of JSON, once each corner has its own
            at = json.loads(_AT.sub(_corner, m[3]).replace("(", "[").replace(")", "]"))
        except (ValueError, RecursionError):
            return None
    elif s.count(";") >= 2:
        corners = [places.point(x) for x in s.strip("; ").split(";")]
        name, at = "POLYGON", None if None in corners else [[[p[1], p[0]] for p in corners if p]]
    else:
        return None
    depth = {"LINESTRING": 1, "MULTILINESTRING": 2, "POLYGON": 2, "MULTIPOLYGON": 3}.get(name)
    if depth is None or not isinstance(at, list):
        return None
    filled = name.endswith("POLYGON")
    parts = [[at]] if depth == 1 else [[x] for x in at] if name == "MULTILINESTRING" else [at] if depth == 2 else at
    out, left = [], MAX_POINTS
    for part in parts:
        rings: list[tuple[Point, ...]] = []
        for ring in part if isinstance(part, list) else ():
            line = _line(ring, filled, left)
            if line is None:
                return None
            left -= len(line)
            rings.append(line)
        if not rings:
            return None
        out.append(tuple(rings))
    if not out:
        return None
    every: Line = [p for part in out for ring in part for p in ring]
    lat, lon = [p[0] for p in every], [p[1] for p in every]
    return Shape(filled, tuple(out), (min(lat), min(lon), max(lat), max(lon)))


def _corner(m: re.Match) -> str:
    n = m[0].split()
    return json.dumps([float(x) for x in n]) if n else ""


def _line(ring: Any, closed: bool, most: int) -> tuple[Point, ...] | None:
    if not isinstance(ring, list) or len(ring) > most:
        return None
    out: Line = []
    for c in ring:
        p = places.point({"type": "Point", "coordinates": c}) if isinstance(c, list) else None
        if p is None:
            return None
        if not out or out[-1] != p:
            out.append(p)
    if closed and out and out[0] != out[-1]:
        out.append(out[0])
    if len(out) > most or len(out) < (4 if closed else 2) or closed and not any(_across(out[0], out[1], p) for p in out[2:]):
        return None  # too few corners or too many, or all on one line
    return tuple(out)


def _across(a: Point, b: Point, p: Point) -> bool:
    return abs((b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])) > 1e-13


def text(s: Shape) -> str:
    def ring(r: tuple[Point, ...]) -> str:
        return "(" + ", ".join(" ".join(places.text((lon, lat)).split(", ")) for lat, lon in r) + ")"
    said = ["(" + ", ".join(map(ring, part)) + ")" if s.filled else ring(part[0]) for part in s.parts]
    name = "POLYGON" if s.filled else "LINESTRING"
    return f"{name} {said[0]}" if len(said) == 1 else f"MULTI{name} ({', '.join(said)})"


def read(v: Any) -> Any:
    """A value for an area, as it is stored. What is none stays as it was written."""
    s = shape(v)
    return text(s) if s else " ".join(v.split()) if isinstance(v, str) else v


# --------------------------------------------------------------------------- how large
def km2(s: Shape) -> float | None:
    """Along a round earth, without the holes. A line has none."""
    if not s.filled:
        return None
    total = 0.0
    for outline, *holes in s.parts:
        total += _round(outline) - sum(map(_round, holes))
    return max(total, 0.0)


def _round(ring: tuple[Point, ...]) -> float:
    return abs(sum(math.radians(b[1] - a[1]) * (2 + math.sin(math.radians(a[0])) + math.sin(math.radians(b[0])))
                   for a, b in zip(ring, ring[1:], strict=False))) * places.EARTH_KM ** 2 / 2


def length(s: Shape) -> float:
    """Kilometres along a line, or around an area with its holes."""
    return sum(places.km(a, b) for a, b in s.sides())


# --------------------------------------------------------------------------- one point, one side
def _on(p: Point, a: Point, b: Point) -> bool:
    """Whether a point is on a side, or closer to it than the last digit."""
    dy, dx = b[0] - a[0], b[1] - a[1]
    y, x = p[0] - a[0], p[1] - a[1]
    along = (y * dy + x * dx) / (dy * dy + dx * dx)
    along = 0.0 if along < 0 else 1.0 if along > 1 else along
    return abs(y - along * dy) <= _NEAR and abs(x - along * dx) <= _NEAR


def _where(p: Point, s: Shape) -> int:
    """1 inside, 0 on a border or on a line, -1 outside."""
    lat, lon = p
    if not (s.box[0] - _NEAR <= lat <= s.box[2] + _NEAR and s.box[1] - _NEAR <= lon <= s.box[3] + _NEAR):
        return -1
    found = -1
    for part in s.parts:
        odd = False
        for ring in part:
            for a, b in zip(ring, ring[1:], strict=False):
                low, high = (a[0], b[0]) if a[0] < b[0] else (b[0], a[0])
                if lat < low - _NEAR or lat > high + _NEAR:
                    continue
                if _on(p, a, b):
                    return 0
                if (a[0] > lat) != (b[0] > lat) and lon < a[1] + (lat - a[0]) * (b[1] - a[1]) / (b[0] - a[0]):
                    odd = not odd
        if odd and s.filled:
            found = 1
    return found


def _meet(a: Point, b: Point, sides: list[tuple[Point, Point]]) -> list[float]:
    """How far along the side from ``a`` to ``b`` other sides cross or touch it: 0 at its start and 1 at its end."""
    dy, dx = b[0] - a[0], b[1] - a[1]
    south, north, west, east = min(a[0], b[0]) - _NEAR, max(a[0], b[0]) + _NEAR, min(a[1], b[1]) - _NEAR, max(a[1], b[1]) + _NEAR
    out = []
    for c, d in sides:
        if c[0] < south and d[0] < south or c[0] > north and d[0] > north or c[1] < west and d[1] < west or c[1] > east and d[1] > east:
            continue
        for e in (c, d):
            if _on(e, a, b):
                out.append(min(1.0, max(0.0, ((e[0] - a[0]) * dy + (e[1] - a[1]) * dx) / (dy * dy + dx * dx))))
        ey, ex = d[0] - c[0], d[1] - c[1]
        if cross := dy * ex - dx * ey:
            t = ((c[0] - a[0]) * ex - (c[1] - a[1]) * ey) / cross
            u = ((c[0] - a[0]) * dx - (c[1] - a[1]) * dy) / cross
            if 0 <= t <= 1 and 0 <= u <= 1:
                out.append(t)
        for t, e in ((0.0, a), (1.0, b)):
            if _on(e, c, d):
                out.append(t)
    return out


def _by(s: Shape, box: tuple[float, float, float, float]) -> list[tuple[Point, Point]]:
    """The sides that can reach into a box."""
    south, west, north, east = box[0] - _NEAR, box[1] - _NEAR, box[2] + _NEAR, box[3] + _NEAR
    return [(a, b) for a, b in s.sides() if not (a[0] < south and b[0] < south or a[0] > north and b[0] > north or
                                                a[1] < west and b[1] < west or a[1] > east and b[1] > east)]


def _middles(a: Point, b: Point, sides: list[tuple[Point, Point]]) -> Iterator[Point]:
    """A point in the middle of each piece into which other sides cut the one from ``a`` to ``b``."""
    cuts = sorted({0.0, 1.0, *_meet(a, b, sides)})
    for t, u in zip(cuts, cuts[1:], strict=False):
        yield a[0] + (b[0] - a[0]) * (t + u) / 2, a[1] + (b[1] - a[1]) * (t + u) / 2


# --------------------------------------------------------------------------- two of them
def _within(s: Shape, area: Shape) -> bool:
    if s.box[0] < area.box[0] - _NEAR or s.box[1] < area.box[1] - _NEAR or s.box[2] > area.box[2] + _NEAR or s.box[3] > area.box[3] + _NEAR:
        return False
    border = _by(area, s.box)
    if any(_where(p, area) < 0 for part in s.parts for ring in part for p in (ring[0], ring[len(ring) // 2])):
        return False
    if any(_where(p, area) < 0 for a, b in s.sides() for p in (b, *_middles(a, b, border))):
        return False
    own = [*s.sides()]  # and it must not go around a hole
    return not s.filled or not any(_where(p, s) > 0 for a, b in border for p in _middles(a, b, own))


def _touch(s: Shape, t: Shape) -> bool:
    if s.box[0] > t.box[2] + _NEAR or t.box[0] > s.box[2] + _NEAR or s.box[1] > t.box[3] + _NEAR or t.box[1] > s.box[3] + _NEAR:
        return False
    if any(_where(part[0][0], y) >= 0 for x, y in ((s, t), (t, s)) for part in x.parts):
        return True  # one part begins in the other. If none does, they touch only where sides meet
    other = _by(t, s.box)
    return any(_meet(a, b, other) for a, b in _by(s, t.box))


def km(p: Point, s: Shape) -> float:
    """From a place to the closest point, 0 inside. Exact enough for some hundred kilometres."""
    if _where(p, s) >= 0:
        return 0.0
    wide, best = math.cos(math.radians(p[0])), math.inf
    for a, b in s.sides():
        ay, ax, dy, dx = a[0] - p[0], (a[1] - p[1]) * wide, b[0] - a[0], (b[1] - a[1]) * wide
        whole = dy * dy + dx * dx
        t = min(1.0, max(0.0, -(ay * dy + ax * dx) / whole)) if whole else 0.0
        best = min(best, math.hypot(ay + t * dy, ax + t * dx))
    return math.radians(best) * places.EARTH_KM


# --------------------------------------------------------------------------- conditions
@lru_cache(maxsize=64)
def _asked(value: str) -> Shape | None:
    """The area of a condition: two corners, or an area as it is written."""
    if (box := places.corners(value)) is None:
        return shape(value)
    (s, w), (n, e) = box
    if s == n or w == e:
        return None
    return shape({"type": "MultiPolygon", "coordinates": [[[[a, s], [b, s], [b, n], [a, n], [a, s]]] for a, b in (
        ((w, e),) if w < e else tuple((a, b) for a, b in ((w, 180.0), (-180.0, e)) if a < b))]})


def check(op: str, value: Any) -> None:
    """Refuse a condition that could never be answered."""
    if op not in OPS:
        return
    s = _asked(value) if op != "near" and isinstance(value, str) else None
    if s and sum(len(ring) for part in s.parts for ring in part) > MAX_ASKED:
        raise ValueError(f"an area in a condition can have up to {MAX_ASKED} corners. Keep a larger one as a property of a record, and compare with inside(place, area) in a formula")
    if op == "touches":
        if s is None and places.point(value) is None:
            raise ValueError(f"write a place, two corners or an area, as in 19.076, 72.8777 or {places.SAY_INSIDE}")
    elif s is None or not s.filled:
        places.check(op, value)


def holds(v: Any, op: str, value: Any) -> bool:
    """``v`` is a place or an area. What is neither has no answer, so nothing holds for it."""
    p = places.point(v)
    s = None if p else shape(v)
    if op == "near":
        asked = places.near(value) if s else None
        return places.holds(v, op, value) if p else bool(s and asked and km(asked[1], s) <= asked[0] + 1e-9)
    if not (p or s) or not isinstance(value, str):
        return False
    if op == "touches" and (at := places.point(value)):
        return p == at if p else bool(s) and _where(at, s) >= 0
    if p and places.corners(value):
        return places.holds(v, "inside", value)  # also between two corners that are one place
    area = _asked(value)
    if area is None or op == "inside" and not area.filled:
        return False
    if p:
        return _where(p, area) >= 0
    return bool(s) and (_within(s, area) if op == "inside" else _touch(s, area))


def inside(v: Any, area: Any) -> bool | None:
    """Whether a place or an area is inside another area of a record, or None if one of them cannot be read."""
    p, s, around = places.point(v), shape(v), shape(area)
    if around is None or not around.filled or not (p or s):
        return None
    return _where(p, around) >= 0 if p else bool(s) and _within(s, around)


# --------------------------------------------------------------------------- on a map
def marks(values: list[Any]) -> tuple[list[dict], int]:
    """The areas to draw, the most common first, and how many values are not drawn."""
    counts: dict[str, int] = {}
    for v in values:
        if s := shape(v):
            said = text(s) if not isinstance(v, str) else v
            counts[said] = counts.get(said, 0) + 1
    out, left = [], MAX_DRAWN
    for said, n in sorted(counts.items(), key=lambda x: (-x[1], x[0])):
        s = shape(said)
        left -= sum(len(ring) for part in s.parts for ring in part) if s else 0
        if left < 0 or len(out) == MAX_SHAPES:
            break
        out.append({"label": said, "count": n, "only": [{"op": "eq", "value": said}]})
    return out, len(values) - sum(counts[str(b["label"])] for b in out)

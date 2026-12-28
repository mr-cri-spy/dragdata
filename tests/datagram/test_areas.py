"""Properties that hold an area or a line: how one is written, what is inside or touches it, and what a map shows."""
from __future__ import annotations

import json
import math
from time import perf_counter

import pytest

from dragdata.datagram import areas, places
from dragdata.datagram.conditions import compare

from .conftest import H
from .test_actions import Client

SQUARE = "POLYGON ((72 18, 74 18, 74 20, 72 20, 72 18))"
RING = "POLYGON ((72 18, 74 18, 74 20, 72 20, 72 18), (72.5 18.5, 73.5 18.5, 73.5 19.5, 72.5 19.5, 72.5 18.5))"
ROAD = "LINESTRING (71 19, 75 19)"
TWO = "MULTIPOLYGON (((72 18, 73 18, 73 19, 72 18)), ((80 10, 81 10, 81 11, 80 10)))"


def _box(w, s, e, n):
    return f"POLYGON (({w} {s}, {e} {s}, {e} {n}, {w} {n}, {w} {s}))"


def _round(corners, lat=19.0, lon=73.0, size=1.0):
    at = [(lat + size * math.sin(2 * math.pi * i / corners), lon + size * math.cos(2 * math.pi * i / corners)) for i in range(corners)]
    return areas.read({"type": "Polygon", "coordinates": [[[x, y] for y, x in at]]})


@pytest.mark.parametrize("given, kept", [
    (SQUARE, SQUARE), (RING, RING), (ROAD, ROAD), (TWO, TWO),
    ("polygon((72 18,74 18,74.0 20,72 20.0000001,72 18))", SQUARE), ("SRID=4326;POLYGON Z ((72 18 5, 74 18 5, 74 20 5, 72 20 5, 72 18 5))", SQUARE),
    ("18, 72; 18, 74; 20, 74; 20, 72", SQUARE), ("18, 72; 18, 72; 18, 74; 20, 74; 20, 72;", SQUARE),
    (json.dumps({"type": "Polygon", "coordinates": [[[72, 18], [74, 18], [74, 20], [72, 20], [72, 18]]]}), SQUARE),
    ({"type": "Feature", "properties": {}, "geometry": {"type": "MultiPolygon", "coordinates": [[[[72, 18], [74, 18], [74, 20], [72, 20]]]]}}, SQUARE),
    ({"type": "LineString", "coordinates": [[71, 19], [75, 19]]}, ROAD), ("MULTILINESTRING ((71 19, 75 19))", ROAD),
    ("MULTILINESTRING ((1 2, 3 4), (5 6, 7 8))", "MULTILINESTRING ((1 2, 3 4), (5 6, 7 8))")])
def test_how_an_area_is_written(given, kept):
    assert areas.read(given) == kept and areas.read(kept) == kept
    assert areas.shape(given) == areas.shape(kept) is not None


@pytest.mark.parametrize("given", [
    "", "the north side", "POLYGON ((72 18, 74 18, 72 18))", "POLYGON ((1 1, 2 2, 3 3, 1 1))", "POLYGON ((72 98, 74 18, 74 20, 72 98))", "POLYGON (72 18, 74 18, 74 20)",
    "POLYGON EMPTY", "POLYGON ()", "POLYGON (())", "POLYGON ((1 1, 2 1, 2 2, 1 1)", "POLYGON ((1.2.3 1, 2 1, 2 2, 1 1))", "LINESTRING (1 1)", "LINESTRING (1 1, 1 1)", "POLYGON ((1, 2 1, 2 2))",
    "18, 72; 18, 74", "18, 72; x; 20, 74", '{"type": "Polygon"}', '{"type": "Polygon", "coordinates": [[1, 2, 3]]}', '{"type": "Feature", "geometry": null}', "{", "[]", 5, None, True, "POLYGON ((nan 1, 2 1, 2 2, 1 1))",
    '{"type": "Polygon", "coordinates": [[["a", 1], [2, 1], [2, 2]]]}', '{"type": ["Polygon"], "coordinates": []}'])
def test_what_is_no_area(given):
    assert areas.shape(given) is None and compare(given, "inside", SQUARE) is False and compare(given, "touches", SQUARE) is False
    assert areas.read(given) == given


def test_at_most_a_thousand_corners():
    assert areas.shape(_round(999)) and not areas.shape({"type": "Polygon", "coordinates": [[[math.cos(i / 200), math.sin(i / 200)] for i in range(1100)]]})


@pytest.mark.parametrize("left, op, right, holds", [
    # a place
    ("19, 73", "inside", SQUARE, True), ("19, 73", "inside", RING, False), ("18.2, 72.2", "inside", RING, True), ("18.5, 73", "inside", RING, True),
    ("18, 73", "inside", SQUARE, True), ("20, 74", "inside", SQUARE, True), ("17.99999, 73", "inside", SQUARE, False), ("10.2, 80.9", "inside", TWO, True), ("19, 73", "inside", ROAD, False),
    ("19, 73", "touches", SQUARE, True), ("19, 73", "touches", ROAD, True), ("19.1, 73", "touches", ROAD, False), ("19, 73", "touches", "19.0, 73.0", True), ("19, 73", "touches", "19, 73.1", False),
    ("19, 73", "touches", "18, 72 to 20, 74", True), ("19, 73", "inside", "19, 73 to 19, 73", True),
    # an area
    (_box(72.5, 18.5, 73, 19), "inside", SQUARE, True), (SQUARE, "inside", SQUARE, True), (SQUARE, "inside", _box(72, 18, 73, 20), False), (SQUARE, "inside", RING, False), (RING, "inside", SQUARE, True),
    (RING, "inside", RING, True), (_box(72.6, 18.6, 73.4, 19.4), "inside", RING, False), (_box(72.6, 18.6, 73.4, 19.4), "touches", RING, False), (_box(72.5, 18.5, 73.5, 19.5), "touches", RING, True),
    (_box(72.1, 18.1, 73.9, 18.4), "inside", RING, True), (_box(72.1, 18.1, 73.9, 18.6), "inside", RING, False), (_box(72.1, 18.1, 73.9, 19.9), "inside", RING, False),
    (_box(74, 18, 75, 20), "touches", SQUARE, True), (_box(74.00001, 18, 75, 20), "touches", SQUARE, False), (_box(74, 18, 75, 20), "inside", SQUARE, False), (_box(70, 10, 80, 30), "touches", SQUARE, True),
    (_box(71, 18.9, 75, 19.1), "touches", SQUARE, True), (_box(71, 18.9, 75, 19.1), "inside", SQUARE, False), (SQUARE, "touches", "19, 73", True), (RING, "touches", "19, 73", False), (TWO, "inside", SQUARE, False),
    (SQUARE, "inside", "18, 72 to 20, 74", True), (SQUARE, "inside", "18, 72 to 19.9, 74", False), (SQUARE, "touches", "19.9, 73.9 to 30, 80", True), (SQUARE, "touches", "21, 73.9 to 30, 80", False),
    # a line
    (ROAD, "touches", SQUARE, True), (ROAD, "inside", SQUARE, False), ("LINESTRING (72.1 19, 73.9 19)", "inside", SQUARE, True), ("LINESTRING (72.1 19, 73.9 19)", "inside", RING, False), ("LINESTRING (72 18, 74 18)", "inside", SQUARE, True),
    (ROAD, "touches", "19, 72.123", True), (ROAD, "touches", "19.1, 72", False), (ROAD, "touches", "LINESTRING (73 18, 73 20)", True), (ROAD, "touches", "LINESTRING (73 18, 73 18.9)", False),
    # how far
    (SQUARE, "near", "1 m of 19, 73", True), (RING, "near", "50 km of 19, 73", False), (RING, "near", "56 km of 19, 73", True), (ROAD, "near", "112 km of 20, 73", True), (ROAD, "near", "110 km of 20, 73", False),
    (SQUARE, "near", "x", False)])
def test_a_condition(left, op, right, holds):
    assert compare(left, op, right) is holds
    assert compare([left, "x"], op, right) is holds and compare(None, op, right) is False


def test_two_neighbours_whose_border_is_written_with_different_corners():
    """A corner on a slanting border is rounded, so it is a little off the straight side of the other area."""
    left = "POLYGON ((0 0, 1 3, -2 3, 0 0))"
    right = "POLYGON ((0 0, 5 0, 1 3, 0.777777 2.333331, 0.333333 0.999999, 0 0))"
    both = "POLYGON ((0 0, 5 0, 1 3, -2 3, 0 0))"
    assert compare(left, "touches", right) and compare(left, "inside", both) and compare(right, "inside", both) and not compare(right, "inside", left)


def test_over_the_line_where_the_day_changes():
    fiji = "MULTIPOLYGON (((177 -19, 180 -19, 180 -16, 177 -16, 177 -19)), ((-180 -19, -179 -19, -179 -16, -180 -16, -180 -19)))"
    assert compare(fiji, "inside", "-20, 170 to 0, -170") and compare(fiji, "touches", "-17, 179 to -16, -179.5") and not compare(fiji, "touches", "-17, -178 to -16, 170")


def test_how_large():
    assert areas.km2(areas.shape(_box(0, 0, 1, 1))) == pytest.approx(12_364, rel=0.002)  # one degree at the equator
    assert areas.km2(areas.shape(RING)) == pytest.approx(areas.km2(areas.shape(SQUARE)) - areas.km2(areas.shape(_box(72.5, 18.5, 73.5, 19.5))))
    assert areas.km2(areas.shape(TWO)) > 0 and areas.km2(areas.shape(ROAD)) is None
    assert areas.length(areas.shape("LINESTRING (0 0, 0 1, 1 1)")) == pytest.approx(places.km((0, 0), (1, 0)) + places.km((1, 0), (1, 1)))


def test_no_text_and_no_area_keeps_it_busy():
    start = perf_counter()
    for text in ("POLYGON" + " " * 90_000 + "x", "POLYGON ((" + "1 " * 45_000, "MULTIPOLYGON " + "(" * 90_000, "{" * 90_000, '{"type":' * 10_000, ";" * 90_000, "POLYGON (" + "(" * 3_000 + ")" * 3_000 + ")"):
        assert areas.shape(text) is None
    assert perf_counter() - start < 2
    many, asked = _round(999), _round(199, size=1.0001)
    start = perf_counter()
    assert compare(many, "touches", asked) and compare(many, "inside", _round(199, size=1.1))
    assert perf_counter() - start < 2


ZONES = [("Z1", "West", SQUARE), ("Z2", "East", _box(74, 18, 76, 20)), ("Z3", "Ring", RING), ("Z4", "Road", ROAD), ("Z5", "Odd", "near the lake"), ("Z6", "Again", SQUARE), ("Z7", "Blank", "")]


@pytest.fixture
def w(dg):
    c = Client(dg)
    c.z = c.call("PUT", "ontology/types", {"name": "Zone", "key": "code", "title": "label", "properties": [{"name": "label"}, {"name": "border", "type": "area"}]})["id"]
    c.s = c.call("PUT", "ontology/types", {"name": "Shop", "key": "shop_id", "title": "label", "properties": [
        {"name": "label"}, {"name": "site", "type": "place"}, {"name": "zone_code"}]})["id"]
    dg.upload(c.ws, [("zones.csv", ("code,label,border\n" + "".join(f'{a},{b},"{x}"\n' for a, b, x in ZONES)).encode())])
    c.ids = {o["title"]: o["id"] for o in c.get("objects?size=100")["items"]}
    return c


def _explore(w, *conditions, **over):
    return w.call("POST", "explore", {"steps": [{"object_type_id": w.z, "conditions": list(conditions)}], **over})


def _titles(w, op, value, prop="border"):
    return sorted(o["title"] for o in _explore(w, {"property": prop, "op": op, "value": value})["objects"])


def test_from_a_file_and_by_hand(w):
    def border(title):
        return w.get(f"objects/{w.ids[title]}")["object"]["properties"].get("border")
    assert border("West") == SQUARE and border("Odd") == "near the lake" and not border("Blank")
    w.call("POST", f"objects/{w.ids['Blank']}/properties", {"property": "border", "value": "18, 72; 18, 74; 20, 74; 20, 72"})
    assert border("Blank") == SQUARE
    assert any(q["code"] == "NOT_AS_SAID" and "areas or lines" in q["message"] and "row 5" in q["message"] for d in w.get("datasets")["items"] for q in w.get(f"datasets/{d['id']}")["dataset"]["quality"])


def test_what_is_there_and_the_map(w):
    assert _titles(w, "touches", "19, 73") == ["Again", "Road", "West"] and _titles(w, "inside", SQUARE) == ["Again", "Ring", "West"]
    assert _titles(w, "touches", "18, 75 to 19, 77") == ["East", "Road"] and _titles(w, "near", "1 km of 18.2, 72.2") == ["Again", "Ring", "West"]
    [c] = _explore(w, charts=["border"])["charts"]
    assert c["kind"] == "area" and [(b["label"], b["count"]) for b in c["bars"]][0] == (SQUARE, 2) and len(c["bars"]) == 4 and c["more"] == 1 and c["without"] == 1
    for b in c["bars"]:
        assert _explore(w, *({"property": "border", **o} for o in b["only"]))["total"] == b["count"]
    assert any(x["kind"] == "area" for x in _explore(w)["charts"])
    [two] = _explore(w, {"property": "border", "op": "touches", "value": "19, 73"}, charts=["border"], against=[{"object_type_id": w.z, "conditions": []}])["charts"]
    assert {b["label"]: (b["count"], b["other"]) for b in two["bars"]}[SQUARE] == (2, 2)


def test_a_map_has_a_most(monkeypatch):
    boxes = [_box(i / 10, 1, i / 10 + 0.05, 2) for i in range(300)]
    bars, more = areas.marks([*boxes, boxes[7], "x"])
    assert len(bars) == 250 and bars[0] == {"label": areas.read(boxes[7]), "count": 2, "only": [{"op": "eq", "value": areas.read(boxes[7])}]} and more == 51
    monkeypatch.setattr(areas, "MAX_DRAWN", 12)
    assert [len(areas.marks(boxes)[0]), areas.marks(boxes)[1]] == [2, 298]


def test_formulas(w):
    for name, formula in (("size", "round(area_km2(border))"), ("km", "round(length_km(border))"), ("mumbai", 'inside("19.076, 72.8777", border)'), ("small", f'inside(border, "{SQUARE}")')):
        w.call("PUT", f"ontology/types/{w.z}/formulas", {"name": name, "formula": formula})
    assert _titles(w, "eq", True, "mumbai") == ["Again", "West"] and _titles(w, "eq", False, "mumbai") == ["East", "Ring"]
    assert _titles(w, "is_empty", None, "mumbai") == ["Blank", "Odd", "Road"]
    assert _titles(w, "eq", True, "small") == ["Again", "Ring", "West"] and _titles(w, "eq", False, "small") == ["East", "Road"]
    assert _titles(w, "gt", 46_000, "size") == ["Again", "East", "West"] and _titles(w, "is_empty", None, "size") == ["Blank", "Odd", "Road"]
    assert "Road" in _titles(w, "gt", 415, "km") and "Road" not in _titles(w, "gt", 425, "km")


def test_a_metric_and_what_it_is_not_for(w):
    w.call("PUT", "measures", {"kind": "metric", "name": "here", "title": "Zones here", "object_type_id": w.z, "conditions": [{"property": "border", "op": "touches", "value": "19, 73"}]})
    assert w.get("measures/here")["result"]["value"] == 3
    split = w.call("PUT", "measures", {"kind": "metric", "name": "by", "title": "By border", "object_type_id": w.z, "group_by": "border"}, 422)
    assert "holds areas" in str(split)
    for own in ({"key": "border"}, {"key": "code", "title": "border"}):
        w.call("PUT", "ontology/types", {"name": "Plot", **own, "properties": [{"name": "border", "type": "area"}]}, 422)
    w.call("PATCH", f"ontology/types/{w.z}", {"title_property": "border"}, 422)


@pytest.mark.parametrize("over", [{"op": "touches", "value": "5"}, {"op": "touches"}, {"op": "touches", "value": 5}, {"op": "inside", "value": ROAD}, {"op": "inside", "value": "19, 73"}, {"op": "near", "value": SQUARE},
                                  {"op": "touches", "days_from_today": 1}, {"op": "touches", "value": _round(300)}])
def test_a_condition_that_cannot_be_answered(w, over):
    w.call("POST", "explore", {"steps": [{"object_type_id": w.z, "conditions": [{"property": "border", **over}]}]}, 422)


def test_the_export(w):
    out = w.dg.client.get(f"/api/dg/workspaces/{w.ws}/ontology/export?format=ttl&instances=true", headers=H).text
    assert f'"{SQUARE}"^^' in out and '"near the lake"^^' not in out and "wktLiteral" in out


def test_the_point_that_closes_a_ring_counts():
    ring = [[math.cos(i / 160), math.sin(i / 160)] for i in range(areas.MAX_POINTS)]
    assert not areas.shape({"type": "Polygon", "coordinates": [ring]}) and areas.shape({"type": "Polygon", "coordinates": [ring[:-1]]})

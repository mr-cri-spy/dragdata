"""Properties that hold a place: how one is written, what is near it, and what a map shows."""
from __future__ import annotations

import pytest

from dragdata.datagram import places
from dragdata.datagram.conditions import compare

from .conftest import H
from .test_actions import Client

MUMBAI, PUNE, SURAT = "19.076, 72.8777", "18.5204, 73.8567", "21.1702, 72.8311"


@pytest.fixture
def w(dg):
    c = Client(dg)
    c.a = c.call("PUT", "ontology/types", {"name": "Shop", "key": "code", "title": "label", "properties": [
        {"name": "label"}, {"name": "site", "type": "place"}, {"name": "sales", "type": "decimal"}, {"name": "lat", "type": "decimal"}, {"name": "lon", "type": "decimal"}]})["id"]
    c.files = dg.upload(c.ws, [("shops.csv", b'code,label,site,sales,lat,lon\nS1,Fort,"19.0760,72.877700",10,19.076,72.8777\nS2,Camp,POINT(73.8567 18.5204),20,18.5204,73.8567\n'
                                b'S3,Ring,"21.1702 N, 72.8311 E",5,21.1702,72.8311\nS4,Van,,1,,\nS5,Odd,near the lake,2,,\nS6,Port,"19.076, 72.8777",3,19.076,72.8777\n')])
    return c


def _explore(w, *conditions, **over):
    return w.call("POST", "explore", {"steps": [{"object_type_id": w.a, "conditions": list(conditions)}], **over})


def _titles(w, op, value, prop="site"):
    return sorted(o["title"] for o in _explore(w, {"property": prop, "op": op, "value": value})["objects"])


@pytest.mark.parametrize("given, kept", [
    ("19.0760,72.877700", MUMBAI), ("(19.076; 72.8777)", MUMBAI), ("19.076 72.8777", MUMBAI), ("geo:19.076,72.8777", MUMBAI),
    ("33.86° S, 151.21° E", "-33.86, 151.21"), ("POINT (72.8777 19.076)", MUMBAI), ('{"type": "Point", "coordinates": [72.8777, 19.076]}', MUMBAI),
    ({"lat": 19.076, "lng": 72.8777}, MUMBAI), ("-0.0000001, 10", "0, 10"), ("0, 100", "0, 100"),
    ("91, 10", "91, 10"), ("10, 181.5", "10, 181.5"), ("near  the lake", "near the lake"), ("", ""), (None, None), ("{", "{"), ({"lat": "nan", "lon": 1}, {"lat": "nan", "lon": 1})])
def test_how_a_place_is_written(given, kept):
    assert places.read(given) == kept
    assert (places.point(given) is not None) == (kept not in ("91, 10", "10, 181.5", "near the lake", "", None, "{") and not isinstance(kept, dict))


def test_how_far():
    assert places.km(places.point(MUMBAI), places.point(PUNE)) == pytest.approx(120.2, abs=0.5)
    assert places.km((0, 179.9), (0, -179.9)) == pytest.approx(22.2, abs=0.1) and places.km((90, 0), (90, 120)) == pytest.approx(0)


@pytest.mark.parametrize("op, value, holds", [
    ("near", f"121 km of {MUMBAI}", True), ("near", f"119 km of {MUMBAI}", False), ("near", f"500 m of {PUNE}", True), ("near", "x", False),
    ("inside", "18, 73 to 19, 74", True), ("inside", "18, 74 to 19, 75", False), ("inside", "0, 170 to 40, -170", False)])
def test_a_condition_on_a_place(op, value, holds):
    assert compare(PUNE, op, value) is holds
    assert compare(None, op, value) is False and compare("near the lake", op, value) is False
    assert compare([PUNE, "x"], op, value) is holds


def test_over_the_line_where_the_day_changes():
    assert compare("-17.7, 178.1", "inside", "-20, 170 to 0, -170") and not compare("-17.7, 0", "inside", "-20, 170 to 0, -170")


def test_a_file_and_a_person_write_the_same_place(w):
    items = {o["key"]: o["id"] for o in w.get("objects?size=100")["items"]}
    site = {k: w.get(f"objects/{i}")["object"]["properties"].get("site") for k, i in items.items()}
    assert {k.upper(): v for k, v in site.items() if k[0] in "sS"} == {"S1": MUMBAI, "S2": PUNE, "S3": SURAT, "S4": None, "S5": "near the lake", "S6": MUMBAI}
    w.call("POST", f"objects/{items['s4']}/properties", {"property": "site", "value": "18.5204 N 73.8567 E"})
    assert w.get(f"objects/{items['s4']}")["object"]["properties"]["site"] == PUNE


def test_what_is_near_and_on_the_map(w):
    assert _titles(w, "near", f"150 km of {MUMBAI}") == ["Camp", "Fort", "Port"] and _titles(w, "eq", MUMBAI) == ["Fort", "Port"]
    d = _explore(w, charts=["site"])
    [c] = d["charts"]
    assert c["kind"] == "place" and [(b["label"], b["count"]) for b in c["bars"]] == [(MUMBAI, 2), (PUNE, 1), (SURAT, 1)]
    assert c["without"] == 1 and c["more"] == 1  # the one that is not written as a place
    for b in c["bars"]:
        assert _explore(w, *({"property": "site", **o} for o in b["only"]))["total"] == b["count"]
    assert any(x["kind"] == "place" for x in _explore(w)["charts"])
    two = _explore(w, {"property": "sales", "op": "gt", "value": 5}, charts=["site"], against=[{"object_type_id": w.a, "conditions": []}])["charts"][0]
    assert {b["label"]: (b["count"], b["other"]) for b in two["bars"]} == {MUMBAI: (1, 2), PUNE: (1, 1), SURAT: (0, 1)}


def test_two_columns_make_a_place_with_a_formula(w):
    w.call("PUT", f"ontology/types/{w.a}/formulas", {"name": "at", "formula": 'concat(lat, ",", lon)'})
    w.call("PUT", f"ontology/types/{w.a}/formulas", {"name": "far", "formula": f'round(distance(at, "{MUMBAI}"))'})
    [c] = _explore(w, {"property": "lat", "op": "is_set"}, charts=["at"])["charts"]
    assert c["kind"] == "place" and c["bars"][0]["count"] == 2
    assert _explore(w, *({"property": "at", **o} for o in c["bars"][0]["only"]))["total"] == 2
    assert _titles(w, "gt", 100, "far") == ["Camp", "Ring"]


def test_a_metric_and_an_agent(w):
    w.call("PUT", "measures", {"kind": "metric", "name": "here", "title": "Sales near", "object_type_id": w.a, "aggregate": "sum", "property": "sales",
                               "conditions": [{"property": "site", "op": "near", "value": f"1 km of {MUMBAI}"}]})
    assert w.get("measures/here")["result"]["value"] == 13


@pytest.mark.parametrize("over", [{"op": "near", "value": "5"}, {"op": "near", "value": MUMBAI}, {"op": "near", "value": 5}, {"op": "near", "value": "5 km of 95, 1"},
                                  {"op": "inside", "value": MUMBAI}, {"op": "inside", "value": "20, 1 to 10, 2"}, {"op": "near", "days_from_today": 1}, {"op": "near"}])
def test_a_condition_that_cannot_be_answered(w, over):
    w.call("POST", "explore", {"steps": [{"object_type_id": w.a, "conditions": [{"property": "site", **over}]}]}, 422)


def test_many_places_become_fewer_marks():
    values = [f"{10 + i * 0.0137:.4f}, {70 + (i * 7919 % 1000) * 0.0091:.4f}" for i in range(1000)]
    marks = places.marks(values)
    assert len(marks) <= places.MAX_CELLS and sum(m["count"] for m in marks) == 1000
    for m in marks:
        [only] = m["only"]
        assert sum(compare(v, only["op"], only["value"]) for v in values) == m["count"]


@pytest.mark.parametrize("values, yes", [([MUMBAI, PUNE], True), (["12, 5", "3, 4"], False), (["Goa, India"], False), (["1200.5, 30"], False), ([MUMBAI, "x"], False), ([], False), ([5.5], False)])
def test_what_looks_like_places(values, yes):
    assert places.all_places(values) is yes


def test_the_export_says_where(w):
    assert "POINT(72.8777 19.076)" in w.dg.client.get(f"/api/dg/workspaces/{w.ws}/ontology/export?format=ttl&instances=true", headers=H).text


def test_no_text_keeps_it_busy():
    from time import perf_counter
    start = perf_counter()
    for text in ("1" + " " * 40_000 + "x", "1" + "\t" * 40_000 + "2" + " " * 40_000 + "x", "POINT(" + " " * 40_000 + "x", "5 km" + " " * 40_000 + "of"):
        assert places.point(text) is None and not places.holds("1, 2", "near", text)
    assert perf_counter() - start < 1
    assert places.point("19.076 ,   72.8777") == places.point("19.076;72.8777") == places.point("19.076 72.8777") == (19.076, 72.8777)
    assert places.point("19.0 ° N  72.5°E") == (19.0, 72.5) and places.point("19.07672.8777") is None


def test_a_number_too_long_for_a_place_stays_as_it_is():
    long = '{"lat": 1' + "0" * 400 + ', "lng": 2}'
    assert places.point(long) is None and places.read(long) == long and places.point("{" * 100_000) is None

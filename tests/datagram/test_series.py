"""Values over time: a line of linked records, and the value at either end of it."""
from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from dragdata.datagram import series

from .test_actions import Client

READINGS = (b"reading_id,pump_id,taken_at,pressure,state\n"
            b"R1,P1,2026-01-03 08:00,5.1,ok\nR2,P1,2026-01-03 20:00,9.4,high\nR3,P1,2026-01-01 08:00,4.5,ok\n"
            b"R4,P2,2026-01-02 08:00,7,ok\nR5,P2,2026-01-04 08:00,,ok\nR6,P2,,3,ok\n")


@pytest.fixture
def w(dg):
    c = Client(dg)
    dg.upload(c.ws, [("pumps.csv", b"pump_id,site\nP1,Pune\nP2,Pune\nP3,Goa\n"), ("readings.csv", READINGS)])
    c.types = {t["name"]: t for t in c.get("ontology")["object_types"]}
    c.ids = {o["key"].upper(): o["id"] for o in c.get("objects?size=100")["items"]}
    return c


def _put(w, formula, status=200, name="told", about="Pump"):
    return w.call("PUT", f"ontology/types/{w.types[about]['id']}/formulas", {"name": name, "formula": formula, "description": ""}, status)


def _told(w, key, name="told", client=None):
    return next((c["value"] for c in w.get(f"objects/{w.ids[key]}", client)["calculated"] if c["name"] == name), "not shown")


def test_a_line_is_in_order_and_says_what_it_leaves_out(w):
    _put(w, "series(Reading, takenAt, pressure)")
    one = _told(w, "P1")
    assert [(p["at"], p["value"]) for p in one["points"]] == [("2026-01-01T08:00:00", 4.5), ("2026-01-03T08:00:00", 5.1), ("2026-01-03T20:00:00", 9.4)]
    assert (one["count"], one["left_out"], one["averages"], one["latest"]) == (3, 0, False, 9.4)
    two = _told(w, "P2")
    assert [p["value"] for p in two["points"]] == [7] and two["left_out"] == 2  # one without a value, one without a time
    assert _told(w, "P3") is None


def test_the_value_at_either_end(w):
    _put(w, "latest(Reading, takenAt, pressure)")  # both of the last day: the time of day decides
    assert _told(w, "P1") == 9.4 and _told(w, "P3") is None
    assert _told(w, "P2") is None  # R6 has no time, so it could be the last one
    _put(w, "latest(Reading, takenAt, pressure, not is_empty(takenAt) and not is_empty(pressure))")
    assert _told(w, "P2") == 7
    _put(w, "earliest(Reading, takenAt, state)")  # also a text
    assert _told(w, "P1") == "ok"
    _put(w, "latest(Reading, takenAt, state) = \"high\"")
    assert _told(w, "P1") is True


def test_two_at_the_same_time():
    at = datetime(2026, 1, 1)
    assert series.at_end("latest", [(at, 1), (at, 1)]) == 1 and series.at_end("latest", [(at, 1), (at, 2)]) is None


def test_times_with_a_zone_are_compared_in_utc():
    assert series.moment("2026-01-01T05:30:00+05:30") == series.moment("2026-01-01") == datetime(2026, 1, 1)
    assert series.moment("soon") is series.moment(None) is None


def test_a_long_line_keeps_its_peaks():
    points = [(datetime(2026, 1, 1) + timedelta(minutes=n), Decimal(100 if n == 3333 else 1)) for n in range(5000)]
    out = series.line(points)
    assert out["averages"] and out["count"] == 5000 and len(out["points"]) == series.STRETCHES
    assert max(p["high"] for p in out["points"]) == 100 and min(p["low"] for p in out["points"]) == 1
    same = series.line([(datetime(2026, 1, 1), Decimal(n)) for n in range(2000)])
    assert [(p["low"], p["high"]) for p in same["points"]] == [(0, 1999)]


@pytest.mark.parametrize("formula, why", [
    ("series(Reading, pressure, pressure)", "needs a date first"),
    ("series(Reading, takenAt)", "Write it as series(Linked, date, value, condition)"),
    ("latest(Reading)", "Write it as latest"),
    ("series(Reading, takenAt, state)", "needs a number"),
    ("series(Reading, takenAt, pressure) + 1", "needs a number"),
    ("concat(series(Reading, takenAt, pressure))", "cannot be used inside a formula"),
    ("latest(Reading, takenAt, pressure, 1, 2)", "Write it as latest"),
])
def test_what_makes_no_line_is_refused(w, formula, why):
    assert why in _put(w, formula, 422)["detail"]


def test_other_formulas_metrics_and_rules_use_one_value(w):
    _put(w, "series(Reading, takenAt, pressure)", name="line")
    assert "cannot be used inside a formula" in _put(w, "is_empty(line)", 422)["detail"]
    rule = {"kind": "rule", "name": "high", "title": "High", "object_type_id": w.types["Pump"]["id"], "conditions": [{"property": "line", "op": "is_set"}]}
    w.call("PUT", "measures", rule, 422)
    _put(w, "latest(Reading, takenAt, pressure)", name="now")
    w.call("PUT", "measures", {**rule, "conditions": [{"property": "now", "op": "gt", "value": 9}]})
    assert [o["key"].upper() for o in w.get("measures/high")["result"]["objects"]] == ["P1"]
    seen = w.call("POST", "explore", {"steps": [{"object_type_id": w.types["Pump"]["id"]}]})
    assert "now" in str(seen) and "'line'" not in str(seen)


def test_nothing_hidden_is_told(w):
    _put(w, "series(Reading, takenAt, pressure)")
    viewer = w.member("v@example.com", "viewer")
    assert _told(w, "P1", client=viewer)["count"] == 3
    w.call("PUT", f"ontology/types/{w.types['Reading']['id']}/visibility", {"property": "takenAt", "visible_to": "owner"})
    assert _told(w, "P1", client=viewer) == "not shown" and _told(w, "P1")["count"] == 3


def test_a_new_name_is_followed(w):
    _put(w, "series(Reading, takenAt, pressure)")
    w.call("POST", f"ontology/types/{w.types['Reading']['id']}/rename-property", {"property": "takenAt", "to": "measuredAt"})
    assert _told(w, "P1")["count"] == 3


def test_it_is_tried_before_it_is_saved(w):
    d = w.call("POST", f"ontology/types/{w.types['Pump']['id']}/formulas/preview", {"name": "line", "formula": "series(Reading, takenAt, pressure)"})
    assert d["type"] == "time series" and (d["looked_at"], d["empty"]) == (3, 1)


def test_the_ends_of_the_calendar_and_long_numbers():
    assert series.moment("0001-01-01T00:00:00+05:30") is None and series.moment("9999-12-31T23:59:00-05:30") is None
    start, big = datetime(2026, 1, 1), Decimal("123456789012345678901234567890.25")
    line = series.line([(start + timedelta(hours=n), big) for n in range(series.MAX_POINTS + 1)])
    assert all(Decimal(str(p["value"])) == Decimal(str(p["high"])) for p in line["points"])


def test_a_function_in_code_from_before_these_words():
    from dragdata.datagram import formulas as F
    got = F.build([{"name": "a", "type": "decimal"}], {"x": "latest(a)", "y": "a + 1"}, own={"latest": (lambda args: args[0], 1, 1)})
    assert "Give that function another name" in got.problems["x"] and "y" in got.ready

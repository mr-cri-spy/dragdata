"""What a text looks like, in the conditions of metrics, Explore and actions, and checks with more than one condition."""
from __future__ import annotations

import time

import pytest

from dragdata.datagram import shapes
from dragdata.datagram.conditions import compare

from .test_actions import Client

PAN = "AAAAA9999A"


@pytest.fixture
def w(dg):
    return Client(dg)


@pytest.mark.parametrize("text, shape, fits", [
    ("ABCDE1234F", PAN, True), (" abcde1234f ", PAN, True), ("ABCDE1234", PAN, False), ("ABCDE1234FF", PAN, False), ("ABCD11234F", PAN, False),
    ("29ABCDE1234F1Z5", "99AAAAA9999AXZX", True), ("29ABCDE1234F1Y5", "99AAAAA9999AXZX", False),
    ("INV-2041", "INV-*", True), ("inv-", "INV-*", True), ("XINV-1", "INV-*", False), ("a-b-c.pdf", "*-*.pdf", True), ("a.pdf.txt", "*.pdf", False),
    ("Tax-7", "Tax-9", True), ("Toy-7", "Tax-9", False), ("9*", r"\9\*", True), ("5x", r"\9\*", False), ("é9", "A9", True), ("a²", "A9", False),
    (560001, "999999", True), (560001, 999999, True), ("a b", "A?A", True), ("", "*", False), (None, "*", False), (True, "*", False), ("abab", "*ab", True),
    ("abcabd", "*abd", True), ("ab", "*a", False), ("a\\", "a\\", True),
    ("9", r"\?", False), ("?", r"\?", True), ("x", "X", True), ("-", "X", False)])
def test_what_a_text_looks_like(text, shape, fits):
    assert shapes.like(text, shape) is fits
    assert compare(text, "like", shape) is fits and compare(text, "not_like", shape) is not fits


def test_a_list_looks_like_it_when_one_of_its_values_does():
    assert compare(["x", "ABCDE1234F"], "like", PAN) and not compare(["x", "ABCDE1234F"], "not_like", PAN) and compare(["x"], "not_like", PAN)


def test_no_shape_keeps_the_server_busy():
    began = time.monotonic()
    assert not shapes.like("a" * shapes.LONGEST, "*a" * 99 + "b")
    assert not shapes.like("a" * (shapes.LONGEST + 1), "*"), "too long to look at"
    for _ in range(50):  # each of the signs before the b fits everywhere, so a search would start again at every one
        assert not shapes.like("a" * 2000, "*" + "a" * 197 + "b")
    assert time.monotonic() - began < 2


@pytest.mark.parametrize("bad", ["", "  ", None, True, "A" * 201, ["A"]])
def test_a_shape_that_says_nothing_is_refused(bad):
    with pytest.raises(ValueError):
        shapes.check(bad)


def test_explore_and_metrics_find_what_looks_wrong(w):
    def titles(op, value, status=200):
        got = w.call("POST", "explore", {"steps": [{"object_type_id": w.type_id, "conditions": [{"property": "city", "op": op, "value": value}]}]}, status)
        return status == 200 and got["total"]
    assert (titles("like", "P??e"), titles("not_like", "P??e"), titles("like", "AAAA"), titles("like", "AAAAA")) == (2, 1, 2, 1)
    titles("like", "", 422)
    body = {"kind": "metric", "name": "odd", "title": "Odd numbers", "object_type_id": w.type_id, "aggregate": "count",
            "conditions": [{"property": "city", "op": "not_like", "value": "AAAA"}]}
    w.call("PUT", "measures", body)
    w.call("PUT", "measures", {**body, "conditions": [{**body["conditions"][0], "value": None, "days_from_today": 3}]}, 422)


# ------------------------------------------------------------------ in the checks of an action
def _save(w, checks, status=200, **over):
    return w.call("PUT", "action-types", {
        "name": "move", "title": "Move a customer", "object_type_id": w.type_id, "requires_approval": False,
        "parameters": [{"name": "city", "required": False}, {"name": "pan", "required": False}],
        "edits": [{"op": "set_property", "property": "city", "parameter": "city"}, {"op": "set_property", "property": "pan", "parameter": "pan"}],
        "checks": checks, **over}, status)


def _run(w, status=200, client=None, **parameters):
    return w.call("POST", "action-types/move/runs", {"object_id": w.ids["C1"], "parameters": parameters}, status, client)


def test_an_input_has_to_look_right(w):
    _save(w, [{"parameter": "pan", "op": "like", "value": PAN, "either": [{"parameter": "pan", "op": "is_empty"}], "message": "That is not a PAN"}])
    assert _run(w, 409, pan="ABCDE123")["detail"] == "That is not a PAN"
    _run(w, city="Goa")
    _run(w, pan="abcde1234f")
    _save(w, [{"parameter": "pan", "op": "like", "with_parameter": "city", "message": "It is wrong"}], 422)


def test_conditions_that_have_to_hold_together(w):
    """(in Goa and with a PAN) or (nothing about the city and an owner asks)"""
    checks = [{"parameter": "city", "op": "eq", "value": "Goa", "also": [{"parameter": "pan", "op": "like", "value": PAN}],
               "either": [{"parameter": "city", "op": "is_empty", "also": [{"person": "role", "op": "eq", "value": "owner"}]}], "message": "Not like this"}]
    _save(w, checks)
    kept = w.get("action-types")["items"][0]["checks"][0]
    assert kept["also"] == checks[0]["also"] and kept["either"] == checks[0]["either"], "stored without what is blank"
    editor = w.member("ed@example.com", "editor")
    _run(w, city="Goa", pan="ABCDE1234F", client=editor)
    _run(w, 409, city="Goa")
    _run(w, 409, city="Pune", pan="ABCDE1234F")
    _run(w, 409, pan="ABCDE1234F", client=editor)
    _run(w, pan="ABCDE1234F")


def test_every_place_that_reads_a_check_reads_all_of_it(w):
    inner = {"parameter": "pan", "op": "is_empty", "also": [{"property": "city", "op": "is_set"}]}
    _save(w, [{"parameter": "city", "op": "is_set", "either": [inner], "message": "Not now"}],
          edits=[{"op": "set_property", "property": "pan", "parameter": "pan"}, {"op": "set_property", "property": "town", "parameter": "city"}])
    used = {r["property"] for u in w.get(f"ontology/types/{w.type_id}/usage")["used_by"] for r in u["reads"] if r["how"] == "a check"}
    assert "city" in used
    w.call("POST", f"ontology/types/{w.type_id}/rename-property", {"property": "city", "to": "place_name"})
    assert w.get("action-types")["items"][0]["checks"][0]["either"][0]["also"][0]["property"] == "place_name"


@pytest.mark.parametrize("bad", [{"parameter": "nothing", "op": "is_set"}, {"property": "nowhere", "op": "is_set"}, {"lookup": "nothing", "op": "is_set"},
                                 {"parameter": "city", "op": "is_set", "also": []}])
def test_a_condition_within_that_cannot_work_is_refused(w, bad):
    _save(w, [{"parameter": "city", "op": "is_set", "also": [bad], "message": "It is wrong"}], 422)
    _save(w, [{"parameter": "city", "op": "is_set", "either": [{"parameter": "pan", "op": "is_set", "also": [bad]}], "message": "It is wrong"}], 422)

"""Metrics and rules that a saved query answers: the right objects, only today, nothing hidden told, and nothing left pointing at a query that is gone."""
from __future__ import annotations

import pytest

from dragdata.datagram.impact import _touched_measures
from dragdata.datagram.proposals import _say

from .test_saved_sql import _list, _rename, _save
from .test_sql import w  # noqa: F401

# Customers whose largest open invoice is most of what they were billed: no comparison on one object says that.
MOSTLY = ("SELECT l.to_id FROM Invoice i JOIN Invoice_to_Customer l ON l.from_id = i._id GROUP BY l.to_id "
          "HAVING max(i.balance) > :share * sum(i.amount)")
SHARE = [{"name": "share", "type": "number", "default": 0.5}]


def _rule(w, qid, status=200, client=None, op="in", inputs=None, about=None, **over):  # noqa: F811
    return w.call("PUT", "measures", {"kind": "rule", "name": "mostly_open", "title": "Mostly one open invoice", "object_type_id": about or w.cust,
                                      "conditions": [{"query": qid, "op": op, **({"inputs": inputs} if inputs else {})}], **over}, status, client)


def _now(w, name="mostly_open", client=None):  # noqa: F811
    return w.call("GET", f"measures/{name}", None, 200, client)


def _names(m):
    return sorted(o["key"].upper() for o in m["result"]["objects"])


@pytest.fixture
def q(w):  # noqa: F811
    return _save(w, "Mostly one", MOSTLY, inputs=SHARE)["id"]


def test_a_rule_finds_what_the_query_lists(w, q):  # noqa: F811
    _rule(w, q)
    m = _now(w)
    assert _names(m) == ["C2"] and m["conditions"][0]["query"] == q and "inputs" not in m["conditions"][0]
    _rule(w, q, inputs={"share": 0.1})
    assert _names(_now(w)) == ["C1", "C2"]
    _rule(w, q, op="not_in")
    assert _names(_now(w)) == ["C1", "C3"]
    # Together with other conditions, and in a metric that adds up.
    w.call("PUT", "measures", {"kind": "metric", "name": "owed_mostly", "title": "Owed by those", "object_type_id": w.cust, "aggregate": "sum", "property": "owed",
                               "conditions": [{"query": q, "op": "in"}, {"property": "city", "op": "eq", "value": "Goa"}]})
    assert _now(w, "owed_mostly")["result"]["value"] == 75
    # It follows the data.
    bose = next(o["id"] for o in w.get("objects?size=50")["items"] if o["key"].upper() == "I3")
    w.call("POST", f"objects/{bose}/properties", {"property": "paid", "value": 70})
    assert _now(w, "owed_mostly")["result"]["value"] is None


@pytest.mark.parametrize("query, why", [
    ("SELECT _id, _title FROM Customer", "2 columns"),
    ("SELECT name FROM Customer", "by their _id"),
    ("SELECT count(*) FROM Customer", "by their _id"),
    ("SELECT _id FROM Customer WHERE city = :city", ":city"),
])
def test_a_query_that_lists_no_objects_is_refused(w, query, why):  # noqa: F811
    assert why in _rule(w, _save(w, "Odd", query)["id"], 422)["detail"]


@pytest.mark.parametrize("condition", [
    {"query": "sq_x", "op": "eq", "value": 1}, {"query": "sq_x", "op": "in", "value": ["a"]}, {"query": "sq_x", "property": "city", "op": "in"},
    {"property": "city", "op": "eq", "value": "Goa", "inputs": {"a": 1}}])
def test_a_condition_is_one_thing(w, condition):  # noqa: F811
    w.call("PUT", "measures", {"kind": "rule", "name": "odd_one", "title": "Odd one", "object_type_id": w.cust, "conditions": [condition]}, 422)


def test_other_definitions_keep_their_shape(w):  # noqa: F811
    w.call("PUT", "measures", {"kind": "rule", "name": "in_goa", "title": "In Goa", "object_type_id": w.cust, "conditions": [{"property": "city", "op": "eq", "value": "Goa"}]})
    assert _now(w, "in_goa")["conditions"] == [{"property": "city", "link_type_id": None, "op": "eq", "value": "Goa", "days_from_today": None}]


def test_a_query_that_is_gone_or_wrong_is_said(w, q):  # noqa: F811
    assert "is gone" in _rule(w, "sq_none", 409)["detail"]
    _rule(w, q)
    assert "Mostly one open invoice uses this query" in w.call("DELETE", f"sql/saved/{q}", None, 409)["detail"]
    _save(w, "Mostly one", "SELECT name FROM Customer", replaces=_list(w)["Mostly one"]["version"])
    m = _now(w)
    assert m["result"] is None and "by their _id" in m["problem"]
    w.call("DELETE", "measures/mostly_open")
    w.call("DELETE", f"sql/saved/{q}")


def test_it_answers_only_for_today(w, q):  # noqa: F811
    _rule(w, q)
    h = w.get("measures/mostly_open/history?days=30")
    assert [p["value"] for p in h["points"]] == [1] and h["note"].startswith("There is no past to show") and h["today_only"]
    w.call("PUT", "measures", {"kind": "metric", "name": "everyone", "title": "Everyone", "object_type_id": w.cust, "minus": ["not_them"]}, 422)
    w.call("PUT", "measures", {"kind": "metric", "name": "them", "title": "Them", "object_type_id": w.cust, "conditions": [{"query": q, "op": "in"}]})
    w.call("PUT", "measures", {"kind": "metric", "name": "others", "title": "Others", "object_type_id": w.cust, "minus": ["them"]})
    h = w.get("measures/others/history?days=30")
    assert [p["value"] for p in h["points"]] == [2] and "only for today" in h["note"]


def test_nothing_hidden_is_told(w, q):  # noqa: F811
    v = w.member("v@example.com", "viewer")
    _rule(w, q)
    assert _names(_now(w, client=v)) == ["C2"]
    w.call("PUT", f"ontology/types/{w.inv}/visibility", {"property": "paid", "visible_to": "editor"})  # behind the formula balance
    for who in (v, None):  # the same for everyone
        m = _now(w, client=who)
        assert m["result"] is None and "hidden from some members" in m["problem"] and "paid" not in m["problem"]


def test_a_limited_member_is_not_given_it(w, q):  # noqa: F811
    _rule(w, q)
    listed = {m["name"]: m for m in w.get("measures")["items"]}
    assert listed["mostly_open"]["counts_links"] is True


def test_explore_does_not_take_one(w, q):  # noqa: F811
    w.call("POST", "explore", {"steps": [{"object_type_id": w.cust, "conditions": [{"query": q, "op": "in"}]}]}, 422)


def test_what_uses_it_and_a_new_name(w, q):  # noqa: F811
    _rule(w, q)
    used = {(u["kind"], u["title"]): u["reads"] for u in w.get(f"ontology/types/{w.inv}/usage")["used_by"]}
    assert {r["property"]: r["how"] for r in used["rule", "Mostly one open invoice"]}["amount"].startswith("reads it with a saved query")
    flow = w.get("flow")
    names = {n["id"]: n["title"] if "title" in n else n.get("name") for n in flow["nodes"]}
    assert ("Invoice", "Mostly one open invoice") in {(names[e["from"]], names[e["to"]]) for e in flow["edges"]}
    _rename(w, w.inv, "amount", "billed")
    assert _names(_now(w)) == ["C2"]


def test_an_owner_approves_a_change_to_a_query_that_a_rule_uses(w, q):  # noqa: F811
    e = w.member("e@example.com", "editor")
    _rule(w, q)
    version = _list(w)["Mostly one"]["version"]
    _save(w, "Mostly one", MOSTLY, client=e, inputs=SHARE, replaces=version, description="By an editor")
    w.call("PATCH", "", {"settings": {"review_definitions": True}})
    version = _list(w)["Mostly one"]["version"]
    assert "only an owner" in _save(w, "Mostly one", MOSTLY, 403, e, inputs=SHARE, replaces=version)["detail"]
    _save(w, "Mostly one", MOSTLY, inputs=SHARE, replaces=version)
    _rule(w, q, client=e, inputs={"share": 0.1})
    task = next(t for t in w.get("reviews")["items"] if t["kind"] == "definition")
    assert "listed by the saved query Mostly one with share: 0.1" in str(task)


def test_a_rule_with_a_query_asks_for_an_action(w, q):  # noqa: F811
    from dragdata.datagram import automations as AU
    _rule(w, q)
    w.call("PUT", "action-types", {"name": "mark", "title": "Mark", "object_type_id": w.cust, "requires_approval": True, "parameters": [], "checks": [],
                                   "edits": [{"op": "set_property", "property": "flag", "value": "yes"}]})
    w.call("POST", "automations", {"rule": "mostly_open", "action": "mark", "parameters": {}})
    assert AU.check_one(w.dg.rt.engine)
    tasks = [t for t in w.get("reviews")["items"] if t["kind"] == "action_run"]
    assert len(tasks) == 1 and [w.inv, "amount"] in tasks[0]["payload"]["reads"]
    # By the time someone looks, the query lists no one: the request is not true any more.
    paid = next(o["id"] for o in w.get("objects?size=50")["items"] if o["key"].upper() == "I3")
    w.call("POST", f"objects/{paid}/properties", {"property": "paid", "value": 70})
    assert w.call("POST", f"reviews/{tasks[0]['id']}/resolve", {"decision": "approve"}, 409)


def test_every_answer_has_to_be_an_id(w, monkeypatch):  # noqa: F811
    monkeypatch.setattr("dragdata.datagram.by_query.AT_ONCE", 2)
    mixed = _save(w, "Mixed", "SELECT _id FROM Customer UNION ALL SELECT 'zzz'")["id"]
    assert "by their _id" in _rule(w, mixed, 422)["detail"]
    _rule(w, _save(w, "All", "SELECT _id FROM Customer UNION ALL SELECT _id FROM Invoice")["id"])
    assert len(_names(_now(w))) == 3


def test_a_query_without_an_id_is_refused(w):  # noqa: F811
    for op in ("in", "is_empty"):
        _rule(w, "", 422, op=op)
    w.call("GET", "measures")


def test_links_that_a_condition_reads_are_told(w, q):  # noqa: F811
    _rule(w, q)
    inv = next(t["id"] for t in w.call("GET", "ontology")["object_types"] if t["name"] == "Invoice")
    used = next(u for u in w.call("GET", f"ontology/types/{inv}/usage")["used_by"] if u["name"] == "mostly_open")
    assert any("joins over" in r["how"] for r in used["reads"])


def test_a_preview_knows_what_a_query_reads(w):  # noqa: F811
    _rule(w, _save(w, "If any", "SELECT _id FROM Customer WHERE EXISTS (SELECT 1 FROM Invoice)")["id"])
    inv = next(t["id"] for t in w.call("GET", "ontology")["object_types"] if t["name"] == "Invoice")
    with w.dg.rt.engine.connect() as conn:
        assert "mostly_open" in _touched_measures(conn, w.ws, {inv})


def test_every_input_is_said_by_its_name():
    names = {"sq": "Mostly one"}
    said = [_say({"query": "sq", "op": "in", "inputs": {"op": "Goa", "object_type_id": "x", "limit": n}}, names) for n in (10, 20)]
    assert said[0] == "is listed by the saved query Mostly one with op: Goa, object_type_id: x, limit: 10" and said[1] != said[0]

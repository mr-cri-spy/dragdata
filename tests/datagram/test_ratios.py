"""A metric divided by another one: the parts stay visible, and it has a past like any other."""
from __future__ import annotations

from dragdata.datagram.visibility import EVERYTHING
from dragdata.datagram import measures as M

from .test_actions import _mcp
from .test_past import _day, w  # noqa: F401


def _share(w, status=200, **over):  # noqa: F811
    if "how_many" not in {m["name"] for m in w.get("measures")["items"]}:
        w.metric(name="how_many", title="All invoices", aggregate="count", property=None, conditions=[])
    body = {"kind": "metric", "name": "share_open", "title": "Share of invoices open", "object_type_id": w.inv["id"],
            "aggregate": "count", "conditions": [{"property": "status", "op": "eq", "value": "open"}],
            "over": "how_many", "percent": True, **over}
    return w.call("PUT", "measures", body, status)


def test_a_share_shows_both_parts(w):  # noqa: F811
    _share(w)
    r = w.get("measures/share_open")["result"]
    assert (r["value"], r["divided"], r["over"]["value"], r["over"]["title"]) == (0.666667, 2, 3, "All invoices")
    assert {o["key"] for o in r["objects"]} == {"i1", "i2"} and not [k for k in r if k.startswith("_")]
    said = w.call("POST", "ask", {"question": "what is the share of invoices open?"})["answer"]
    assert said == "Share of invoices open: 66.67%, which is 2 divided by 3 (All invoices)."
    assert _mcp(w)("datagram_measures", name="share_open")[0]["measures"][0]["summary"] == said


def test_a_share_has_a_past(w):  # noqa: F811
    w.edit("i1", "status", "paid")
    w.settle(10)
    _share(w)
    v = w.values("share_open")
    assert (v[_day(20)], v[_day(11)], v[_day(10)], v[_day(0)]) == (0.666667, 0.666667, 0.333333, 0.333333)
    said = w.call("POST", "ask", {"question": "trend of the share of invoices open"})["answer"]
    assert f"66.67% on {_day(20)}, 33.33% on {_day(0)} (down 33.33 points)" in said
    assert w.get(f"measures/share_open?on={_day(12)}")["result"]["over"]["value"] == 3


def test_groups_are_divided_group_by_group(w):  # noqa: F811
    _share(w, group_by="status")
    groups = {g["group"]: g["value"] for g in w.get("measures/share_open")["result"]["groups"]}
    assert groups == {"open": 1, "paid": 0}
    _share(w, group_by="status", aggregate="avg", property="amount")  # an average of nothing is not zero
    assert {g["group"] for g in w.get("measures/share_open")["result"]["groups"]} == {"open"}


def test_nothing_is_divided_by_zero(w):  # noqa: F811
    w.metric(name="how_many", title="All invoices", aggregate="count", property=None,
             conditions=[{"property": "status", "op": "eq", "value": "lost"}])
    _share(w)
    item = w.get("measures/share_open")
    assert item["result"]["value"] is None and item["result"]["over"]["value"] == 0
    assert "no value, which is 2 divided by 0" in M.say(item)


def test_what_a_metric_may_be_divided_by(w):  # noqa: F811
    _share(w)
    _share(w, 422, over="share_open")
    _share(w, 422, over=None)
    assert "no metric named" in _share(w, 422, over="missing")["detail"]
    assert "itself divided" in _share(w, 422, name="again", over="share_open")["detail"]
    w.metric(name="open_ones", title="Open ones", aggregate="count", property=None)
    assert "cannot be divided too" in _share(w, 409, name="how_many", over="open_ones")["detail"]
    assert "divided by this metric" in w.call("DELETE", "measures/how_many", status=409)["detail"]
    customer = next(t for t in w.get("ontology")["object_types"] if t["name"] == "Customer")
    w.metric(name="customers", title="All customers", object_type_id=customer["id"], aggregate="count", property=None, conditions=[])
    assert "other objects" in _share(w, 422, over="customers", group_by="status")["detail"]
    _share(w, over="customers", percent=False)
    assert w.get("measures/share_open")["result"]["over"]["value"] == 3
    w.call("DELETE", "measures/how_many")


def test_a_hidden_part_hides_the_whole(w):  # noqa: F811
    w.metric(name="how_many", title="All amounts", conditions=[])
    _share(w)
    viewer = w.member("viewer@example.com", "viewer")
    w.call("PUT", f"ontology/types/{w.inv['id']}/visibility", {"property": "amount", "visible_to": "editor"})
    item = w.get("measures/share_open", viewer)
    assert item["result"] is None and "hidden" in item["problem"]
    w.call("GET", "measures/share_open/history", status=403, client=viewer)


def test_two_currencies_are_flagged(w):  # noqa: F811
    w.rows("bills.csv", "bill_id,amount,currency\nB1,10,INR\nB2,20,USD\n")
    bill = next(t for t in w.get("ontology")["object_types"] if t["name"] == "Bill")
    for name, code in (("in_inr", "INR"), ("in_usd", "USD")):
        w.metric(name=name, title=f"Bills in {code}", object_type_id=bill["id"],
                 conditions=[{"property": "currency", "op": "eq", "value": code}], **({"over": "in_inr"} if code == "USD" else {}))
    r = w.get("measures/in_usd")["result"]
    assert r["value"] == 2 and r["warning"] == "This divides amounts in USD by amounts in INR"
    with w.dg.rt.engine.connect() as conn:
        assert M.list_measures(conn, w.ws, EVERYTHING, "in_usd")[0]["result"]["warning"] == r["warning"]

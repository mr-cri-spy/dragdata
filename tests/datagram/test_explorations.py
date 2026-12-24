"""Saved explorations: shared with the team, never with a hidden property, and kept working when a property is renamed."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest

from dragdata.datagram import explorations as X
from dragdata.datagram.actions import ActionError
from dragdata.datagram.visibility import View

from .test_explore import _ask, w  # noqa: F401


def _save(w, name, *steps, status=200, client=None, replace=False, **over):  # noqa: F811
    return w.call("PUT", "explorations", {"name": name, "replace": replace, "explored": {"steps": list(steps), **over}}, status, client)


def _list(w, client=None):  # noqa: F811
    return {x["name"]: x for x in w.call("GET", "explorations", None, 200, client)["items"]}


def _where(prop, op="gt", value=1):
    return {"property": prop, "op": op, "value": value}


def test_save_open_replace_and_delete(w):  # noqa: F811
    v = w.member("v@example.com", "viewer")
    pune = {"object_type_id": w.cust, "conditions": [_where("city", "eq", "Pune")]}
    done = _save(w, " Pune  invoices ", pune, {"object_type_id": w.inv, "link": w.link}, charts=["amount"], sort="amount", page=3)
    got = _list(w, v)["Pune invoices"]
    assert got["problem"] is None and "page" not in got["explored"] and got["by"] == "admin@example.com"
    assert w.call("POST", "explore", got["explored"], 200, v)["total"] == 3
    assert "already" in _save(w, "pune invoices", pune, status=409)["detail"]
    assert _save(w, "Pune Invoices", pune, replace=True) == done and [*_list(w)] == ["Pune Invoices"]
    assert _ask(w, *_list(w)["Pune Invoices"]["explored"]["steps"])["total"] == 2
    _save(w, "Mine", pune, status=403, client=v)
    w.call("DELETE", f"explorations/{done['id']}", None, 403, v)
    w.call("DELETE", f"explorations/{done['id']}")
    w.call("DELETE", f"explorations/{done['id']}", None, 404)
    assert _list(w) == {} and [a["action"] for a in w.get("audit")["items"][:3]] == ["exploration.deleted", "exploration.saved", "exploration.saved"]


def test_one_that_cannot_be_opened_is_not_saved(w, monkeypatch):  # noqa: F811
    _save(w, "Bad", {"object_type_id": w.inv, "conditions": [_where("nothing")]}, status=422)
    _save(w, "Bad", {"object_type_id": w.cust}, {"object_type_id": w.inv, "link": "lt_no"}, status=422)
    _save(w, "  ", {"object_type_id": w.inv}, status=422)
    monkeypatch.setattr(X, "MAX_PER_WORKSPACE", 1)
    _save(w, "One", {"object_type_id": w.inv})
    _save(w, "Two", {"object_type_id": w.inv}, status=409)
    _save(w, "One", {"object_type_id": w.inv}, replace=True)


def test_nothing_hidden_is_told(w):  # noqa: F811
    v = w.member("v@example.com", "viewer")
    w.call("PUT", f"ontology/types/{w.inv}/visibility", {"property": "paid", "visible_to": "editor"})
    one = {"object_type_id": w.inv}
    _save(w, "Filter", {**one, "conditions": [_where("paid")]})
    _save(w, "Formula", {**one, "conditions": [_where("balance")]})
    _save(w, "Earlier step", {**one, "conditions": [_where("paid")]}, {"object_type_id": w.cust, "link": w.link})
    _save(w, "The others", one, against=[{**one, "conditions": [_where("paid")]}])
    _save(w, "Shown", one, columns=["amount", "paid"], charts=["balance", "status"], sort="paid")
    assert len(_list(w)) == 5
    seen = _list(w, v)
    assert [*seen] == ["Shown"]
    assert "Filter" not in str(w.call("GET", f"ontology/types/{w.inv}/usage", None, 200, v))
    x = seen["Shown"]["explored"]
    assert (x["columns"], x["charts"], x["sort"]) == (["amount"], ["status"], None)
    # Neither is an editor told, also once the filter before the hidden one is gone.
    e = w.member("e@example.com", "editor")
    w.call("PUT", f"ontology/types/{w.inv}/visibility", {"property": "paid", "visible_to": "owner"})
    _save(w, "Two filters", {**one, "conditions": [_where("balance"), _where("paid")]})
    w.call("DELETE", f"ontology/types/{w.inv}/formulas/balance")
    assert [*_list(w, e)] == ["Shown"] and "Two filters" in _list(w)
    used = [u["title"] for u in w.call("GET", f"ontology/types/{w.inv}/usage", None, 200, e)["used_by"] if u["kind"] == "exploration"]
    assert used == ["Shown"]
    _save(w, "Two filters", one, status=409, client=e, replace=True)
    # A member who is limited to some objects has no Explore at all.
    uid = next(m["id"] for m in w.get("members")["items"] if m["email"] == "v@example.com")
    w.call("PUT", f"members/{uid}/limit", {"sees": [{"object_type_id": w.cust, "property": "city", "values": ["Goa"]}]})
    w.call("GET", "explorations", None, 403, v)


def test_a_renamed_property_and_what_uses_a_type(w):  # noqa: F811
    inv = {"object_type_id": w.inv, "conditions": [_where("amount", "gt", 60)]}
    _save(w, "Money", inv, columns=["amount"], charts=["amount", "status"], sort="amount", against=[{"object_type_id": w.inv, "conditions": [_where("amount", "lt", 60)]}])
    _save(w, "Their customers", inv, {"object_type_id": w.cust, "link": w.link}, columns=["city"])
    _save(w, "Customers", {"object_type_id": w.cust})
    before = {n: w.call("POST", "explore", x["explored"])["total"] for n, x in _list(w).items()}
    used = {u["title"]: {r["property"] for r in u["reads"]} for u in w.get(f"ontology/types/{w.inv}/usage")["used_by"] if u["kind"] == "exploration"}
    assert used == {"Money": {None, "amount", "status"}, "Their customers": {None, "amount"}}
    done = w.call("POST", f"ontology/types/{w.inv}/rename-property", {"property": "amount", "to": "invoiced"})
    assert "2 saved explorations" in done["updated"] and "Money" not in str(w.get("ontology")["versions"])
    x = _list(w)["Money"]["explored"]
    assert (x["columns"], x["charts"], x["sort"], x["against"][0]["conditions"][0]["property"]) == (["invoiced"], ["invoiced", "status"], "invoiced", "invoiced")
    assert {n: w.call("POST", "explore", x["explored"])["total"] for n, x in _list(w).items()} == before


def test_a_count_of_links_is_a_use_of_the_type_at_the_other_end(w):  # noqa: F811
    _save(w, "Busy", {"object_type_id": w.cust, "conditions": [{"link_type_id": w.link, "op": "gte", "value": 2}]})
    used = [u for u in w.get(f"ontology/types/{w.inv}/usage")["used_by"] if u["kind"] == "exploration"]
    assert [(u["title"], [r["how"] for r in u["reads"]]) for u in used] == [("Busy", ["a condition on links"])]


def test_one_that_uses_something_gone(w):  # noqa: F811
    v = w.member("v@example.com", "viewer")
    done = _save(w, "Balance", {"object_type_id": w.inv, "conditions": [_where("balance")]})
    w.call("DELETE", f"ontology/types/{w.inv}/formulas/balance")
    got = _list(w)["Balance"]
    assert got["explored"] is None and "no longer" in got["problem"] and _list(w, v) == {}
    w.call("DELETE", f"explorations/{done['id']}")


def test_two_people_cannot_both_save_the_last_one(w, monkeypatch):  # noqa: F811
    engine = w.dg.rt.engine
    if engine.dialect.name != "postgresql":
        pytest.skip("SQLite has one writer at a time")
    monkeypatch.setattr(X, "MAX_PER_WORKSPACE", 1)

    def keep(conn, name, type_id):
        X.save(conn, w.ws, X.Saved(name=name, explored={"steps": [{"object_type_id": type_id}]}), View.load(conn, w.ws, "owner"), {"email": "a@example.com"})

    def the_other():
        with engine.begin() as conn:
            keep(conn, "Customers", w.cust)

    with ThreadPoolExecutor(1) as pool:
        with engine.begin() as conn:
            keep(conn, "Invoices", w.inv)  # another type, and none was saved before
            waiting = pool.submit(the_other)
            with pytest.raises(TimeoutError):
                waiting.result(1)
        with pytest.raises(ActionError, match="Delete one first"):
            waiting.result(20)

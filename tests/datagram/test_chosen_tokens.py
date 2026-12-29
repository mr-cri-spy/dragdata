"""A token that opens only the parts of a workspace that an owner picked, for programs."""
from __future__ import annotations

import pytest
import sqlalchemy as sa

from dragdata.datagram import agent_access as AA
from dragdata.datagram import db as T

from . import test_by_function as base
from .test_agent_access import _rpc, _token
from .test_asking import LATE
from .test_by_function import OWES, _code
from .test_library import _api, _file, _load

w = base.w


def _made(w, types=("Customer",), status=200, scopes=("read",), **more):
    return w.call("POST", "agent-tokens", {"name": "Portal", "scopes": list(scopes), "only": {"types": [w.types[t]["id"] for t in types], **more}}, status)


def _ask(w, token, *steps, status=200, path="objects", **more):
    return _api(w, token, path, {"steps": list(steps), **more}, status).json()


@pytest.fixture
def full(w):
    """Functions, a metric and an action, and the link between customers and invoices."""
    _code(w, OWES)
    _code(w, LATE)
    w.call("PUT", "measures", {"kind": "metric", "name": "invoiced", "title": "Invoiced", "object_type_id": w.types["Invoice"]["id"], "aggregate": "sum", "property": "amount"})
    w.call("PUT", "action-types", w.definition())
    what = _api(w, _token(w)["token"], "ontology").json()
    w.customer, w.invoice = w.types["Customer"]["id"], w.types["Invoice"]["id"]
    w.link = next(x["id"] for t in what["types"] if t["id"] == w.customer for x in t["links"] if x["type_id"] == w.invoice)
    return w


def test_only_the_chosen_types_are_there(full):
    w = full
    token = _made(w)["token"]
    assert token.startswith(AA.CHOSEN_PREFIX)
    what = _api(w, token, "ontology").json()
    assert [t["name"] for t in what["types"]] == ["Customer"] and all(x["type_id"] == w.customer for x in what["types"][0]["links"])
    assert what["actions"] == what["functions"] == what["metrics"] == []
    assert len(_ask(w, token, {"object_type_id": w.customer})["objects"]) == 3
    gone = _ask(w, token, {"object_type_id": "ot_none"}, status=403)
    assert _ask(w, token, {"object_type_id": w.invoice}, status=403) == gone  # the same as for one that is not there
    assert _ask(w, token, {"object_type_id": w.invoice}, status=403, path="aggregate") == gone
    assert _ask(w, token, {"object_type_id": w.invoice}, status=403, ids=[w.ids["I1"]]) == gone


def test_a_link_to_another_type_is_neither_followed_nor_counted(full):
    w = full
    counted = {"object_type_id": w.customer, "conditions": [{"link_type_id": w.link, "op": "gte", "value": 2}]}
    led = [{"object_type_id": w.customer}, {"object_type_id": w.invoice, "link": w.link}]
    token, both = _made(w)["token"], _made(w, ("Customer", "Invoice"))["token"]
    assert "does not open that link" in _ask(w, token, counted, status=403)["detail"]
    _ask(w, token, *led, status=403)
    back = [{"object_type_id": w.customer}, {"object_type_id": w.invoice, "link": w.link}, {"object_type_id": w.customer, "link": w.link}]
    _ask(w, token, *back, status=403)  # nor by going there and back
    assert len(_ask(w, both, counted)["objects"]) == 1 and len(_ask(w, both, *led)["objects"]) == 4 and _ask(w, both, *back)["objects"]


def test_actions_functions_and_metrics_by_name(full):
    w = full
    token = _made(w, scopes=("read", "propose"), actions=["raise_limit"], functions=["owes"], metrics=["invoiced"])["token"]
    what = _api(w, token, "ontology").json()
    assert [[x["name"] for x in what[k]] for k in ("actions", "functions", "metrics")] == [["raise_limit"], ["owes"], ["invoiced"]]
    assert _api(w, token, "metrics/invoiced").json()["value"] == 1000
    out = _api(w, token, "functions/owes", {"inputs": {"customer": w.ids["C1"]}}).json()
    assert out["value"] == 600 and {r["type"] for r in out["looked_at"]["records"]} == {"Customer"} and out["looked_at"]["count"] == 4
    say = {"object_id": w.ids["C1"], "parameters": {"limit": 9000, "reason": "growth"}, "why": "Pays on time for a year"}
    assert _api(w, token, "actions/raise_limit", say).json()["status"] == "waiting"
    _api(w, token, "actions/raise_limit", {**say, "object_id": w.ids["I1"]}, 403)
    bare = _made(w, scopes=("read", "propose"))["token"]
    for path, body in (("functions/owes", {"inputs": {}}), ("metrics/invoiced", None), ("actions/raise_limit", say)):
        found = _api(w, bare, path, body, 403).json()["detail"]
        name = path.split("/")[1]
        assert _api(w, bare, path.replace(name, "nothing"), body, 403).json()["detail"] == found.replace(name, "nothing")


def test_what_does_not_fit_together_is_refused_before_there_is_a_token(full):
    w = full
    for status, more, said in ((422, {"functions": ["late"]}, "'late' takes or gives records of a type that is not chosen"), (422, {"metrics": ["none"]}, "no metric 'none'"),
                               (422, {"actions": ["raise_limit"]}, "may propose"), (422, {"extra": []}, "")):
        assert said in str(_made(w, status=status, **more)["detail"])
    assert "about a type" in _made(w, ("Invoice",), 422, ("read", "propose"), actions=["raise_limit"])["detail"]
    w.call("POST", "agent-tokens", {"name": "x", "scopes": ["read"], "only": {"types": ["ot_none"]}}, 422)
    w.call("POST", "agent-tokens", {"name": "x", "scopes": ["read"], "only": {"types": []}}, 422)
    assert w.get("agent-tokens")["items"][0]["name"] != "x"
    assert _made(w, ("Customer", "Invoice"), functions=["late"])["token"]


def test_an_agent_cannot_use_one(full):
    w = full
    _rpc(w, _made(w)["token"], status=403)
    _rpc(w, _token(w)["token"])


def test_without_its_list_or_with_one_too_many_a_token_opens_nothing(full):
    w = full
    chosen, whole = _made(w), _token(w)
    with w.dg.rt.engine.begin() as conn:
        assert AA.authenticate(conn, chosen["token"])["only"].types == [w.customer] and AA.authenticate(conn, whole["token"])["only"] is None
        conn.execute(T.agent_token_reach.delete())
        assert AA.authenticate(conn, chosen["token"]) is None
        conn.execute(T.agent_token_reach.insert().values(token_id=whole["id"], chosen={"types": [w.customer]}))
        assert AA.authenticate(conn, whole["token"]) is None
        conn.execute(sa.delete(T.agent_token_reach))


def test_its_library_has_only_what_it_opens(full, tmp_path):
    w = full
    made = _made(w, functions=["owes"])
    text = w.c.get(f"/api/dg/workspaces/{w.ws}/library/python?token={made['id']}").text
    assert text == _api(w, made["token"], "library/python").text != _file(w)
    lib = _load(text, tmp_path)
    assert lib.Customer and not hasattr(lib, "Invoice") and "invoiced" not in text and "raise_limit" not in text and "def owes" in text
    assert w.c.get(f"/api/dg/workspaces/{w.ws}/library/python?token=agt_none").status_code == 404
    parts = w.get("library")
    assert {"Customer", "Invoice"} <= {t["name"] for t in parts["types"]} and [m["title"] for m in parts["metrics"]] == ["Invoiced"]
    editor = w.member("editor@example.com", "editor")
    assert editor.get(f"/api/dg/workspaces/{w.ws}/library").status_code == 403
    row = next(t for t in w.get("agent-tokens")["items"] if t["id"] == made["id"])
    assert row["only"]["types"] == [w.customer] and row["only"]["functions"] == ["owes"]


def test_a_function_that_changed_since_is_looked_at_again(full):
    w = full
    one = "def one(customer: Customer) -> number:\n    return 1\n"
    _code(w, one)
    token, whole = _made(w, functions=["one"])["token"], _token(w)["token"]
    assert _api(w, token, "functions/one", {"inputs": {"customer": w.ids["C1"]}}).json()["value"] == 1
    _code(w, one.replace("Customer", "Invoice").replace("return 1", "return customer.amount"), replaces=1)
    asked = {"inputs": {"customer": w.ids["I2"]}}
    assert _api(w, whole, "functions/one", asked).json()["value"] == 200
    assert "that this token does not open" in _api(w, token, "functions/one", asked, 403).json()["detail"]


def test_a_run_is_told_only_to_the_token_that_asked(full):
    w = full
    say = {"object_id": w.ids["C1"], "parameters": {"limit": 9000, "reason": "growth"}, "why": "Pays on time for a year"}
    first, second = (_made(w, scopes=("read", "propose"), actions=["raise_limit"])["token"] for _ in range(2))  # both are named Portal
    run = _api(w, first, "actions/raise_limit", say).json()
    assert _api(w, first, f"runs/{run['id']}").json() == run
    _api(w, second, f"runs/{run['id']}", status=404)
    assert _api(w, second, "actions/raise_limit", say).json()["id"] == run["id"]  # the same request, so it asked too
    assert _api(w, second, f"runs/{run['id']}").json() == run

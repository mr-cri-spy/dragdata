"""Calculated properties: right values, no code, nothing hidden given away, and usable in metrics and rules."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from dragdata.datagram import automations as AU
from dragdata.datagram import db as T
from dragdata.datagram import formulas as F

from .test_actions import Client, _mcp

TODAY = date(2026, 4, 10)
PROPS = [{"name": n, "type": t} for n, t in (
    ("amount", "decimal"), ("paid", "integer"), ("due", "date"), ("sent", "datetime"), ("status", "text"),
    ("urgent", "boolean"), ("net pay", "decimal"), ("and", "text"))]
ROW = {"amount": 1000.5, "paid": 400, "due": "2026-04-01", "sent": "2026-03-01T10:00:00", "status": "Open", "urgent": True,
       "net pay": "1,200.50", "and": "x"}


def _value(text, row=None, props=PROPS, **others):
    made = F.build(props, {**others, "it": text})
    if "it" in made.problems:
        raise F.FormulaError(made.problems["it"])
    return made.values(ROW if row is None else row, ["it"], TODAY)["it"]


@pytest.mark.parametrize("text, want", [
    ("amount - paid", 600.5), ("2 + 3 * 4", 14), ("(2 + 3) * 4", 20), ("-paid + 1", -399), ("10 - 2 - 3", 5), ("--2", 2),
    ("8 / 2 / 2", 2), ("1 / 3", 0.3333333333), ("0.1 + 0.2", 0.3), ("[net pay] * 2", 2401),
    ("round(amount / 3, 2)", 333.5), ("round(2.5)", 3), ("abs(paid - 1000)", 600), ("min(paid, amount, 7)", 7),
    ("max(due, today())", "2026-04-10"), ("today() - due", 9), ("days_between(due, today())", 9), ("due + 30", "2026-05-01"),
    ("sent - 1", "2026-02-28"), ("year(due)", 2026), ("month(due)", "2026-04"),
    ("if(due < today() and status != 'paid', 'late', \"on time\")", "late"), ("status = 'OPEN'", True),
    ("not urgent or paid > 5", True), ("not not urgent", True), ("concat(status, ' ', paid, ' ', due)", "Open 400 2026-04-01"),
    ("upper(status)", "OPEN"), ("contains(status, 'pe')", True), ("concat([and], lower('Y'))", "xy"), ("is_empty(status)", False),
    ("IF(yes, 1, 2)", 1), ("first(empty, paid)", 400)])
def test_values(text, want):
    got = _value(text)
    assert got == want and type(got) is type(want)


@pytest.mark.parametrize("text, want", [
    ("amount - paid", None), ("first(paid, 0) + 1", 1), ("is_empty(paid)", True), ("concat('a', paid)", "a"),
    ("if(paid > 1, 1, 2)", None), ("paid > 1 or amount > 1", True), ("paid > 1 and amount < 1", False), ("paid > 1 and amount > 1", None),
    ("amount / 0", None), ("amount / (amount - amount)", None), ("due", None), ("today() + 99999999", None),
    ("round(amount, 99)", None), ("10000000000000000000000000 * 10000000000", None)])
def test_what_is_not_known_stays_empty(text, want):
    assert _value(text, {"amount": 5, "due": "soon"}) == want


@pytest.mark.parametrize("text, why", [
    ("amount +", "stops too early"), ("amount paid", "missing before 'paid'"), ("(amount", "closing bracket"),
    ("nothing + 1", "no property 'nothing'"), ("Amount + 1", "Did you mean amount"), ("status * 2", "needs a number"),
    ("status + 'x'", "concat"), ("due * 2", "needs a number"), ("due + due", "needs a number"), ("amount > status", "one kind"),
    ("status > 'a'", "compares numbers or dates"), ("if(amount, 1, 2)", "needs a yes or no"), ("if(yes, 1, 'a')", "one kind"),
    ("status = empty", "is_empty"), ("empty", "never gives"), ("system('ls')", "no function 'system'"), ("__import__('os')", "no function"),
    ("amount.real", "'.' cannot be read"), ("abs(1, 2)", "takes 1 value, not 2"), ("today(1)", "takes 0"), ("(" * 60 + "1" + ")" * 60, "too many parts"),
    ("1 +" * 400 + "1", "1000 characters"), ("'open", "cannot be read")])
def test_a_wrong_formula_says_why(text, why):
    with pytest.raises(F.FormulaError, match=why.replace("(", r"\(")):
        _value(text)


def test_formulas_use_each_other_but_not_in_a_circle():
    assert _value("left / amount * 100 > 60", left="amount - paid") is True
    made = F.build(PROPS, {"a": "b + 1", "b": "a + 1", "c": "a + 1", "d": "paid", "paid": "1", "e": "amount"})
    assert set(made.ready) == {"e"} and "needs attention" in made.problems["d"] and "each other" in made.problems["b"] and "needs attention" in made.problems["c"]
    assert "a property called paid" in made.problems["paid"]
    made = F.build(PROPS, {"a": "b * 2", "b": "amount - paid"})
    assert made.needs["a"] == {"amount", "paid"}


# --------------------------------------------------------------------------- in a workspace
@pytest.fixture
def w(dg):
    c = Client(dg)
    day = T.now().date()
    c.old, c.new = (day - timedelta(days=40)).isoformat(), (day + timedelta(days=40)).isoformat()
    dg.upload(c.ws, [("invoices.csv", (
        "invoice_id,customer_id,amount,paid,currency,due_date\n"
        f"I1,C1,100.50,40,INR,{c.old}\nI2,C1,200,200,INR,{c.old}\nI3,C2,70,,INR,{c.new}\n").encode())])
    c.inv = next(t for t in c.get("ontology")["object_types"] if t["name"] == "Invoice")
    c.at = f"ontology/types/{c.inv['id']}/formulas"
    return c


def _save(w, formula="amount - first(paid, 0)", name="balance", status=200):
    return w.call("PUT", w.at, {"name": name, "formula": formula}, status)


def _of(w):
    return next(t for t in w.get("ontology")["object_types"] if t["id"] == w.inv["id"])


def _metric(w, status=200, **over):
    return w.call("PUT", "measures", {"kind": "metric", "name": "open_balance", "title": "Open balance", "object_type_id": w.inv["id"],
                                      "aggregate": "sum", "property": "balance", **over}, status)


def _object(w, key):
    items = w.get(f"objects?type_id={w.inv['id']}")["items"]
    return w.get(f"objects/{next(o['id'] for o in items if o['key'] == key)}")


def test_preview_then_save_then_see_it_on_an_object(w):
    p = w.call("POST", w.at + "/preview", {"name": "balance", "formula": "amount - paid"})
    assert (p["type"], p["reads"], p["looked_at"], p["empty"]) == ("decimal", ["amount", "paid"], 3, 1)
    assert _of(w)["formulas"] == []
    _save(w)
    [f] = _of(w)["formulas"]
    assert f["formula"] == "amount - first(paid, 0)" and f["problem"] is None and f["type"] == "decimal"
    [c] = _object(w, "i1")["calculated"]
    assert (c["name"], c["value"], c["reads"]) == ("balance", 60.5, ["amount", "paid"])
    assert w.get("ontology")["versions"][0]["change"]["op"] == "create_formula"


def test_refusals(w):
    assert "already has a property" in _save(w, name="Amount", status=409)["detail"]
    assert "cannot use itself" in _save(w, "balance + 1", status=422)["detail"]
    _save(w)
    _save(w, "balance * 2", "double")
    assert "each other" in _save(w, "double + 1", status=422)["detail"]
    assert "double uses it" in _save(w, "currency", status=409)["detail"]
    assert "double uses balance" in w.call("DELETE", w.at + "/balance", None, 409)["detail"]
    w.call("DELETE", w.at + "/double", None)
    _metric(w)
    assert "Open balance uses balance" in w.call("DELETE", w.at + "/balance", None, 409)["detail"]
    w.call("DELETE", "measures/open_balance", None)
    w.call("DELETE", w.at + "/balance", None)
    assert _of(w)["formulas"] == []


def test_metrics_rules_and_the_past_use_it(w):
    _save(w)
    _save(w, "if(due_date < today() and balance > 0, 'late', 'fine')".replace("due_date", "dueDate"), "standing")
    _metric(w, group_by="standing")
    r = w.get("measures/open_balance")["result"]
    assert r["value"] == 130.5 and {g["group"]: g["value"] for g in r["groups"]} == {"late": 60.5, "fine": 70}
    assert w.get(f"measures/open_balance?on={T.now().date()}")["result"]["value"] == 130.5
    _metric(w, kind="rule", name="late", title="Late invoices", aggregate="count", property=None,
            conditions=[{"property": "standing", "op": "eq", "value": "late"}])
    found = w.get("measures/late")["result"]
    assert found["value"] == 1 and found["objects"][0]["key"] == "i1"
    used = w.get(f"ontology/types/{w.inv['id']}/usage")["used_by"]
    assert {u["title"] for u in used if any(x["property"] == "paid" for x in u["reads"])} == {"balance", "standing", "Open balance", "Late invoices"}


def test_a_hidden_input_hides_the_result(w):
    _save(w)
    _metric(w)
    w.call("PUT", f"ontology/types/{w.inv['id']}/visibility", {"property": "paid", "visible_to": "owner"})
    assert _object(w, "i1")["calculated"][0]["value"] == 60.5
    tool = _mcp(w)
    oid = _object(w, "i1")["object"]["id"]
    assert tool("datagram_get_object", object_id=oid)[0]["calculated"] == []
    [m] = tool("datagram_measures")[0]["measures"]
    assert m["result"] is None and "hidden" in m["problem"]


def test_an_agent_sees_it(w):
    _save(w)
    tool = _mcp(w)
    got = next(t for t in tool("datagram_ontology")[0]["object_types"] if t["name"] == "Invoice")
    assert got["calculated_properties"][0]["formula"] == "amount - first(paid, 0)"
    assert tool("datagram_get_object", object_id=_object(w, "i1")["object"]["id"])[0]["calculated"][0]["value"] == 60.5


def test_a_rename_is_followed(w):
    _save(w, "amount -  first( paid , 0) + year(dueDate) * 0")
    _metric(w)
    at = f"ontology/types/{w.inv['id']}/rename-property"
    assert "already called balance" in w.call("POST", at, {"property": "paid", "to": "balance"}, 409)["detail"]
    assert w.call("POST", at, {"property": "paid", "to": "not"})["updated"] == ["balance"]
    assert _of(w)["formulas"][0]["formula"] == "amount -  first( [not] , 0) + year(dueDate) * 0"
    w.call("POST", at, {"property": "not", "to": "received"})
    assert _of(w)["formulas"][0]["formula"] == "amount -  first( received , 0) + year(dueDate) * 0"
    assert w.get("measures/open_balance")["result"]["value"] == 130.5


def test_a_file_that_brings_the_same_name_does_not_change_the_meaning_quietly(w, dg):
    _save(w)
    _save(w, "balance * 2", "twice")
    _metric(w)
    dg.upload(w.ws, [("more.csv", b"invoice_id,customer_id,amount,balance\nI9,C1,5,1\nI8,C2,6,2\n")])
    assert "balance" in {p["name"] for p in _of(w)["properties"]}
    first, twice = _of(w)["formulas"]
    assert "Rename that property" in first["problem"] and "It uses balance, which needs attention" in twice["problem"]
    assert "needs attention" in w.get("measures/open_balance")["problem"]
    # A formula that stopped is still named wherever its inputs are.
    assert first["reads"] == twice["reads"] == ["amount", "paid"]
    used = w.get(f"ontology/types/{w.inv['id']}/usage")
    assert {u["title"] for u in used["used_by"] if any(x["property"] == "paid" for x in u["reads"])} >= {"balance", "twice"}
    # Renaming the new property starts them again. The formula and the metric still mean the formula.
    done = w.call("POST", f"ontology/types/{w.inv['id']}/rename-property", {"property": "balance", "to": "ledgerBalance"})
    assert done["updated"] == [] and [f["problem"] for f in _of(w)["formulas"]] == [None, None]
    assert _of(w)["formulas"][1]["formula"] == "balance * 2" and w.get("measures/open_balance")["result"]["value"] == 141.5


def test_viewers_see_them_and_cannot_change_them(w):
    _save(w)
    viewer = w.member("v@example.com", "viewer")
    assert w.get(f"objects/{_object(w, 'i1')['object']['id']}", viewer)["calculated"][0]["value"] == 60.5
    for method, path in (("PUT", w.at), ("POST", w.at + "/preview")):
        w.call(method, path, {"name": "x", "formula": "1"}, 403, viewer)


def test_long_formulas_that_use_each_other_and_very_large_results(w):
    _save(w, "+".join(["1"] * 500), "a")
    _save(w, "a" + "+1" * 499, "b")
    _save(w, "b" + "+1" * 499, "c")
    _save(w, "1000000000000000000.12345678901", "large")
    _save(w, "1" * 59 + ".12345678901", "larger")
    _save(w, "1" * 900 + ".12345678901", "largest")
    got = {c["name"]: c["value"] for c in _object(w, "i1")["calculated"]}
    assert (got["a"], got["b"], got["c"]) == (500, 999, 1498) and float(got["large"]) == pytest.approx(1e18)
    assert float(got["larger"]) == pytest.approx(float("1" * 59)) and "largest" in got
    assert {"a", "b", "c", "large", "paid"} <= set(w.get(f"ontology/types/{w.inv['id']}/usage")["properties"])


@pytest.mark.parametrize("edited_after", range(12))
def test_a_formula_edited_while_a_metric_is_read_gives_nothing_hidden_away(w, monkeypatch, edited_after):
    """The access check and the calculation must be about the same formula, whenever the edit lands."""
    _save(w, "amount * 1")
    _metric(w)
    w.call("PUT", f"ontology/types/{w.inv['id']}/visibility", {"property": "paid", "visible_to": "owner"})
    viewer, real, reads = w.member("v@example.com", "viewer"), F._texts, iter(range(1000))
    monkeypatch.setattr(F, "_texts", lambda *a: {n: t if next(reads) < edited_after else "first(paid, 0)" for n, t in real(*a).items()})
    m = w.get("measures/open_balance", viewer)
    assert m["result"]["value"] == 370.5 if m["result"] else "hidden" in m["problem"]
    monkeypatch.undo()


def test_an_automatic_request_is_not_approved_on_something_hidden_since(w):
    _save(w, "amount - 60", "due")
    w.call("PUT", "measures", {"kind": "rule", "name": "owing", "title": "Owing", "object_type_id": w.inv["id"],
                               "conditions": [{"property": "due", "op": "gt", "value": 100}]})
    w.call("PUT", "action-types", {"name": "chase", "title": "Chase", "object_type_id": w.inv["id"], "parameters": [{"name": "how", "type": "text"}],
                                   "edits": [{"op": "set_property", "property": "chased", "parameter": "how"}]})
    w.call("PUT", f"ontology/types/{w.inv['id']}/visibility", {"property": "paid", "visible_to": "owner"})
    w.call("POST", "automations", {"rule": "owing", "action": "chase", "parameters": {"how": "call"}})
    assert AU.check_one(w.dg.rt.engine)
    [task] = [r for r in w.get("reviews")["items"] if r["kind"] == "action_run"]
    assert [w.inv["id"], "amount"] in task["payload"]["reads"] and [w.inv["id"], "paid"] not in task["payload"]["reads"]
    _save(w, "paid", "due")  # still true of this invoice, but only an owner may know that
    refused = w.call("POST", f"reviews/{task['id']}/resolve", {"decision": "approve"}, 409)
    assert "viewers cannot see" in refused["detail"] and "chased" not in _object(w, "i2")["object"]["properties"]
    _save(w, "amount - 50", "due")
    w.call("POST", f"reviews/{task['id']}/resolve", {"decision": "approve"})
    assert _object(w, "i2")["object"]["properties"]["chased"] == "call"


@pytest.mark.parametrize("edited_after", range(6))
def test_a_request_records_what_its_match_really_read(w, monkeypatch, edited_after):
    _save(w, "amount", "due")
    w.call("PUT", "measures", {"kind": "rule", "name": "owing", "title": "Owing", "object_type_id": w.inv["id"],
                               "conditions": [{"property": "due", "op": "gte", "value": 200}]})
    w.call("PUT", "action-types", {"name": "chase", "title": "Chase", "object_type_id": w.inv["id"], "parameters": [{"name": "how", "type": "text"}],
                                   "edits": [{"op": "set_property", "property": "chased", "parameter": "how"}]})
    w.call("POST", "automations", {"rule": "owing", "action": "chase", "parameters": {"how": "call"}})
    real, reads = F._texts, iter(range(1000))
    monkeypatch.setattr(F, "_texts", lambda *a: {n: t if next(reads) < edited_after else "paid + 1000" for n, t in real(*a).items()})
    assert AU.check_one(w.dg.rt.engine)
    monkeypatch.undo()
    asked = {r["payload"]["object_id"]: {p for _, p in r["payload"]["reads"]} - {"chased"}
             for r in w.get("reviews")["items"] if r["kind"] == "action_run"}
    # Both formulas match I2. Only the edited one matches I1, whose amount is 100.50.
    edited = _object(w, "i1")["object"]["id"] in asked
    assert asked and all(read == ({"paid"} if edited else {"amount"}) for read in asked.values())

"""Calculated properties: right values, no code, nothing hidden given away, and usable in metrics and rules."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from dragdata.datagram import automations as AU
from dragdata.datagram import db as T
from dragdata.datagram import formulas as F
from dragdata.datagram import linked as L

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


# --------------------------------------------------------------------------- over linked records
@pytest.fixture
def links(w):
    w.dg.upload(w.ws, [("customers.csv", b"customer_id,customer_name\nC1,Asha\nC2,Ravi\nC3,Meera\n")])
    w.cust = next(t for t in w.get("ontology")["object_types"] if t["name"] == "Customer")
    w.cat = f"ontology/types/{w.cust['id']}/formulas"
    return w


def _over(w, formula, name="owed", status=200):
    return w.call("PUT", w.cat, {"name": name, "formula": formula}, status)


def _seen(w, as_user=None):
    """Each customer's calculated values by key."""
    out = {}
    for o in w.get(f"objects?type_id={w.cust['id']}")["items"]:
        out[o["key"]] = {c["name"]: c["value"] for c in w.get(f"objects/{o['id']}", *([as_user] if as_user else []))["calculated"]}
    return out


def _custom(w):
    return next(t for t in w.get("ontology")["object_types"] if t["id"] == w.cust["id"])


def _cmetric(w, status=200, **over):
    return w.call("PUT", "measures", {"kind": "metric", "name": "all_owed", "title": "All owed", "object_type_id": w.cust["id"],
                                      "aggregate": "sum", "property": "owed", **over}, status)


@pytest.mark.parametrize("formula, want", [
    ("count(Invoice)", (2, 1, 0)), ("count(invoice, amount > 150)", (1, 0, 0)), ("total(Invoice, amount)", (300.5, 70, 0)),
    ("total(Invoice, amount - first(paid, 0), dueDate < today())", (60.5, 0, 0)), ("total(Invoice, paid)", (240, None, 0)),
    ("total(Invoice, amount, paid > 100)", (200, None, 0)), ("average(Invoice, amount)", (150.25, 70, None)),
    ("smallest(Invoice, amount)", (100.5, 70, None)), ("year(largest(Invoice, dueDate)) > 2000", (True, True, None)),
    ("round(total(Invoice, amount) / count(Invoice))", (150, 70, None)), ("first(average(Invoice, amount), 0) + 1", (151.25, 71, 1)),
    ("if(count(Invoice) = 0, 'new', customerName)", ("Asha", "Ravi", "new"))])
def test_values_over_linked_records(links, formula, want):
    _over(links, formula)
    got = _seen(links)
    assert tuple(got[k]["owed"] for k in ("c1", "c2", "c3")) == want
    if not isinstance(want[0], (str, bool)):  # a metric over every customer reads the same values
        _cmetric(links)
        assert links.get("measures/all_owed")["result"]["value"] == pytest.approx(sum(v for v in want if v is not None))
        assert links.get(f"measures/all_owed?on={T.now().date()}")["result"]["value"] == pytest.approx(sum(v for v in want if v is not None))


@pytest.mark.parametrize("formula, why", [
    ("total(Invoice)", "Write it as total"), ("total(Invoice, amount, paid > 1, 2)", "Write it as total"), ("count(Invoice, amount)", "yes or no"),
    ("total(Invoice, currency)", "number"), ("smallest(Invoice, currency)", "number or a date"), ("count(Order)", "no linked records called 'Order'"),
    ("total(Invoice, nothing)", "Invoice has no property 'nothing'"), ("total(Invoice, Amount)", "Did you mean amount"),
    ("total(Invoice, count(Invoice))", "inside another"), ("total(Invoice, customerName)", "Invoice has no property"), ("count()", "which linked records"),
    ("count(Invoice", "closing bracket"), ("count", "no property 'count'")])
def test_wrong_formulas_over_linked_records_say_why(links, formula, why):
    assert why in _over(links, formula, status=422)["detail"]


def test_a_linked_record_counts_once_and_one_that_is_only_mentioned_has_no_values(links):
    links.dg.upload(links.ws, [("again.csv", b"invoice_id,customer_id,note\nI1,C1,seen\nI2,C1,seen\n"),
                               ("receipts.csv", b"receipt_id,invoice_id,value\nR1,I1,10\nR2,I1,5\nR3,I77,8\n")])
    _over(links, "total(Invoice, amount)")
    assert _seen(links)["c1"]["owed"] == 300.5
    receipt = next(t for t in links.get("ontology")["object_types"] if t["name"] == "Receipt")
    links.call("PUT", f"ontology/types/{receipt['id']}/formulas", {"name": "of", "formula": "total(Invoice, amount)"})
    items = links.get(f"objects?type_id={receipt['id']}")["items"]
    got = {o["key"]: links.get(f"objects/{o['id']}")["calculated"][0]["value"] for o in items}
    assert got == {"r1": 100.5, "r2": 100.5, "r3": None}


def test_it_uses_formulas_of_the_linked_type_and_keeps_them_working(links):
    _save(links)
    _over(links, "total(Invoice, balance)")
    assert _seen(links)["c1"]["owed"] == 60.5
    assert "Customer.owed uses balance" in links.call("DELETE", links.at + "/balance", None, 409)["detail"]
    assert "Customer.owed uses it" in _save(links, "currency", status=409)["detail"]
    _save(links, "amount")
    assert _seen(links)["c1"]["owed"] == 300.5


# --------------------------------------------------------------------------- two links away
@pytest.fixture
def far(links):
    """Receipts of the invoices, and the visits of the bank that brought them: two and three links from a customer."""
    links.dg.upload(links.ws, [("receipts.csv", b"receipt_id,invoice_id,visit_id,value\nR1,I1,V1,10\nR2,I1,V1,5\nR3,I2,V2,8\nR4,I3,V2,7\n"),
                               ("visits.csv", b"visit_id,cost\nV1,2\nV2,3\n")])
    links.at_of = {t["name"]: f"ontology/types/{t['id']}/formulas" for t in links.get("ontology")["object_types"]}
    links.type = {t["name"]: t["id"] for t in links.get("ontology")["object_types"]}
    _put(links, "Invoice", "received", "total(Receipt, value)")
    return links


def _put(w, kind, name, formula, status=200):
    return w.call("PUT", w.at_of[kind], {"name": name, "formula": formula}, status)


@pytest.mark.parametrize("formula, want", [
    ("total(Invoice, received)", (23, 7, 0)), ("total(Invoice, amount - received)", (277.5, 63, 0)),
    ("count(Invoice, received > 10)", (1, 0, 0)), ("largest(Invoice, received)", (15, 7, None)),
    ("total(Invoice, received) / count(Invoice)", (11.5, 7, None))])
def test_a_formula_reaches_two_links_away(far, formula, want):
    _over(far, formula)
    got = _seen(far)
    assert tuple(got[k]["owed"] for k in ("c1", "c2", "c3")) == want
    _cmetric(far)
    for on in ("", f"?on={T.now().date()}"):
        assert far.get(f"measures/all_owed{on}")["result"]["value"] == sum(v for v in want if v is not None)


def test_what_is_not_known_two_links_away_stays_empty(far):
    _put(far, "Invoice", "receipts", "count(Receipt)")
    _over(far, "total(Invoice, received)")
    _over(far, "total(Invoice, receipts)", "receipts")
    far.dg.upload(far.ws, [("more.csv", b"receipt_id,invoice_id,visit_id,value\nR5,I3,V1,\n"),
                           ("orders.csv", b"invoice_id,customer_id,note\nI1,C1,seen\n")])
    got = _seen(far)
    assert (got["c1"]["owed"], got["c2"]["owed"], got["c2"]["receipts"]) == (23, None, 2)
    # I77 is only mentioned by a receipt. Its receipts are known, and it still has no values.
    far.dg.upload(far.ws, [("odd.csv", b"receipt_id,invoice_id,visit_id,value\nR6,I77,V1,4\n")])
    _put(far, "Receipt", "of_invoice", "total(Invoice, received)")
    at = {o["key"]: o["id"] for o in far.get(f"objects?type_id={far.type['Receipt']}")["items"]}
    value = {k: {c["name"]: c["value"] for c in far.get(f"objects/{at[k]}")["calculated"]}["of_invoice"] for k in ("r1", "r6")}
    assert value == {"r1": 15, "r6": None}


def test_no_further_than_two_links_and_never_round_in_a_circle(far):
    _put(far, "Receipt", "net", "value - total(Visit, cost)")
    _put(far, "Invoice", "earned", "total(Receipt, net)")  # Receipt to Visit is the second link
    assert "more than 2 links away" in _over(far, "total(Invoice, earned)", status=422)["detail"]
    _over(far, "total(Invoice, received)")
    # Making the end of it reach further would stop the formula that is two links away.
    assert "Customer.owed uses it" in _put(far, "Invoice", "received", "total(Receipt, net)", 409)["detail"]
    _put(far, "Receipt", "worth", "value")
    _put(far, "Invoice", "received", "total(Receipt, worth)")
    assert _seen(far)["c1"]["owed"] == 23
    assert "Customer.owed uses it" in _put(far, "Receipt", "worth", "value - total(Visit, cost)", 409)["detail"]
    assert "uses worth" in far.call("DELETE", far.at_of["Receipt"] + "/worth", None, 409)["detail"]
    # Two types that read each other end somewhere, or are refused.
    _put(far, "Invoice", "of_all", "total(Customer, owed)", 422)
    _put(far, "Invoice", "beside", "total(Customer, invoices)", 422)
    _over(far, "count(Invoice)", "invoices")
    _put(far, "Invoice", "beside", "total(Customer, invoices)")
    assert "links away" in _over(far, "total(Invoice, beside)", "invoices", 422)["detail"]


def test_hidden_two_links_away_hides_it_and_a_rename_is_followed(far):
    _over(far, "total(Invoice, received)")
    _cmetric(far)
    [f] = _custom(far)["formulas"]
    assert {(x["type"], *x["properties"]) for x in f["linked"]} == {("Invoice",), ("Receipt", "value")}
    used = far.get(f"ontology/types/{far.type['Receipt']}/usage")["used_by"]
    assert {u["title"] for u in used if any(r["property"] == "value" for r in u["reads"])} >= {"Invoice.received", "Customer.owed", "All owed"}
    far.call("POST", f"ontology/types/{far.type['Receipt']}/rename-property", {"property": "value", "to": "sum"})
    assert _seen(far)["c1"]["owed"] == 23
    viewer = far.member("v@example.com", "viewer")
    assert _seen(far, viewer)["c1"] == {"owed": 23}
    far.call("PUT", f"ontology/types/{far.type['Receipt']}/visibility", {"property": "sum", "visible_to": "owner"})
    assert _seen(far, viewer)["c1"] == {} and _seen(far)["c1"]["owed"] == 23
    m = far.get("measures/all_owed", viewer)
    assert m["result"] is None and "hidden" in m["problem"]


def test_a_past_day_two_links_away(far):
    _over(far, "total(Invoice, received)")
    _cmetric(far)
    ago = T.now() - timedelta(days=3)
    with far.dg.rt.engine.begin() as conn:
        for t in (T.objects, T.links):
            conn.execute(t.update().values(created_at=ago, updated_at=ago))
        conn.execute(T.object_versions.update().values(created_at=ago))
        conn.execute(T.object_described.update().values(since=ago))
    far.dg.upload(far.ws, [("late.csv", b"receipt_id,invoice_id,visit_id,value\nR9,I3,V2,100\n")])
    assert far.get("measures/all_owed")["result"]["value"] == 130
    assert far.get(f"measures/all_owed?on={T.now().date() - timedelta(days=1)}")["result"]["value"] == 30


def test_what_uses_it_and_renames(links):
    _over(links, "total(Invoice, amount - first(paid, 0), paid > 0 or is_empty(paid))")
    _cmetric(links)
    used = links.get(f"ontology/types/{links.inv['id']}/usage")["used_by"]
    assert {u["title"] for u in used if any(r["property"] == "paid" for r in u["reads"])} == {"Customer.owed", "All owed"}
    flow = links.get("flow")
    metric = next(n["id"] for n in flow["nodes"] if n["title"] == "All owed")
    invoice = next(n["id"] for n in flow["nodes"] if n["kind"] == "type" and n["title"] == "Invoice")
    assert any({e["from"], e["to"]} == {invoice, metric} for e in flow["edges"])
    done = links.call("POST", f"ontology/types/{links.inv['id']}/rename-property", {"property": "paid", "to": "received"})
    assert "Customer.owed" in done["updated"]
    links.call("PATCH", f"ontology/types/{links.inv['id']}", {"name": "Sales Bill"})
    [f] = _custom(links)["formulas"]
    assert f["formula"] == "total([Sales Bill], amount - first(received, 0), received > 0 or is_empty(received))" and f["problem"] is None
    assert links.get("measures/all_owed")["result"]["value"] == 130.5


def test_a_property_with_the_same_name_on_both_types_is_renamed_on_one(links):
    links.dg.upload(links.ws, [("limits.csv", b"customer_id,customer_name,amount\nC1,Asha,1000\nC2,Ravi,50\n")])
    _over(links, "amount - total(Invoice, amount) + amount * 0")
    links.call("POST", f"ontology/types/{links.cust['id']}/rename-property", {"property": "amount", "to": "ceiling"})
    assert _custom(links)["formulas"][0]["formula"] == "ceiling - total(Invoice, amount) + ceiling * 0"
    links.call("POST", f"ontology/types/{links.inv['id']}/rename-property", {"property": "amount", "to": "gross"})
    assert _custom(links)["formulas"][0]["formula"] == "ceiling - total(Invoice, gross) + ceiling * 0"
    assert _seen(links)["c1"]["owed"] == 699.5


def test_what_is_hidden_on_the_linked_type_hides_the_total(links):
    _over(links, "total(Invoice, amount, paid > 0)")
    _over(links, "count(Invoice)", "invoices")
    _cmetric(links)
    viewer = links.member("v@example.com", "viewer")
    assert _seen(links, viewer)["c1"] == {"owed": 300.5, "invoices": 2}
    links.call("PUT", f"ontology/types/{links.inv['id']}/visibility", {"property": "paid", "visible_to": "owner"})
    assert _seen(links, viewer)["c1"] == {"invoices": 2} and _seen(links)["c1"]["owed"] == 300.5
    m = links.get("measures/all_owed", viewer)
    assert m["result"] is None and "hidden" in m["problem"]


def test_a_member_who_sees_some_objects_gets_no_total_over_others(links):
    _over(links, "total(Invoice, amount)")
    _over(links, "concat(customerName, '!')", "loud")
    _cmetric(links)
    viewer = links.member("v@example.com", "viewer")
    uid = next(m["id"] for m in links.get("members")["items"] if m["email"] == "v@example.com")
    sees = [{"object_type_id": links.cust["id"], "property": "customerName", "values": ["Asha"]}]
    assert "All owed" in str(links.call("PUT", f"members/{uid}/limit", {"sees": sees, "measures": ["all_owed"]}, 422)["detail"])
    links.call("PUT", f"members/{uid}/limit", {"sees": sees, "measures": []})
    mine = links.get(f"objects?type_id={links.cust['id']}", viewer)["items"]
    assert [o["key"] for o in mine] == ["c1"]
    assert {c["name"] for c in links.get(f"objects/{mine[0]['id']}", viewer)["calculated"]} == {"loud"}


def test_a_past_day_uses_the_links_and_values_of_that_day(links):
    _over(links, "total(Invoice, amount)")
    _cmetric(links)
    with links.dg.rt.engine.begin() as conn:  # everything was loaded three days ago
        for t in (T.objects, T.links):
            conn.execute(t.update().values(created_at=T.now() - timedelta(days=3), updated_at=T.now() - timedelta(days=3)))
        conn.execute(T.object_versions.update().values(created_at=T.now() - timedelta(days=3)))
        conn.execute(T.object_described.update().values(since=T.now() - timedelta(days=3)))
    links.dg.upload(links.ws, [("later.csv", f"invoice_id,customer_id,amount,paid,currency,due_date\nI5,C3,1000,0,INR,{links.old}\n".encode())])
    assert links.get("measures/all_owed")["result"]["value"] == 1370.5
    assert links.get(f"measures/all_owed?on={T.now().date() - timedelta(days=1)}")["result"]["value"] == 370.5


def test_a_dashboard_list_shows_it_and_a_deleted_file_names_the_metric(links):
    _over(links, "total(Invoice, amount)")
    _cmetric(links)
    board = links.call("POST", "dashboards", {"name": "Money", "tiles": [{"kind": "list", "object_type_id": links.cust["id"], "columns": ["owed"], "sort": "owed", "descending": True}]})
    assert [o["values"] for o in links.get(f"dashboards/{board['id']}")["tiles"][0]["objects"]] == [[300.5], [70], [0]]
    p = links.call("POST", links.cat + "/preview", {"name": "n", "formula": "total(Invoice, amount)"})
    assert p["linked"][0]["type"] == "Invoice" and p["linked"][0]["properties"] == ["amount"] and p["empty"] == 0
    assert next(t["linked"] for t in links.get("ontology")["object_types"] if t["id"] == links.cust["id"])[0]["use"] == "Invoice"
    from dragdata.datagram import impact
    fid = next(f["id"] for f in links.get("files")["items"] if f["filename"] == "invoices.csv")
    [m] = [m for m in impact.without_file(links.dg.rt.engine, links.ws, fid)["measures"] if m["title"] == "All owed"]
    assert m["before"] == 370.5 and m["after"] in (0, None)
    tool = _mcp(links)
    got = next(t for t in tool("datagram_ontology")[0]["object_types"] if t["name"] == "Customer")
    assert got["linked_records"][0]["name"] == "Invoice"


def test_which_records_a_name_stands_for():
    types = {i: {"id": i, "name": n, "status": "active"} for i, n in (("a", "Order"), ("b", "Sales Rep"), ("c", "City"))}

    def link(i, name, s, t, status="active"):
        return {"id": i, "name": name, "source_type_id": s, "target_type_id": t, "status": status}
    ends = L.ends(types, [link("1", "sold by", "a", "b"), link("2", "checked_by", "a", "b"), link("3", "in", "c", "a"),
                          link("4", "follows", "a", "a"), link("5", "old", "a", "c", "rejected")], "a")
    assert {e.link: e.own for e in ends} == {"sold by": "source", "checked_by": "source", "in": "target"}
    assert "several links to Sales Rep" in L.find(ends, "Sales Rep") and "sold by" in L.find(ends, "Sales Rep")
    assert L.find(ends, "SOLD BY").type_id == "b" and L.find(ends, "city").link == "in" and "no linked records" in L.find(ends, "follows")
    assert [n["use"] for n in L.names(ends)] == ["City", "checked_by", "[sold by]"]


def test_an_automatic_request_is_kept_from_those_who_cannot_see_a_linked_input(links):
    _over(links, "total(Invoice, amount, paid > 0)")
    links.call("PUT", "measures", {"kind": "rule", "name": "owing", "title": "Owing", "object_type_id": links.cust["id"],
                                   "conditions": [{"property": "owed", "op": "gt", "value": 100}]})
    links.call("PUT", "action-types", {"name": "chase", "title": "Chase", "object_type_id": links.cust["id"], "parameters": [{"name": "how", "type": "text"}],
                                       "edits": [{"op": "set_property", "property": "chased", "parameter": "how"}]})
    links.call("POST", "automations", {"rule": "owing", "action": "chase", "parameters": {"how": "call"}})
    assert AU.check_one(links.dg.rt.engine)
    [task] = [r for r in links.get("reviews")["items"] if r["kind"] == "action_run"]
    assert {(links.inv["id"], "amount"), (links.inv["id"], "paid")} <= {tuple(x) for x in task["payload"]["reads"]}
    editor = links.member("e@example.com", "editor")
    assert task["id"] in [r["id"] for r in links.get("reviews", editor)["items"]]
    links.call("PUT", f"ontology/types/{links.inv['id']}/visibility", {"property": "paid", "visible_to": "owner"})
    assert task["id"] in [r["id"] for r in links.get("reviews")["items"]] and task["id"] not in [r["id"] for r in links.get("reviews", editor)["items"]]


def test_a_currency_worked_out_from_linked_records_is_the_same_on_a_past_day(links):
    _over(links, "year(today())")
    _over(links, "count(Invoice)", "currency")  # any value will do: 2 for one customer and 1 for another
    _cmetric(links)
    ago = T.now() - timedelta(days=3)
    with links.dg.rt.engine.begin() as conn:
        for t in (T.objects, T.links):
            conn.execute(t.update().values(created_at=ago, updated_at=ago))
        conn.execute(T.object_versions.update().values(created_at=ago))
        conn.execute(T.object_described.update().values(since=ago))
    for day in ("", f"?on={(T.now() - timedelta(days=1)).date()}"):
        assert "mixes amounts in 1, 2" in (links.get(f"measures/all_owed{day}")["result"]["warning"] or ""), day


def test_a_currency_from_linked_records_is_read_for_the_past_only_where_it_matters(links, monkeypatch):
    from dragdata.datagram import past

    _over(links, "year(today())")
    _over(links, "count(Invoice, amount > 0)", "currency")
    _cmetric(links)
    _cmetric(links, name="how_many", title="How many", aggregate="count", property=None)
    read, guarded = [], []
    start, renamed = past.Past.__init__, past.Past.renamed_on
    monkeypatch.setattr(past.Past, "__init__", lambda self, conn, ws, tids, ways=None, others=(), quick=False: read.append(ways) or start(self, conn, ws, tids, ways, others, quick))
    monkeypatch.setattr(past.Past, "renamed_on", lambda self, pairs: guarded.append((links.inv["id"], "amount") in pairs) or renamed(self, pairs))
    assert links.get("measures/how_many/history")["points"][-1]["value"] == 3
    links.get("measures/all_owed/history")
    assert read[0] == set() and len(read[1]) == 1, "a count does not read the invoices"
    assert guarded == [False, True], "values under an older name of what the currency uses are not trusted"

"""Explore: filters, charts whose bars add up and filter to what they count, steps over links, and nothing hidden shown."""
from __future__ import annotations

import json
from decimal import Decimal, localcontext

import pytest

from dragdata.datagram import db as T
from dragdata.datagram import explore as E
from dragdata.datagram.actions import compare

from .conftest import H
from .test_actions import Client


@pytest.fixture
def w(dg):
    c = Client(dg)
    dg.upload(c.ws, [
        ("customers.csv", b"customer_id,name,city\nC1,Asha,Pune\nC2,Bose,Goa\nC3,Chand,Pune\n"),
        ("invoices.csv", b"invoice_id,customer_id,amount,paid,status,due_date\nI1,C1,100,40,Open,2026-01-05\nI2,C1,200,200,Paid,2026-02-11\n"
                         b"I3,C2,70,,Open,2026-04-01\nI4,C2,5,0,Paid,\nI5,C1,-20,0,Open,2026-04-30\n")])
    c.types = {t["name"]: t for t in c.get("ontology")["object_types"]}
    c.inv, c.cust = c.types["Invoice"]["id"], c.types["Customer"]["id"]
    c.call("PUT", f"ontology/types/{c.inv}/formulas", {"name": "balance", "formula": "amount - first(paid, 0)"})
    c.link = next(x["id"] for x in c.get("ontology")["link_types"] if {x["source_type_id"], x["target_type_id"]} == {c.inv, c.cust})
    return c


def _chart(name, here, there=None, typed=None):
    return E._chart(name, E._held(here, name), E._held(there, name) if there is not None else None, typed)


def _ask(w, *steps, client=None, status=200, **over):
    return w.call("POST", "explore", {"steps": list(steps), **over}, status, client)


def _titles(d):
    return [o["title"] for o in d["objects"]]


def _charts(d):
    return {c["property"]: c for c in d["charts"]}


def test_a_whole_type(w):
    d = _ask(w, {"object_type_id": w.inv})
    assert (d["total"], _titles(d)) == (5, ["I1", "I2", "I3", "I4", "I5"])
    charts = _charts(d)
    assert "invoiceId" not in charts and [(b["label"], b["count"]) for b in charts["status"]["bars"]] == [("Open", 3), ("Paid", 2)]
    assert (charts["amount"]["sum"], charts["amount"]["avg"], charts["amount"]["min"], charts["amount"]["max"]) == (355, 71, -20, 200)
    due = charts["dueDate"]
    assert [(b["label"], b["count"]) for b in due["bars"]] == [("2026-01", 1), ("2026-02", 1), ("2026-03", 0), ("2026-04", 2)] and due["without"] == 1
    assert charts["balance"]["sum"] == 115 and {"name": "balance", "type": "decimal", "formula": True} in d["properties"]
    assert [(x["type"], x["count"]) for x in d["links"]] == [("Customer", 2)]


def test_each_bar_filters_to_exactly_what_it_counts(w):
    for c in _ask(w, {"object_type_id": w.inv})["charts"]:
        assert sum(b["count"] for b in c["bars"]) + c["without"] == 5, c
        for b in c["bars"]:
            only = [{"property": c["property"], **o} for o in b["only"]]
            assert _ask(w, {"object_type_id": w.inv, "conditions": only})["total"] == b["count"], (c["property"], b)


@pytest.mark.parametrize("many", [0, 2_000])
def test_steps_follow_links(w, monkeypatch, many):
    monkeypatch.setattr("dragdata.datagram.measures.MANY", many)
    pune = {"object_type_id": w.cust, "conditions": [{"property": "city", "op": "eq", "value": "Pune"}]}
    d = _ask(w, pune, {"object_type_id": w.inv, "link": w.link, "conditions": [{"property": "balance", "op": "gt", "value": 0}]})
    assert _titles(d) == ["I1"] and d["steps"] == [{"type": "Customer", "total": 2}, {"type": "Invoice", "total": 1}]
    back = _ask(w, {"object_type_id": w.inv, "conditions": [{"property": "amount", "op": "lt", "value": 10}]}, {"object_type_id": w.cust, "link": w.link})
    assert _titles(back) == ["Asha", "Bose"]
    none = _ask(w, {"object_type_id": w.cust, "conditions": [{"property": "city", "op": "eq", "value": "Oslo"}]}, {"object_type_id": w.inv, "link": w.link})
    assert (none["total"], none["charts"], none["columns"]) == (0, [], [])
    assert "no such link" in _ask(w, pune, {"object_type_id": w.cust, "link": w.link}, status=422)["detail"]
    _ask(w, pune, {"object_type_id": w.inv}, status=422)
    _ask(w, {**pune, "link": w.link}, status=422)


def test_columns_sorting_and_pages(w):
    d = _ask(w, {"object_type_id": w.inv}, columns=["balance", "nope"], charts=["status"], sort="balance", descending=True, size=2)
    assert [(o["title"], o["values"]) for o in d["objects"]] == [("I3", [70]), ("I1", [60])]
    assert d["columns_left_out"] == 1 and [c["property"] for c in d["charts"]] == ["status"]
    assert _titles(_ask(w, {"object_type_id": w.inv}, sort="balance", descending=True, size=2, page=2)) == ["I5"]
    assert _titles(_ask(w, {"object_type_id": w.inv}, sort="dueDate"))[-1] == "I4", "without a value last"
    assert _titles(_ask(w, {"object_type_id": w.inv}, sort="dueDate", descending=True))[-1] == "I4"


def test_a_saved_metric_has_the_same_objects(w):
    only = [{"property": "balance", "op": "gt", "value": 0}, {"property": "dueDate", "op": "gte", "value": "2026-01-01"}]
    w.call("PUT", "measures", {"kind": "metric", "name": "late", "title": "Late ones", "object_type_id": w.inv, "conditions": only})
    assert w.get("measures/late")["result"]["value"] == _ask(w, {"object_type_id": w.inv, "conditions": only})["total"] == 2


def test_a_reader_gets_nothing_that_is_hidden_from_them(w):
    w.call("PUT", f"ontology/types/{w.inv}/visibility", {"property": "paid", "visible_to": "editor"})
    v = w.member("v@example.com", "viewer")
    d = _ask(w, {"object_type_id": w.inv}, client=v)
    for name in ("paid", "balance"):
        assert name not in {p["name"] for p in d["properties"]} | {*d["columns"]} | {*_charts(d)}
        assert "hidden" in _ask(w, {"object_type_id": w.inv, "conditions": [{"property": name, "op": "gt", "value": 1}]}, client=v, status=403)["detail"]
        assert _titles(_ask(w, {"object_type_id": w.inv}, client=v, sort=name)) == ["I1", "I2", "I3", "I4", "I5"]
    # Nor on a step before the last one.
    _ask(w, {"object_type_id": w.inv, "conditions": [{"property": "paid", "op": "gt", "value": 1}]}, {"object_type_id": w.cust, "link": w.link}, client=v, status=403)
    text = _csv(w, v, columns=["amount", "paid", "balance"])
    assert text.splitlines()[0] == "Name,amount"


def _csv(w, client, status=200, **over):
    r = client.post(f"/api/dg/workspaces/{w.ws}/explore/export.csv", json={"steps": [{"object_type_id": w.inv}], **over}, headers=H)
    assert r.status_code == status, r.text
    return r.text


def test_export_and_a_limited_member(w, dg):
    dg.upload(w.ws, [("invoices2.csv", b"invoice_id,customer_id,amount,paid,status,due_date\nI6,C1,1,0,=1+1,\n")])
    rows = _csv(w, w.c, columns=["status", "amount"], sort="amount").splitlines()
    assert rows[:3] == ["Name,status,amount", "I5,Open,-20", "I6,'=1+1,1"] and len(rows) == 7
    assert w.get("audit")["items"][0]["action"] == "objects.exported"
    v = w.member("v@example.com", "viewer")
    uid = next(m["id"] for m in w.get("members")["items"] if m["email"] == "v@example.com")
    w.call("PUT", f"members/{uid}/limit", {"sees": [{"object_type_id": w.cust, "property": "city", "values": ["Goa"]}]})
    _ask(w, {"object_type_id": w.inv}, client=v, status=404)
    assert _ask(w, {"object_type_id": w.cust}, client=v)["total"] < _ask(w, {"object_type_id": w.cust})["total"]
    _csv(w, v, status=403)
    _ask(w, {"object_type_id": w.inv}, client=dg.new_user("stranger@example.com"), status=404)


def test_mixed_currencies_are_said(w, dg):
    dg.upload(w.ws, [("bills.csv", b"bill_id,total,currency\nB1,10,INR\nB2,20,USD\nB3,30,INR\n")])
    bill = next(t["id"] for t in w.get("ontology")["object_types"] if t["name"] == "Bill")
    assert "INR, USD" in _charts(_ask(w, {"object_type_id": bill}))["total"]["warning"]
    assert "warning" not in _charts(_ask(w, {"object_type_id": bill, "conditions": [{"property": "currency", "op": "eq", "value": "inr"}]}))["total"]
    # The currency of a bill without a total is not in the total. A reader who may not see currencies is not told that they differ.
    dg.upload(w.ws, [("fees.csv", b"fee_id,cost,points,currency\nF1,10,1,INR\nF2,,2,USD\nF3,30,3,INR\n")])
    fee = next(t["id"] for t in w.get("ontology")["object_types"] if t["name"] == "Fee")
    charts = _charts(_ask(w, {"object_type_id": fee}, charts=["cost", "points"]))
    assert "warning" not in charts["cost"] and "INR, USD" in charts["points"]["warning"]
    w.call("PUT", f"ontology/types/{fee}/visibility", {"property": "currency", "visible_to": "editor"})
    charts = _charts(_ask(w, {"object_type_id": fee}, charts=["cost", "points"], client=w.member("v@example.com", "viewer")))
    assert not any("warning" in c for c in charts.values()) and charts["points"]["sum"] == 6


def test_a_link_counts_only_objects_that_it_leads_to(w, dg):
    dg.upload(w.ws, [("more_invoices.csv", b"invoice_id,customer_id,amount,paid,status,due_date\nI9,C77,1,1,Open,2026-01-05\n")])
    one = {"object_type_id": w.inv, "conditions": [{"property": "amount", "op": "eq", "value": 1}]}
    d = _ask(w, one)
    assert d["total"] == 1 and [x["count"] for x in d["links"]] == [0]
    after = _ask(w, one, {"object_type_id": w.cust, "link": w.link})
    assert (after["total"], after["left_out"]) == (0, {"referenced_only": 1})


@pytest.mark.parametrize("values, kind", [([10**24, 2 * 10**24], "number"), ([10**29, 1e-29], "number"), ([0, 1e-30], "text"), ([1, 10**30], "text")])
def test_very_large_and_very_small_numbers(values, kind):
    c = _chart("n", [(None, {"n": v}) for v in values])
    assert c and c["kind"] == kind and sum(b["count"] for b in c["bars"]) == len(values)
    for b in c["bars"]:
        assert sum(all(compare(v, o["op"], o["value"]) for o in b["only"]) for v in values) == b["count"], b
    if kind == "number":
        with localcontext(prec=100):
            assert Decimal(str(c["sum"])) == sum(Decimal(str(v)) for v in values)


@pytest.mark.parametrize("values", [[1, 2], [0, 100], [-5, 5], [0.1, 0.35, 0.9], [1, 1_000_000_000], [99, 101], [-0.003, 12.5, 7], [3, 3], [0, 9], [10, 80]])
def test_ranges_cover_every_number_once(values):
    bars, _ = E._numbers(E._tally((v, 1) for v in values))
    assert 1 <= len(bars) <= E.MAX_BARS and sum(b["count"] for b in bars) == len(values)
    for v in values if len(bars) > 1 else []:
        assert sum(Decimal(str(b["label"])) <= Decimal(str(v)) < Decimal(str(b["to"])) for b in bars) == 1


@pytest.mark.parametrize("values, n", [(["2026-01-31", "2026-02-02"], 3), (["2024-02-29", "2026-01-01"], 24), (["1990-01-01", "2026-05-05"], 37),
                                       (["2026-01-01", "9999-12-31"], 2), (["9999-12-31", "9999-12-31"], 1), (["9999-01-01", "9999-12-31"], 12)])
def test_dates_of_any_span(values, n):
    bars, more = E._dates(E._tally((v, 1) for v in values))
    assert len(bars) == n and sum(b["count"] for b in bars) + more == 2


# --------------------------------------------------------------------------- comparing two sets
def _where(w, prop, op, value, type_id=None):
    return {"object_type_id": type_id or w.inv, "conditions": [{"property": prop, "op": op, "value": value}]}


def test_two_sets_are_compared(w):
    big, unpaid = _where(w, "amount", "gte", 70), _where(w, "status", "eq", "open")
    d = _ask(w, big, against=[unpaid])  # I1, I2, I3 against I1, I3, I5
    assert _titles(d) == ["I1", "I2", "I3"] and d["against"] == {
        "total": 3, "both": 2, "here": 1, "there": 1, "left_out": {}, "steps": [{"type": "Invoice", "total": 3}]}
    charts = _charts(d)
    assert [(b["label"], b["count"], b["other"]) for b in charts["status"]["bars"]] == [("Open", 2, 3), ("Paid", 1, 0)]
    assert (charts["amount"]["sum"], charts["amount"]["other"]["sum"], charts["amount"]["other"]["min"]) == (370, 150, -20)
    assert charts["paid"]["without"] == 1 and charts["paid"]["other"]["without"] == 1
    for keep, there in (("both", ["I1", "I3"]), ("here", ["I2"]), ("there", ["I5"]), ("either", ["I1", "I2", "I3", "I5"])):
        d = _ask(w, big, against=[unpaid], keep=keep)
        assert (_titles(d), d["total"], d["links"]) == (there, len(there), []) and _charts(d) == charts
        rows = _csv(w, w.c, steps=[big], against=[unpaid], keep=keep, columns=["amount"]).splitlines()
        assert [r.split(",")[0] for r in rows[1:]] == there
    assert _ask(w, big)["against"] is None and "other" not in _charts(_ask(w, big))["amount"]


def test_customers_of_one_month_and_not_of_the_other(w):
    to = {"object_type_id": w.cust, "link": w.link}
    d = _ask(w, _where(w, "status", "eq", "Open"), to, against=[_where(w, "dueDate", "lt", "2026-03-01"), to], keep="here")
    assert _titles(d) == ["Bose"] and (d["against"]["both"], d["against"]["there"]) == (1, 0)


def test_each_bar_counts_both_sets_as_its_filter_does(w):
    a, b = _where(w, "amount", "lt", 150), _where(w, "amount", "gte", 5)
    for c in _ask(w, a, against=[b])["charts"]:
        for bar in c["bars"]:
            only = [{"property": c["property"], **o} for o in bar["only"]]
            for one, n in ((a, bar["count"]), (b, bar["other"])):
                assert _ask(w, {**one, "conditions": [*one["conditions"], *only]})["total"] == n, (c["property"], bar)


@pytest.mark.parametrize("ours, theirs", [([0.1, 0.35], [0.9, -4]), ([1, 1_000_000_000], [7]), ([3], [3]), ([], [1, 2]), ([1.5, 2.25], []), ([10**24], [2 * 10**24, 5]),
                                          (["2026-01-31"], ["2026-02-02", "2025-12-01T10:00:00"]), (["9999-12-31"], ["2026-01-01"]), (["a", "A"], ["b", "1", 1])])
def test_both_sets_share_the_bars(ours, theirs):
    here, there = ([(None, {"n": v}) for v in vs] for vs in (ours, theirs))
    c = _chart("n", here, there)
    assert sum(b["count"] for b in c["bars"]) == len(ours) and sum(b["other"] for b in c["bars"]) == len(theirs)


def test_what_cannot_be_compared(w):
    one = {"object_type_id": w.inv}
    _ask(w, one, against=[{"object_type_id": w.cust}], status=422)
    _ask(w, one, keep="both", status=422)
    _ask(w, one, against=[{**one, "link": w.link}], status=422)
    w.call("PUT", f"ontology/types/{w.inv}/visibility", {"property": "paid", "visible_to": "editor"})
    v = w.member("v@example.com", "viewer")
    assert "hidden" in _ask(w, one, against=[_where(w, "paid", "gt", 1)], client=v, status=403)["detail"]
    assert "paid" not in _charts(_ask(w, one, against=[_where(w, "amount", "gt", 1)], client=v))


def test_text_written_for_programs_gets_no_chart_by_itself(w, dg):
    dg.upload(w.ws, [("jobs.csv", b'job_id,settings,state\nJ1,"{""a"": 1}",on\nJ2,"{""a"": 1}",off\nJ3,"{""a"": 2}",on\n')])
    job = next(t["id"] for t in w.get("ontology")["object_types"] if t["name"] == "Job")
    assert [*_charts(_ask(w, {"object_type_id": job}))] == ["state"]
    assert [*_charts(_ask(w, {"object_type_id": job}, charts=["settings"]))] == ["settings"]


def test_amounts_that_cashflow_keeps_as_text_are_charted_as_numbers(w):
    w.call("POST", "cashflow/demo/load", {})
    inv = next(t["id"] for t in w.get("ontology")["object_types"] if t["name"] == "SalesInvoice")
    d = _ask(w, {"object_type_id": inv}, columns=["amount"])
    amounts = [o["values"][0] for o in d["objects"] if o["values"][0]]
    assert amounts and all(isinstance(v, str) for v in amounts)
    c = _charts(d)["amount"]
    assert c["kind"] == "number" and c["sum"] == sum(float(v) for v in amounts)
    for b in c["bars"]:
        if b["count"]:
            assert _ask(w, {"object_type_id": inv, "conditions": [{"property": "amount", **o} for o in b["only"]]})["total"] == b["count"]
    # Digits in a text property stay text: a code is not an amount.
    assert _chart("n", [(None, {"n": "7"}), (None, {"n": "8"})], typed="text")["kind"] == "text"
    assert _chart("n", [(None, {"n": "7"}), (None, {"n": "x"})], typed="decimal")["kind"] == "text"
    # So do numbers that a browser would round when a bar is clicked.
    for long in ("9007199254740993", "1." + "0" * 98 + "1"):
        assert _chart("n", [(None, {"n": long}), (None, {"n": "8"})], typed="decimal")["kind"] == "text"
    assert _chart("n", [(None, {"n": "0.10"}), (None, {"n": "12500000000.00"})], typed="decimal")["kind"] == "number"


def test_values_that_are_equal_but_not_the_same_are_counted_apart_and_in_their_order():
    values = ["b", 1, True, 1.0, "1", "b", {"x": 1}, {"x": 1}, 1]
    got = E._tally((v, 1) for v in values)
    assert [(type(v), v, n) for v, n in got] == [(str, "b", 2), (int, 1, 2), (bool, True, 1), (float, 1.0, 1), (str, "1", 1), (dict, {"x": 1}, 2)]
    c = _chart("n", [(None, {"n": v}) for v in ["Open", "paid", "open", "OPEN", "paid"]])
    assert [(b["label"], b["count"]) for b in c["bars"]] == [("OPEN", 3), ("paid", 2)]  # the one written like this comes first in the alphabet


@pytest.mark.parametrize("said", ['{"a": [1, 2.5, null, true], "b": "\\u20b9 5"}', "[]", '[{"x": ""}]', "null", '"é"', "12345678901234567890"])
def test_what_is_stored_as_json_reads_as_before(said):
    assert T._read_json(said) == T._read_json(said.encode()) == json.loads(said)
    assert T._read_json("[]") is not T._read_json("[]")  # nobody changes the list of another one

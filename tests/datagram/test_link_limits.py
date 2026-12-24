"""How many records a link may join: files are kept and listed, new links beyond the limit are refused."""
from __future__ import annotations

import pytest

from dragdata.datagram import automations as AU
from dragdata.datagram import link_limits

from .test_actions import _mcp
from .test_creating_actions import _bill, _invoice
from .test_creating_actions import w as w  # noqa: PLC0414  the fixture


def _limit(w, lid=None, status=200, client=None, **sides):
    return w.call("PUT", f"ontology/links/{lid or w.link}/limit", sides, status, client)


def _link(w, lid=None):
    return next(lt for lt in w.get("ontology")["link_types"] if lt["id"] == (lid or w.link))


def _sides(w):
    """The limits that mean "one customer for each invoice" and "one invoice for each customer"."""
    out = _link(w)["source_type_id"] == w.inv
    return ("one_target", "one_source") if out else ("one_source", "one_target")


@pytest.fixture
def split(w, dg):
    """Invoice I1 is on two customers, in two files that disagree."""
    dg.upload(w.ws, [("invoices_again.csv", b"invoice_id,customer_id,amount,status\nI1,C2,100,open\n")])
    return w


def test_the_page_says_what_the_data_does_so_far(w):
    lt, (per_invoice, _) = _link(w), _sides(w)
    assert lt["one_target"] is lt["one_source"] is False
    assert lt["over_limit"] == 0
    assert lt["most_targets" if per_invoice == "one_target" else "most_sources"] == 1


def test_records_from_files_are_kept_and_listed(split):
    w = split
    before = _link(w)["link_count"]
    _limit(w, **{_sides(w)[0]: True})
    lt = _link(w)
    assert (lt["over_limit"], lt["link_count"]) == (1, before)
    found = w.get(f"ontology/links/{w.link}/over")
    assert found["total"] == 1
    row, = found["items"]
    assert (row["id"], row["count"], {x["id"] for x in row["linked"]}) == (w.ids["I1"], 2, {w.ids["C1"], w.ids["C2"]})


def test_both_sides_are_counted(split):
    _limit(split, one_target=True, one_source=True)
    found = split.get(f"ontology/links/{split.link}/over")
    assert found["total"] == _link(split)["over_limit"] == 2  # I1 has two customers, and C2 two invoices
    assert {i["side"] for i in found["items"]} == {"one_target", "one_source"}


def test_the_worst_come_first_whichever_side_they_are_on(w, dg, monkeypatch):
    """I1 to I3 are on two customers each, and C2 has three invoices. A short list still starts with C2."""
    dg.upload(w.ws, [("again.csv", b"invoice_id,customer_id,amount,status\nI1,C2,1,open\nI2,C1,1,open\nI3,C1,1,open\n"),
                     ("third.csv", b"invoice_id,customer_id,amount,status\nI3,C2,1,open\n")])
    _limit(w, one_target=True, one_source=True)
    monkeypatch.setattr(link_limits, "LISTED", 2)
    found = w.get(f"ontology/links/{w.link}/over")
    assert [i["count"] for i in found["items"]] == [3, 3]
    assert {i["id"] for i in found["items"]} == {w.ids["C1"], w.ids["C2"]}
    assert found["total"] == 5


def test_a_rule_asks_again_once_the_limit_is_gone(w, dg):
    _invoice(w)
    _limit(w, **{_sides(w)[1]: True})
    w.call("PUT", "measures", {"kind": "rule", "name": "big", "title": "Big limits", "object_type_id": w.type_id,
                               "conditions": [{"property": "creditLimit", "op": "gte", "value": 5000}]})
    w.call("POST", "automations", {"rule": "big", "action": "bill", "parameters": {"number": "I9", "amount": 5}})

    def check():
        with dg.rt.engine.begin() as conn:
            AU.wake(conn, w.ws)
        assert AU.check_one(dg.rt.engine)
        return w.get("automations")["items"][0]["result"]
    first = check()
    assert first["asked"] == 0 and "already linked to" in first["refused"][0]["reason"]
    _limit(w)
    assert check()["asked"] == 2


def test_an_action_cannot_go_over_the_limit(w):
    _invoice(w)
    _limit(w, **{_sides(w)[1]: True})
    refused = _bill(w, status=409)
    assert "already linked to" in refused["detail"]
    assert "I9" not in {o["key"] for o in w.get("objects?size=100")["items"]}
    _limit(w)
    _bill(w)


def test_an_approval_checks_the_limit_again(w):
    _invoice(w, requires_approval=True)
    run = _bill(w)
    _limit(w, **{_sides(w)[1]: True})
    w.call("POST", f"reviews/{run['review_task_id']}/resolve", {"decision": "approve"}, 409)
    assert "I9" not in {o["key"] for o in w.get("objects?size=100")["items"]}


def test_a_link_made_by_hand_keeps_to_it_and_undo_frees_the_place(w):
    def add(b, status=200):
        return w.call("POST", "links", {"source_id": w.ids["C1"], "target_id": w.ids[b], "name": "reports to"}, status)
    first = add("C2")
    made = next(lt["id"] for lt in w.get("ontology")["link_types"] if lt["name"] == "reports to")
    _limit(w, made, one_target=True)
    assert "may have only one “reports to” link" in add("C3", 409)["detail"]
    w.call("POST", f"action-runs/{first['run_id']}/undo", {})
    add("C3")
    assert _link(w, made)["over_limit"] == 0


def test_who_may_set_it_and_what_is_recorded(w):
    _limit(w, one_target=True, status=403, client=w.member("v@example.com", "viewer"))
    _limit(w, "lt_missing", one_target=True, status=404)
    _limit(w, one_target=True)
    _limit(w, one_target=True)  # no change, so no new version
    made = [v for v in w.get("ontology")["versions"] if v["change"]["op"] == "limit_link"]
    assert [v["change"]["one_target"] for v in made] == [True]
    _limit(w)
    assert _link(w)["one_target"] is False
    assert w.get(f"ontology/links/{w.link}/over") == {"total": 0, "items": []}


def test_agents_and_exports_know_the_limit(split, dg):
    from pyshacl import validate
    from rdflib import Graph
    w = split
    url = f"/api/dg/workspaces/{w.ws}/ontology/export?format=ttl&instances=true"

    def conforms():
        g = Graph().parse(data=dg.client.get(url).text, format="turtle")
        return validate(g, shacl_graph=g, inference="none", advanced=True)[0]
    assert conforms()
    _limit(w, **{_sides(w)[0]: True})
    assert not conforms()
    limits = [lt["limit"] for lt in _mcp(w)("datagram_ontology")[0]["link_types"]]
    assert any(x and "at most one Customer" in x for x in limits)

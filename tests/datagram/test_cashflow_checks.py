"""CashFlow checks as saved settings, a queue that follows the records, and approved follow-ups."""
from __future__ import annotations

from datetime import date, timedelta

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T
from dragdata.datagram import webhooks as W
from dragdata.datagram.cashflow import analyse_records, sample_records
from dragdata.datagram.cashflow_settings import Checks

H = {"x-datagram-client": "web"}
DAY = date(2026, 12, 20)


def _checks(**sections) -> Checks:
    return Checks.model_validate(sections)


def _kinds(**sections) -> set[str]:
    return {c["kind"] for c in analyse_records(sample_records(DAY), DAY, _checks(**sections))}


def test_defaults_give_the_original_scores():
    got = {c["kind"]: (c["exposure"], c["priority_score"], c["priority"]) for c in analyse_records(sample_records(DAY), DAY)}
    assert got == {
        "overdue_invoice": (485000, 72, "high"), "delivered_not_invoiced": (360000, 61, "medium"),
        "short_payment": (70000, 35, "low"), "duplicate_invoice": (74000, 45, "medium"),
        "po_mismatch": (30000, 44, "low"), "unmatched_payment": (89000, 32, "low")}


@pytest.mark.parametrize("sections,gone", [
    ({"delivered_not_invoiced": {"wait_days": 17}}, "delivered_not_invoiced"),
    ({"overdue_invoice": {"grace_days": 54}}, "overdue_invoice"),
    ({"overdue_invoice": {"minimum_balance": 485000}}, "overdue_invoice"),
    ({"short_payment": {"minimum_balance": 70000}}, "short_payment"),
    ({"po_mismatch": {"tolerance_amount": 30000}}, "po_mismatch"),
    ({"po_mismatch": {"tolerance_percent": 31}}, "po_mismatch"),
    ({"duplicate_invoice": {"enabled": False}}, "duplicate_invoice"),
    ({"unmatched_payment": {"enabled": False}}, "unmatched_payment"),
])
def test_each_setting_changes_only_its_own_check(sections, gone):
    assert _kinds() - _kinds(**sections) == {gone}


def test_a_delivery_with_no_date_is_still_shown():
    records = sample_records(DAY)
    del next(r for r in records if r["record_type"] == "delivery")["attributes"]["delivery_date"]
    found = analyse_records(records, DAY, _checks(delivered_not_invoiced={"wait_days": 90}))
    assert "delivered_not_invoiced" in {c["kind"] for c in found}


class Flow:
    def __init__(self, dg):
        self.dg, self.ws = dg, dg.workspace("CashFlow checks")
        self.base = f"/api/dg/workspaces/{self.ws}"
        self.call("POST", "/cashflow/demo/load")

    def raw(self, method, path, body=None, client=None):
        return (client or self.dg.client).request(method, self.base + path, json=body, headers=H)

    def call(self, method, path, body=None):
        r = self.raw(method, path, body)
        assert r.status_code == 200, r.text
        return r.json()

    def cases(self, status="active"):
        return {c["kind"]: c for c in self.call("GET", f"/cashflow/exceptions?status={status}")["items"]}

    def pay(self, amount, ref="PAY-1"):
        return self.call("POST", "/cashflow/records/import", {"records": [
            {"record_type": "payment", "external_id": ref, "source_file": "bank.csv", "origin": "synthetic",
             "attributes": {"payment_ref": ref, "invoice_ref": "INV-2201", "payment_amount": amount,
                            "payment_date": date.today().isoformat()}}]})

    def history(self, case):
        return [e["action"] for e in self.call("GET", f"/cashflow/exceptions/{case['id']}/history")["items"]]

    def member(self, role):
        c = self.dg.new_user(f"{role}@example.com")
        self.call("POST", "/members", {"email": f"{role}@example.com", "role": role})
        return c


@pytest.fixture()
def flow(dg):
    return Flow(dg)


def test_a_paid_invoice_leaves_the_queue_and_comes_back_if_the_payment_is_corrected(flow):
    case = flow.cases()["overdue_invoice"]
    assert flow.pay(485000)["cases_cleared"] == 1
    assert "overdue_invoice" not in flow.cases()
    assert flow.cases("cleared")["overdue_invoice"]["id"] == case["id"]
    assert flow.call("GET", "/cashflow/summary")["cleared_cases"] == 1
    back = flow.pay(0)
    assert (back["cases_reopened"], back["cases_created"]) == (1, 0)
    assert flow.cases()["overdue_invoice"]["id"] == case["id"]
    assert flow.history(case) == ["found_again", "cleared"]


def test_a_persons_decision_stands(flow):
    case = flow.cases()["overdue_invoice"]
    flow.call("POST", f"/cashflow/exceptions/{case['id']}/transition", {"action": "dismiss"})
    flow.pay(485000)
    flow.pay(0)
    assert flow.cases("dismissed")["overdue_invoice"]["id"] == case["id"]


def test_preview_says_what_saving_does_and_changes_nothing(flow):
    saved = flow.call("GET", "/cashflow/checks")
    assert saved["version"] == 0 and saved["checks"] == saved["defaults"]
    checks = saved["checks"]
    checks["po_mismatch"]["enabled"] = False
    checks["ranking"]["high_from"] = 60
    seen = flow.call("POST", "/cashflow/checks/preview", checks)
    assert (seen["opened"], seen["cleared"], seen["active"], seen["high_priority"]) == (0, 1, 5, 2)
    assert len(flow.cases()) == 6 and flow.call("GET", "/cashflow/checks")["version"] == 0

    done = flow.call("PUT", "/cashflow/checks", {"version": 0, "checks": checks})
    assert (done["cases_cleared"], done["checks_version"]) == (1, 1)
    summary = flow.call("GET", "/cashflow/summary")
    assert (summary["open_cases"], summary["high_priority"], summary["open_exposure"]) == (5, 2, seen["open_exposure"])
    now = flow.call("GET", "/cashflow/checks")
    assert now["checks"] == checks and [h["version"] for h in now["history"]] == [1]


def test_two_people_cannot_overwrite_each_other_and_bad_settings_are_refused(flow):
    checks = flow.call("GET", "/cashflow/checks")["checks"]
    checks["overdue_invoice"]["grace_days"] = 7
    flow.call("PUT", "/cashflow/checks", {"version": 0, "checks": checks})
    checks["overdue_invoice"]["grace_days"] = 9
    assert flow.raw("PUT", "/cashflow/checks", {"version": 0, "checks": checks}).status_code == 409
    for section, bad in (("ranking", {"value_steps": [5, 4, 9]}), ("ranking", {"high_from": 45}),
                         ("overdue_invoice", {"grace_days": -1}), ("overdue_invoice", {"unknown": 1})):
        body = {**checks, section: {**checks[section], **bad}}
        assert flow.raw("PUT", "/cashflow/checks", {"version": 1, "checks": body}).status_code == 422, bad


def test_only_owners_change_checks(flow):
    editor = flow.member("editor")
    checks = Checks().model_dump(mode="json")
    assert flow.raw("GET", "/cashflow/checks", client=editor).status_code == 200
    assert flow.raw("POST", "/cashflow/checks/preview", checks, editor).status_code == 403
    assert flow.raw("PUT", "/cashflow/checks", {"version": 0, "checks": checks}, editor).status_code == 403


def test_follow_up_is_sent_only_after_a_person_sends_it(flow, monkeypatch):
    monkeypatch.setattr(W, "check_url", lambda url: None)
    case = flow.cases()["overdue_invoice"]
    path = f"/cashflow/exceptions/{case['id']}/follow-up"
    draft = flow.call("GET", path)
    assert "INV-2201" in draft["subject"] and "₹4,85,000.00" in draft["message"] and draft["receivers"] == 0
    text = {"subject": draft["subject"], "message": draft["message"] + "\nKiran"}
    assert flow.raw("POST", path, text).status_code == 409  # nobody is listening

    flow.call("POST", "/webhooks", {"name": "Mail", "url": "https://mail.example.com/in", "events": ["cashflow.follow_up"]})
    d = T.webhook_deliveries
    with flow.dg.rt.engine.connect() as conn:
        assert conn.execute(sa.select(sa.func.count()).select_from(d)).scalar() == 0
    assert flow.call("GET", path)["receivers"] == 1
    assert flow.raw("POST", path, {"subject": " ", "message": "x"}).status_code == 422
    assert flow.call("POST", path, text) == {"queued": 1}
    with flow.dg.rt.engine.connect() as conn:
        sent = conn.execute(sa.select(d.c.event, d.c.payload)).one()
    assert sent.event == "cashflow.follow_up"
    assert sent.payload["data"]["message"] == text["message"] and sent.payload["data"]["case"]["reference"] == "INV-2201"
    assert flow.history(case) == ["follow_up_sent"]
    viewer = flow.member("viewer")
    assert flow.raw("POST", path, text, viewer).status_code == 403


def test_follow_up_is_refused_when_it_would_reveal_a_hidden_field_or_the_case_is_closed(flow, monkeypatch):
    monkeypatch.setattr(W, "check_url", lambda url: None)
    flow.call("POST", "/webhooks", {"name": "Mail", "url": "https://mail.example.com/in", "events": ["cashflow.follow_up"]})
    cases = flow.cases()
    text = {"subject": "s", "message": "m"}
    flow.call("POST", f"/cashflow/exceptions/{cases['po_mismatch']['id']}/transition", {"action": "resolve"})
    assert flow.raw("POST", f"/cashflow/exceptions/{cases['po_mismatch']['id']}/follow-up", text).status_code == 409
    types = flow.call("GET", "/ontology")["object_types"]
    tid = next(t["id"] for t in types if any(p["name"] == "exposure" for p in t["properties"]))
    flow.call("PUT", f"/ontology/types/{tid}/visibility", {"property": "exposure", "visible_to": "owner"})
    r = flow.raw("POST", f"/cashflow/exceptions/{cases['overdue_invoice']['id']}/follow-up", text)
    assert r.status_code == 409 and "hidden" in r.json()["detail"]


def test_grace_days_count_from_the_due_date():
    due = (DAY - timedelta(days=5)).isoformat()
    record = {"record_type": "invoice", "external_id": "I", "source_file": "f",
              "attributes": {"invoice_number": "I", "invoice_amount": 100, "due_date": due}}
    assert analyse_records([record], DAY, _checks(overdue_invoice={"grace_days": 4}))
    assert not analyse_records([record], DAY, _checks(overdue_invoice={"grace_days": 5}))

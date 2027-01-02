"""Labels that somebody looks after: they keep owners out too, and only their keepers change them."""
from __future__ import annotations

import pytest

from dragdata.datagram import db as T
from dragdata.datagram import labels as L
from dragdata.datagram.visibility import CLEARED, FOR_OWNERS

from .conftest import H, says
from .test_visibility import SECRET, Seeded, _leaks


@pytest.fixture
def s(dg):
    s = Seeded(dg, "viewer")
    s.person = lambda email: next(m["id"] for m in s.get("members")["items"] if m["email"] == email)
    s.other = s.member("other@example.com", "owner")
    s.me = next(m["id"] for m in s.get("members")["items"] if m["email"] != "other@example.com")
    s.them = s.person("other@example.com")

    def label(keepers=(s.me,), people=(s.me,), lid=None, name="Payroll", kinds=(), props=("phone", "creditLimit"), status=200, client=None):
        body = {"id": lid, "name": name, "kinds": list(kinds), "people": list(people),
                "properties": [{"object_type_id": s.type_id, "property": p} for p in props]}
        return s.call("PUT", "labels", {**body, **({} if keepers is None else {"keepers": list(keepers)})}, status, client)
    s.label = label
    return s


def test_no_route_shows_an_owner_what_a_label_keeps_them_out_of(s):
    s.call("POST", "cashflow/demo/load")
    assert _leaks(s.everything(s.other))
    s.label()
    seen = s.everything(s.other)
    assert _leaks(seen) == [] and _leaks(s.everything(s.c))
    assert {status for status, _ in seen.values()} <= {200, 403, 404, 422}  # the last two for ids of another kind
    assert s.get(f"objects/{s.ids['C1']}", s.other)["object"]["hidden_properties"] == ["creditLimit", "phone"]
    s.call("POST", f"objects/{s.ids['C1']}/properties", {"property": "phone", "value": "1"}, 403, s.other)
    assert "keeps you out" in s.call("GET", "graph/export", status=403, client=s.other)["detail"]
    for method, path, body in (("POST", "sql", {"query": 'SELECT * FROM "Customer"'}), ("POST", "ask", {"question": "credit limit of Asha Traders"})):
        assert not SECRET.search(str(s.call(method, path, body, client=s.other)))
    s.label(people=(s.me, s.them), lid=s.get("labels")["items"][0]["id"])
    assert _leaks(s.everything(s.other))


def test_cases_of_a_function_are_closed_to_an_owner_who_is_kept_out(s):
    s.call("PUT", "functions", {"code": "def cap(c: Customer) -> number:\n    return c.creditLimit\n", "examples": [], "replaces": 0})
    case = {"inputs": {"c": s.ids["C2"]}, "gives": 48213}
    made = s.call("POST", "functions/cap/cases", case)["id"]
    s.call("GET", "functions/cap/cases", client=s.other)
    s.label()
    for method, path, body in (("GET", "", None), ("POST", "", case), ("PUT", f"/{made}", case), ("DELETE", f"/{made}", None), ("POST", f"/{made}/try", None)):
        assert not SECRET.search(str(s.call(method, f"functions/cap/cases{path}", body, 403, s.other)))
    assert s.call("POST", f"functions/cap/cases/{made}/try")["right"] is True


def test_an_owner_who_is_kept_out_still_runs_the_workspace(s):
    s.label()
    for path in ("labels", "groups", "directory", "webhooks", "agent-tokens", "members", "files", "objects"):
        s.call("GET", path, client=s.other)
    s.dg.new_user("new@example.com")
    s.call("POST", "members", {"email": "new@example.com", "role": "viewer"}, client=s.other)
    s.call("DELETE", f"members/{s.person('new@example.com')}", client=s.other)
    s.call("GET", f"ontology/types/{s.type_id}/values?property=city", client=s.other)
    s.call("GET", f"ontology/types/{s.type_id}/values?property=phone", status=403, client=s.other)


def test_a_file_is_deleted_without_telling_what_a_metric_on_it_was(s):
    fid = next(f["id"] for f in s.get("files")["items"] if f["filename"] == "update.csv")
    assert SECRET.search(str(s.get(f"files/{fid}/impact")["measures"]))
    s.label()
    seen = s.get(f"files/{fid}/impact", s.other)
    assert seen["measured"] and seen["measures"][0]["problem"] and not SECRET.search(str(seen))
    s.call("DELETE", f"files/{fid}", client=s.other)


def test_who_sees_what_cannot_be_used_to_count_hidden_values(s):
    s.label()
    s.member("viewer@example.com", "viewer")
    sees = [{"object_type_id": s.type_id, "property": "phone", "values": ["5550199999"]}]
    s.call("PUT", f"members/{s.person('viewer@example.com')}/limit", {"sees": sees}, 403, s.other)
    s.call("PUT", "groups", {"name": "Some", "sees": sees}, 403, s.other)
    s.call("PUT", f"members/{s.person('viewer@example.com')}/limit", {"sees": sees})


def test_only_a_keeper_changes_the_label(s):
    lid = s.label()["id"]
    mine, theirs = s.get("labels")["items"][0], s.get("labels", s.other)["items"][0]
    assert mine["keepers"] == [s.me] and mine["may_change"] and not theirs["may_change"]
    assert "Only" in s.label(lid=lid, people=(s.them,), keepers=(s.them,), status=403, client=s.other)["detail"]
    s.label(lid=lid, people=(s.them,), keepers=None, status=403, client=s.other)
    s.call("DELETE", f"labels/{lid}", status=403, client=s.other)
    s.label(lid=lid, keepers=None, name="Pay")  # a client that does not know of keepers leaves them
    assert s.get("labels")["items"][0]["keepers"] == [s.me]
    s.label(lid=lid, keepers=(s.them,))  # handed over
    s.label(lid=lid, status=403)
    s.label(lid=lid, keepers=(), people=(), client=s.other)  # opened to every owner again
    assert _leaks(s.everything(s.other)) and s.get("labels")["items"][0]["may_change"]
    s.call("DELETE", f"labels/{lid}")


def test_only_owners_can_be_keepers(s):
    s.member("ed@example.com", "editor")
    s.label(keepers=(s.person("ed@example.com"),), status=422)
    s.label(keepers=("usr_x",), status=422)


def test_a_label_always_has_a_keeper(s):
    lid = s.label()["id"]
    me = next(m["email"] for m in s.get("members")["items"] if m["id"] == s.me)
    assert "looks after" in s.call("DELETE", f"members/{s.me}", status=409, client=s.other)["detail"]
    s.call("POST", "members", {"email": me, "role": "viewer"}, 409, s.other)
    s.call("POST", "members", {"email": me, "role": "owner"}, client=s.other)  # nothing changes for them
    assert s.get("labels")["items"][0]["may_change"]
    s.label(lid=lid, keepers=(s.me, s.them))
    s.call("POST", "members", {"email": "other@example.com", "role": "editor"})
    assert s.get("labels")["items"][0]["keepers"] == [s.me]
    s.call("POST", "members", {"email": "other@example.com", "role": "owner"})
    assert not s.get("labels", s.other)["items"][0]["may_change"]  # it does not come back with the role


def test_a_rule_of_the_directory_cannot_give_away_what_others_look_after(s):
    lid = s.label()["id"]
    rule = {"directory_group": "Finance", "role": "viewer", "labels": [lid]}
    s.call("PUT", "directory", {"rules": [rule]}, 422, s.other)
    s.call("PUT", "directory", {"rules": [rule]})
    s.call("PUT", "directory", {"rules": [{**rule, "role": "editor"}]}, client=s.other)  # it gave the label before
    s.call("PUT", "directory", {"rules": [{**rule, "directory_group": "Everyone"}]}, 422, s.other)
    s.call("PUT", "directory", {"rules": []}, client=s.other)


def test_a_file_that_was_not_read_needs_the_label_from_an_owner_too(s):
    fid = s.get("files")["items"][0]["id"]
    with s.dg.rt.engine.begin() as conn:
        conn.execute(T.files.update().where(T.files.c.id == fid).values(status="QUEUED"))
    s.call("GET", f"files/{fid}/download", client=s.other)
    lid = s.label(kinds=("pay",), props=())["id"]
    s.call("GET", f"files/{fid}/download", status=403, client=s.other)
    s.call("GET", f"files/{fid}/download")
    s.label(lid=lid, kinds=("pay",), props=(), people=())
    s.call("GET", f"files/{fid}/download", status=403)  # looking after it is not holding it


def test_what_is_worked_out_and_new_names_stay_closed(s):
    s.call("PUT", f"ontology/types/{s.type_id}/formulas", {"name": "twice", "formula": "creditLimit * 2"})
    s.label()
    assert says("96426", s.get(f"objects/{s.ids['C1']}")) and not says("96426", s.get(f"objects/{s.ids['C1']}", s.other))
    s.call("POST", f"ontology/types/{s.type_id}/rename-property", {"property": "creditLimit", "to": "ceiling"}, client=s.other)
    assert "ceiling" in s.get(f"objects/{s.ids['C1']}", s.other)["object"]["hidden_properties"]
    assert _leaks(s.everything(s.other)) == []


def test_what_a_change_would_do_is_told_without_the_questions(s):
    s.call("PATCH", "", {"settings": {"review_definitions": True}})
    ed = s.member("ed@example.com", "editor")
    rid = s.call("POST", f"ontology/types/{s.type_id}/rename-property", {"property": "city", "to": "town"}, client=ed)["review_id"]
    s.label()
    assert not SECRET.search(str(s.get(f"reviews/{rid}/effect", s.other)))


def test_the_list_for_owners_names_routes_that_are_there_and_ask_for_an_owner(s):
    paths = {(m.upper(), p) for p, ms in s.dg.app.openapi()["paths"].items() for m in ms}
    assert FOR_OWNERS <= paths and not FOR_OWNERS & CLEARED


def test_other_workspaces_are_not_touched(s):
    s.label()
    ws2 = s.dg.workspace("Second")
    assert s.c.get(f"/api/dg/workspaces/{ws2}/labels", headers=H).json()["items"] == []
    with s.dg.rt.engine.connect() as conn:
        assert L.keepers(conn, ws2) == {} and L.unseen(conn, s.ws, s.them, "owner") and not L.unseen(conn, s.ws, s.me, "owner")


def test_who_holds_the_label_is_for_those_who_look_after_it(s):
    lid = s.label(people=(s.me, s.them))["id"]
    theirs = s.get("labels", s.other)["items"][0]
    assert theirs["people"] == [] and theirs["keepers"] == [s.me]  # whom to ask is no secret
    assert set(s.get("labels")["items"][0]["people"]) == {s.me, s.them}

    def said(client=None):
        return [e["detail"] for e in s.get("audit", client)["items"] if e["action"] == "workspace.label_saved"]
    assert "people" in said()[0] and "people" not in said(s.other)[0] and said(s.other)[0]["name"] == "Payroll"
    s.label(lid=lid, keepers=(), people=())
    assert ["people" in d for d in said(s.other)] == [True, False]  # the older line was written when others looked after it


def test_what_someone_was_limited_to_does_not_tell_a_hidden_value(s):
    s.member("viewer@example.com", "viewer")
    uid = s.person("viewer@example.com")
    sees = [{"object_type_id": s.type_id, "property": "phone", "values": ["5550199999"]}]
    s.call("PUT", f"members/{uid}/limit", {"sees": sees})
    s.call("PUT", "groups", {"name": "Some", "sees": sees})
    s.label()
    hidden = [{**sees[0], "values": [], "hidden": True}]
    assert next(m["sees"] for m in s.get("members", s.other)["items"] if m["id"] == uid) == hidden
    assert s.get("groups", s.other)["items"][0]["sees"] == hidden
    assert next(m["sees"] for m in s.get("members")["items"] if m["id"] == uid) == sees == s.get("groups")["items"][0]["sees"]


def test_deleting_a_file_does_not_tell_that_a_hidden_value_would_change(s):
    s.dg.upload(s.ws, [("scores.csv", b"customer_id,name,score\nC1,Asha Traders,7\n")])
    fid = next(f["id"] for f in s.get("files")["items"] if f["filename"] == "scores.csv")

    def counts(client):
        return [(o["changed"], o["unchanged"]) for o in s.get(f"files/{fid}/impact", client)["objects"]]
    assert counts(s.other) == [(1, 0)]
    s.label(props=("score",))
    assert counts(s.c) == [(1, 0)] and counts(s.other) == [(0, 1)]


def test_the_log_does_not_tell_who_opened_or_was_given_a_kept_label(s):
    lid = s.label(name="Payroll", props=("phone",))["id"]
    free = s.label(name="Limits", keepers=None, props=("creditLimit",))["id"]
    with s.dg.rt.engine.begin() as conn:
        for action, target, detail in (
                ("label.opened", lid, {"name": "Payroll", "until": "x", "keepers": [s.me]}), ("label.closed", lid, {"keepers": [s.me]}),
                ("label.opened", free, {"name": "Limits", "until": "x", "keepers": []}),
                ("workspace.labels_given", s.them, {"user": s.them, "labels": [lid], "changed": [lid], "keepers": {lid: [s.me]}}),
                ("workspace.labels_given", s.me, {"user": s.me, "labels": [lid, free], "changed": [free], "keepers": {lid: [s.me]}}),
                ("workspace.labels_given", s.me, {"user": s.me, "labels": [lid], "by": "written before"})):
            conn.execute(T.audit_events.insert().values(workspace_id=s.ws, actor_id=s.me, action=action, target=target, detail=detail, created_at=T.now()))

    def log(client=None):
        return [(e["action"], e["target"], e["detail"]) for e in s.get("audit", client)["items"] if e["action"].startswith("label.") or "given" in e["action"]]
    assert len(log()) == 6
    theirs = log(s.other)
    assert all(lid not in str(x) for x in theirs)
    with s.dg.rt.engine.connect() as conn:
        told = L.audited(conn, s.ws, s.them, "owner")
        assert told({"action": "label.opened", "target": free, "actor_id": s.me, "detail": {}}) is not None
        assert told({"action": "label.opened", "target": lid, "actor_id": s.me, "detail": {}}) is None
        assert told({"action": "label.opened", "target": lid, "actor_id": s.them, "detail": {}}) is not None  # their own
        given = told({"action": "workspace.labels_given", "target": s.me, "actor_id": None, "detail": {
            "labels": [lid, free], "changed": [free], "keepers": {lid: [s.me], free: []}}})
        assert given["detail"] == {"labels": [free], "changed": [free]}
        assert told({"action": "workspace.labels_given", "target": s.me, "actor_id": None, "detail": {"labels": [lid, free], "changed": [lid]}}) is None


def test_who_looked_after_it_is_written_down_even_if_it_was_not_sent(s):
    lid = s.label(people=(s.me, s.them))["id"]
    s.label(lid=lid, keepers=None, people=(s.me, s.them))  # an older browser does not send the keepers
    s.label(lid=lid, keepers=(), people=())
    assert ["people" in e["detail"] for e in s.get("audit", s.other)["items"] if e["action"] == "workspace.label_saved"] == [True, False, False]

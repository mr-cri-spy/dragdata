"""Web pages of a customer's own: who may sign in, what they then see and do, and which sites a browser lets ask."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
import urllib.parse
from datetime import timedelta

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from dragdata.datagram import db as T
from dragdata.datagram import oauth
from dragdata.datagram import own_pages as OP

from . import test_by_function as by_function
from .conftest import PASSWORD, H
from .test_actions import Client
from .test_asking import LATE
from .test_by_function import OWES, _code
from .test_library import NASTY, _compiles, _needs, _set
from .test_oauth import BASE, CHALLENGE, VERIFIER, _age

SITE = "https://sales.example.org"
BACK = SITE + "/app/"
LOCAL = "http://localhost:5173/"


@pytest.fixture
def w(dg_with):
    w = by_function.w.__wrapped__(dg_with(public_url=BASE))
    _code(w, OWES)
    _code(w, LATE)
    w.call("PUT", "action-types", w.definition(checks=w.definition()["checks"][1:]))
    w.call("PUT", "measures", {"kind": "metric", "name": "invoiced", "title": "Invoiced", "object_type_id": w.types["Invoice"]["id"], "aggregate": "sum", "property": "amount"})
    w.page = _add(w)
    return w


def _body(w, **over):
    only = {"types": [w.type_id, w.types["Invoice"]["id"]], "actions": ["raise_limit"], "functions": ["owes"], "metrics": ["invoiced"], **over.pop("only", {})}
    return {"name": "Sales desk", "returns": [BACK, LOCAL], "only": only, **over}


def _add(w, status=200, client=None, **over):
    return w.call("POST", "web-pages", _body(w, **over), status, client).get("id")


def _ask(w, **over):
    return {"response_type": "code", "client_id": w.page, "redirect_uri": BACK, "code_challenge": CHALLENGE, "code_challenge_method": "S256", "state": "s", **over}


def _consent(w, path="decision", status=200, client=None, approve=True, **over):
    body, c = _ask(w, **over), client or w.c
    if path == "decision":
        shown = c.post("/api/dg/oauth/request", json=body, headers=H).json()
        body = {"seen": shown.get("seen", ""), **body, "approve": approve}
    r = c.post(f"/api/dg/oauth/{path}", json=body, headers=H)
    assert r.status_code == status, r.text
    return r.json()


def _code_for(w, client=None, **over):
    to = _consent(w, client=client, **over)["redirect_to"]
    assert to.startswith(over.get("redirect_uri", BACK) + "?")
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(to).query))
    assert (q["state"], q["iss"]) == ("s", BASE)
    return q["code"]


def _token(w, status=200, origin=SITE, **form):
    r = TestClient(w.dg.app).post("/api/dg/oauth/token", data={"client_id": w.page, **form}, headers={"origin": origin})
    assert r.status_code == status, r.text
    return r.json()


def _swap(w, code, status=200, **over):
    return _token(w, status, **{"grant_type": "authorization_code", "code": code, "redirect_uri": BACK, "code_verifier": VERIFIER, **over})


def _renew(w, token, status=200, **over):
    return _token(w, status, grant_type="refresh_token", refresh_token=token, **over)


def _in(w, client=None):
    return _swap(w, _code_for(w, client))["access_token"]


def _api(w, token, path, body=None, status=200, origin=SITE, method=None):
    r = TestClient(w.dg.app).request(method or ("GET" if body is None else "POST"), f"/api/dg/v1/{path}", json=body,
                                     headers={"authorization": f"Bearer {token}", **({"origin": origin} if origin else {})})
    assert r.status_code == status, r.text
    return r.json()


def _of(w, name="Invoice", **more):
    return {"steps": [{"object_type_id": w.types[name]["id"]}], **more}


# --------------------------------------------------------------------------- signing in
def test_a_member_signs_in_and_out(w):
    asha = w.member("asha@example.com", "viewer")
    shown = _consent(w, "request")
    assert (shown["name"], shown["returns_to"], shown["others"], shown["workspace"]) == ("Sales desk", "sales.example.org", 2, w.get("")["name"])
    assert shown["types"] == ["Customer", "Invoice"] and shown["actions"] == ["Raise the credit limit"]
    theirs = _consent(w, "request", client=asha)
    assert theirs["email"] == "asha@example.com" and theirs["actions"] == []  # it needs an editor
    got = _swap(w, _code_for(w, asha))
    assert got["expires_in"] == 3600 and got["access_token"].startswith(OP.ACCESS)
    me = _api(w, got["access_token"], "me")
    assert (me["email"], me["role"]) == ("asha@example.com", "viewer")
    assert len(_api(w, got["access_token"], "objects", _of(w))["objects"]) == 4
    item, = w.get("web-pages")["items"]
    assert (item["id"], item["people"], item["returns"]) == (w.page, 1, [BACK, LOCAL])
    new = _renew(w, got["refresh_token"])
    _api(w, new["access_token"], "sign-out", method="POST")
    for t in (got, new):
        _api(w, t["access_token"], "me", status=401)
    assert _renew(w, new["refresh_token"], 400)["error"] == "invalid_grant" and w.get("web-pages")["items"][0]["people"] == 0
    with w.dg.rt.engine.connect() as conn:
        kept = str(conn.execute(sa.select(T.page_tokens)).all())
    assert got["access_token"] not in kept and got["refresh_token"] not in kept


def test_who_is_not_a_member_learns_nothing(w):
    stranger = w.dg.new_user("stranger@example.com")
    odd = _consent(w, "request", 422, stranger, client_id="wpg_none")["detail"]
    assert _consent(w, "request", 422, stranger)["detail"] == odd and "Sales" not in odd
    _consent(w, "decision", 422, stranger)
    assert TestClient(w.dg.app).post("/api/dg/oauth/request", json=_ask(w), headers=H).status_code == 401


@pytest.mark.parametrize("wrong", [{"redirect_uri": SITE + "/app"}, {"redirect_uri": SITE + "/app/?x=1"}, {"redirect_uri": "http://localhost:5174/"}, {"redirect_uri": "https://evil.example/app/"},
                                   {"code_challenge_method": "plain"}, {"code_challenge": "short"}, {"response_type": "token"}])
def test_an_odd_request_is_refused_before_anyone_is_sent_away(w, wrong):
    for path in ("request", "decision"):
        _consent(w, path, 422, **wrong)
    assert w.dg.count(T.oauth_codes) == 0


def test_saying_no_gives_nothing(w):
    to = _consent(w, approve=False)["redirect_to"]
    assert to.startswith(BACK) and "error=access_denied" in to and w.dg.count(T.oauth_codes) == 0


def test_a_code_works_once_and_only_for_its_page(w):
    code = _code_for(w)
    for wrong in ({"code_verifier": "x" * 50}, {"redirect_uri": LOCAL}, {"client_id": _add(w, name="Another")}):
        _swap(w, code, 400, **wrong)
    got = _swap(w, code)
    _swap(w, code, 400)  # somebody else has it too, so the first one ends as well
    _api(w, got["access_token"], "me", status=401)


def test_who_said_yes_to_something_else_is_asked_again(w):
    seen = _consent(w, "request")["seen"]
    w.call("PUT", f"web-pages/{w.page}", _body(w, only={"actions": []}))
    _swap(w, _code_for(w))  # who has seen the page as it is now
    w.call("PUT", f"web-pages/{w.page}", _body(w))
    assert _consent(w, "request")["seen"] == seen
    w.call("PUT", f"web-pages/{w.page}", _body(w, name="Another name"))
    n = w.dg.count(T.oauth_codes)
    for stale in (seen, ""):
        assert "has just changed" in _consent(w, "decision", 409, seen=stale)["detail"]
    assert w.dg.count(T.oauth_codes) == n
    _consent(w, approve=False, seen=seen)  # no is no


def _new_password(w, client, status=200):
    r = client.post("/api/dg/auth/password", json={"current": PASSWORD, "new": "another-example-password"}, headers=H)
    assert r.status_code == status, r.text


def test_a_password_that_changes_while_someone_says_yes(w, monkeypatch):
    here = w.member("asha@example.com", "viewer")
    elsewhere, ask = w.dg.login("asha@example.com", client=TestClient(w.dg.app)), _ask(w) | {"seen": _consent(w, "request")["seen"], "approve": True}
    real, once = oauth.user_from_request, []

    def then_changed(engine, request):
        user = real(engine, request)
        if not once:
            once.append(1)
            _new_password(w, elsewhere)
        return user
    monkeypatch.setattr(oauth, "user_from_request", then_changed)
    r = here.post("/api/dg/oauth/decision", json=ask, headers=H)
    assert once and r.status_code == 401 and w.dg.count(T.oauth_codes) == 0


def test_a_new_password_waits_for_a_yes_that_is_being_given(w, monkeypatch):
    here = w.member("asha@example.com", "viewer")
    elsewhere, done, real = w.dg.login("asha@example.com", client=TestClient(w.dg.app)), [], oauth.still_signed_in
    t = threading.Thread(target=lambda: (_new_password(w, elsewhere), done.append(1)))

    def then_changed(*a):
        real(*a)
        t.start()
        t.join(1)
        assert not done
    monkeypatch.setattr(oauth, "still_signed_in", then_changed)
    code = _code_for(w, here)
    t.join(20)
    assert done and w.dg.count(T.oauth_codes) == 0
    _swap(w, code, 400)


@pytest.mark.parametrize("what", ["password", "page", "member"])
def test_what_ends_a_session_waits_for_a_sign_in_that_is_being_made(w, what):
    asha = w.member("asha@example.com", "viewer")
    code, done = _code_for(w, asha), []
    uid = _uid(w)
    do = {"password": lambda: _new_password(w, asha), "page": lambda: w.call("PUT", f"web-pages/{w.page}", _body(w, name="Other")),
          "member": lambda: w.c.delete(f"/api/dg/workspaces/{w.ws}/members/{uid}", headers=H)}[what]
    with w.dg.rt.engine.begin() as conn:
        made = oauth.exchange_code(conn, {"client_id": w.page, "code": code, "redirect_uri": BACK, "code_verifier": VERIFIER})
        t = threading.Thread(target=lambda: (do(), done.append(1)))
        t.start()
        t.join(1)
        assert not done
    t.join(20)
    assert done
    _api(w, made["access_token"], "me", status=401)


def _uid(w, email="asha@example.com"):
    return next(m["id"] for m in w.get("members")["items"] if m["email"] == email)


def test_coming_back_does_not_bring_a_session_back(w):
    asha = w.member("asha@example.com", "viewer")
    other = w.dg.workspace("Other")
    got, waiting, uid = _swap(w, _code_for(w, asha)), _code_for(w, asha), _uid(w)
    w.call("POST", "members", {"email": "asha@example.com", "role": "editor"})
    _api(w, got["access_token"], "me")  # another role is no reason to end it
    w.c.post(f"/api/dg/workspaces/{other}/members", json={"email": "asha@example.com", "role": "viewer"}, headers=H)
    assert w.c.delete(f"/api/dg/workspaces/{other}/members/{uid}", headers=H).status_code == 200
    _api(w, got["access_token"], "me")
    assert w.c.delete(f"/api/dg/workspaces/{w.ws}/members/{uid}", headers=H).status_code == 200
    w.call("POST", "members", {"email": "asha@example.com", "role": "viewer"})
    _api(w, got["access_token"], "me", status=401)
    _renew(w, got["refresh_token"], 400)
    _swap(w, waiting, 400)


def test_a_refresh_token_that_comes_back_ends_the_session(w):
    first = _swap(w, _code_for(w))
    _renew(w, first["refresh_token"], 400, client_id=_add(w, name="Another"))
    second = _renew(w, first["refresh_token"])
    _renew(w, first["refresh_token"])  # two requests at the same time
    _age(w, T.page_tokens, minutes=1)
    _renew(w, first["refresh_token"], 400)
    _api(w, second["access_token"], "me", status=401)


def test_a_session_does_not_outlive_its_day(w):
    got = _swap(w, _code_for(w))
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.page_sessions.update().values(expires_at=T.now() + timedelta(minutes=10)))
    new = _renew(w, got["refresh_token"])
    assert 0 < new["expires_in"] <= 600
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.page_sessions.update().values(expires_at=T.now()))
    _api(w, new["access_token"], "me", status=401)
    _renew(w, new["refresh_token"], 400)


@pytest.mark.parametrize("how", ["changed", "closed", "left", "password", "workspace"])
def test_what_ends_a_session(w, how):
    asha = w.member("asha@example.com", "viewer")
    token, waiting = _in(w, asha), _code_for(w, asha)
    if how == "changed":
        w.call("PUT", f"web-pages/{w.page}", _body(w, only={"actions": []}))
    elif how == "closed":
        w.call("DELETE", f"web-pages/{w.page}")
        w.call("DELETE", f"web-pages/{w.page}", status=404)
    elif how == "left":
        assert w.c.delete(f"/api/dg/workspaces/{w.ws}/members/{_uid(w)}", headers=H).status_code == 200
    elif how == "password":
        with w.dg.rt.engine.begin() as conn:
            OP.end_all(conn, conn.execute(sa.select(T.users.c.id).where(T.users.c.email == "asha@example.com")).scalar())
    else:
        with w.dg.rt.engine.begin() as conn:
            conn.execute(T.workspaces.update().where(T.workspaces.c.id == w.ws).values(deleted_at=T.now()))
    _api(w, token, "me", status=401)
    _swap(w, waiting, 400)


# --------------------------------------------------------------------------- with their own rights
def test_nobody_sees_more_than_they_may(w):
    w.call("PUT", f"ontology/types/{w.types['Invoice']['id']}/visibility", {"property": "amount", "visible_to": "editor"})
    viewer, owner = _in(w, w.member("asha@example.com", "viewer")), _in(w)
    seen, all_ = (_api(w, t, "objects", _of(w)) for t in (viewer, owner))
    assert all("amount" not in o["values"] for o in seen["objects"]) and all(o["values"]["amount"] for o in all_["objects"])
    few = _api(w, viewer, "objects", _of(w, columns=["state", "amount"]))
    assert few["hidden"] == ["amount"] and all(set(o["values"]) == {"state"} for o in few["objects"])
    assert _api(w, owner, "objects", _of(w, columns=["state", "amount"]))["hidden"] == []
    _api(w, viewer, "objects", _of(w, columns=["nothing"]), 422)
    _api(w, viewer, "objects", _of(w, sort="amount"), 422)
    _api(w, viewer, "aggregate", _of(w, aggregate="sum", property="amount"), 403)
    assert _api(w, owner, "aggregate", _of(w, aggregate="sum", property="amount"))["value"] == 1000
    mine, theirs = (_api(w, t, "ontology") for t in (viewer, owner))
    assert mine["version"] == theirs["version"]  # one library for everybody
    assert "amount" not in str(mine["types"]) and "amount" in str(theirs["types"])


def test_nobody_hears_of_a_change_that_they_may_not_see(w):
    w.call("PUT", f"ontology/types/{w.types['Invoice']['id']}/visibility", {"property": "amount", "visible_to": "editor"})
    asha = w.member("asha@example.com", "viewer")
    uid = next(m["id"] for m in w.get("members")["items"] if m["email"] == "asha@example.com")
    w.call("PUT", f"members/{uid}/limit", {"sees": [{"object_type_id": w.types["Invoice"]["id"], "property": "state", "values": ["held"]}], "measures": []})
    limited, viewer, owner = _in(w, asha), _in(w, w.member("ravi@example.com", "viewer")), _in(w)
    asked = _of(w, columns=["state", "amount"])
    before = [_api(w, t, "watch", asked) for t in (limited, viewer, owner)]
    assert [len(b["objects"]) for b in before] == [1, 4, 4] and [b["hidden"] for b in before] == [["amount"], ["amount"], []]
    _set(w, "I1", amount="77")
    after = [_api(w, t, "watch", {**asked, "seen": b["mark"]}) for t, b in zip((limited, viewer, owner), before, strict=True)]
    assert [a["objects"] is None for a in after] == [True, True, False] and set(after[0]) == {"mark", "objects"}
    _set(w, "I1", state="held")
    now = _api(w, limited, "watch", {**asked, "seen": before[0]["mark"]})
    assert {o["id"] for o in now["objects"]} == {w.ids["I1"], w.ids["I4"]}
    _api(w, limited, "watch", _of(w, "Booking"), 403)
    _api(w, viewer, "watch", _of(w, sort="amount"), 422)


def test_only_the_chosen_parts_are_there(w):
    token = _in(w)
    _api(w, token, "watch", _of(w, "Booking"), 403)
    _api(w, token, "objects", _of(w, "Booking"), 403)
    _api(w, token, "functions/late", {"inputs": {"customer": w.ids["C1"], "day": "2026-06-01"}}, 403)
    assert _api(w, token, "functions/owes", {"inputs": {"customer": w.ids["C1"]}})["value"] == 600
    assert _api(w, token, "metrics/invoiced")["value"] == 1000
    assert {t["name"] for t in _api(w, token, "ontology")["types"]} == {"Customer", "Invoice"}
    _api(w, token, "library/typescript", status=403)


def test_a_limited_member_has_only_their_records(w):
    asha = w.member("asha@example.com", "viewer")
    uid = next(m["id"] for m in w.get("members")["items"] if m["email"] == "asha@example.com")
    w.call("PUT", f"members/{uid}/limit", {"sees": [{"object_type_id": w.types["Invoice"]["id"], "property": "state", "values": ["held"]}], "measures": []})
    token = _in(w, asha)
    assert [o["id"] for o in _api(w, token, "objects", _of(w))["objects"]] == [w.ids["I4"]]
    assert _api(w, token, "objects", _of(w, ids=[w.ids["I1"]]))["objects"] == []
    assert _api(w, token, "aggregate", _of(w, aggregate="sum", property="amount"))["value"] == 400
    assert _api(w, token, "aggregate", _of(w, aggregate="count"))["value"] == 1
    what = _api(w, token, "ontology")
    assert [t["name"] for t in what["types"]] == ["Invoice"] and (what["actions"], what["functions"], what["metrics"]) == ([], [], [])
    link = next(x for x in w.links.values() if x["source_type_id"] == w.types["Invoice"]["id"] or x["target_type_id"] == w.types["Invoice"]["id"])
    r = TestClient(w.dg.app).post("/api/dg/v1/objects", json={"steps": [{"object_type_id": w.types["Invoice"]["id"]}, {"object_type_id": w.type_id, "link": link["id"]}]},
                                  headers={"authorization": f"Bearer {token}", "origin": SITE})
    assert "Bharat" not in r.text and "Asha" not in r.text and (r.status_code != 200 or r.json()["objects"] == [])
    _api(w, token, "functions/owes", {"inputs": {"customer": w.ids["C1"]}}, 403)
    _api(w, token, "metrics/invoiced", status=404)
    _api(w, token, "actions/raise_limit", {"object_id": w.ids["C1"], "parameters": {"limit": 1, "reason": "growth"}, "why": "To try it here"}, 403)


def test_a_label_on_a_whole_kind_of_record_closes_it_only_to_who_does_not_hold_it(w):
    asha, ravi = w.member("asha@example.com", "viewer"), w.member("ravi@example.com", "viewer")
    uid = next(m["id"] for m in w.get("members")["items"] if m["email"] == "asha@example.com")
    w.call("PUT", "labels", {"id": None, "name": "Clients", "types": [w.type_id], "people": [uid]})
    assert _consent(w, "request", client=asha)["types"] == ["Customer", "Invoice"]
    shown = _consent(w, "request", client=ravi)
    assert shown["types"] == ["Invoice"] and "Customer" not in str(shown)
    holds, not_ = _in(w, asha), _in(w, ravi)
    assert len(_api(w, holds, "objects", _of(w, "Customer"))["objects"]) == 3
    assert "Customer" not in str(_api(w, not_, "ontology")["types"])
    r = TestClient(w.dg.app).post("/api/dg/v1/objects", json=_of(w, "Customer"), headers={"authorization": f"Bearer {not_}"})
    assert r.status_code != 200 or r.json()["objects"] == []
    assert len(_api(w, not_, "objects", _of(w))["objects"]) == 4
    assert "class Customer" not in _library(w) and "interface Customer" in _library(w)  # the owner sees it
    assert w.c.get(f"/api/dg/workspaces/{w.ws}/library/typescript").status_code == 409


def test_an_action_is_done_as_the_person(w):
    ask = {"object_id": w.ids["C1"], "parameters": {"limit": 9000, "reason": "growth"}, "why": "Pays on time for a year"}
    viewer = _in(w, w.member("v@example.com", "viewer"))
    _api(w, viewer, "actions/raise_limit", ask, 403)
    assert _api(w, viewer, "ontology")["actions"] == []
    ed, other = _in(w, w.member("ed@example.com", "editor")), _in(w, w.member("other@example.com", "editor"))
    assert _api(w, ed, "actions/raise_limit", {**ask, "check_only": True})["status"] == "possible" and w.dg.count(T.action_runs) == 0
    run = _api(w, ed, "actions/raise_limit", {**ask, "key": "visit-01"})
    assert run["status"] == "waiting" and _api(w, ed, "actions/raise_limit", {**ask, "key": "visit-01"})["id"] == run["id"]
    kept, = w.get("action-runs")["items"]
    assert kept["submitted_by"] == "ed@example.com" and kept["via"] != "agent"
    assert _api(w, ed, f"runs/{run['id']}")["status"] == "waiting"
    _api(w, other, f"runs/{run['id']}", status=404)
    assert _api(w, other, "actions/raise_limit", {**ask, "key": "visit-01"})["id"] != run["id"]  # a key is one person's
    with w.dg.rt.engine.connect() as conn:
        said = conn.execute(sa.select(T.audit_events.c.detail).where(T.audit_events.c.target == run["id"])).scalars().all()
    assert any(d.get("web_page") == "Sales desk" for d in said)
    lid = w.call("PUT", "labels", {"id": None, "name": "Closed", "kinds": [], "properties": [], "types": [w.type_id], "people": []})["id"]
    _api(w, ed, f"runs/{run['id']}", status=404)  # they may not see that record any more
    w.call("DELETE", f"labels/{lid}")
    assert _api(w, ed, f"runs/{run['id']}")["status"] == "waiting"
    w.call("PUT", "action-types", w.definition(checks=[], requires_approval=False))
    assert _api(w, ed, "actions/raise_limit", {**ask, "parameters": {"limit": 777, "reason": "season"}})["status"] == "applied"
    assert float(w.props("C1")["creditLimit"]) == 777


# --------------------------------------------------------------------------- other sites
def _browser(w, method, path, **headers):
    return TestClient(w.dg.app).request(method, path, headers=headers)


def test_a_browser_lets_only_registered_sites_ask(w):
    pre = {"access-control-request-method": "POST", "access-control-request-headers": "authorization,content-type"}
    for origin in (SITE, "http://localhost:5173"):
        r = _browser(w, "OPTIONS", "/api/dg/v1/objects", origin=origin, **pre)
        assert r.status_code == 204 and r.headers["access-control-allow-origin"] == origin and "Origin" in r.headers["vary"]
        assert "access-control-allow-credentials" not in r.headers
    refused = _browser(w, "GET", "/api/dg/v1/me", origin=SITE)  # the page must be able to read why
    assert refused.status_code in (401, 403) and refused.headers["access-control-allow-origin"] == SITE
    for origin, path in (("https://evil.example", "/api/dg/v1/objects"), ("null", "/api/dg/v1/objects"), (SITE.replace("https", "http"), "/api/dg/v1/objects"), (SITE + ".evil.example", "/api/dg/v1/me"),
                         (SITE, "/api/dg/auth/login"), (SITE, f"/api/dg/workspaces/{w.ws}/objects"), (SITE, "/api/dg/oauth/decision"), (SITE, "/api/dg/mcp")):
        for method in ("OPTIONS", "GET"):
            assert "access-control-allow-origin" not in _browser(w, method, path, origin=origin, **pre).headers, (origin, path)
    w.call("DELETE", f"web-pages/{w.page}")
    assert "access-control-allow-origin" not in _browser(w, "OPTIONS", "/api/dg/v1/objects", origin=SITE, **pre).headers


def test_the_session_of_one_page_does_not_work_on_another(w):
    _add(w, name="Another", returns=["https://other.example.org/"])
    token = _in(w)
    _api(w, token, "me", status=403, origin="https://other.example.org")
    _api(w, token, "me", origin=None)
    _api(w, token, "me", origin="http://localhost:5173")
    r = TestClient(w.dg.app).get(f"/api/dg/workspaces/{w.ws}/objects", headers={"authorization": f"Bearer {token}"})
    assert r.status_code == 401  # nothing but the interface for programs
    r = TestClient(w.dg.app).post("/api/dg/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers={"authorization": f"Bearer {token}"})
    assert r.status_code == 401


def test_the_site_of_an_address():
    for url, want in (("https://A.Example/x?y=1", "https://a.example"), ("https://a.example:443/", "https://a.example"), ("http://localhost:80/", "http://localhost"),
                      ("http://localhost:3000/a", "http://localhost:3000"), ("http://[::1]:5/", "http://[::1]:5")):
        assert OP.origin_of(url) == want


# --------------------------------------------------------------------------- registering
def test_only_an_owner_registers_and_only_what_is_there(w, dg_with):
    ed = w.member("ed@example.com", "editor")
    _add(w, 403, ed)
    assert ed.get(f"/api/dg/workspaces/{w.ws}/web-pages").status_code == 403
    for bad in ({"returns": ["http://sales.example.org/"]}, {"returns": ["https://a@sales.example.org/"]}, {"returns": ["https://sales.example.org/#x"]}, {"returns": ["javascript:alert(1)"]},
                {"returns": []}, {"name": " "}, {"only": {"types": []}}, {"only": {"types": ["ot_none"]}}, {"only": {"actions": ["none"]}}):
        _add(w, 422, **bad)
    other = Client(w.dg)
    assert other.get("web-pages")["items"] == []
    other.call("PUT", f"web-pages/{w.page}", _body(w), 404)
    other.call("DELETE", f"web-pages/{w.page}", status=404)
    for i in range(OP.MAX_PAGES - 1):
        _add(w, name=f"Page {i}")
    _add(w, 409, name="One more")


def test_without_a_public_address_there_is_nowhere_to_sign_in(dg):
    c = Client(dg)
    assert c.get("web-pages") == {"possible": False, "items": []}
    c.call("POST", "web-pages", {"name": "A", "returns": [BACK], "only": {"types": [c.type_id]}}, 409)


# --------------------------------------------------------------------------- the library
APP = '''import { DataGram, SignIn, Customer, Invoice, type Person } from "./datagram_client.ts";

const signIn = new SignIn();
const dg = new DataGram(signIn, { timeout: 5000 });
const person: Person | null = await signIn.ready();
if (!person) await signIn.start();
for await (const i of dg.objects(Invoice)) { const amount: number | null = i.amount; void [amount, i.$hidden.includes("amount")]; }
const c1 = (await dg.objects(Customer).get("C1"))!;
await dg.actions.raiseLimit(c1, { limit: "1", reason: "growth" }, { why: "Because" });
await signIn.end();
// @ts-expect-error a page has no token of its own
new DataGram({ token: "x" });
'''


def _library(w):
    r = w.c.get(f"/api/dg/workspaces/{w.ws}/library/typescript?page={w.page}")
    assert r.status_code == 200, r.text
    return r.text


def test_the_library_of_a_page_compiles_and_holds_nothing_secret(w, tmp_path):
    text = _library(w)
    assert w.page in text and BACK in text and "DATAGRAM_TOKEN" not in text and not re.search(r"dg(pa|pr|pt|at)_\w", text)
    assert "class Booking" not in text and "interface Booking" not in text
    for path, status in ((f"python?page={w.page}", 422), ("typescript?page=wpg_none", 404)):
        assert w.c.get(f"/api/dg/workspaces/{w.ws}/library/{path}").status_code == status
    (tmp_path / "datagram_client.ts").write_text(text)
    (tmp_path / "app.ts").write_text(APP)
    from dragdata.datagram import library
    (tmp_path / "nasty.ts").write_text(library.write("typescript", NASTY, BASE, {"id": "wpg_1", "name": "*/ x", "returns": ['https://a.example/"']}))
    _compiles(tmp_path)


BROWSER = '''
import { createHash } from "node:crypto";
const kept = new Map(), asked = [];
globalThis.sessionStorage = { getItem: (k) => kept.get(k) ?? null, setItem: (k, v) => kept.set(k, v), removeItem: (k) => kept.delete(k) };
globalThis.history = { state: null, replaceState: (_s, _t, u) => go(String(u)) };
const go = (u) => { const at = new URL(u); globalThis.location = { href: at.href, origin: at.origin, pathname: at.pathname, search: at.search, assign: (to) => { globalThis.sent = to; } }; };
const answers = [];
globalThis.fetch = async (url, how) => { asked.push([url, how.headers?.authorization ?? String(how.body), how.credentials]); const [status, body] = answers.shift(); return new Response(JSON.stringify(body), { status }); };
const { SignIn, DataGram, Invoice } = await import("./datagram_client.ts");
const out = {}, tried = async (p) => { try { return await p(); } catch (e) { return [e.status, e.message]; } };

go("http://localhost:5173/");
let s = new SignIn();
out.nobody = [await s.ready(), await tried(() => s.token())];
await s.start();
const q = new URL(sent).searchParams, asking = JSON.parse([...kept.values()][0]);
out.sent = [sent.split("?")[0], q.get("redirect_uri"), q.get("code_challenge") === createHash("sha256").update(asking.verifier).digest("base64url")];
go(`http://localhost:5173/?tab=2&code=c&state=other&iss=${encodeURIComponent(BASE)}`);
out.foreign = [await new SignIn().ready(), asked.length];
go(`http://localhost:5173/?tab=2&code=c&state=${q.get("state")}&iss=${encodeURIComponent(BASE)}`);
s = new SignIn();
answers.push([200, { access_token: "a1", refresh_token: "r1", expires_in: 30 }], [200, { access_token: "a2", refresh_token: "r2", expires_in: 3600 }], [200, { name: "Asha", email: "a@example.com", role: "viewer" }]);
const [one, two] = await Promise.all([s.ready(), s.ready()]);
out.person = [one, one === two, location.href, asked.length];
out.form = Object.fromEntries(new URLSearchParams(asked[0][1]));
out.verified = out.form.code_verifier === asking.verifier; delete out.form.code_verifier;
out.renewed = asked[1][1];
const dg = new DataGram(s);
answers.push([200, { objects: [{ id: "o", type_id: "t", title: "I1", values: { state: "open" } }], next: null, hidden: ["amount"] }]);
const row = await dg.objects(Invoice).first();
out.row = [row.state, row.amount, row.$hidden, asked.at(-1)[1], asked.every((a) => a[2] === "omit")];
answers.push([401, { detail: "The session has ended. Sign in again" }]);
out.ended = [await new SignIn().ready(), kept.size];
go("https://elsewhere.example/");
out.elsewhere = await tried(() => new SignIn().start());
out.other = await tried(() => new SignIn().start("http://localhost:5173/"));
go("http://localhost:5173/"); await new SignIn().start();
go(`http://localhost:5173/?code=c&state=${new URL(sent).searchParams.get("state")}&iss=${encodeURIComponent(BASE)}`);
s = new SignIn();
answers.push([200, { access_token: "a3", refresh_token: "r3", expires_in: 3600 }], [200, { name: "Asha", email: "a@example.com", role: "viewer" }], [200, { ok: true }]);
const coming = s.ready(); await null; await null; await null;
await Promise.all([s.end(), coming]);
out.left = [await s.ready(), kept.size, asked.at(-1)[0].split("/v1/")[1], asked.at(-1)[1], answers.length];
go(`http://localhost:5173/`); await new SignIn().start();
go(`http://localhost:5173/?code=c&state=${new URL(sent).searchParams.get("state")}&iss=https%3A%2F%2Fevil.example`);
out.evil = [await tried(() => new SignIn().ready()), answers.length, location.href];
console.log(JSON.stringify(out));
'''


def test_the_library_signs_in_as_a_browser_would(w, tmp_path):
    node = shutil.which("node")
    version = subprocess.run([node, "-p", "process.versions.node"], capture_output=True, text=True).stdout.split(".") if node else ["0", "0"]
    _needs((int(version[0]), int(version[1])) >= (22, 6), "Node 22.6 or later")
    (tmp_path / "datagram_client.ts").write_text(_library(w))
    (tmp_path / "app.mjs").write_text(f"const BASE = {json.dumps(BASE)};" + BROWSER)
    r = subprocess.run([node, "--experimental-strip-types", "--no-warnings", "app.mjs"], cwd=tmp_path, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["nobody"] == [None, [401, "Nobody is signed in"]]
    assert out["sent"] == [BASE + "/app/connect", LOCAL, True] and out["foreign"] == [None, 0]
    assert out["person"] == [{"name": "Asha", "email": "a@example.com", "role": "viewer"}, True, LOCAL + "?tab=2", 3]
    assert out["form"] == {"grant_type": "authorization_code", "code": "c", "redirect_uri": LOCAL, "client_id": w.page} and out["verified"]
    assert "refresh_token=r1" in out["renewed"]
    assert out["row"] == ["open", None, ["amount"], "Bearer a2", True]
    assert out["ended"] == [None, 0] and "not a registered address" in out["elsewhere"][1]
    assert "is on another site" in out["other"][1] and out["left"] == [None, 0, "sign-out", "Bearer a3", 0]
    assert "did not come from DataGram" in out["evil"][0][1] and out["evil"][1:] == [0, LOCAL]

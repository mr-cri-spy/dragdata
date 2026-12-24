"""Sign-in for agents: discovery, consent, one-time codes, rotating refresh tokens, and what is refused."""
from __future__ import annotations

import base64
import hashlib
import json
import urllib.parse
from datetime import timedelta

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from dragdata.datagram import db as T
from dragdata.datagram import oauth as O
from dragdata.datagram.config import public_url
from dragdata.datagram.webhooks import WebhookError

from .test_actions import Client
from .test_agent_access import _call, _rpc

BASE = "https://dg.example.com"
APP = "https://app.example.org/oauth/client.json"
CLI = "https://cli.example.org/client.json"
BACK = "https://app.example.org/cb?x=1"
VERIFIER = "v" * 50
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).rstrip(b"=").decode()
DOCS = {APP: {"client_id": APP, "client_name": "Helper <b>AI</b>", "redirect_uris": [BACK], "token_endpoint_auth_method": "none"},
        CLI: {"client_id": CLI, "client_name": "CLI", "redirect_uris": ["http://localhost/callback", "http://127.0.0.1/callback"]}}


@pytest.fixture
def w(dg_with, monkeypatch):
    def fetch(url):
        if url not in DOCS:
            raise WebhookError("it answered 404")
        return json.dumps(DOCS[url]).encode()
    monkeypatch.setattr(O, "fetch_document", fetch)
    return Client(dg_with(public_url=BASE))


def _ask(**over):
    return {"response_type": "code", "client_id": APP, "redirect_uri": BACK, "code_challenge": CHALLENGE,
            "code_challenge_method": "S256", "resource": BASE + "/api/dg/mcp", "scope": "read propose", "state": "s&1", **over}


def _post(w, path, body, status=200, client=None, headers=None):
    r = (client or w.c).post(f"/api/dg/oauth/{path}", json=body, headers={"x-datagram-client": "web"} if headers is None else headers)
    assert r.status_code == status, r.text
    return r.json()


def _code(w, client=None, scopes=("read", "propose"), days=30, **over):
    to = _post(w, "decision", {**_ask(**over), "approve": True, "workspace_id": w.ws, "scopes": list(scopes), "expires_in_days": days},
               client=client)["redirect_to"]
    assert to.startswith("https://app.example.org/cb?x=1&") or over
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(to).query))
    assert q["state"] == "s&1" and q["iss"] == BASE
    return q["code"]


def _token(w, status=200, **form):
    r = TestClient(w.dg.app).post("/api/dg/oauth/token", data={k: v for k, v in form.items() if v is not None})
    assert r.status_code == status, r.text
    assert r.headers["cache-control"] == "no-store"
    return r.json()


def _swap(w, code, status=200, **over):
    return _token(w, status, **{"grant_type": "authorization_code", "code": code, "client_id": APP, "redirect_uri": BACK,
                                "code_verifier": VERIFIER, "resource": BASE + "/api/dg/mcp", **over})


def _renew(w, token, status=200, **over):
    return _token(w, status, **{"grant_type": "refresh_token", "refresh_token": token, "client_id": APP, **over})


def _age(w, table, **delta):
    """Move a table's times into the past."""
    with w.dg.rt.engine.begin() as conn:
        for r in conn.execute(sa.select(table)).mappings().all():
            conn.execute(table.update().where(table.c.id == r["id"]).values(
                {c: T.aware(r[c]) - timedelta(**delta) for c in ("used_at", "expires_at") if r.get(c)}))


def test_an_app_finds_the_way_in_from_the_address_alone(w):
    r = _rpc(w, None, status=401)
    where = f"{BASE}/.well-known/oauth-protected-resource/api/dg/mcp"
    assert f'resource_metadata="{where}"' in r.headers["www-authenticate"]
    anyone = TestClient(w.dg.app)
    for path in (O.METADATA_PATH, "/.well-known/oauth-protected-resource"):
        meta = anyone.get(path).json()
        assert meta["resource"] == BASE + "/api/dg/mcp" and meta["authorization_servers"] == [BASE]
    server = anyone.get("/.well-known/oauth-authorization-server").json()
    assert server["issuer"] == BASE and server["code_challenge_methods_supported"] == ["S256"]
    assert server["client_id_metadata_document_supported"] and server["token_endpoint_auth_methods_supported"] == ["none"]
    assert "registration_endpoint" not in server


def test_nothing_is_offered_until_the_public_address_is_known(dg):
    assert dg.client.get(O.METADATA_PATH).status_code == 404
    assert dg.client.post("/api/dg/oauth/token").status_code in (404, 405)
    r = _rpc(Client(dg), None, status=401)
    assert "resource_metadata" not in r.headers["www-authenticate"]


def test_the_public_address_is_checked():
    assert public_url("https://DG.example.com/") == BASE and public_url("") == ""
    assert public_url("http://localhost:8000") == "http://localhost:8000"
    for bad in ("http://dg.example.com", "https://dg.example.com/app", "dg.example.com", "https://a@dg.example.com", "https://dg.example.com?x"):
        with pytest.raises(ValueError):
            public_url(bad)


def test_an_owner_connects_an_app_and_ends_it(w):
    shown = _post(w, "request", _ask())
    assert (shown["name"], shown["host"], shown["returns_to"], shown["this_computer"]) == (
        "Helper b AI /b", "app.example.org", "app.example.org", False)
    assert [x["id"] for x in shown["workspaces"]] == [w.ws] and shown["scopes"] == ["read", "propose"]
    t = _swap(w, _code(w))
    assert t["token_type"] == "Bearer" and t["expires_in"] == 3600 and t["scope"] == "read propose"
    assert _call(w, t["access_token"], "datagram_search", query="bharat")["structuredContent"]["results"]
    listed = w.get("agent-tokens")
    item, = listed["items"]
    assert listed["sign_in_url"] == BASE + "/api/dg/mcp"
    assert (item["signed_in_from"], item["status"], item["calls"]) == ("app.example.org", "active", 1)
    w.call("DELETE", f"agent-tokens/{item['id']}")
    _rpc(w, t["access_token"], status=401)
    assert _renew(w, t["refresh_token"], 400)["error"] == "invalid_grant"
    with w.dg.rt.engine.connect() as conn:  # no secret is stored
        kept = str(conn.execute(sa.select(T.oauth_tokens)).all()) + str(conn.execute(sa.select(T.agent_tokens)).all())
    assert t["access_token"] not in kept and t["refresh_token"] not in kept


def test_saying_no_goes_back_without_a_code(w):
    to = _post(w, "decision", {**_ask(), "approve": False})["redirect_to"]
    assert "error=access_denied" in to and "code=" not in to
    assert w.dg.count(T.oauth_codes) == 0


def test_the_app_gets_no_more_than_it_asked_for_or_the_person_allowed(w):
    t = _swap(w, _code(w, scopes=("read",)))
    assert t["scope"] == "read"
    r = _call(w, t["access_token"], "datagram_propose_change", 403, title="x", change="other", rationale="y")
    assert 'error="insufficient_scope"' in r.headers["www-authenticate"] and "resource_metadata=" in r.headers["www-authenticate"]
    assert _swap(w, _code(w, scope="read"))["scope"] == "read"


@pytest.mark.parametrize("over", [
    {"redirect_uri": "https://evil.example.net/cb"}, {"redirect_uri": BACK + "&y=2"}, {"redirect_uri": "https://app.example.org/cb"},
    {"client_id": "https://unknown.example.org/c.json"}, {"client_id": "https://app.example.org"}, {"client_id": "my-app"},
    {"response_type": "token"}, {"code_challenge_method": "plain"}, {"code_challenge": ""},
    {"resource": "https://other.example.com/api/dg/mcp"}, {"redirect_uri": "javascript:alert(1)"}])
def test_a_bad_request_stops_here_and_never_redirects(w, over):
    assert "redirect_to" not in _post(w, "request", _ask(**over), 422)
    assert "redirect_to" not in _post(w, "decision", {**_ask(**over), "approve": False}, 422)


@pytest.mark.parametrize("change", [{"client_id": CLI}, {"redirect_uris": "x"}, {"client_name": ""}, {"redirect_uris": ["javascript:alert(1)"]},
                                    {"token_endpoint_auth_method": "private_key_jwt"}])
def test_an_app_that_describes_itself_badly_is_refused(w, monkeypatch, change):
    monkeypatch.setitem(DOCS, APP, {**DOCS[APP], **change})
    back = "javascript:alert(1)" if "javascript" in str(change) else BACK
    _post(w, "request", _ask(redirect_uri=back), 422)


def test_a_program_on_this_computer_may_use_any_port_but_no_other_path(w):
    for uri in ("http://localhost:3118/callback", "http://127.0.0.1:9/callback"):
        assert _post(w, "request", _ask(client_id=CLI, redirect_uri=uri))["this_computer"]
    for uri in ("http://localhost:3118/other", "https://localhost:3118/callback", "http://localhost.evil.net:1/callback",
                "http://localhost@evil.net/callback", "http://[::1]:5/callback"):
        _post(w, "request", _ask(client_id=CLI, redirect_uri=uri), 422)


def test_only_a_signed_in_owner_can_decide(w):
    yes = {**_ask(), "approve": True, "workspace_id": w.ws, "scopes": ["read"]}
    _post(w, "request", _ask(), 401, client=TestClient(w.dg.app))
    _post(w, "decision", yes, 401, client=TestClient(w.dg.app))
    _post(w, "decision", yes, 403, headers={})  # another site cannot send the header
    editor = w.member("ed@example.com", "editor")
    assert _post(w, "request", _ask(), client=editor)["workspaces"] == []
    _post(w, "decision", yes, 403, client=editor)
    _post(w, "decision", yes, 404, client=w.dg.new_user("stranger@example.com"))


def test_a_code_needs_its_own_verifier_app_and_address(w):
    code = _code(w)
    for over in ({"code_verifier": "x" * 50}, {"code_verifier": None}, {"client_id": CLI}, {"redirect_uri": "https://app.example.org/cb"}):
        assert _swap(w, code, 400, **over)["error"] == "invalid_grant"
    assert _swap(w, code, 400, resource="https://other.example.com")["error"] == "invalid_target"
    _swap(w, code)


def test_a_code_works_once_and_a_second_use_ends_the_connection(w):
    code = _code(w)
    t = _swap(w, code)
    assert _swap(w, code, 400)["error"] == "invalid_grant"
    _rpc(w, t["access_token"], status=401)
    late = _code(w)
    _age(w, T.oauth_codes, minutes=3)
    assert _swap(w, late, 400)["error"] == "invalid_grant"


def test_refresh_tokens_are_replaced_and_an_old_one_ends_the_connection(w):
    first = _swap(w, _code(w))
    second = _renew(w, first["refresh_token"])
    assert second["refresh_token"] != first["refresh_token"]
    _rpc(w, second["access_token"])
    assert _renew(w, second["refresh_token"], 400, client_id=CLI)["error"] == "invalid_grant"
    lost = _renew(w, first["refresh_token"])  # the answer may have been lost, so a quick retry is fine
    _rpc(w, lost["access_token"])
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.oauth_tokens.update().where(T.oauth_tokens.c.used_at.is_not(None)).values(used_at=T.now() - timedelta(minutes=5)))
    assert _renew(w, first["refresh_token"], 400)["error"] == "invalid_grant"
    for t in (second, lost):
        _rpc(w, t["access_token"], status=401)
        _renew(w, t["refresh_token"], 400)


def test_an_access_token_ends_after_an_hour_and_never_outlives_the_connection(w):
    t = _swap(w, _code(w, days=1))
    _rpc(w, t["refresh_token"], status=401)  # a refresh token opens nothing
    assert _renew(w, t["access_token"], 400)["error"] == "invalid_grant"
    _age(w, T.oauth_tokens, minutes=61)
    _rpc(w, t["access_token"], status=401)
    t = _renew(w, t["refresh_token"])
    _rpc(w, t["access_token"])
    _age(w, T.agent_tokens, hours=23, minutes=30)
    assert _renew(w, t["refresh_token"])["expires_in"] <= 1800
    _age(w, T.agent_tokens, hours=1)
    _renew(w, t["refresh_token"], 400)


def test_access_ends_when_the_person_is_no_longer_an_owner(w):
    owner = w.member("second@example.com", "owner")
    waiting, t = _code(w, client=owner), _swap(w, _code(w, client=owner))
    _rpc(w, t["access_token"])
    m = T.memberships
    with w.dg.rt.engine.begin() as conn:
        uid = conn.execute(sa.select(T.users.c.id).where(T.users.c.email == "second@example.com")).scalar()
        conn.execute(m.update().where(m.c.workspace_id == w.ws, m.c.user_id == uid).values(role="editor"))
    _rpc(w, t["access_token"], status=401)
    _renew(w, t["refresh_token"], 400)
    assert _swap(w, waiting, 400)["error"] == "invalid_grant"


def test_the_token_form_is_read_strictly(w):
    c = TestClient(w.dg.app)
    twice = c.post("/api/dg/oauth/token", content="grant_type=refresh_token&grant_type=x")
    assert twice.status_code == 400 and twice.json()["error"] == "invalid_request"
    assert _token(w, 400, grant_type="password")["error"] == "unsupported_grant_type"
    assert c.post("/api/dg/oauth/token", content="a=" + "x" * 20_000).status_code == 413


def test_the_metadata_address_must_be_public(monkeypatch):
    with pytest.raises(WebhookError):
        O.fetch_document("https://127.0.0.1/client.json")
    with pytest.raises(WebhookError):
        O.fetch_document("https://localhost/client.json")

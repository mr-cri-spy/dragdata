"""Webhooks: signed, retried, sent only for changes that happened, and never to a private address."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import socket
from datetime import timedelta

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T
from dragdata.datagram import webhooks as W

from .conftest import H
from .test_actions import Client

URL = "https://hooks.example.com/in?team=1"


@pytest.fixture
def w(dg):
    return Client(dg)


class Receiver:
    def __init__(self, *answers):
        self.answers, self.got = list(answers), []

    def __call__(self, url, body, headers):
        self.got.append((url, body, headers))
        a = self.answers.pop(0) if self.answers else 200
        if isinstance(a, Exception):
            raise a
        return a


def _send(w, receiver):
    return W.deliver_one(w.dg.rt.engine, w.dg.settings, receiver)


def _add(w, events=("action.applied", "action.undone"), **kw):
    return w.call("POST", "webhooks", {"name": "ERP", "url": URL, "events": list(events), **kw})


def _due(w):
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.webhook_deliveries.update().values(next_attempt_at=T.now() - timedelta(seconds=1)))


def test_approved_action_is_sent_signed_and_undo_too(w):
    hook = _add(w)
    w.call("PUT", "action-types", w.definition())
    run = w.submit()
    receiver = Receiver()
    assert _send(w, receiver) is None  # waiting for approval: nothing to tell anyone
    w.call("POST", f"reviews/{run['review_task_id']}/resolve", {"decision": "approve"})
    mid = _send(w, receiver)
    url, body, head = receiver.got[0]
    event = json.loads(body)
    assert url == URL and event["type"] == "action.applied" and event["data"]["object"]["key"] == "c1"
    assert event["data"]["changes"][0] == {"op": "set_property", "property": "creditLimit", "previous": 5000, "value": 9000}
    signed = f"{head['webhook-id']}.{head['webhook-timestamp']}.".encode() + body
    want = hmac.new(base64.b64decode(hook["secret"][6:]), signed, hashlib.sha256).digest()
    assert head["webhook-id"] == mid and head["webhook-signature"] == "v1," + base64.b64encode(want).decode()
    w.call("POST", f"action-runs/{run['id']}/undo")
    _send(w, receiver)
    assert json.loads(receiver.got[1][1])["type"] == "action.undone"
    assert _send(w, receiver) is None
    listed = w.get("webhooks")
    assert "secret" not in str(listed) and hook["secret"] not in str(listed) and "ciphertext" not in str(listed)


def test_signature_matches_the_standard_webhooks_example():
    secret, body = "whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw", b'{"test": 2432232314}'
    assert W.sign(secret, "msg_p5jXN8AQM9LWM0D4loKWxJek", 1614265330, body) == "v1,g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE="


def test_failures_retry_with_the_same_id_then_stop_and_can_be_resent(w):
    _add(w)
    w.call("POST", f"objects/{w.ids['C1']}/properties", {"property": "city", "value": "Goa"})
    receiver = Receiver(500, 302, TimeoutError(), W.WebhookError("The host is not on the public internet"), 500, 500)
    first = _send(w, receiver)
    assert _send(w, receiver) is None  # not due again yet
    for _ in range(5):
        _due(w)
        assert _send(w, receiver) == first
    _due(w)
    assert _send(w, receiver) is None
    d = w.get("webhooks")["deliveries"][0]
    assert (d["status"], d["attempts"], d["last_status"]) == ("failed", 6, 500)
    w.call("POST", f"webhook-deliveries/{first}/retry")
    assert _send(w, receiver) == first and w.get("webhooks")["deliveries"][0]["status"] == "delivered"
    w.call("POST", f"webhook-deliveries/{first}/retry", status=409)


def test_only_wanted_events_and_only_real_changes_are_queued(w):
    _add(w, events=["action.undone"])
    run = w.call("POST", f"objects/{w.ids['C1']}/properties", {"property": "city", "value": "Goa"})["run_id"]
    assert w.dg.count(T.webhook_deliveries) == 0
    w.call("POST", f"action-runs/{run}/undo")
    w.call("POST", f"action-runs/{run}/undo", status=409)
    assert w.dg.count(T.webhook_deliveries) == 1


def test_only_owners_manage_webhooks_and_only_in_their_workspace(w):
    hook = _add(w)
    editor = w.member("e@example.com", "editor")
    assert editor.get(f"/api/dg/workspaces/{w.ws}/webhooks").status_code == 403
    w.call("POST", "webhooks", {"name": "x", "url": URL, "events": ["action.applied"]}, 403, editor)
    other = w.dg.workspace("Other")
    for method, path in (("DELETE", ""), ("POST", "/test")):
        r = w.c.request(method, f"/api/dg/workspaces/{other}/webhooks/{hook['id']}{path}", headers=H)
        assert r.status_code == 404
    w.call("POST", f"webhooks/{hook['id']}/test")
    w.call("DELETE", f"webhooks/{hook['id']}")
    assert w.dg.count(T.webhook_deliveries) == 0
    with w.dg.rt.engine.connect() as conn:
        assert conn.execute(sa.select(T.webhooks)).all() == []


@pytest.mark.parametrize("url", ["http://example.com/x", "https://example.com:8443/", "https://u:p@example.com/",
                                 "ftp://example.com", "https:///path", "https://exa mple.com", "https://example.com:x/"])
def test_bad_addresses_are_refused(w, url):
    w.call("POST", "webhooks", {"name": "x", "url": url, "events": ["action.applied"]}, 422)


@pytest.mark.parametrize("addresses", [
    ["127.0.0.1"], ["10.0.0.5"], ["169.254.169.254"], ["100.64.0.1"], ["0.0.0.0"], ["::1"], ["fd00::1"], ["fe80::1%eth0"],
    ["::ffff:10.0.0.1"], ["64:ff9b::a00:1"], ["2002:a00:1::"], ["224.0.0.1"], ["93.184.215.14", "10.0.0.1"], []])
def test_private_addresses_are_never_contacted(monkeypatch, addresses):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", (x, 443)) for x in addresses])
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: pytest.fail("connected"))
    with pytest.raises(W.WebhookError, match="public internet"):
        W.send(URL, b"{}", {})


def test_connects_to_the_address_that_was_checked(monkeypatch):
    seen = []

    def connect(address, timeout):
        seen.append(address)
        raise ConnectionRefusedError
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", ("93.184.215.14", 443))])
    monkeypatch.setattr(socket, "create_connection", connect)
    with pytest.raises(ConnectionRefusedError):
        W.send(URL, b"{}", {})
    assert seen == [("93.184.215.14", 443)]

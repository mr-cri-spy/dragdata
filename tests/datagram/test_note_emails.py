"""Emails that say notes wait, and actions that tell whoever the record names."""
from __future__ import annotations

import smtplib
from datetime import timedelta

import pytest
import sqlalchemy as sa

from dragdata.datagram import config
from dragdata.datagram import db as T
from dragdata.datagram import note_emails as NE

from .conftest import says
from .test_creating_actions import w as _w
from .test_notices import _define, _notes, _run

w = pytest.fixture(_w.__wrapped__ if hasattr(_w, "__wrapped__") else _w)
MAIL = {"smtp_host": "mail.example.com", "email_from": "datagram@example.com", "public_url": "https://dg.example.com"}


@pytest.fixture
def mail(w, monkeypatch):
    """The settings with a mail server, a clock that can be moved, and what was sent."""
    from dataclasses import replace

    class Mail:
        settings, sent, ahead, fails = replace(w.dg.rt.settings, **MAIL), [], timedelta(0), None

        def go(self, **later):
            """Send all that is due after this much time."""
            self.ahead += timedelta(**later)
            self.sent.clear()
            while NE.mail_one(w.dg.rt.engine, self.settings, self.send):
                pass
            return self.sent

        def send(self, _, m):
            if self.fails:
                raise self.fails
            self.sent.append(m)
    it = Mail()
    now = T.now
    monkeypatch.setattr(NE.T, "now", lambda: now() + it.ahead)
    monkeypatch.setattr(w.dg.rt, "settings", it.settings)
    return it


def _want(w, who=None, on=True, status=200):
    return w.call("PUT", "notices/email", {"on": on}, status, who)


# --------------------------------------------------------------------------- the email
def test_an_email_says_how_many_notes_wait_and_not_what_they_say(w, mail):
    editor = w.member("e@example.com", "editor")
    _define(w)
    _run(w, editor)  # before the owner asked for emails
    mail.ahead += timedelta(seconds=1)
    assert _want(w) == {"offered": True, "on": True, "address": "admin@example.com", "problem": ""}
    assert mail.go(minutes=1) == []
    _run(w, editor)
    assert mail.go() == []  # a moment, so that notes of one change go together
    [m] = mail.go(minutes=1)
    assert m["To"] == "admin@example.com" and m["Subject"].startswith("1 note to read in ")
    text = m.get_content()
    assert f"https://dg.example.com/app/w/{w.ws}/overview" in text
    assert not says("9000", m) and "Asha" not in str(m) and "e@example.com" not in str(m)
    assert mail.go(hours=1) == []  # the same note is not told twice


def test_requests_to_approve_lead_to_the_queue(w, mail):
    editor = w.member("e@example.com", "editor")
    _define(w, requires_approval=True)
    _want(w)
    _run(w, editor)
    _run(w, editor, key="C2")
    [m] = mail.go(minutes=1)
    assert m["Subject"].startswith("2 requests to approve in ") and "/reviews" in m.get_content()


def test_the_next_email_waits_a_quarter_of_an_hour(w, mail):
    editor = w.member("e@example.com", "editor")
    _define(w)
    _want(w)
    _run(w, editor)
    assert len(mail.go(minutes=1)) == 1
    _run(w, editor, key="C2")
    _run(w, editor, key="C2", limit=1)
    assert mail.go(minutes=5) == []
    [m] = mail.go(minutes=11)
    assert m["Subject"].startswith("2 notes to read in ")


def test_no_email_for_what_was_read_or_may_not_be_seen(w, mail):
    editor, viewer = w.member("e@example.com", "editor"), w.member("v@example.com", "viewer")
    _define(w, notify=[{"to": "owners", "message": "Now {limit}"}, {"members": ["v@example.com"], "message": "Now {limit}"}])
    _want(w)
    _want(w, viewer)
    _run(w, editor)
    w.call("POST", "notices/read", {})
    w.call("PUT", f"ontology/types/{w.type_id}/visibility", {"property": "creditLimit", "visible_to": "owner"})
    assert mail.go(minutes=1) == []


def test_only_who_asked_gets_one_and_leaving_ends_it(w, mail):
    editor, viewer = w.member("e@example.com", "editor"), w.member("v@example.com", "viewer")
    _define(w, notify=[{"members": ["admin@example.com", "v@example.com"], "message": "Look at {record}"}])
    _run(w, editor)
    assert mail.go(minutes=1) == []
    assert _want(w, viewer)["on"] and not w.call("GET", "notices/email")["on"]
    mail.ahead += timedelta(seconds=1)
    _run(w, editor)
    uid = next(m["id"] for m in w.get("members")["items"] if m["email"] == "v@example.com")
    w.call("DELETE", f"members/{uid}")
    assert mail.go(minutes=1) == [] and w.dg.count(T.note_emails) == 0
    _want(w)
    _want(w)
    assert w.dg.count(T.note_emails) == 1
    assert _want(w, on=False)["on"] is False and w.dg.count(T.note_emails) == 0


def test_a_failed_email_is_tried_again_and_the_person_is_told(w, mail):
    editor = w.member("e@example.com", "editor")
    _define(w)
    _want(w)
    _run(w, editor)
    mail.fails = smtplib.SMTPRecipientsRefused({"admin@example.com": (550, b"secret words of the server")})
    assert mail.go(minutes=1) == []
    assert w.call("GET", "notices/email")["problem"] == "The mail server refused this address"
    mail.fails = None
    assert mail.go(minutes=1) == []  # not at once
    assert len(mail.go(minutes=5)) == 1 and w.call("GET", "notices/email")["problem"] == ""
    # A server that stays away does not keep the same notes for ever, and later ones still go out.
    mail.fails = OSError("no route")
    _run(w, editor, key="C2")
    for _ in range(6):
        mail.go(hours=13)
    mail.fails = None
    assert mail.go(hours=13) == []
    with w.dg.rt.engine.connect() as conn:  # by now the test's session has ended
        assert "could not be reached" in conn.execute(sa.select(T.note_emails.c.last_error)).scalar()
    with w.dg.rt.engine.begin() as conn:
        conn.execute(sa.update(T.notices).values(created_at=NE.T.now()))
    assert len(mail.go(minutes=1)) == 1


def test_a_deleted_workspace_sends_nothing(w, mail):
    _want(w)
    assert w.dg.client.delete(f"/api/dg/workspaces/{w.ws}", headers={"x-datagram-client": "web"}).status_code == 200
    assert w.dg.count(T.note_emails) == 0


# --------------------------------------------------------------------------- where it is off
def test_without_a_mail_server_it_is_not_offered(w):
    assert w.call("GET", "notices/email") == {"offered": False, "on": False, "address": "admin@example.com", "problem": ""}
    _want(w, status=409)
    assert _want(w, on=False)["on"] is False


def test_it_is_off_where_anyone_can_sign_up(w, mail):
    from dataclasses import replace
    assert mail.settings.emails and not replace(mail.settings, allow_signup=True).emails


@pytest.mark.parametrize("env, why", [
    ({}, "DATAGRAM_EMAIL_FROM, DATAGRAM_PUBLIC_URL"),
    ({"DATAGRAM_EMAIL_FROM": "Me <a@example.com>", "DATAGRAM_PUBLIC_URL": "https://dg.example.com"}, "one plain address"),
    ({"DATAGRAM_EMAIL_FROM": "a@example.com", "DATAGRAM_PUBLIC_URL": "https://dg.example.com", "DATAGRAM_SMTP_SECURITY": "none"}, "on this computer")])
def test_settings_that_cannot_work_are_refused_at_the_start(monkeypatch, env, why):
    for k in ("DATAGRAM_PUBLIC_URL", "RENDER_EXTERNAL_URL"):
        monkeypatch.delenv(k, raising=False)
    for k, v in {"DATAGRAM_SMTP_HOST": "mail.example.com", **env}.items():
        monkeypatch.setenv(k, v)
    with pytest.raises(ValueError, match=why):
        config.load_settings()


@pytest.mark.parametrize("security", ["starttls", "tls"])
def test_a_password_is_only_sent_over_a_safe_line(mail, monkeypatch, security):
    from dataclasses import replace
    did = []

    class Server:
        def __init__(self, host, port, here, **kw):
            did.append("safe" if "context" in kw else "open")

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def starttls(self, context):
            did.append("safe")

        def login(self, *_):
            did.append("login")

        def send_message(self, _):
            did.append("sent")
    monkeypatch.setattr(smtplib, "SMTP", Server)
    monkeypatch.setattr(smtplib, "SMTP_SSL", Server)
    NE.send(replace(mail.settings, smtp_security=security, smtp_user="u", smtp_password="example"), None)
    assert did[-3:] == ["safe", "login", "sent"]


# --------------------------------------------------------------------------- whoever the record names
ASSIGN = {"name": "assign", "title": "Assign", "parameters": [{"name": "owner_email", "type": "text"}],
          "edits": [{"op": "set_property", "property": "caredForBy", "parameter": "owner_email"}],
          "notify": [{"property": "caredForBy", "message": "{record} is yours now"}]}


def test_an_action_tells_the_person_the_record_names_after_it(w):
    asha, ben = w.member("asha@example.com", "viewer"), w.member("ben@example.com", "viewer")
    _define(w, **ASSIGN)
    _run(w, name="assign", owner_email=" Asha@Example.com ")
    assert [n["text"] for n in _notes(w, asha)["items"]] == ["Asha Traders is yours now"] and _notes(w, ben)["items"] == []
    _run(w, name="assign", owner_email="ben@example.com")
    assert _notes(w, ben)["unread"] == 1 and _notes(w, asha)["unread"] == 1
    _run(w, name="assign", owner_email="stranger@example.com")  # not a member, so nobody is told
    _run(w, name="assign", owner_email="admin@example.com")  # who did it knows
    assert _notes(w, ben)["unread"] == 1 and _notes(w)["items"] == []


def test_a_renamed_or_hidden_property_still_works(w):
    asha = w.member("asha@example.com", "viewer")
    _define(w, **ASSIGN)
    w.call("POST", f"ontology/types/{w.type_id}/rename-property", {"property": "caredForBy", "to": "keeper"})
    assert w.get("action-types")["items"][0]["notify"] == [{"to": None, "members": [], "message": "{record} is yours now", "property": "keeper"}]
    _run(w, name="assign", owner_email="asha@example.com")
    assert _notes(w, asha)["unread"] == 1
    w.call("PUT", f"ontology/types/{w.type_id}/visibility", {"property": "keeper", "visible_to": "editor"})
    assert _notes(w, asha)["items"] == []


def test_it_must_be_a_property_the_record_has(w):
    assert "not a property" in str(_define(w, 422, notify=[{"property": "nobody", "message": "Hello there"}])["detail"])
    _define(w)
    assert "property" not in w.get("action-types")["items"][0]["notify"][0]


def test_the_page_of_a_type_says_that_an_action_tells_them(w):
    _define(w, **ASSIGN)
    assert "tells the person it names" in str(w.get(f"ontology/types/{w.type_id}/usage"))

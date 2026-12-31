"""Functions in code that ask another system. The systems here are small servers of the tests."""
from __future__ import annotations

import time

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T
from dragdata.datagram import outside as O
from dragdata.datagram.small_python import CodeError

from .test_actions import Client, _mcp
from .test_web_pages import site  # noqa: F401  a fixture

RATES = {"name": "rates", "url": "https://api.example.com/v1/rate/{currency}?on={day}", "answer": "data", "secret_in": "bearer", "secret": "example-key"}
IN_RUPEES = '''def in_rupees(amount: number, currency: text, day: date) -> number:
    """What an amount in another currency is worth."""
    found = ask_system("rates", currency=currency, day=day)
    if found is None:
        return None
    return round(amount * found["rate"], 2)
'''
RAISE = '''def by_score(customer: Customer) -> changes:
    """The limit that the credit bureau allows."""
    found = ask_system("bureau", city=customer.city)
    change(customer, creditLimit=found["limit"])
'''
BUREAU = {"name": "bureau", "url": "https://api.example.com/limit?city={city}", "keep_minutes": 0}


@pytest.fixture
def w(dg, monkeypatch, site):  # noqa: F811
    w = Client(dg)
    monkeypatch.setattr(O, "memory", O._Memory())

    def online(page):
        s = site(page)
        monkeypatch.setattr(O, "resolve", lambda host: "203.0.113.9")
        monkeypatch.setattr(O, "_PinnedConnection", s.open)
        return s
    w.online = online
    w.system = lambda status=200, **more: w.call("PUT", "outside-systems", {**RATES, **more}, status)
    w.code = lambda code, status=200, replaces=0: w.call("PUT", "functions", {"code": code, "examples": [], "replaces": replaces}, status)
    w.ask = lambda name="in_rupees", status=200, client=None, **inputs: w.call("POST", f"functions/{name}/ask", {
        "inputs": inputs or {"amount": 10, "currency": "USD", "day": "2026-05-01"}}, status, client)
    return w


def _rates(w, page=None):
    s = w.online(page or (lambda q, h: {"data": {"rate": 83.254, "on": q.get("on")}}))
    w.system()
    w.code(IN_RUPEES)
    return s


def test_a_function_works_with_what_another_system_answers(w):
    seen = []
    s = _rates(w, lambda q, h: seen.append(h.get("authorization")) or {"data": {"rate": 83.254}})
    viewer = w.member("v@example.com", "viewer")
    assert w.ask()["value"] == 832.54
    assert w.ask(client=viewer)["value"] == 832.54
    assert s.asked == ["/v1/rate/USD?on=2026-05-01"]  # the second one is remembered
    assert seen == ["Bearer example-key"]
    w.ask(amount=1, currency="EUR", day="2026-05-01")
    assert len(s.asked) == 2


def test_the_key_and_the_systems_are_for_owners_and_the_key_is_never_shown(w):
    _rates(w)
    listed = w.c.get(f"/api/dg/workspaces/{w.ws}/outside-systems")
    assert "example-key" not in listed.text
    one = listed.json()["items"][0]
    assert (one["has_secret"], one["gaps"], one["used_by"], one["use"]) == (True, ["currency", "day"], ["in_rupees"], 'ask_system("rates", currency=..., day=...)')
    with w.dg.rt.engine.connect() as conn:
        assert "example-key" not in str(conn.execute(sa.select(T.outside_systems)).all())
        assert "example-key" not in str(conn.execute(sa.select(T.audit_events)).all())
    editor = w.member("e@example.com", "editor")
    for method, path, body in (("GET", "outside-systems", None), ("PUT", "outside-systems", RATES), ("POST", "outside-systems/try", RATES), ("DELETE", "outside-systems/rates", None)):
        w.call(method, path, body, 403, editor)


def test_the_key_stays_with_the_host_it_was_entered_for(w):
    seen = []
    _rates(w, lambda q, h: seen.append(h.get("authorization")) or {"data": {"rate": 2}})
    w.system(secret=None, about="Rates of the central bank")
    assert w.ask()["value"] == 20 and seen == ["Bearer example-key"]
    for change in ({"url": "https://other.example.com/v1/rate/{currency}?on={day}"}, {"secret_in": "address", "secret_name": "q"}):
        assert "Enter the key again" in w.system(422, secret=None, **change)["detail"]
        assert "Enter the key again" in w.call("POST", "outside-systems/try", {**RATES, "secret": None, **change}, 422)["detail"]


def test_what_is_filled_in_stays_in_its_place(w):
    s = _rates(w)
    w.ask(amount=1, currency="USD/../../admin?x=1#&", day="2026-05-01")
    assert s.asked == ["/v1/rate/USD%2F..%2F..%2Fadmin%3Fx%3D1%23%26?on=2026-05-01"]
    assert "with a dot alone" in w.ask(status=409, amount=1, currency="..", day="2026-05-01")["detail"]
    assert "needs a value" in w.ask(status=422, amount=1, currency="", day="2026-05-01")["detail"]
    assert "500 characters" in w.ask(status=409, amount=1, currency="x" * 501, day="2026-05-01")["detail"]
    assert len(s.asked) == 1


def test_a_body_keeps_numbers_and_quotes(w):
    s = w.online(lambda q, h: {"ok": True})
    w.system(name="tax", url="https://api.example.com/check", method="POST", secret_in="none", answer="ok",
             body='{"amount": "{amount}", "who": "Mr {who}", "each": ["{who}", 1.10]}')
    w.code('def is_ok(amount: number, who: text) -> yesno:\n    return ask_system("tax", amount=amount, who=who)\n')
    assert w.ask("is_ok", amount=1234567890.12, who='a"b')["value"] is True
    assert s.bodies == ['{"amount": 1234567890.12, "who": "Mr a\\"b", "each": ["a\\"b", 1.1]}'.replace("1.1]", "1.10]")] or s.bodies == [
        '{"amount": 1234567890.12, "who": "Mr a\\"b", "each": ["a\\"b", 1.1]}']


@pytest.mark.parametrize("page, says", [
    ((302, {"location": "https://elsewhere.example.com"}, b""), "leads to another one"), ((401, {}, b"no"), "its key may be wrong"),
    ((429, {}, b""), "wants fewer questions"), ((500, {}, b"secret detail"), "rates answered 500"), (b"<html>", "did not answer with JSON"),
    (b'{"data": NaN}', "did not answer with JSON"), (b"[" * 5000, "did not answer with JSON"), (b" " * (O.MAX_BYTES + 1), "larger than 1024 KB"),
    ({"data": {"rate": 1, "about": "x" * 4001}}, "a text that is too long. Say where"), ({"data": [list(range(900))] * 6}, "holds too much"), ((200, {"content-encoding": "gzip"}, b"x"), "compressed")],
    ids=["redirect", "key", "often", "error", "page", "nan", "deep", "large", "long", "many", "packed"])
def test_an_answer_that_is_none_is_said_and_not_remembered(w, page, says):
    s = _rates(w, lambda q, h: page)
    got = w.ask(status=409)["detail"]
    assert says in got and "secret detail" not in got
    w.ask(status=409)
    assert len(s.asked) == 2


def test_unknown_is_blank(w):
    _rates(w, lambda q, h: (404, {}, b"no such rate"))
    assert w.ask()["value"] is None


def test_an_answer_in_drops_does_not_hold_the_server(w, monkeypatch):
    monkeypatch.setattr(O, "SECONDS", 0.3)
    _rates(w, lambda q, h: time.sleep(1.2) or {"data": {"rate": 1}})
    began = time.monotonic()
    assert "did not answer within" in w.ask(status=409)["detail"]
    assert time.monotonic() - began < 1.1


def test_looking_up_the_host_does_not_hold_the_server_either(w, monkeypatch):
    _rates(w)
    monkeypatch.setattr(O, "SECONDS", 0.2)
    monkeypatch.setattr(O, "resolve", lambda host: time.sleep(1.5) or "203.0.113.9")
    began = time.monotonic()
    assert "did not answer within" in w.ask(status=409)["detail"] and time.monotonic() - began < 1.2


def test_a_connection_is_made_in_the_time_that_is_left():
    """A server that takes the connection and then says nothing."""
    import socket

    from dragdata.datagram.webhooks import _PinnedConnection
    real, waits = socket.create_connection, []
    with socket.create_server(("127.0.0.1", 0)) as quiet:
        with pytest.MonkeyPatch.context() as m:
            m.setattr(socket, "create_connection", lambda at, timeout: waits.append(timeout) or real(quiet.getsockname(), timeout))
            conn = _PinnedConnection("example.com", "203.0.113.9")
            conn.until = time.monotonic() + 0.3
            began = time.monotonic()
            with pytest.raises(OSError):
                conn.connect()
    assert time.monotonic() - began < 2 and 0 < waits[0] <= 0.3 and conn.sock is None


def test_a_key_of_spaces_and_a_gap_written_with_escapes(w):
    w.online(lambda q, h: {"ok": True})
    assert "only spaces" in w.system(422, secret="   ")["detail"]
    w.system(name="tax", url="https://api.example.com/check", method="POST", secret_in="none", answer="ok", body='{"who": "\\u007bwho}"}')
    assert next(s for s in w.get("outside-systems")["items"] if s["name"] == "tax")["gaps"] == ["who"]


def test_the_server_for_agents_reads_the_key_as_the_web_app_does(w):
    from dragdata.datagram import mcp_server
    _rates(w)
    engine = mcp_server.connected(w.dg.settings)
    with engine.connect() as conn:
        assert O._secret(conn, O._one(conn, w.ws, "rates")) == "example-key"
    engine.dispose()


def test_how_often_is_limited(w, monkeypatch):
    s = _rates(w)
    monkeypatch.setattr(O, "MOST_IN_A_MINUTE", 12)
    w.code('def many(n: number) -> number:\n    total = 0\n    for i in range(n):\n        total += ask_system("rates", currency=str(i), day=today())["rate"]\n    return total\n')
    assert "10 times" in w.ask("many", 409, n=11)["detail"]
    assert len(s.asked) == 10
    w.ask(amount=1, currency="A", day="2026-05-01")
    w.ask(amount=1, currency="B", day="2026-05-01")
    assert "within a minute" in w.ask(status=409, amount=1, currency="C", day="2026-05-01")["detail"]
    assert w.ask("many", n=10)["value"] == 832.54  # all of them are remembered


def _action(w, **over):
    w.code(RAISE)
    return w.call("PUT", "action-types", {
        "name": "raise_limit", "title": "Raise the limit", "object_type_id": w.type_id, "requires_approval": False, "parameters": [], "checks": [],
        "edits": [{"op": "by_function", "function": "by_score", "inputs": [{"name": "customer", "special": "object_id"}]}], **over})


def test_an_action_changes_a_record_by_what_another_system_says(w):
    answers = iter([500, 600, 700, 800])
    s = w.online(lambda q, h: {"limit": next(answers)})
    w.call("PUT", "outside-systems", BUREAU)
    _action(w)
    assert w.submit(parameters={})["status"] == "applied"
    assert float(w.props("C1")["creditLimit"]) == 500 and len(s.asked) == 1  # both runs of the function work with one answer


def test_what_is_approved_is_what_was_shown(w):
    limit = [500]
    w.online(lambda q, h: {"limit": limit[0]})
    w.call("PUT", "outside-systems", BUREAU)
    _action(w, requires_approval=True)
    assert w.submit(parameters={})["status"] == "waiting"
    [task] = [t for t in w.get("reviews")["items"] if t["kind"] == "action_run"]
    limit[0] = 900
    assert "not the same any more" in w.call("POST", f"reviews/{task['id']}/resolve", {"decision": "approve"}, 409)["detail"]
    limit[0] = 500
    w.call("POST", f"reviews/{task['id']}/resolve", {"decision": "approve"})
    assert float(w.props("C1")["creditLimit"]) == 500


def test_agents_ask_only_what_an_owner_opened(w):
    _rates(w)
    call = _mcp(w)
    asked = {"name": "in_rupees", "inputs": {"amount": 10, "currency": "USD", "day": "2026-05-01"}}
    said, failed = call("datagram_function", **asked)
    assert failed and "not open to agents" in str(said)
    w.system(for_programs=True, secret=None)
    said, failed = call("datagram_function", **asked)
    assert not failed and "832.54" in str(said)
    assert not O._BY_PROGRAM.get()


def test_where_an_answer_may_not_differ_it_is_refused(w):
    _rates(w)
    got = w.call("PUT", f"ontology/types/{w.type_id}/formulas", {"name": "worth", "formula": 'in_rupees(creditLimit, "USD", today())'}, 422)
    assert "asks another system" in got["detail"]
    assert "asks another system" in w.call("PUT", "functions", {"code": IN_RUPEES, "examples": [{"given": [1, "USD", "2026-05-01"], "gives": 1}], "replaces": 1}, 422)["detail"]
    assert "no other function can call it" in w.code("def twice(a: number) -> number:\n    return in_rupees(a, \"USD\", today()) * 2\n", 422)["detail"]


@pytest.mark.parametrize("line, says", [
    ('ask_system("other", currency=a)', "no other system called other"), ('ask_system("rates", currency=a)', 'ask_system("rates", currency=..., day=...)'),
    ("ask_system(a, currency=a)", "in quotes"), ('ask_system("rates", **{"day": a})', "ask_system")], ids=["name", "gaps", "variable", "spread"])
def test_a_question_that_cannot_work_is_found_on_saving(w, line, says):
    w.system()
    assert says in w.code(f"def f(a: text) -> text:\n    return {line}\n", 422)["detail"]


def test_a_system_that_is_asked_stays(w):
    _rates(w)
    assert "in_rupees asks rates" in w.call("DELETE", "outside-systems/rates", None, 409)["detail"]
    assert "gaps have to stay" in w.system(409, url="https://api.example.com/v1/{currency}")["detail"]
    w.system(url="https://api.example.com/v2/{day}/{currency}")
    w.call("DELETE", "functions/in_rupees?version=1")
    w.call("DELETE", "outside-systems/rates")
    w.call("DELETE", "outside-systems/rates", None, 404)
    assert w.get("outside-systems")["items"] == []


@pytest.mark.parametrize("over", [
    {"url": "http://api.example.com/x"}, {"url": "https://{host}.example.com/x"}, {"url": "https://api.example.com/x?{day}=1"}, {"url": "https://api.example.com/{Day}"},
    {"url": "https://u:p@api.example.com/x"}, {"body": "{}"}, {"method": "POST", "body": '{"a": {day}}'}, {"method": "POST", "body": '{"{day}": 1}'},
    {"secret_in": "header", "secret_name": "Host"}, {"secret_in": "header", "secret_name": ""}, {"name": "Rates"}, {"secret": ""}],
    ids=["plain", "host", "name", "capital", "user", "get", "bare", "key", "ours", "unnamed", "system", "nokey"])
def test_a_system_that_cannot_be_asked_safely_is_refused(w, over):
    w.system(422, **over)


def test_trying_it_out_saves_nothing(w):
    s = w.online(lambda q, h: {"data": {"rate": 1.5}})
    got = w.call("POST", "outside-systems/try", {**RATES, "values": {"currency": "USD", "day": "2026-05-01"}})
    assert got == {"found": True, "answer": '{"rate": 1.5}', "cut": False} and len(s.asked) == 1
    assert "needs day" in w.call("POST", "outside-systems/try", {**RATES, "values": {"currency": "USD"}}, 422)["detail"]
    assert w.get("outside-systems")["items"] == []


def test_only_the_public_internet():
    for host in ("127.0.0.1", "localhost", "169.254.169.254"):
        with pytest.raises(CodeError, match="not on the public internet"):
            O._fetch(O.System(name="x", url=f"https://{host}/x"), "", "/x", None)

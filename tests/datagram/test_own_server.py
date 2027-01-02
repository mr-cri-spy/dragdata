"""Functions with libraries on a server of the owner's own: the file that serves them, and how DataGram takes them over."""
from __future__ import annotations

import http.client
import io
import json
import logging
import math
import threading
import time
from datetime import date, datetime
from decimal import Decimal
from wsgiref.simple_server import WSGIRequestHandler, make_server

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T
from dragdata.datagram import outside as O
from dragdata.datagram import own_server as OS
from dragdata.datagram.datagram_functions import Functions

from .test_actions import Client, _mcp

KEY = "a-key-for-tests-only"
URL = "https://api.example.com/risk"


def _app(*more, key=KEY):
    app = Functions(key=key)

    @app.function
    def credit_risk(amount: float, days_late: int) -> float:
        """How likely it is that
        this is "never" paid \\."""
        return math.sqrt(amount) / 1000 * days_late

    @app.function
    def next_visit(city: str, after: date) -> date | None:
        return date(after.year + 1, 1, 2) if city == "Pune" else None
    for f in more:
        app.function(f)
    return app


def _ask(app, method, path, doc=None, key=KEY, raw=None):
    body = raw if raw is not None else b"" if doc is None else json.dumps(doc).encode()
    said = []
    out = b"".join(app({"REQUEST_METHOD": method, "PATH_INFO": path, "HTTP_AUTHORIZATION": f"Bearer {key}", "CONTENT_LENGTH": str(len(body)),
                        "wsgi.input": io.BytesIO(body)}, lambda status, head: said.append(int(status[:3]))))
    return said[0], json.loads(out, parse_float=Decimal)


# --------------------------------------------------------------------------- the file on the owner's server
def test_the_server_lists_its_functions_and_answers():
    app = _app()
    status, found = _ask(app, "GET", "/")
    assert status == 200 and found["functions"][0] == {
        "name": "credit_risk", "about": 'How likely it is that this is "never" paid \\.', "gives": "number",
        "inputs": [{"name": "amount", "kind": "number"}, {"name": "days_late", "kind": "number"}]}
    assert found["functions"][1]["gives"] == "date | None"
    assert _ask(app, "POST", "/credit_risk", {"amount": 10000, "days_late": 5}) == (200, {"gives": Decimal("0.5")})
    assert _ask(app, "POST", "/next_visit", {"city": "Pune", "after": "2026-05-01"}) == (200, {"gives": "2027-01-02"})
    assert _ask(app, "POST", "/next_visit", {"city": "Delhi", "after": "2026-05-01"}) == (200, {"gives": None})


@pytest.mark.parametrize("ask,status", [
    (("GET", "/", None, "another-example-key"), 401), (("POST", "/credit_risk", {"amount": 1, "days_late": 1}, ""), 401),
    (("GET", "/credit_risk"), 405), (("POST", "/", {}), 405), (("DELETE", "/credit_risk"), 405), (("POST", "/gone", {}), 410),
    (("POST", "/credit_risk", {"amount": 1}), 400), (("POST", "/credit_risk", {"amount": "1", "days_late": 1}), 400),
    (("POST", "/credit_risk", {"amount": 1, "days_late": 1.5}), 400), (("POST", "/credit_risk", {"amount": True, "days_late": 1}), 400),
    (("POST", "/credit_risk", [1]), 400), (("POST", "/next_visit", {"city": "Pune", "after": "soon"}), 400),
], ids=lambda v: None if isinstance(v, tuple) else str(v))
def test_the_server_refuses_what_it_does_not_understand(ask, status):
    assert _ask(_app(), *ask)[0] == status


@pytest.mark.parametrize("path,key,status", [("/credit_risk", "another-example-key", 401), ("/", KEY, 405), ("/gone", KEY, 410)])
def test_a_question_is_read_before_it_is_refused(path, key, status):
    """A connection that closes with something unread is reset, most of all on Windows, and the reason may not arrive."""
    left = io.BytesIO(b'{"amount": 1}')
    said = []
    _app()({"REQUEST_METHOD": "POST", "PATH_INFO": path, "HTTP_AUTHORIZATION": f"Bearer {key}", "CONTENT_LENGTH": "13", "wsgi.input": left},
           lambda line, head: said.append(int(line[:3])))
    assert said == [status] and left.read() == b""


def test_a_number_that_is_too_large_and_a_long_question_are_refused():
    app = _app()
    assert _ask(app, "POST", "/credit_risk", raw=b'{"amount": 1, "days_late": 1.0e999999999}')[0] == 400
    assert _ask(app, "POST", "/credit_risk", raw=b"no json")[0] == 400
    assert _ask(app, "POST", "/credit_risk", raw=b" " * (512 * 1024 + 1))[0] == 413


def test_what_goes_wrong_is_in_the_log_of_the_server_and_not_in_the_answer(caplog):
    def fails(who: str) -> str:
        raise RuntimeError(f"no {who}")

    def lies(who: str) -> float:
        return who

    def nothing(who: str) -> float:
        return float("nan")
    app = _app(fails, lies, nothing)
    with caplog.at_level(logging.ERROR):
        for name in ("fails", "lies", "nothing"):
            status, out = _ask(app, "POST", f"/{name}", {"who": "Asha"})
            assert status == 500 and "Asha" not in str(out) and name in out["error"]
    assert "no Asha" in caplog.text and "said to give a float" in caplog.text


def test_answers_of_every_kind_keep_their_value():
    class Single:  # as numpy has them
        def item(self):
            return 2.5

    class Many:
        def tolist(self):
            return [1, None]

    def exact(x: str) -> Decimal:
        return Decimal("12345678901234567.89")

    def single(x: str) -> float:
        return Single()

    def many(x: str) -> list[float | None]:
        return Many()

    def yes(x: bool) -> bool:
        return not x

    def when(x: str) -> list[date]:
        return [datetime(2026, 5, 1, 10), date(2026, 5, 2)]
    app = _app(exact, single, many, yes, when)
    got = {n: _ask(app, "POST", f"/{n}", {"x": True if n == "yes" else "a"})[1]["gives"] for n in ("exact", "single", "many", "yes", "when")}
    assert got == {"exact": Decimal("12345678901234567.89"), "single": Decimal("2.5"), "many": [1, None], "yes": False, "when": ["2026-05-01", "2026-05-02"]}
    assert _ask(app, "GET", "/")[1]["functions"][4]["gives"] == "list[number | None]"


def test_a_function_that_datagram_could_not_call_is_refused_at_the_start():
    def no_kind(a) -> float: ...
    def no_answer(a: float): ...
    def a_star(*a: float) -> float: ...
    def with_a_start(a: float = 1) -> float: ...
    def maybe(a: float | None) -> float: ...
    def nothing_in() -> float: ...
    def Capital(a: float) -> float: ...
    def a_dict(a: float) -> dict: ...
    def credit_risk(a: float) -> float: ...
    for f in (no_kind, no_answer, a_star, with_a_start, maybe, nothing_in, Capital, a_dict, credit_risk):
        with pytest.raises(TypeError):
            _app(f)
    for key in ("", "short", "with a space in the key"):
        with pytest.raises(ValueError, match="16 letters"):
            Functions(key=key)


# --------------------------------------------------------------------------- DataGram
@pytest.fixture
def w(dg, monkeypatch):
    w = Client(dg)
    monkeypatch.setattr(O, "memory", O._Memory())
    monkeypatch.setattr(O, "resolve", lambda host: "203.0.113.9")
    w.app, w.asked, w.running = _app(), [], []

    class Quiet(WSGIRequestHandler):
        def log_message(self, *a):
            pass

    def under(environ, start):  # the owner's address has a path of its own
        w.asked.append((environ["REQUEST_METHOD"], environ["PATH_INFO"]))
        environ["PATH_INFO"] = environ["PATH_INFO"].removeprefix("/risk")
        return w.app(environ, start)
    server = make_server("127.0.0.1", 0, under, handler_class=Quiet)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(O, "_PinnedConnection", lambda host, address: http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5))
    w.look = lambda status=200, client=None, **more: w.call("POST", "function-server/look", {"url": URL, "secret": KEY, **more}, status, client)
    w.add = lambda *names, status=200, client=None, **more: w.call(
        "POST", "function-server/add", {"url": URL, "secret": KEY, "names": names or ["credit_risk", "next_visit"], **more}, status, client)
    w.ask = lambda name, status=200, client=None, **inputs: w.call("POST", f"functions/{name}/ask", {"inputs": inputs}, status, client)
    w.states = lambda **more: {x["name"]: x["state"] for x in w.look(**more)["items"]}
    yield w
    server.shutdown()
    server.server_close()


def test_an_owner_takes_over_functions_and_everyone_can_ask_them(w):
    first = w.look()["items"][0]
    assert (first["name"], first["about"], first["state"], first["problem"]) == ("credit_risk", "How likely it is that this is 'never' paid /.", "new", None)
    assert [(x["name"], x["version"]) for x in w.add()["items"]] == [("credit_risk", 1), ("next_visit", 1)]
    assert w.states() == {"credit_risk": "same", "next_visit": "same"}
    viewer = w.member("v@example.com", "viewer")
    assert w.ask("credit_risk", client=viewer, amount=10000, days_late=3)["value"] == 0.3
    assert w.ask("next_visit", city="Pune", after="2026-05-01")["value"] == "2027-01-02"
    assert w.ask("next_visit", city="Delhi", after="2026-05-01")["value"] is None
    assert ("POST", "/risk/credit_risk") in w.asked
    code = next(f for f in w.get("functions")["items"] if f["name"] == "credit_risk")
    assert code["about"] == "How likely it is that this is 'never' paid /." and code["problem"] is None
    assert w.add()["items"][0]["version"] == 1  # the same again is no new version


def test_only_owners_and_the_key_is_never_shown(w):
    w.add()
    editor = w.member("e@example.com", "editor")
    w.look(403, editor)
    w.add(status=403, client=editor)
    w.call("GET", "function-server/file", None, 403, editor)
    file = w.c.get(f"/api/dg/workspaces/{w.ws}/function-server/file")
    assert "class Functions" in file.text and "attachment" in file.headers["content-disposition"]
    compile(file.text, "datagram_functions.py", "exec")
    with w.dg.rt.engine.connect() as conn:
        for table in (T.outside_systems, T.audit_events, T.code_functions):
            assert KEY not in str(conn.execute(sa.select(table)).all())
    assert KEY not in json.dumps(w.look(secret=None)) and KEY not in json.dumps(w.get("outside-systems"))


def test_the_saved_key_goes_only_to_the_server_it_was_entered_for(w):
    w.add("credit_risk")
    assert w.add("next_visit", secret=None)["items"][0]["name"] == "next_visit"
    before = len(w.asked)
    for url in ("https://other.example.com/risk", "https://api.example.com/other"):
        assert "Enter the key" in w.look(422, url=url, secret=None)["detail"]
        assert "Enter the key" in w.add("credit_risk", status=422, url=url, secret=None)["detail"]
    assert len(w.asked) == before


def test_a_function_with_other_inputs_fails_until_it_is_added_again(w):
    w.add("credit_risk")

    def credit_risk(amount: float, country: str) -> list[float]:
        return [amount]
    w.app = Functions(key=KEY)
    w.app.function(credit_risk)
    assert "answered 400" in w.ask("credit_risk", 409, amount=1, days_late=1)["detail"]
    assert w.states() == {"credit_risk": "changed"}
    assert w.add("credit_risk")["items"] == [{"name": "credit_risk", "version": 2, "was": "changed", "for_programs": False}]
    assert w.ask("credit_risk", amount=7, country="IN")["value"] == [7]
    assert "no function next_visit" in w.add("credit_risk", "next_visit", status=409)["detail"]
    w.app = Functions(key=KEY)
    assert "answered 410" in w.ask("credit_risk", 409, amount=8, country="IN")["detail"]  # and not a blank


def test_a_function_that_something_else_asks_for_keeps_its_inputs_and_nothing_is_half_done(w):
    w.add("credit_risk")
    w.call("PUT", "functions", {"code": 'def twice(a: number) -> number:\n    return ask_system("credit_risk", amount=a, days_late=1)["gives"] * 2\n', "examples": [], "replaces": 0})

    def credit_risk(amount: float) -> float:
        return amount

    def another(amount: float) -> float:
        return amount
    w.app = Functions(key=KEY)
    w.app.function(credit_risk)
    w.app.function(another)
    assert "twice asks credit_risk" in w.add("another", "credit_risk", status=409)["detail"]
    assert w.states() == {"credit_risk": "changed", "another": "new"}
    assert [s["name"] for s in w.get("outside-systems")["items"]] == ["credit_risk"]


def test_what_is_there_under_the_same_name_is_not_replaced(w):
    w.call("PUT", "functions", {"code": "def credit_risk(a: number) -> number:\n    return a\n", "examples": [{"given": [1], "gives": 1}], "replaces": 0})
    w.call("PUT", "outside-systems", {"name": "next_visit", "url": "https://api.example.com/visit?c={city}"})
    assert w.states() == {"credit_risk": "taken", "next_visit": "taken"}
    for name in ("credit_risk", "next_visit"):
        assert "already something else" in w.add(name, status=409)["detail"]


@pytest.mark.parametrize("change", ["answer", "body", "code", "alone", "other inputs"])
def test_what_an_owner_changed_here_is_not_replaced(w, change):
    w.add()
    system = {"name": "credit_risk", "url": f"{URL}/credit_risk", "method": "POST", "secret_in": "bearer", "body": '{"amount": "{amount}", "days_late": "{days_late}"}'}
    url = URL
    if change == "code":
        code = next(f["code"] for f in w.get("functions")["items"] if f["name"] == "credit_risk")
        w.call("PUT", "functions", {"code": code.replace('found["gives"]', 'found["gives"] * 2'), "examples": [], "replaces": 1})
    elif change == "alone":  # what someone made by hand for another server, with no function
        url = "https://new.example.com/risk"
        w.call("DELETE", "functions/credit_risk?version=1")
        assert w.states()["credit_risk"] == "new"
    elif change == "other inputs":  # made by hand for the same address, so nothing says what else it is asked with
        w.call("DELETE", "functions/credit_risk?version=1")
        w.call("PUT", "outside-systems", {**system, "body": '{"amount": "{amount}"}'})
    else:
        w.call("PUT", "outside-systems", {**system, **({"answer": "gives"} if change == "answer" else {"body": '{"amount": "{amount}", "days_late": "{days_late}", "by": "us"}'})})
    before = w.get("outside-systems")["items"], w.get("functions")["items"]
    assert w.states(url=url)["credit_risk"] == "taken"
    assert "changed here" in w.add("credit_risk", url=url, status=409)["detail"]
    assert (w.get("outside-systems")["items"], w.get("functions")["items"]) == before


def test_long_code_that_somebody_wrote_is_refused_at_once():
    code = "def f(a: number) -> number:\n    if a:\n" + "        x = 1\n" * 200 + "\n    return a\n"
    start = time.perf_counter()
    assert OS._made(code) is None
    assert time.perf_counter() - start < 1


def test_functions_of_every_kind_are_known_again(w):
    def dates(day: date, on: bool) -> list[date]:
        return [day]
    dates.__doc__ = "x" * 199 + " y"  # cut at the gap

    def maybe(a: Decimal) -> date | None: ...
    w.app = Functions(key=KEY)
    for f in (dates, maybe):
        w.app.function(f)
    w.add("dates", "maybe")
    assert w.states() == {"dates": "same", "maybe": "same"}
    assert set(w.states(url="https://new.example.com/risk").values()) == {"elsewhere"}


def test_the_newest_key_of_a_server_is_used_again(w):
    w.add()
    new = "another-example-key"
    w.app = _app(key=new)
    w.add("next_visit", secret=new)
    assert w.states(secret=None)["next_visit"] == "same"


def test_a_server_that_moves_is_followed_with_its_key(w):
    w.add("credit_risk")
    assert w.states(url="https://new.example.com/risk")["credit_risk"] == "elsewhere"
    assert w.add("credit_risk", url="https://new.example.com/risk")["items"][0]["was"] == "elsewhere"
    assert w.get("outside-systems")["items"][0]["url"] == "https://new.example.com/risk/credit_risk"
    assert w.states(url="https://new.example.com/risk", secret=None)["credit_risk"] == "same"


def test_a_name_that_means_something_else_here_is_said_before_it_is_added(w):
    def round(amount: float) -> float: ...
    def days(date: str) -> float: ...
    w.app = _app(round, days)
    found = {x["name"]: x["problem"] for x in w.look()["items"]}
    assert found["credit_risk"] is None and found["round"].startswith("round cannot be the name") and found["days"]
    assert w.add("round", status=422)["detail"].startswith("round: ")


ODD = [
    "[]", "no json", '{"functions": []}', '{"datagram_functions": 2, "functions": []}',
    *(json.dumps({"datagram_functions": 1, "functions": [{"name": "f", "about": "", "gives": "number", "inputs": [{"name": "a", "kind": "number"}], **odd}]}) for odd in (
        {"name": 'f(x: number) -> number:\n    return 1\ndef g'}, {"gives": "number:\n    return 1 #"}, {"gives": "changes"},
        {"inputs": [{"name": "a", "kind": "Customer"}]}, {"inputs": [{"name": "a)", "kind": "number"}]}, {"inputs": []}, {"inputs": [{"name": "a", "kind": "number"}] * 2}))]


@pytest.mark.parametrize("answer", ODD, ids=range(len(ODD)))
def test_a_server_that_says_something_odd_is_refused(w, answer):
    w.app = lambda environ, start: start("200 OK", [("Content-Length", str(len(answer)))]) and None or [answer.encode()]
    assert "no list of functions" in w.look(422)["detail"]
    assert "no list of functions" in w.add("f", status=422)["detail"]


def test_what_a_server_writes_about_a_function_stays_a_text(w):
    about = 'a""" + ask_system("credit_risk")\n    return 1\n    """ \\" \x00\u2028 b'
    doc = json.dumps({"datagram_functions": 1, "functions": [{"name": "f", "about": about, "gives": "number", "inputs": [{"name": "a", "kind": "number"}]}]}).encode()
    w.app = lambda environ, start: start("200 OK", [("Content-Length", str(len(doc)))]) and None or [doc]
    w.add("f")
    f = w.get("functions")["items"][0]
    assert f["code"].count("\n") == 4 and f["code"].count('"""') == 2 and f["asks"] == ["f"] and f["about"].endswith("b")


def test_errors_of_the_server_are_said(w):
    assert "The server answered 401, so its key may be wrong" in w.look(422, secret="another-example-key")["detail"]
    assert "https" in str(w.look(422, url="http://api.example.com")["detail"])
    for url in ("https://api.example.com/{a}", "https://api.example.com/?a=1", "https://user:pw@api.example.com"):
        w.look(422, url=url)


def test_programs_can_use_one_only_if_the_owner_says_so(w):
    call = _mcp(w)
    w.add("credit_risk")
    assert "not open to agents" in str(call("datagram_function", name="credit_risk", inputs={"amount": 10000, "days_late": 3}))
    w.add("credit_risk", for_programs=True)
    assert "0.3" in str(call("datagram_function", name="credit_risk", inputs={"amount": 10000, "days_late": 3}))
    w.add("credit_risk", keep_minutes=0)  # what is not said stays as it was
    w.add("credit_risk")
    s = w.get("outside-systems")["items"][0]
    assert (s["for_programs"], s["keep_minutes"]) == (True, 0)


def test_a_long_text_can_go_in_a_body_and_not_in_an_address(w):
    def letters(text_of: str) -> int:
        return len(text_of)
    w.app = _app(letters)
    w.add("letters")
    assert w.ask("letters", text_of="x" * 3000)["value"] == 3000

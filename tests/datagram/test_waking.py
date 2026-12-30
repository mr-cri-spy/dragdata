"""A question for news that stays open until there is some."""
from __future__ import annotations

import time
from concurrent.futures import Future, ThreadPoolExecutor
from threading import Timer

import httpx
import pytest
import sqlalchemy as sa

from dragdata.datagram import bulk, waking, watching
from dragdata.datagram import db as T

from .test_agent_access import _token
from .test_library import _api, _invoices, _python, _set, address, w  # noqa: F401


@pytest.fixture
def ask(w, address, monkeypatch):  # noqa: F811
    """Asks in another thread, as programs do. Nobody looks now and then, so an answer in time was woken."""
    monkeypatch.setattr(waking, "LOOK", 60)
    monkeypatch.setattr(watching, "PAUSE", 0.05)
    with ThreadPoolExecutor(8) as pool:
        def later(token, body, timeout=30) -> Future:
            return pool.submit(lambda: httpx.post(f"{address}/api/dg/v1/watch", json=body, headers={"authorization": f"Bearer {token}"}, timeout=timeout, trust_env=False))
        later.pool = pool
        yield later


def _open(n: int) -> None:
    """Until so many questions are open, and those have had their first look."""
    until = time.monotonic() + 10
    while len(waking._waiting) != n:
        assert time.monotonic() < until, len(waking._waiting)
        time.sleep(0.01)
    time.sleep(0.3)


def test_an_open_question_is_answered_when_something_changed(w, ask):  # noqa: F811
    token = _token(w, "read")["token"]
    asked = _invoices(w, columns=["state"], wait=20)
    first = ask(token, asked).result().json()  # what there is now is told at once
    assert len(first["objects"]) == 4 and first["held"] is True
    waiting = ask(token, {**asked, "seen": first["mark"]})
    _open(1)
    _set(w, "I1", amount="5")  # nobody asked for it
    with pytest.raises(ZeroDivisionError), w.dg.rt.engine.begin() as conn:
        conn.execute(T.objects.update().where(T.objects.c.id == w.ids["I2"]).values(status="removed", updated_at=T.now()))
        raise ZeroDivisionError  # it never happened
    time.sleep(0.5)
    assert not waiting.done()
    began = time.monotonic()
    _set(w, "I1", state="held")
    got = waiting.result(10).json()
    assert time.monotonic() - began < 5 and got["held"] is True
    assert {o["id"]: o["values"]["state"] for o in got["objects"]}[w.ids["I1"]] == "held"
    _open(0)
    with w.dg.rt.engine.connect() as conn:
        assert conn.execute(sa.select(T.agent_tokens.c.calls)).scalar() == 2  # however often it was looked at


def test_rows_that_come_as_a_stream_wake_too(w, ask):  # noqa: F811
    token = _token(w, "read")["token"]
    asked = _invoices(w, columns=["state"], wait=20)
    waiting = ask(token, {**asked, "seen": _api(w, token, "watch", asked).json()["mark"]})
    _open(1)
    with w.dg.rt.engine.begin() as conn:
        o = dict(conn.execute(sa.select(T.objects).where(T.objects.c.id == w.ids["I1"])).mappings().one())
        bulk.insert(conn, T.objects, [{**o, "id": T.new_id("obj"), "key_value": "i9", "updated_at": T.now()}])
    assert len(waiting.result(10).json()["objects"]) == 5


def test_an_open_question_ends(w, ask, monkeypatch):  # noqa: F811
    made = _token(w, "read")
    token = made["token"]
    asked = _invoices(w, columns=["state"])
    seen = {**asked, "seen": _api(w, token, "watch", asked).json()["mark"]}
    began = time.monotonic()
    assert ask(token, {**seen, "wait": 1}).result().json() == {"mark": seen["seen"], "objects": None, "held": True}  # when its time is over
    assert 1 <= time.monotonic() - began < 5
    waiting = ask(token, {**seen, "wait": 20})  # when its token does
    _open(1)
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.agent_tokens.update().values(revoked_at=T.now()))
    _set(w, "I1", state="held")
    assert waiting.result(10).json()["objects"] is None
    _api(w, token, "watch", seen, 401)
    token = _token(w, "read")["token"]
    seen["seen"] = _api(w, token, "watch", asked).json()["mark"]
    monkeypatch.setattr(waking, "LOOK", 0.2)
    with pytest.raises(httpx.TimeoutException):  # when nobody is there any more
        ask(token, {**seen, "wait": 25}, timeout=1).result()
    _open(0)
    _api(w, token, "watch", {**seen, "wait": 26}, 422)


def test_only_so_many_questions_stay_open(w, ask, monkeypatch):  # noqa: F811
    monkeypatch.setattr(waking, "MAX_EACH", 1)
    tokens = [_token(w, "read")["token"] for _ in range(2)]
    asked = _invoices(w, columns=["state"])
    marks = [_api(w, t, "watch", asked).json()["mark"] for t in tokens]
    first = ask(tokens[0], {**asked, "seen": marks[0], "wait": 20})
    _open(1)
    assert ask(tokens[0], {**asked, "seen": marks[0], "wait": 20}).result(5).json() == {"mark": marks[0], "objects": None, "held": False}
    second = ask(tokens[1], {**asked, "seen": marks[1], "wait": 20})
    _open(2)
    monkeypatch.setattr(waking, "MAX_EACH", 20)
    monkeypatch.setattr(waking, "MAX_WAITING", 2)
    assert ask(tokens[0], {**asked, "wait": 20}).result(5).json()["held"] is False
    _set(w, "I1", state="held")
    assert all(len(x.result(10).json()["objects"]) == 4 for x in (first, second))
    _open(0)
    assert not waking._each


def test_one_question_is_about_many_lists(w, ask, address):  # noqa: F811
    token = _token(w, "read")["token"]
    late, rest = (_invoices(w, columns=[c]) for c in ("state", "amount"))
    alone = [_api(w, token, "watch", x).json() for x in (late, rest)]
    first = _api(w, token, "watch/many", {"lists": [late, rest]}).json()
    assert first["lists"] == alone  # the same marks, so that it does not matter how somebody asks

    def later(lists, wait=20) -> Future:
        return ask.pool.submit(lambda: httpx.post(f"{address}/api/dg/v1/watch/many", json={"lists": lists, "wait": wait},
                                                  headers={"authorization": f"Bearer {token}"}, timeout=30, trust_env=False))
    seen = [{**x, "seen": a["mark"]} for x, a in zip((late, rest), alone, strict=True)]
    waiting = later(seen)
    _open(1)
    assert waking._each.total() == 2  # each list counts
    _set(w, "I1", state="held")
    got = waiting.result(10).json()
    assert got["held"] is True and len(got["lists"][0]["objects"]) == 4 and got["lists"][1] == {"mark": alone[1]["mark"], "objects": None}
    _open(0)
    seen[0]["seen"] = got["lists"][0]["mark"]
    quiet = later(seen, 1).result(10).json()
    assert [x["objects"] for x in quiet["lists"]] == [None, None] and quiet["held"] is True


def test_a_wrong_list_spoils_no_other(w, monkeypatch):  # noqa: F811
    token = _token(w, "read")["token"]
    good = _invoices(w, columns=["state"])
    got = _api(w, token, "watch/many", {"lists": [{**good, "sort": "nothing"}, good, {**good, "colour": "red"}, {**good, "wait": 3}], "wait": 20}).json()["lists"]
    assert len(got[1]["objects"]) == 4 and [x.get("status") for x in got] == [422, None, 422, 422]
    assert "colour" in got[2]["problem"] and "red" not in got[2]["problem"]
    _api(w, token, "watch/many", {"lists": []}, 422)
    _api(w, token, "watch/many", {"lists": [good] * 21}, 422)
    _api(w, None, "watch/many", {"lists": [good]}, 401)
    monkeypatch.setattr(waking, "MAX_EACH", 1)
    marks = [{**good, "seen": got[1]["mark"]}] * 2
    began = time.monotonic()
    assert _api(w, token, "watch/many", {"lists": marks, "wait": 20}).json()["held"] is False and time.monotonic() - began < 5
    assert not waking._each


def test_the_python_library_watches_many_lists_at_once(w, tmp_path, address, monkeypatch):  # noqa: F811
    monkeypatch.setattr(waking, "LOOK", 60)
    lib, dg = _python(w, tmp_path, address)
    all_, state = dg.objects(lib.Invoice), lib.Invoice.props.state
    news = dg.watch({"open": all_.where(state.eq("open")), "held": all_.where(state.eq("held"))})
    assert [(n, len(c.added)) for n, c in (next(news), next(news))] == [("open", 3), ("held", 1)]
    change = Timer(1, _set, (w, "I1"), {"state": "held"})
    change.start()
    (one, gone), (two, added) = next(news), next(news)
    assert (one, two) == ("open", "held") and [r.object_id for r in gone.gone] == [r.object_id for r in added.added] == [w.ids["I1"]]
    assert list(dg.watch({})) == []
    wrong = dg.watch({"fine": all_, "far": all_.where(state.eq("open")).order_by(state)})
    real = dg._call

    def closed(*a):
        out = real(*a)
        out["lists"][1] = {"problem": "You may not read this", "status": 403}
        return out
    monkeypatch.setattr(dg, "_call", closed)
    assert next(wrong)[0] == "fine"
    with pytest.raises(lib.DataGramError, match="far: You may not") as said:
        next(wrong)
    assert said.value.status == 403


def test_the_python_library_leaves_its_question_open(w, tmp_path, address, monkeypatch):  # noqa: F811
    monkeypatch.setattr(waking, "LOOK", 60)
    lib, dg = _python(w, tmp_path, address)
    news = dg.objects(lib.Invoice).select(lib.Invoice.props.state).watch()
    assert len(next(news).added) == 4
    change = Timer(1.5, _set, (w, "I1"), {"state": "held"})
    change.start()
    began = time.monotonic()
    assert [r.object_id for r in next(news).changed] == [w.ids["I1"]] and 1 < time.monotonic() - began < 6
    monkeypatch.setattr(waking, "MAX_EACH", 0)  # without a place it asks now and then
    waits: list[float] = []
    monkeypatch.setattr(lib.time, "sleep", lambda s: waits.append(s) or _set(w, "I1", state=f"s{len(waits)}"))
    assert next(news).changed and next(news).changed and waits == [0.5, 5]

"""Checked questions asked on their own: when, what is kept, and who is told."""
from __future__ import annotations

from datetime import timedelta

import pytest
import sqlalchemy as sa

from dragdata.datagram import checked as CQ
from dragdata.datagram import db as T
from dragdata.datagram import question_rounds as QR
from dragdata.datagram.ai import OutOfTime

from .conftest import says
from .test_proposals import w  # noqa: F401

R = T.question_rounds
HOW_MANY = {"question": "how many invoices", "says": ["3 Invoice"]}
MORE = b"invoice_id,customer_id,amount,paid,status\nI4,C1,5,0,open\n"


@pytest.fixture
def clock(w):  # noqa: F811
    """Time passes for the rounds only, so that nobody is signed out."""
    def later(**by):
        with w.dg.rt.engine.begin() as conn:
            row = conn.execute(sa.select(R)).one()
            conn.execute(R.update().values({k: T.aware(t) - timedelta(**by) for k in ("next_at", "lease_until") if (t := getattr(row, k))}
                                           or {"every": row.every}))
    return later


def _new(w, **body):  # noqa: F811
    return w.call("POST", "checked-questions", body)["id"]


def _every(w, every, status=200, client=None):  # noqa: F811
    return w.call("PUT", "question-schedule", {"every": every}, status, client)


def _round(w):  # noqa: F811
    return QR.ask_one_round(w.dg.rt.engine, w.dg.rt.settings)


def _notes(w, client=None):  # noqa: F811
    return [n for n in w.get("notices", client)["items"] if n.get("place") == "search"]


def _passed(w):  # noqa: F811
    return [x["last"] and x["last"]["passed"] for x in w.get("checked-questions")["items"]]


def test_a_broken_one_is_told_once_until_it_was_right_again(w, clock):  # noqa: F811
    cid = _new(w, **HOW_MANY)
    assert _round(w) is None, "nothing is asked before an owner chooses when"
    _every(w, "day")
    seen = w.get("checked-questions")
    assert seen["every"] == "day" and seen["asking"] and seen["last_at"] is None and _passed(w) == [None]
    assert _round(w) == w.ws and _round(w) is None
    seen = w.get("checked-questions")
    assert _passed(w) == [True] and seen["last_at"] and not seen["asking"] and not _notes(w)

    w.dg.upload(w.ws, [("more.csv", MORE)])
    clock(hours=23)
    assert _round(w) is None
    clock(hours=2)
    assert _round(w) == w.ws and _passed(w) == [False]
    note, = _notes(w)
    assert note["title"] == "A checked question has a wrong answer" and note["text"] == "“how many invoices”"
    assert not _notes(w, w.ed), "an editor is not told what owners check"
    clock(days=1)
    assert _round(w) == w.ws and _notes(w)[0]["count"] == 1

    # A new wording is judged anew, and so is one that was right in between.
    assert w.call("PUT", f"checked-questions/{cid}", {**HOW_MANY, "says": ["4 Invoice"]}) and _passed(w) == [None]
    clock(days=1)
    assert _round(w) and _passed(w) == [True] and _notes(w)[0]["count"] == 1
    w.call("PUT", f"checked-questions/{cid}", HOW_MANY)
    clock(days=1)
    assert _round(w) and _passed(w) == [False] and _notes(w)[0]["count"] == 2
    _every(w, None)
    clock(days=1)
    assert _round(w) is None and _passed(w) == [False]


def test_soon_after_new_data(w, clock):  # noqa: F811
    _new(w, **HOW_MANY)
    _every(w, "arrival")
    assert _round(w) == w.ws
    clock(days=2)
    assert _round(w) is None, "nothing new came"
    w.dg.upload(w.ws, [("more.csv", MORE)])
    assert _round(w) is None, "more files may follow"
    clock(minutes=2)
    assert _round(w) == w.ws and _passed(w) == [False] and len(_notes(w)) == 1


def test_a_file_that_comes_during_a_round_starts_another(w, clock, monkeypatch):  # noqa: F811
    _new(w, **HOW_MANY)
    _every(w, "arrival")
    tried = CQ.tried

    def slow(*a):
        with w.dg.rt.engine.begin() as conn:
            QR.wake(conn, w.ws)
        return tried(*a)
    monkeypatch.setattr(QR.CQ, "tried", slow)
    assert _round(w) == w.ws and _round(w) is None
    monkeypatch.setattr(QR.CQ, "tried", tried)
    clock(minutes=2)
    assert _round(w) == w.ws and _round(w) is None


def test_one_that_cannot_be_asked_is_not_called_wrong(w, clock, monkeypatch):  # noqa: F811
    for q in ("how many invoices", "invoices of C1", "still to pay"):
        _new(w, question=q, says=["nothing like it"])
    tried = CQ.tried

    def odd(conn, ws, settings, check, until):
        if "C1" in check.question:
            raise OutOfTime
        if "pay" in check.question:
            raise RuntimeError("secret words")
        return tried(conn, ws, settings, check, until)
    monkeypatch.setattr(QR.CQ, "tried", odd)
    _every(w, "hour")
    assert _round(w) == w.ws and _passed(w) == [False, None, None]
    assert _notes(w)[0]["text"] == "“how many invoices”"
    monkeypatch.setattr(QR.CQ, "tried", tried)
    clock(hours=1)
    assert _round(w) and _passed(w) == [False] * 3
    note, = _notes(w)
    assert note["title"] == "3 checked questions have a wrong answer" and note["count"] == 2
    monkeypatch.setattr(QR, "NAMED", 1)
    w.call("POST", "notices/read", {})
    _new(w, question="how many customers", says=["no"])
    clock(hours=1)
    assert _round(w) and [n["text"] for n in _notes(w) if not n["read"]] == ["“how many invoices”, and 3 more"]


def test_a_round_that_ends_early_goes_on_with_the_rest(w, clock, monkeypatch):  # noqa: F811
    for q in ("how many invoices", "invoices of C1"):
        _new(w, question=q, finds=["I1"])
    monkeypatch.setattr(QR, "ROUND_SECONDS", 0.0)
    times = iter([0.0, 0.0, 0.0, 1.0] * 2)
    monkeypatch.setattr(QR, "monotonic", lambda: next(times))
    _every(w, "hour")
    assert _round(w) and sum(x["last"] is not None for x in w.get("checked-questions")["items"]) == 1
    clock(hours=1)
    assert _round(w) and all(x["last"] for x in w.get("checked-questions")["items"])


def _short(monkeypatch, asks):
    """Rounds in which there is time for so many questions."""
    n = iter(range(10_000))
    monkeypatch.setattr(QR, "ROUND_SECONDS", asks * 2 - 0.5)  # the clock is read twice for each question
    monkeypatch.setattr(QR, "monotonic", lambda: float(next(n)))


def test_after_new_data_the_rest_is_asked_at_once(w, clock, monkeypatch):  # noqa: F811
    for q in ("how many invoices", "invoices of C1", "invoices of C2"):
        _new(w, question=q, finds=["I1"])
    _short(monkeypatch, 1)
    asked, tried = [], CQ.tried
    monkeypatch.setattr(QR.CQ, "tried", lambda *a: asked.append(a[3].question) or tried(*a))
    _every(w, "arrival")
    assert _round(w) and w.get("checked-questions")["asking"]
    assert _round(w) and _round(w) and _round(w) is None and len(set(asked)) == len(asked) == 3
    assert not w.get("checked-questions")["asking"]


def test_new_data_during_the_rest_asks_them_all(w, clock, monkeypatch):  # noqa: F811
    for q in ("how many invoices", "invoices of C1"):
        _new(w, question=q, finds=["I1"])
    _short(monkeypatch, 1)
    _every(w, "arrival")
    assert _round(w)
    with w.dg.rt.engine.begin() as conn:
        QR.wake(conn, w.ws)
    monkeypatch.setattr(QR, "ROUND_SECONDS", 1000.0)
    asked, tried = [], CQ.tried
    monkeypatch.setattr(QR.CQ, "tried", lambda *a: asked.append(a[3].question) or tried(*a))
    clock(minutes=2)
    assert _round(w) and len(asked) == 2 and _round(w) is None


def test_one_that_was_changed_meanwhile_is_not_told_as_another(w, clock, monkeypatch):  # noqa: F811
    _new(w, question="invoices of C1", finds=["never there"])
    _every(w, "hour")
    assert _round(w) and len(_notes(w)) == 1
    other = _new(w, question="how many invoices", finds=["nor this"])
    tried = CQ.tried

    def meanwhile(conn, ws, settings, check, *a):
        if check.question == "how many invoices":
            with w.dg.rt.engine.begin() as c2:
                c2.execute(CQ.C.update().where(CQ.C.c.question == check.question).values(question="how many invoices are there"))
        return tried(conn, ws, settings, check, *a)
    monkeypatch.setattr(QR.CQ, "tried", meanwhile)
    clock(hours=1)
    assert other and _round(w) and len(_notes(w)) == 1


def test_a_round_that_never_ended_is_asked_again(w, clock, monkeypatch):  # noqa: F811
    _new(w, **HOW_MANY)
    _every(w, "week")

    def dies(*_):
        raise SystemExit
    ask = QR._ask
    monkeypatch.setattr(QR, "_ask", dies)
    with pytest.raises(SystemExit):
        _round(w)
    monkeypatch.setattr(QR, "_ask", ask)
    assert w.get("checked-questions")["asking"] and _round(w) is None
    clock(minutes=11)
    assert _round(w) == w.ws and _round(w) is None and _passed(w) == [True]


def test_what_was_found_is_dropped_when_the_schedule_changed_meanwhile(w, monkeypatch):  # noqa: F811
    _new(w, question="how many invoices", says=["9"])
    _every(w, "day")
    ask = QR._ask

    def meanwhile(*a):
        _every(w, None)
        return ask(*a)
    monkeypatch.setattr(QR, "_ask", meanwhile)
    assert _round(w) == w.ws and not _notes(w) and _passed(w) == [None]
    assert not w.get("checked-questions")["asking"]


def test_only_owners_choose_and_the_answer_is_not_kept(w):  # noqa: F811
    _every(w, "day", 403, w.ed)
    _every(w, "minute", 422)
    _new(w, question="still to pay", says=["1"])
    _every(w, "day")
    _every(w, "hour")
    assert _round(w) == w.ws
    with w.dg.rt.engine.connect() as conn:
        row, = conn.execute(sa.select(T.question_rounds)).all()
    (found,) = row.found.values()
    assert set(found) == {"of", "passed", "at", "told"} and not says("370", row.found)
    said = [a for a in w.get("audit")["items"] if a["action"] == "checked_question.scheduled"]
    assert [a["detail"] for a in said] == [{"every": "hour"}, {"every": "day"}]


def test_a_deleted_workspace_is_not_asked(w):  # noqa: F811
    _new(w, **HOW_MANY)
    _every(w, "day")
    w.call("DELETE", "")
    assert _round(w) is None

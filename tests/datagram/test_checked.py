"""Checked questions: what an answer must say, find and never have, asked again on demand and before a change is approved."""
from __future__ import annotations

import pytest

from dragdata.datagram import checked as CQ
from dragdata.datagram import db as T

from .test_proposals import _ask, w  # noqa: F401

HOW_MANY = {"question": "how many invoices", "says": ["3 Invoice"]}


def _new(w, status=200, client=None, **over):  # noqa: F811
    return w.call("POST", "checked-questions", over, status, client)


def _again(w, cid):  # noqa: F811
    got = w.call("POST", f"checked-questions/{cid}/ask")
    assert got.pop("at")
    return got


def test_one_that_holds_and_one_that_does_not(w):  # noqa: F811
    good = _new(w, **HOW_MANY)["id"]
    assert _again(w, good) == {"passed": True, "answer": "3 Invoice object(s).", "problems": []}
    bad = _new(w, question="invoices of C1", says=["5 Invoice"], finds=["i1", "I3"], never=["I2"])["id"]
    got = _again(w, bad)
    assert not got["passed"] and got["problems"] == [
        "The answer does not say “5 Invoice”", "It does not find “I3”", "“I2” is in what it gives"]
    w.dg.upload(w.ws, [("more.csv", b"invoice_id,customer_id,amount,paid,status\nI4,C1,5,0,open\n")])
    assert _again(w, good)["problems"] == ["The answer does not say “3 Invoice”"]
    w.call("PUT", f"checked-questions/{good}", {**HOW_MANY, "says": ["4 invoice"]})
    assert _again(w, good)["passed"]
    assert [x["says"] for x in w.get("checked-questions")["items"]] == [["4 invoice"], ["5 Invoice"]]
    w.call("DELETE", f"checked-questions/{bad}")
    for method, path, body in (("DELETE", bad, None), ("PUT", bad, HOW_MANY), ("POST", f"{bad}/ask", None)):
        w.call(method, f"checked-questions/{path}", body, 404)


@pytest.mark.parametrize("answer, words, holds", [
    ("Total: 9,152,434 (INR)", "9152434", True), ("Total: 9152434", "9,152,434", True), ("It is 130", "30", False), ("It is 30.5", "30", False),
    ("It is 30.", "30", True), ("It is -30", "30", False), ("It is 5.30", "30", False), ("In PUNE  city", "pune city", True), ("Puneet", "Pune", False),
    ("paid (late)", "(late)", True), ("1,30", "30", False)])
def test_whole_words_and_numbers(answer, words, holds):
    assert CQ._says(answer, words) is holds


def test_what_is_hidden_is_proven_to_stay_hidden(w):  # noqa: F811
    w.call("PUT", "measures", {**w.due, "conditions": [{"property": "status", "op": "eq", "value": "paid"}]})
    asked = {"question": "still to pay", "never": ["200"]}
    agent, owner = _new(w, **asked)["id"], _new(w, **asked, asked_as="owner")["id"]
    assert not _again(w, agent)["passed"], "an agent is told the amount"
    w.call("PUT", f"ontology/types/{w.inv}/visibility", {"property": "amount", "visible_to": "editor"})
    assert _again(w, agent)["passed"] and not _again(w, owner)["passed"]
    texts = list(CQ._texts({"id": "obj_1", "object_ids": ["obj_2"], "source": "obj_3", "paid": 7, "nodes": [{"title": "A  B"}]}))
    assert texts == ["paid", "7", "nodes", "title", "a b"]


def test_only_owners_and_only_with_something_to_check(w, monkeypatch):  # noqa: F811
    cid = _new(w, **HOW_MANY)["id"]
    for method, path, body in (("GET", "", None), ("POST", "", HOW_MANY), ("PUT", f"/{cid}", HOW_MANY), ("DELETE", f"/{cid}", None), ("POST", f"/{cid}/ask", None)):
        w.call(method, "checked-questions" + path, body, 403, w.ed)
    for over in ({}, {"says": ["  "]}, {"says": [""]}, {"question": "  ", "says": ["x"]}, {"says": ["x"], "asked_as": "viewer"}):
        _new(w, 422, **{"question": "how many invoices", **over})
    monkeypatch.setattr(CQ, "MAX_PER_WORKSPACE", 1)
    assert "Delete one" in _new(w, 409, **HOW_MANY)["detail"]
    said = [a for a in w.get("audit")["items"] if a["action"].startswith("checked_question")]
    assert len(said) == 1 and said[0]["detail"] == {}


def test_an_owner_sees_which_answers_a_change_would_break(w, monkeypatch):  # noqa: F811
    _new(w, question="still to pay", says=["370"])
    _new(w, **HOW_MANY)
    _new(w, question="still to pay", says=["170"])
    rid = _ask(w, "PUT", "measures", {**w.due, "conditions": [{"property": "status", "op": "eq", "value": "open"}]})["review_id"]
    seen = w.get(f"reviews/{rid}/effect")["questions"]
    assert (seen["of"], seen["tried"]) == (3, 3) and [(x["before"], x["after"]) for x in seen["items"]] == [(True, False), (False, True)]
    broken = seen["items"][0]
    assert broken["problems"] == ["The answer does not say “370”"] and "370" in broken["answer_before"] and "170" in broken["answer"]
    assert w.get(f"reviews/{rid}/effect", w.ed)["questions"] is None, "an editor is not shown what owners expect"
    monkeypatch.setattr(CQ, "SECONDS", 0)
    assert w.get(f"reviews/{rid}/effect")["questions"]["tried"] == 1
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.checked_questions.delete())
    _new(w, question="zzzz " * 90, says=["x"])
    assert w.get(f"reviews/{rid}/effect")["questions"] == {"of": 1, "tried": 0, "items": []}, "one long question is given up too"
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.checked_questions.delete())
    assert w.get(f"reviews/{rid}/effect")["questions"] is None

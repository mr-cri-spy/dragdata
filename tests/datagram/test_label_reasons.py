"""Labels that open only to someone who said why, and only for some hours."""
from __future__ import annotations

from datetime import timedelta

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T
from dragdata.datagram import labels
from dragdata.datagram.visibility import View

from .test_label_files import LETTER, PAY, _tells, s  # noqa: F401

WHY = "Checking the March salaries"


@pytest.fixture
def asks(s):  # noqa: F811
    s.load(("pay.csv", PAY), ("letter.pdf", LETTER))
    s.before, s.theirs = _tells(s, s.c), _tells(s, s.viewer)
    s.lid = s.label(people=[s.person("viewer@example.com")], reason_hours=2)["id"]
    s.open = lambda client=None, reason=WHY, status=200: s.call("POST", f"labels/{s.lid}/open", {"reason": reason}, status, client)
    s.mine = lambda client=None: s.get("labels/mine", client)["items"]
    return s


def test_nobody_sees_it_before_they_say_why(asks):
    s = asks  # noqa: F811
    assert _tells(s, s.viewer) == [] and _tells(s, s.c) == []  # the owner is asked too
    assert [(m["name"], m["hours"], m["open_until"]) for m in s.mine(s.viewer)] == [("Board only", 2, None)]
    assert "Say why" in s.call("GET", f"files/{s.fid('pay.csv')}/download", status=403)["detail"]
    s.open(s.viewer)
    assert _tells(s, s.viewer) == s.theirs
    assert s.mine(s.viewer)[0]["open_until"] and _tells(s, s.c) == []  # a reason opens it for the one who gave it
    s.open()
    assert _tells(s, s.c) == s.before
    s.call("GET", f"files/{s.fid('pay.csv')}/download")


def test_it_closes_after_its_hours_or_at_once(asks):
    s = asks  # noqa: F811
    s.open()
    assert _tells(s, s.c)
    s.call("POST", f"labels/{s.lid}/close")
    assert _tells(s, s.c) == [] and s.mine()[0]["open_until"] is None
    s.open()
    with s.dg.rt.engine.begin() as conn:
        conn.execute(T.label_openings.update().values(until=T.now() - timedelta(seconds=1)))
    assert _tells(s, s.c) == []


def test_only_someone_who_may_see_it_is_asked(asks):
    s = asks  # noqa: F811
    s.label(lid=s.lid)  # the viewer no longer holds it, and the hours stay
    assert s.mine(s.viewer) == [] and s.mine()[0]["hours"] == 2
    s.open(s.viewer, status=404)
    s.label(lid=s.lid, keepers=[s.me])  # an owner who looks after it and does not hold it
    assert s.mine() == []
    s.open(status=404)
    s.label(lid=s.lid, people=[s.me])
    s.open(reason="  hm  ", status=422)
    s.open(reason="x" * 501, status=422)
    s.open()
    assert _tells(s, s.c)


def test_losing_the_label_closes_it_although_the_hours_run(asks):
    s = asks  # noqa: F811
    s.open(s.viewer)
    assert _tells(s, s.viewer)
    s.label(lid=s.lid)
    assert _tells(s, s.viewer) == []


def test_reasons_are_read_by_those_who_change_the_label(asks):
    s = asks  # noqa: F811
    s.open(s.viewer, reason="  Checking   the March salaries ")
    item = s.get("labels")["items"][0]
    assert item["reason_hours"] == 2 and [(r["email"], r["reason"]) for r in item["reasons"]] == [("viewer@example.com", WHY)]
    log = s.get("audit")["items"]
    assert any(e["action"] == "label.opened" for e in log) and WHY not in str(log)
    other = s.member("second@example.com", "owner")
    s.label(lid=s.lid, keepers=[s.me])
    assert s.get("labels", other)["items"][0]["reasons"] == [] and s.get("labels")["items"][0]["reasons"]


def test_switching_it_off_and_deleting_it(asks):
    s = asks  # noqa: F811
    s.open()
    s.label(lid=s.lid, people=[s.person("viewer@example.com")], reason_hours=0)
    assert s.mine() == s.mine(s.viewer) == [] and _tells(s, s.c) == s.before and _tells(s, s.viewer)
    s.label(lid=s.lid, reason_hours=25, status=422)
    s.label(lid=s.lid, reason_hours=1)
    s.call("DELETE", f"labels/{s.lid}")
    with s.dg.rt.engine.connect() as conn:
        assert not conn.execute(sa.select(T.label_openings)).all() and not conn.execute(sa.select(T.label_asks)).all()


def test_someone_who_leaves_and_comes_back_is_asked_again(asks):
    s = asks  # noqa: F811
    s.open(s.viewer)
    with s.dg.rt.engine.begin() as conn:
        uid = s.person("viewer@example.com")
        labels.leave(conn, s.ws, uid)
        conn.execute(T.label_people.insert().values(label_id=s.lid, user_id=uid))
    assert _tells(s, s.viewer) == []


def test_without_a_person_nobody_can_say_why(asks):
    s = asks  # noqa: F811
    s.open()
    with s.dg.rt.engine.connect() as conn:
        assert View.load(conn, s.ws, "owner", None).files and not View.load(conn, s.ws, "owner", s.me).files


def test_a_reason_of_someone_who_was_just_taken_out_opens_nothing(asks):
    s = asks  # noqa: F811
    uid = s.person("viewer@example.com")
    s.call("DELETE", f"members/{uid}")
    with s.dg.rt.engine.begin() as conn, pytest.raises(LookupError):
        labels.say_why(conn, s.ws, uid, "viewer", s.lid, WHY)


def test_one_busy_label_does_not_push_out_the_reasons_of_another(asks):
    other = asks.label(files=("orders.csv",), name="Orders", people=[asks.me], reason_hours=2)["id"]
    asks.call("POST", f"labels/{other}/open", {"reason": "An old but only reason"})
    now = T.now()
    with asks.dg.rt.engine.begin() as conn:
        conn.execute(T.label_openings.insert(), [{"id": f"op_{i:04}", "label_id": asks.lid, "user_id": asks.me, "reason": f"Reason number {i}",
                                                 "opened_at": now + timedelta(seconds=i), "until": now} for i in range(1, 511)])
    shown = {i["id"]: i for i in asks.get("labels")["items"]}
    assert "An old but only reason" in str(shown[other])
    assert "Reason number 510" in str(shown[asks.lid]) and str(shown[asks.lid]).count("Reason number") == 20

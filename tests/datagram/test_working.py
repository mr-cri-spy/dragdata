"""Kinds of work: someone chooses one, and only the labels that it leaves open stay open to them."""
from __future__ import annotations

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T
from dragdata.datagram import labels, working

from .test_folders import _meanwhile
from .test_label_files import LETTER, OTHER, PAY, _tells, s  # noqa: F401

OUT, CHOOSE = "not belong to the work", "Choose what you work on"


@pytest.fixture
def w(s):  # noqa: F811
    s.load(("pay.csv", PAY), ("letter.pdf", LETTER), ("desk.csv", OTHER))
    s.vid = s.person("viewer@example.com")
    s.pay = s.label(("pay.csv",), people=[s.vid], name="Payroll")["id"]
    s.legal = s.label(("letter.pdf",), people=[s.vid], name="Legal")["id"]
    s.all, s.owner_all = _tells(s, s.viewer), _tells(s, s.c)

    def work(name="Audit", opens=(), wid=None, status=200, client=None):
        return s.call("PUT", "work", {"id": wid, "name": name, "labels": list(opens)}, status, client).get("id")
    s.work = work
    s.choose = lambda wid, client=None, status=200: s.call("POST", "work/choose", {"id": wid}, status, client)
    s.mine = lambda client=None: s.get("work/mine", client)
    s.rule = lambda must, status=200: s.call("PUT", "work/rule", {"must": must}, status)
    s.file = lambda name, status, client=None: s.call("GET", f"files/{s.fid(name)}/download", status=status, client=client)
    return s


def test_only_what_the_work_leaves_open_is_seen(w):
    audit, screen = w.work("Audit", [w.pay]), w.work("Sharing my screen")
    w.choose(audit, w.viewer)
    w.file("pay.csv", 200, w.viewer)
    assert OUT in w.file("letter.pdf", 403, w.viewer)["detail"]
    assert _tells(w, w.c) == w.owner_all  # it is one person's choice
    w.choose(screen, w.viewer)
    assert _tells(w, w.viewer) == []
    w.choose(screen)
    assert _tells(w, w.c) == []  # an owner's too
    w.choose(None)
    w.choose(None, w.viewer)
    assert _tells(w, w.c) == w.owner_all and _tells(w, w.viewer) == w.all


def test_a_work_gives_no_label(w):
    audit = w.work("Audit", [w.pay])
    w.choose(audit, w.viewer)
    w.label(("pay.csv",), lid=w.pay, name="Payroll")  # taken from the viewer while they work
    w.file("pay.csv", 403, w.viewer)
    assert w.mine(w.viewer)["items"] == [] and w.mine()["items"][0]["name"] == "Audit"
    w.choose(None, w.viewer)
    assert "label that you do not hold" in w.choose(audit, w.viewer, 404)["detail"]
    assert w.choose("wrk_none", w.viewer, 404)["detail"] == w.choose(audit, w.viewer, 404)["detail"]


def test_a_change_of_the_work_counts_at_once_and_its_end_opens_nothing(w):
    audit = w.work("Audit", [w.pay])
    w.choose(audit, w.viewer)
    w.work("Audit", [w.legal], audit)
    w.file("pay.csv", 403, w.viewer)
    w.file("letter.pdf", 200, w.viewer)
    w.call("DELETE", f"work/{audit}")
    assert _tells(w, w.viewer) == []
    assert w.mine(w.viewer)["asked"] and w.mine(w.viewer)["name"] is None
    w.choose(None, w.viewer)
    assert _tells(w, w.viewer) == w.all


def test_an_owner_can_ask_everyone_to_choose(w):
    assert "Make a kind of work first" in w.rule("members", 422)["detail"]
    audit = w.work("Audit", [w.pay])
    w.rule("members")
    assert _tells(w, w.viewer) == [] and _tells(w, w.c) == w.owner_all
    assert CHOOSE in w.file("pay.csv", 403, w.viewer)["detail"]
    assert w.mine(w.viewer)["asked"] and not w.mine(w.viewer)["may_see_all"] and not w.mine()["asked"]
    w.choose(None, w.viewer, 422)
    w.choose(audit, w.viewer)
    w.file("pay.csv", 200, w.viewer)
    w.rule("everyone")
    assert _tells(w, w.c) == [] and w.mine()["asked"]
    assert "the last to choose from" in w.call("DELETE", f"work/{audit}", status=422)["detail"]
    w.rule("nobody")
    assert _tells(w, w.c) == w.owner_all
    w.call("DELETE", f"work/{audit}")


def test_someone_with_no_label_is_not_asked(w):
    w.label(("pay.csv",), lid=w.pay, name="Payroll")
    w.label(("letter.pdf",), lid=w.legal, name="Legal")
    w.work("Audit", [w.pay])
    w.rule("everyone")
    assert not w.mine(w.viewer)["asked"] and "role" not in w.mine(w.viewer)
    assert OUT not in w.file("pay.csv", 403, w.viewer)["detail"] and CHOOSE not in w.file("pay.csv", 403, w.viewer)["detail"]


def test_the_way_back_is_open_when_everything_is_closed(w):
    w.label((), name="All of it", types=["*"], people=[w.vid])
    screen = w.work("Sharing my screen")
    for client in (w.viewer, None):
        w.choose(screen, client)
        assert not w.call("GET", "objects", client=client)["items"]
        assert OUT in w.call("GET", "files", status=403, client=client)["detail"]
        assert w.mine(client)["name"] == "Sharing my screen"
        w.choose(None, client)
        assert w.call("GET", "objects", client=client)["items"]


def test_a_reason_is_only_asked_for_what_belongs_to_the_work(w):
    w.label(("pay.csv",), lid=w.pay, name="Payroll", people=[w.vid], reason_hours=2)
    screen, audit = w.work("Sharing my screen"), w.work("Audit", [w.pay])
    w.choose(screen, w.viewer)
    assert w.get("labels/mine", w.viewer)["items"] == []
    w.call("POST", f"labels/{w.pay}/open", {"reason": "Checking the salaries"}, 404, w.viewer)
    w.choose(audit, w.viewer)
    assert [x["name"] for x in w.get("labels/mine", w.viewer)["items"]] == ["Payroll"]
    assert "Say why" in w.file("pay.csv", 403, w.viewer)["detail"]
    w.call("POST", f"labels/{w.pay}/open", {"reason": "Checking the salaries"}, client=w.viewer)
    w.file("pay.csv", 200, w.viewer)
    w.choose(screen, w.viewer)
    w.file("pay.csv", 403, w.viewer)  # although its hours run


def test_only_those_who_look_after_a_label_leave_it_open_in_a_work(w):
    other = w.member("other@example.com", "owner")
    oid = w.person("other@example.com")
    w.label(("pay.csv",), lid=w.pay, name="Payroll", people=[w.vid], keepers=[oid])
    assert "Only the people who look after Payroll" in w.call("PUT", "work", {"name": "Audit", "labels": [w.pay]}, 403)["detail"]
    audit = w.work("Audit", [w.pay], client=other)
    assert w.mine()["items"] == []  # this owner does not hold it
    w.work("Year-end audit", [w.pay], audit)  # it was open there already
    w.work("Year-end audit", [], audit)       # and closing it further is anyone's
    w.work("Year-end audit", [w.pay], audit, status=403)
    w.work("Year-end audit", [w.pay], audit, client=other)
    # Choosing it takes holding the label, and who holds this one is not for every owner.
    w.choose(audit, w.viewer)
    seen = lambda client: [x for x in w.get("audit?limit=200", client)["items"] if x["action"] == "work.chosen"]  # noqa: E731
    assert not seen(None) and len(seen(w.viewer)) == 1 == len(seen(other)) and "keepers" not in seen(other)[0]["detail"]


def test_what_is_refused(w):
    audit = w.work("Audit", [w.pay])
    w.work("AUDIT ", status=422)
    w.work("  ", status=422)
    w.work("X", ["lab_none"], status=404)
    w.work("X", wid="wrk_none", status=404)
    w.call("DELETE", "work/wrk_none", status=404)
    w.call("PUT", "work/rule", {"must": "some"}, 422)
    for method, path, body in (("GET", "work", None), ("PUT", "work", {"name": "X"}), ("PUT", "work/rule", {"must": "nobody"}), ("DELETE", f"work/{audit}", None)):
        w.call(method, path, body, 403, w.viewer)


def test_nothing_stays_behind(w):
    audit = w.work("Audit", [w.pay, w.legal])
    w.choose(audit, w.viewer)
    w.call("DELETE", f"labels/{w.legal}")
    assert [x["name"] for x in w.get("work")["items"][0]["labels"]] == ["Payroll"]
    w.call("DELETE", f"members/{w.vid}")
    with w.dg.rt.engine.connect() as conn:
        assert not conn.execute(sa.select(T.work_choices)).all()
        assert working.left_open(conn, w.ws, None, "viewer") is None and labels.unseen(conn, w.ws, None)  # an agent sees nothing labelled


def test_a_work_that_now_needs_another_label_is_not_named(w):
    audit = w.work("Audit", [w.pay])
    w.choose(audit, w.viewer)
    other = w.label(("desk.csv",), name="Board")["id"]
    w.work("Merger", [w.pay, other], audit)
    mine = w.mine(w.viewer)
    assert (mine["items"], mine["name"], mine["asked"]) == ([], None, True)
    assert w.mine()["items"][0]["name"] == "Merger"


def test_changes_at_the_same_moment_wait_for_each_other(w):
    audit = w.work("Audit", [w.pay])
    went = _meanwhile(w, lambda c: working.delete(c, w.ws, audit), lambda c: working.ask(c, w.ws, "members"))
    assert "Make a kind of work first" in str(went[0])
    # Another owner comes to look after the label while this one leaves it open in a work.
    w.member("two@example.com", "owner")
    other = w.person("two@example.com")
    went = _meanwhile(w, lambda c: labels.save(c, w.ws, w.pay, "Payroll", [], [], [], w.me, kept_by=[other]),
                      lambda c: working.save(c, w.ws, None, "Year end", [w.pay], w.me))
    assert isinstance(went[0], PermissionError) and w.get("work")["items"] == []


def test_who_was_taken_out_chooses_nothing(w):
    audit, m = w.work("Audit", [w.pay]), T.memberships.c

    def out(c):
        c.execute(T.memberships.delete().where(m.workspace_id == w.ws, m.user_id == w.vid))
        labels.leave(c, w.ws, w.vid)
    went = _meanwhile(w, out, lambda c: working.choose(c, w.ws, w.vid, "viewer", audit, {w.pay}))
    assert isinstance(went[0], LookupError) and w.dg.count(T.work_choices) == 0

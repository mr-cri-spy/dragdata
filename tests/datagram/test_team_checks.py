"""Conditions of an action on the team that the person who asks is in."""
from __future__ import annotations

import pytest

from dragdata.datagram import conditions as C

from . import test_folder_actions as actions
from .test_folders import _folder

s, t, a = actions.s, actions.t, actions.a


def _in(*folders, op="in"):
    return {"person": "team", "op": op, "value": list(folders)}


@pytest.fixture
def accounts(a):
    """A folder, and an action that only its team may use."""
    top = _folder(a, "Accounts")
    a.action("move", checks=[{**_in(top), "message": "Only Accounts can do this"}])
    return top


def test_only_the_team_may(a, accounts):
    assert "Only Accounts can do this" in a.run("move", a.editor, 409)["detail"]
    a.team(accounts, "editor")
    a.run("move", a.editor)
    a.run("move", status=409)  # an owner who is not in it
    a.team(accounts)
    a.run("move", a.editor, 409)


def test_the_team_of_a_folder_is_that_of_those_inside_it(a):
    top = _folder(a, "Accounts")
    below = _folder(a, "Payables", top)
    a.action("below", checks=[{**_in(below), "message": "Not yours"}])
    a.action("top", checks=[{**_in(top), "message": "Not yours"}])
    a.team(top, "editor")
    a.run("below", a.editor)
    a.run("top", a.editor)
    a.team(top)
    a.team(below, "editor")
    a.run("below", a.editor)
    a.run("top", a.editor, 409)


def test_with_an_alternative_and_as_what_is_asked(a, accounts):
    a.action("move", checks=[{"parameter": "note", "op": "eq", "value": "south", "either": [_in(accounts)], "message": "Only south"}],
             parameters=[{"name": "note", "type": "text"}, {"name": "why", "type": "text", "asked_if": [_in(accounts, op="not_in")]}],
             edits=[{"op": "set_property", "property": "zone", "parameter": "note"}, {"op": "set_property", "property": "reason", "parameter": "why"}])
    assert "why" in a.run("move", a.editor, 422)["detail"]
    a.team(accounts, "editor")
    a.run("move", a.editor)


def test_approval_looks_at_the_team_again(a, accounts):
    a.action("move", requires_approval=True, checks=[{**_in(accounts), "message": "Only Accounts can do this"}])
    a.team(accounts, "editor")
    decide = lambda run, status=200: a.call("POST", f"reviews/{run['review_task_id']}/resolve", {"decision": "approve"}, status)  # noqa: E731
    first, second = a.run("move", a.editor), a.run("move", a.editor, key="C2")
    decide(first)
    a.team(accounts)
    assert "Only Accounts" in str(decide(second, 409))


def test_a_folder_that_is_asked_about_stays(a, accounts):
    assert "move" in a.call("DELETE", f"folders/{accounts}", status=422)["detail"]
    said = a.call("DELETE", f"folders/{accounts}", status=422, client=a.editor)["detail"]
    assert "team of this folder" in said and "move" not in said
    a.action("move")
    a.call("DELETE", f"folders/{accounts}")
    assert "does not exist" in str(a.action("move", status=422, checks=[{**_in(accounts), "message": "Gone"}]))


@pytest.mark.parametrize("wrong", [{"op": "eq", "value": "fdr_1"}, {"op": "in", "value": []}, {"op": "in", "value": [1]}, {"op": "in", "with_parameter": "note"}, {"op": "is_set"}])
def test_it_takes_a_list_of_folders(wrong):
    with pytest.raises(ValueError):
        C.Condition(person="team", **wrong)


def test_nothing_holds_for_an_agent_or_a_folder_that_is_gone():
    for op in ("in", "not_in"):
        c = C.Condition(**_in("fdr_1", op=op))
        assert not c.holds({}, {}, {}) and not c.holds({}, {}, {"email": "a@b.c", "role": "owner", "team": {"fdr_2": True}})
    some = C.Condition(**_in("fdr_1", "fdr_2"))
    assert some.holds({}, {}, {"team": {"fdr_1": False, "fdr_2": True}}) and not some.holds({}, {}, {"team": {"fdr_1": False, "fdr_2": False}})


def test_an_agent_is_not_told_which_team():
    said = C.in_words(_in("fdr_1"), {})
    assert "team" in said and "fdr_1" not in said

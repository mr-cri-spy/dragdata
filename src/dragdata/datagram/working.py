"""Kinds of work, such as "Year-end audit", each with the security labels that stay open during it.

An owner makes them. Someone who chooses one sees what they saw before without a label, and of the labels they hold only what the work
leaves open. So a salary does not get into a customer report by accident, and nobody shows protected data while sharing a screen.
A choice only ever closes. It gives nobody a label, and someone can choose only a work whose labels they may all open.

The choice belongs to the person in a workspace, not to one browser: every page, download and program that acts for them follows it
until they choose again. An owner can say that people **must choose**. Until they do, every label is closed to them.

A work that is deleted while somebody is in it leaves every label closed to them, not open, since what they had chosen was to see less.
"""
from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import db as T

W, OPEN, NOW, RULE = T.works.c, T.work_labels.c, T.work_choices.c, T.work_rules.c
MOST = 50
MUST = ("nobody", "members", "everyone")  # who has to choose. "members" are all but owners
CHOOSE = "Choose what you work on, at the top of the page, before you see a part of this"
OUTSIDE = "This may not belong to the work you chose. You can choose another at the top of the page"


def must(conn: Connection, ws: str) -> str:
    return conn.execute(sa.select(RULE.must).where(RULE.workspace_id == ws)).scalar() or "nobody"


def _has_to(rule: str, role: str) -> bool:
    return rule == "everyone" or (rule == "members" and role != "owner")


def chosen(conn: Connection, ws: str, user_id: str | None) -> str | None:
    return conn.execute(sa.select(NOW.work_id).where(NOW.workspace_id == ws, NOW.user_id == user_id)).scalar() if user_id else None


def left_open(conn: Connection, ws: str, user_id: str | None, role: str) -> set[str] | None:
    """The labels that the work of this person leaves open, or None when nothing narrows them."""
    if user_id is None:
        return None  # an agent, which holds no label anyway
    if (wid := chosen(conn, ws, user_id)) is None:
        return set() if _has_to(must(conn, ws), role) else None
    return set(conn.execute(sa.select(OPEN.label_id).join(T.works, W.id == OPEN.work_id).where(W.workspace_id == ws, W.id == wid)).scalars())


def _with_labels(conn: Connection, ws: str) -> list[dict]:
    inside: dict[str, list[dict]] = {}
    lab = T.labels.c
    for wid, lid, name in conn.execute(sa.select(OPEN.work_id, lab.id, lab.name).join(T.labels, lab.id == OPEN.label_id).where(
            lab.workspace_id == ws).order_by(lab.name)):
        inside.setdefault(wid, []).append({"id": lid, "name": name})
    return [{"id": w.id, "name": w.name, "labels": inside.get(w.id, [])} for w in conn.execute(
        sa.select(W.id, W.name).where(W.workspace_id == ws).order_by(W.name))]


def mine(conn: Connection, ws: str, user_id: str, role: str, may: set[str]) -> dict:
    """What someone can choose from, given the labels they ``may`` open. A work that they lack a label for is not named to them."""
    items = [w for w in _with_labels(conn, ws) if {x["id"] for x in w["labels"]} <= may]
    now, has_to = chosen(conn, ws, user_id), _has_to(must(conn, ws), role)
    known = next((w["name"] for w in items if w["id"] == now), None)  # another name may have been given to it since
    return {"items": items, "chosen": now, "name": known, "may_see_all": not has_to,
            "asked": bool(may) and ((now is None and has_to) or (now is not None and known is None))}


def choose(conn: Connection, ws: str, user_id: str, role: str, wid: str | None, may: set[str]) -> str | None:
    """Start a work, or with None go back to everything. Returns its name."""
    m = T.memberships.c  # held, so that taking them out of the workspace waits for this and then ends it
    if not T.hold(conn, T.memberships, m.workspace_id == ws, m.user_id == user_id):
        raise LookupError("You are no longer in this workspace")
    name = None
    if wid is None:
        if _has_to(must(conn, ws), role):
            raise ValueError("An owner asks everyone to choose what they work on")
    else:
        # A work that needs a label they lack is not told apart from one that does not exist.
        name = next((w["name"] for w in mine(conn, ws, user_id, role, may)["items"] if w["id"] == wid), None)
        if name is None:
            raise LookupError("That kind of work does not exist, or needs a label that you do not hold")
    leave(conn, ws, user_id)
    if wid is not None:
        conn.execute(T.work_choices.insert().values(workspace_id=ws, user_id=user_id, work_id=wid, chosen_at=T.now()))
    return name


def leave(conn: Connection, ws: str, user_id: str) -> None:
    conn.execute(T.work_choices.delete().where(NOW.workspace_id == ws, NOW.user_id == user_id))


# --------------------------------------------------------------------------- for owners
def listed(conn: Connection, ws: str) -> dict:
    return {"items": _with_labels(conn, ws), "must": must(conn, ws)}


def _alone(conn: Connection, ws: str) -> None:
    """One change to the kinds of work of a workspace at a time, so that a rule never outlives the last of them."""
    T.hold(conn, T.workspaces, T.workspaces.c.id == ws)


def save(conn: Connection, ws: str, wid: str | None, name: str, opens: list[str], by: str) -> str:
    """Make or change one. Only those who look after a label decide in which work it stays open."""
    from .labels import of_others  # it builds on this module
    if not (name := " ".join(name.split())):
        raise ValueError("Give the work a name")
    _alone(conn, ws)
    known = {w["id"]: w for w in _with_labels(conn, ws)}
    if wid is not None and wid not in known:
        raise LookupError("That kind of work does not exist")
    if any(w["name"].casefold() == name.casefold() and w["id"] != wid for w in known.values()):
        raise ValueError(f"There is already a work called {name}")
    if wid is None and len(known) >= MOST:
        raise ValueError(f"A workspace can have {MOST} kinds of work")
    # Held, so that a label is not deleted between this and the change, and nobody else comes to look after it.
    labels = dict(conn.execute(sa.select(T.labels.c.id, T.labels.c.name).where(
        T.labels.c.workspace_id == ws, T.labels.c.id.in_(opens)).order_by(T.labels.c.id).with_for_update(read=True)).all())
    if set(opens) - labels.keys():
        raise LookupError("That label does not exist")
    before = {x["id"] for x in known[wid]["labels"]} if wid else set()
    if others := sorted(labels[x] for x in (set(opens) - before) & of_others(conn, ws, by)):
        raise PermissionError(f"Only the people who look after {' and '.join(others)} can leave it open during a work")
    if wid is None:
        conn.execute(T.works.insert().values(id=(wid := T.new_id("wrk")), workspace_id=ws, name=name, created_at=T.now()))
    else:
        conn.execute(T.works.update().where(W.id == wid).values(name=name))
        conn.execute(T.work_labels.delete().where(OPEN.work_id == wid))
    if labels:
        conn.execute(T.work_labels.insert(), [{"work_id": wid, "label_id": x} for x in sorted(labels)])
    return wid


def delete(conn: Connection, ws: str, wid: str) -> str:
    _alone(conn, ws)
    known = {w["id"]: w["name"] for w in _with_labels(conn, ws)}
    if wid not in known:
        raise LookupError("That kind of work does not exist")
    if len(known) == 1 and must(conn, ws) != "nobody":
        raise ValueError("People have to choose what they work on, and this is the last to choose from. Change that first")
    conn.execute(T.work_labels.delete().where(OPEN.work_id == wid))
    conn.execute(T.works.delete().where(W.id == wid))
    return known[wid]


def ask(conn: Connection, ws: str, rule: str) -> None:
    """Say who has to choose."""
    if rule not in MUST:
        raise ValueError("Choose who has to say what they work on")
    _alone(conn, ws)
    if rule != "nobody" and not _with_labels(conn, ws):
        raise ValueError("Make a kind of work first, or nobody could choose one")
    conn.execute(T.work_rules.delete().where(RULE.workspace_id == ws))
    conn.execute(T.work_rules.insert().values(workspace_id=ws, must=rule))

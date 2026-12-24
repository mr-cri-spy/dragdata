"""Groups of limited members, such as the sales team in Pune, who all see the same objects and numbers.

A group is written out to each of its members, in the same rows that hold the limit of one member. Every check
of what someone may see therefore stays in one place, and a member who leaves a group, or whose group is
deleted, keeps the limit they had. Nobody ever sees more because a group went away.
"""
from __future__ import annotations

from collections import defaultdict

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import db as T
from . import measures as M
from . import row_limits as R

GR = T.member_groups.c
IN = T.group_members.c


def _apply(conn: Connection, ws: str, sees: list[dict], measures: list[str], user_ids: list[str]) -> None:
    for uid in user_ids:
        R.save(conn, ws, uid, sees)
        M.give(conn, ws, uid, measures)


def save(conn: Connection, ws: str, gid: str | None, name: str, sees: list[dict], measures: list[str],
         members: list[str]) -> str:
    """Create a group, or change it for everyone in it. Someone in another group moves to this one."""
    if gid and conn.execute(sa.select(GR.id).where(GR.workspace_id == ws, GR.id == gid)).scalar() is None:
        raise LookupError("That group does not exist")
    if any(r.id != gid and r.name.casefold() == name.casefold() for r in conn.execute(
            sa.select(GR.id, GR.name).where(GR.workspace_id == ws))):
        raise ValueError(f"There is already a group named {name}")
    R.check(conn, ws, sees)
    ids = M.may_give(conn, ws, measures)
    values = {"name": name, "sees": sees, "measures": ids}
    if gid:
        conn.execute(T.member_groups.update().where(GR.id == gid).values(**values))
    else:
        gid = T.new_id("gp")
        conn.execute(T.member_groups.insert().values(id=gid, workspace_id=ws, created_at=T.now(), **values))
    members = list(dict.fromkeys(members))
    _apply(conn, ws, sees, ids, members)
    conn.execute(T.group_members.delete().where(IN.workspace_id == ws, sa.or_(IN.group_id == gid, IN.user_id.in_(members))))
    if members:
        conn.execute(T.group_members.insert(), [{"workspace_id": ws, "user_id": u, "group_id": gid} for u in members])
    return gid


def join(conn: Connection, ws: str, gid: str, user_id: str) -> None:
    g = conn.execute(sa.select(T.member_groups).where(GR.workspace_id == ws, GR.id == gid)).first()
    if g is None:
        raise LookupError("That group does not exist")
    have = set(conn.execute(sa.select(T.measures.c.id).where(T.measures.c.workspace_id == ws)).scalars())
    _apply(conn, ws, g.sees, [m for m in g.measures if m in have], [user_id])
    leave(conn, ws, user_id)
    conn.execute(T.group_members.insert().values(workspace_id=ws, user_id=user_id, group_id=gid))


def leave(conn: Connection, ws: str, user_id: str) -> None:
    """Their limit stays as it is."""
    conn.execute(T.group_members.delete().where(IN.workspace_id == ws, IN.user_id == user_id))


def delete(conn: Connection, ws: str, gid: str) -> str | None:
    """The deleted group's name. Its members keep their limits."""
    name = conn.execute(sa.select(GR.name).where(GR.workspace_id == ws, GR.id == gid)).scalar()
    conn.execute(T.group_members.delete().where(IN.workspace_id == ws, IN.group_id == gid))
    conn.execute(T.member_groups.delete().where(GR.workspace_id == ws, GR.id == gid))
    return name


def of_members(conn: Connection, ws: str) -> dict[str, dict]:
    """The group of each person who is in one."""
    return {r.user_id: {"id": r.id, "name": r.name} for r in conn.execute(sa.select(IN.user_id, GR.id, GR.name).select_from(
        T.group_members.join(T.member_groups, GR.id == IN.group_id)).where(IN.workspace_id == ws))}


def listed(conn: Connection, ws: str) -> list[dict]:
    m = T.memberships.c
    people = defaultdict(list)
    for gid, uid in conn.execute(sa.select(IN.group_id, IN.user_id).select_from(T.group_members.join(
            T.memberships, sa.and_(m.workspace_id == IN.workspace_id, m.user_id == IN.user_id))).where(
            IN.workspace_id == ws, m.role != "owner")):
        people[gid].append(uid)
    names = dict(conn.execute(sa.select(T.measures.c.id, T.measures.c.name).where(T.measures.c.workspace_id == ws)).all())
    return [{"id": g.id, "name": g.name, "sees": g.sees, "measures": [names[i] for i in g.measures if i in names],
             "members": people[g.id]} for g in conn.execute(sa.select(T.member_groups).where(GR.workspace_id == ws).order_by(GR.name))]

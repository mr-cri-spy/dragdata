"""Folders for the files, dashboards, kinds of records and metrics of a workspace, which a security label can cover as a whole.

What lies in a folder is a file's **name**, as with a label on a file: every version of it is then in the same place, and the next one is
covered before it is read. The tables that DataGram pulls or makes have such a name as well. A name is in one folder at most.

A label on a folder covers the files in it and in the folders inside it. So putting a file in, taking it out, or moving a folder can
show or close values, and where a label comes or goes only those may do it who can change that label. There is one exception:
anybody who may upload can add a file with a new name to a folder that has a label, because that shows nothing.

A dashboard, a kind of record, a metric or rule, and an action lie in a folder by their id. A label then covers the kind with all its records,
and hides the dashboard, metric or action altogether.

A folder can have a **team**, which owners choose. Its people may change all of these and upload the files in the folder and in those
inside it, also when they can only read the rest of the workspace. With ``only_team`` nobody else but an owner may. A team gives no
right to see anything: labels, hidden properties and limits are decided elsewhere, as for everybody. An action says what other people
may do to the records, so there the team only asks, and an owner decides. See ``proposals``.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable
from itertools import islice

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import db as T
from .conditions import teams

F, IN, ON = T.folders.c, T.folder_names.c, T.label_folders.c
WHO, CLOSED = T.folder_people.c, T.folders_closed.c
BY_ID = (T.folder_boards, T.folder_types, T.folder_measures, T.folder_actions)  # what lies in a folder by its id, which is the first column of each
NOT_YOURS = "Only the team of that folder and the owners can change what is in it"
MOST, DEEPEST = 500, 8


def inside(conn: Connection, ws: str) -> dict[str, set[str]]:
    """Each folder with itself and every folder below it."""
    parents = {i: p for i, p in conn.execute(sa.select(F.id, F.parent_id).where(F.workspace_id == ws))}
    out: dict[str, set[str]] = {i: set() for i in parents}
    for i in parents:
        for up in _path(parents, i):
            out[up].add(i)
    return out


def _path(parents: dict[str, str | None], fid: str | None) -> list[str]:
    """The folder and those around it, from the inside out."""
    out: list[str] = []
    while fid in parents and fid not in out:
        out.append(fid)
        fid = parents[fid]
    return out


def labelled(conn: Connection, ws: str) -> dict[str, set[str]]:
    """The names of the files that each label covers through a folder, without regard to capitals."""
    chosen = conn.execute(sa.select(ON.label_id, ON.folder_id).join(T.folders, F.id == ON.folder_id).where(F.workspace_id == ws)).all()
    if not chosen:
        return {}
    below, names = inside(conn, ws), defaultdict(set)
    for fid, name in conn.execute(sa.select(IN.folder_id, IN.name).where(IN.workspace_id == ws)):
        names[fid].add(name)
    out: dict[str, set[str]] = defaultdict(set)
    for lid, fid in chosen:
        out[lid] |= {n for f in below[fid] for n in names[f]}
    return dict(out)


def _parents(conn: Connection, ws: str) -> dict[str, str | None]:
    return {i: p for i, p in conn.execute(sa.select(F.id, F.parent_id).where(F.workspace_id == ws))}


def labels_at(conn: Connection, ws: str, fid: str | None) -> set[str]:
    """The labels that cover what is in this folder."""
    return set() if fid is None else set(conn.execute(sa.select(ON.label_id).where(ON.folder_id.in_(_path(_parents(conn, ws), fid)))).scalars())


def labelled_in(conn: Connection, ws: str, table: sa.Table) -> dict[str, set[str]]:
    """The ids of what each label covers of one of ``BY_ID``."""
    out: dict[str, set[str]] = defaultdict(set)
    at = within(conn, ws, table).items()
    on = conn.execute(sa.select(ON.folder_id, ON.label_id).join(T.folders, F.id == ON.folder_id).where(F.workspace_id == ws)).all() if at else ()
    below = inside(conn, ws) if on else {}
    for fid, lid in on:
        out[lid] |= {b for b, f in at if f in below[fid]}
    return dict(out)


# --------------------------------------------------------------------------- who may change what is in it
class Rights:
    """What one person may change in which folder. Read once for a whole list."""

    def __init__(self, conn: Connection, ws: str, by: str, role: str):
        self.role, self.parents = role, _parents(conn, ws)
        self.closed = set(conn.execute(sa.select(CLOSED.folder_id).join(T.folders, F.id == CLOSED.folder_id).where(F.workspace_id == ws)).scalars())
        self.team = set(conn.execute(sa.select(WHO.folder_id).join(T.folders, F.id == WHO.folder_id).where(F.workspace_id == ws, WHO.user_id == by)).scalars())

    def may(self, fid: str | None) -> bool:
        """Whether they may change what is in this folder, or what is in none."""
        if self.role == "owner":
            return True
        path = set(_path(self.parents, fid))
        return bool(path & self.team) or self.role == "editor" and not path & self.closed

    def in_team(self, fid: str | None) -> bool:
        """Whether they are in the team of this folder, or of one around it."""
        return bool(set(_path(self.parents, fid)) & self.team)


def may(conn: Connection, ws: str, fid: str | None, by: str, role: str) -> bool:
    return role == "owner" or Rights(conn, ws, by, role).may(fid)


def _need(conn: Connection, ws: str, fid: str | None, by: str, role: str) -> None:
    if not may(conn, ws, fid, by, role):
        raise PermissionError(NOT_YOURS if fid else "This needs the editor role")


def teams_of(conn: Connection, ws: str, by: str) -> dict[str, bool]:
    """For every folder, whether this person is in its team, or in the team of one around it. Being an owner does not count."""
    parents = _parents(conn, ws)
    mine = set(conn.execute(sa.select(WHO.folder_id).join(T.folders, F.id == WHO.folder_id).where(F.workspace_id == ws, WHO.user_id == by)).scalars())
    return {fid: bool(mine.intersection(_path(parents, fid))) for fid in parents}


def in_a_team(conn: Connection, ws: str, by: str) -> bool:
    return conn.execute(sa.select(WHO.folder_id).join(T.folders, F.id == WHO.folder_id).where(F.workspace_id == ws, WHO.user_id == by).limit(1)).first() is not None


def _around(conn: Connection, ws: str, fid: str | None) -> tuple[set[str], bool]:
    """Who is in a team there, and whether nobody else may change it."""
    path = _path(_parents(conn, ws), fid)
    return (set(conn.execute(sa.select(WHO.user_id).where(WHO.folder_id.in_(path))).scalars()),
            conn.execute(sa.select(CLOSED.folder_id).where(CLOSED.folder_id.in_(path)).limit(1)).first() is not None)


def _same_people(conn: Connection, ws: str, role: str, a: str | None, b: str | None) -> None:
    if role != "owner" and _around(conn, ws, a) != _around(conn, ws, b):
        raise PermissionError("That changes who may work on what is in the folder. Only an owner can do it")


def set_team(conn: Connection, ws: str, fid: str, people: Iterable[str], only_team: bool) -> str:
    """Who may change what is in the folder. The caller is an owner. Returns its name."""
    in_turn(conn, ws)
    stays(conn, ws, fid)
    m, wanted = T.memberships.c, sorted(set(people))
    here = set(conn.execute(sa.select(m.user_id).where(m.workspace_id == ws, m.user_id.in_(wanted)).with_for_update(read=True)).scalars())
    if set(wanted) - here:
        raise LookupError("Somebody in that list is not a member here")
    conn.execute(T.folder_people.delete().where(WHO.folder_id == fid))
    conn.execute(T.folders_closed.delete().where(CLOSED.folder_id == fid))
    if wanted:
        conn.execute(T.folder_people.insert(), [{"folder_id": fid, "user_id": u} for u in wanted])
    if only_team:
        conn.execute(T.folders_closed.insert().values(folder_id=fid))
    return conn.execute(sa.select(F.name).where(F.id == fid)).scalar_one()


def leave(conn: Connection, ws: str, by: str) -> None:
    """Somebody is taken out of the workspace. Coming back does not bring them back into a team."""
    conn.execute(T.folder_people.delete().where(WHO.user_id == by, WHO.folder_id.in_(sa.select(F.id).where(F.workspace_id == ws))))


def _may(conn: Connection, ws: str, by: str, role: str, before: set[str], after: set[str]) -> set[str]:
    """The labels that come or go. Raises ``PermissionError`` if this person cannot decide that."""
    from .labels import may_change  # it builds on this module
    other = before ^ after
    if other and role != "owner":
        raise PermissionError("A security label covers that folder. Only an owner can take files in or out of it")
    for lid in sorted(other):
        may_change(conn, ws, lid, by)
    return other


def stays(conn: Connection, ws: str, fid: str | None, going: bool = False) -> None:
    """The folder stays until the end of the transaction, or nobody puts a label on it while it is ``going``."""
    if fid is not None and conn.execute(sa.select(F.id).where(F.workspace_id == ws, F.id == fid).with_for_update(read=not going)).first() is None:
        raise LookupError("That folder does not exist")


def in_turn(conn: Connection, ws: str) -> None:
    """One change at a time, so that no folder ends up inside itself and no label is missed. A label that is saved waits here too,
    before it locks anything else."""
    T.hold(conn, T.workspaces, T.workspaces.c.id == ws)


def place(conn: Connection, ws: str, filename: str) -> str | None:
    return conn.execute(sa.select(IN.folder_id).where(IN.workspace_id == ws, IN.name == filename.casefold())).scalar()


def places(conn: Connection, ws: str) -> dict[str, str]:
    """The folder of each name, without regard to capitals."""
    return {n: f for n, f in conn.execute(sa.select(IN.name, IN.folder_id).where(IN.workspace_id == ws))}


def save(conn: Connection, ws: str, fid: str | None, name: str, parent: str | None, by: str, role: str) -> tuple[str, set[str]]:
    """Make a folder, or rename or move one. Returns its id, and the labels that now cover something else."""
    in_turn(conn, ws)
    if not (name := " ".join(name.split())) or "/" in name:
        raise ValueError("Give the folder a name without a slash")
    stays(conn, ws, fid)
    stays(conn, ws, parent)
    all_ = conn.execute(sa.select(F.id, F.name, F.parent_id).where(F.workspace_id == ws)).all()
    if any(r.id != fid and r.parent_id == parent and r.name.casefold() == name.casefold() for r in all_):
        raise ValueError(f"There is already a folder named {name} there")
    parents, below = {r.id: r.parent_id for r in all_}, inside(conn, ws)
    if fid is not None and parent in below[fid]:
        raise ValueError("A folder cannot be inside itself")
    height = max((len(_path(parents, i)) for i in below[fid]), default=0) - len(_path(parents, fid)) if fid else 0
    if len(_path(parents, parent)) + 1 + height > DEEPEST:
        raise ValueError(f"Folders can be {DEEPEST} deep at most")
    _need(conn, ws, parent, by, role)
    if fid is None:
        if len(all_) >= MOST:
            raise ValueError(f"A workspace can have {MOST} folders at most")
        fid = T.new_id("fdr")
        conn.execute(T.folders.insert().values(id=fid, workspace_id=ws, name=name, parent_id=parent, created_at=T.now()))
        return fid, set()  # it is empty
    _need(conn, ws, fid, by, role)
    _same_people(conn, ws, role, parents[fid], parent)
    own = set(conn.execute(sa.select(ON.label_id).where(ON.folder_id == fid)).scalars())  # they go with it
    touched = _may(conn, ws, by, role, labels_at(conn, ws, parents[fid]) | own, labels_at(conn, ws, parent) | own)
    conn.execute(T.folders.update().where(F.id == fid).values(name=name, parent_id=parent))
    return fid, touched


def delete(conn: Connection, ws: str, fid: str, by: str, role: str) -> tuple[str, set[str]]:
    """What is in it goes to the folder around it. Returns its name, and the labels that covered it."""
    in_turn(conn, ws)
    stays(conn, ws, fid, going=True)
    name, parent = conn.execute(sa.select(F.name, F.parent_id).where(F.id == fid)).one()
    _need(conn, ws, fid, by, role)
    _same_people(conn, ws, role, fid, parent)
    asks = sorted(title for title, d in conn.execute(sa.select(T.action_types.c.title, T.action_types.c.definition).where(
        T.action_types.c.workspace_id == ws, T.action_types.c.status == "active")) if fid in teams(d))
    if asks:
        raise ValueError(f"{'An action asks' if len(asks) == 1 else f'{len(asks)} actions ask'} who is in the team of this folder"
                         + (f": {', '.join(asks[:3])}" if role == "owner" else "") + ". An owner can change that first")
    touched = _may(conn, ws, by, role, labels_at(conn, ws, fid), labels_at(conn, ws, parent))
    moving = {n.casefold() for n in conn.execute(sa.select(F.name).where(F.parent_id == fid)).scalars()}
    there = {n.casefold() for n in conn.execute(sa.select(F.name).where(
        F.workspace_id == ws, F.id != fid, F.parent_id == parent if parent else F.parent_id.is_(None))).scalars()}
    if both := sorted(moving & there):
        raise ValueError(f"There are two folders named {both[0]} then. Rename one of them first")
    conn.execute(T.folders.update().where(F.parent_id == fid).values(parent_id=parent))
    if parent:
        conn.execute(T.folder_names.update().where(IN.folder_id == fid).values(folder_id=parent))
        for table in BY_ID:
            conn.execute(table.update().where(table.c.folder_id == fid).values(folder_id=parent))
    else:
        conn.execute(T.folder_names.delete().where(IN.folder_id == fid))
        for table in BY_ID:
            conn.execute(table.delete().where(table.c.folder_id == fid))
    conn.execute(T.label_folders.delete().where(ON.folder_id == fid))
    conn.execute(T.folder_people.delete().where(WHO.folder_id == fid))
    conn.execute(T.folders_closed.delete().where(CLOSED.folder_id == fid))
    conn.execute(T.folders.delete().where(F.id == fid))
    return name, touched


def put(conn: Connection, ws: str, filenames: Iterable[str], fid: str | None, by: str, role: str) -> set[str]:
    """Move files, or take them out with None. Returns the labels that now cover something else."""
    in_turn(conn, ws)
    stays(conn, ws, fid)
    _need(conn, ws, fid, by, role)
    after, touched = labels_at(conn, ws, fid), set()
    names = {n.casefold(): n for n in filenames}
    for key, name in sorted(names.items()):
        was = place(conn, ws, key)
        _need(conn, ws, was, by, role)
        touched |= _may(conn, ws, by, role, labels_at(conn, ws, was), after)
        _set(conn, ws, name, fid)
    return touched


def _set(conn: Connection, ws: str, name: str, fid: str | None) -> None:
    conn.execute(T.folder_names.delete().where(IN.workspace_id == ws, IN.name == name.casefold()))
    if fid is not None:
        conn.execute(T.folder_names.insert().values(workspace_id=ws, name=name.casefold(), folder_id=fid))


def within(conn: Connection, ws: str, table: sa.Table) -> dict[str, str]:
    """The folder of each thing that is in one, for one of ``BY_ID``."""
    thing, at = _which(table), table.c.folder_id
    return {x: f for x, f in conn.execute(sa.select(thing, at).join(T.folders, F.id == at).where(F.workspace_id == ws))}


def _which(table: sa.Table) -> sa.ColumnElement[str]:
    return next(iter(table.primary_key))


def boards(conn: Connection, ws: str) -> dict[str, str]:
    """The folder of each dashboard that is in one."""
    return within(conn, ws, T.folder_boards)


def decides(conn: Connection, ws: str) -> bool:
    """Whether who may change something depends here on the folder it is in, and not on the role alone."""
    return any(conn.execute(sa.select(c).join(T.folders, F.id == c).where(F.workspace_id == ws).limit(1)).first() for c in (WHO.folder_id, CLOSED.folder_id))


def made_in(conn: Connection, table: sa.Table, thing: str, fid: str) -> None:
    """Something new is made in this folder. The caller has seen to it that the person may do that, and that the folder stays."""
    conn.execute(table.insert().values({_which(table): thing, table.c.folder_id: fid}))


def put_in(conn: Connection, ws: str, table: sa.Table, thing: str, fid: str | None, by: str, role: str) -> set[str]:
    """Move one thing of ``BY_ID``, or take it out with None. Returns the labels that now cover something else."""
    in_turn(conn, ws)
    stays(conn, ws, fid)
    was = within(conn, ws, table).get(thing)
    for at in (was, fid):
        _need(conn, ws, at, by, role)
    touched = _may(conn, ws, by, role, labels_at(conn, ws, was), labels_at(conn, ws, fid))
    conn.execute(table.delete().where(_which(table) == thing))
    if fid is not None:
        made_in(conn, table, thing, fid)
    return touched


def uploaded(conn: Connection, ws: str, name: str, fid: str, by: str, role: str) -> set[str]:
    """A file is uploaded to a folder. One with a new name may go anywhere, and an earlier one is moved as in ``put``."""
    in_turn(conn, ws)
    stays(conn, ws, fid)
    _need(conn, ws, fid, by, role)
    known = place(conn, ws, name)
    f = T.files.c  # also a deleted one, whose values the records still have
    if known is None and name.casefold() not in {n.casefold() for n in conn.execute(sa.select(f.filename).where(f.workspace_id == ws).distinct()).scalars()}:
        _set(conn, ws, name, fid)
        return set()
    _need(conn, ws, known, by, role)
    return set() if known == fid else put(conn, ws, [name], fid, by, role)


def choose(conn: Connection, ws: str, lid: str, chosen: list[str]) -> None:
    """The folders that a label covers from now on. The caller has taken its turn."""
    for fid in sorted(set(chosen)):
        stays(conn, ws, fid)
    conn.execute(T.label_folders.delete().where(ON.label_id == lid))
    if chosen:
        conn.execute(T.label_folders.insert(), [{"label_id": lid, "folder_id": f} for f in sorted(set(chosen))])


def files_in(conn: Connection, ws: str, fid: str, most: int) -> list[str]:
    """The ids of the newest files in a folder and in those inside it. Raises ``LookupError`` if there is no such folder."""
    if (ids := inside(conn, ws).get(fid)) is None:
        raise LookupError("That folder does not exist")
    names, f = {n for n, at in places(conn, ws).items() if at in ids}, T.files.c
    # Compared here and not in the database, which does not know every capital letter.
    found = (i for i, n in conn.execute(sa.select(f.id, f.filename).where(f.workspace_id == ws, f.deleted_at.is_(None)).order_by(
        f.created_at.desc())) if n.casefold() in names) if names else ()
    return list(islice(found, most))


def listed(conn: Connection, ws: str, by: str, role: str) -> list[dict]:
    """The folders with the names of the labels on them, for the tree on the page, how many files lie directly in each, and whether
    this person may change what is in it. Owners also read who is in the team."""
    f, at = T.files.c, places(conn, ws)
    names = {n.casefold() for n in conn.execute(sa.select(f.filename).where(f.workspace_id == ws, f.deleted_at.is_(None)).distinct()).scalars()} if at else set()
    many = Counter(fid for n, fid in at.items() if n in names)
    on = defaultdict(list)
    for fid, name in conn.execute(sa.select(ON.folder_id, T.labels.c.name).join(T.labels, T.labels.c.id == ON.label_id).where(
            T.labels.c.workspace_id == ws).order_by(T.labels.c.name)):
        on[fid].append(name)
    rights, team = Rights(conn, ws, by, role), defaultdict(list)
    if role == "owner":
        for fid, uid in conn.execute(sa.select(WHO.folder_id, WHO.user_id).join(T.folders, F.id == WHO.folder_id).where(F.workspace_id == ws).order_by(WHO.user_id)):
            team[fid].append(uid)
    return [{"id": r.id, "name": r.name, "parent_id": r.parent_id, "labels": on[r.id], "files": many[r.id], "may_change": rights.may(r.id),
             "in_team": rights.in_team(r.id), "only_team": r.id in rights.closed, **({"people": team[r.id]} if role == "owner" else {})} for r in conn.execute(
        sa.select(F.id, F.name, F.parent_id).where(F.workspace_id == ws).order_by(F.name))]

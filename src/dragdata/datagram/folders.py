"""Folders for the files of a workspace, which a security label can cover as a whole.

What lies in a folder is a file's **name**, as with a label on a file: every version of it is then in the same place, and the next one is
covered before it is read. The tables that DataGram pulls or makes have such a name as well. A name is in one folder at most.

A label on a folder covers the files in it and in the folders inside it. So putting a file in, taking it out, or moving a folder can
show or close values, and where a label comes or goes only those may do it who can change that label. There is one exception:
anybody who may upload can add a file with a new name to a folder that has a label, because that shows nothing.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable
from itertools import islice

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import db as T

F, IN, ON = T.folders.c, T.folder_names.c, T.label_folders.c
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


def _labels_at(conn: Connection, ws: str, fid: str | None) -> set[str]:
    """The labels that cover what is in this folder."""
    if fid is None:
        return set()
    parents = {i: p for i, p in conn.execute(sa.select(F.id, F.parent_id).where(F.workspace_id == ws))}
    return set(conn.execute(sa.select(ON.label_id).where(ON.folder_id.in_(_path(parents, fid)))).scalars())


def _may(conn: Connection, ws: str, by: str, role: str, before: set[str], after: set[str]) -> set[str]:
    """The labels that come or go. Raises ``PermissionError`` if this person cannot decide that."""
    from .labels import may_change  # it builds on this module
    other = before ^ after
    if other and role != "owner":
        raise PermissionError("A security label covers that folder. Only an owner can take files in or out of it")
    for lid in sorted(other):
        may_change(conn, ws, lid, by)
    return other


def _here(conn: Connection, ws: str, fid: str | None, going: bool = False) -> None:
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
    _here(conn, ws, fid)
    _here(conn, ws, parent)
    all_ = conn.execute(sa.select(F.id, F.name, F.parent_id).where(F.workspace_id == ws)).all()
    if any(r.id != fid and r.parent_id == parent and r.name.casefold() == name.casefold() for r in all_):
        raise ValueError(f"There is already a folder named {name} there")
    parents, below = {r.id: r.parent_id for r in all_}, inside(conn, ws)
    if fid is not None and parent in below[fid]:
        raise ValueError("A folder cannot be inside itself")
    height = max((len(_path(parents, i)) for i in below[fid]), default=0) - len(_path(parents, fid)) if fid else 0
    if len(_path(parents, parent)) + 1 + height > DEEPEST:
        raise ValueError(f"Folders can be {DEEPEST} deep at most")
    if fid is None:
        if len(all_) >= MOST:
            raise ValueError(f"A workspace can have {MOST} folders at most")
        fid = T.new_id("fdr")
        conn.execute(T.folders.insert().values(id=fid, workspace_id=ws, name=name, parent_id=parent, created_at=T.now()))
        return fid, set()  # it is empty
    own = set(conn.execute(sa.select(ON.label_id).where(ON.folder_id == fid)).scalars())  # they go with it
    touched = _may(conn, ws, by, role, _labels_at(conn, ws, parents[fid]) | own, _labels_at(conn, ws, parent) | own)
    conn.execute(T.folders.update().where(F.id == fid).values(name=name, parent_id=parent))
    return fid, touched


def delete(conn: Connection, ws: str, fid: str, by: str, role: str) -> tuple[str, set[str]]:
    """What is in it goes to the folder around it. Returns its name, and the labels that covered it."""
    in_turn(conn, ws)
    _here(conn, ws, fid, going=True)
    name, parent = conn.execute(sa.select(F.name, F.parent_id).where(F.id == fid)).one()
    touched = _may(conn, ws, by, role, _labels_at(conn, ws, fid), _labels_at(conn, ws, parent))
    moving = {n.casefold() for n in conn.execute(sa.select(F.name).where(F.parent_id == fid)).scalars()}
    there = {n.casefold() for n in conn.execute(sa.select(F.name).where(
        F.workspace_id == ws, F.id != fid, F.parent_id == parent if parent else F.parent_id.is_(None))).scalars()}
    if both := sorted(moving & there):
        raise ValueError(f"There are two folders named {both[0]} then. Rename one of them first")
    conn.execute(T.folders.update().where(F.parent_id == fid).values(parent_id=parent))
    if parent:
        conn.execute(T.folder_names.update().where(IN.folder_id == fid).values(folder_id=parent))
    else:
        conn.execute(T.folder_names.delete().where(IN.folder_id == fid))
    conn.execute(T.label_folders.delete().where(ON.folder_id == fid))
    conn.execute(T.folders.delete().where(F.id == fid))
    return name, touched


def put(conn: Connection, ws: str, filenames: Iterable[str], fid: str | None, by: str, role: str) -> set[str]:
    """Move files, or take them out with None. Returns the labels that now cover something else."""
    in_turn(conn, ws)
    _here(conn, ws, fid)
    after, touched = _labels_at(conn, ws, fid), set()
    names = {n.casefold(): n for n in filenames}
    for key, name in sorted(names.items()):
        touched |= _may(conn, ws, by, role, _labels_at(conn, ws, place(conn, ws, key)), after)
        _set(conn, ws, name, fid)
    return touched


def _set(conn: Connection, ws: str, name: str, fid: str | None) -> None:
    conn.execute(T.folder_names.delete().where(IN.workspace_id == ws, IN.name == name.casefold()))
    if fid is not None:
        conn.execute(T.folder_names.insert().values(workspace_id=ws, name=name.casefold(), folder_id=fid))


def uploaded(conn: Connection, ws: str, name: str, fid: str, by: str, role: str) -> set[str]:
    """A file is uploaded to a folder. One with a new name may go anywhere, and an earlier one is moved as in ``put``."""
    in_turn(conn, ws)
    _here(conn, ws, fid)
    known = place(conn, ws, name)
    f = T.files.c  # also a deleted one, whose values the records still have
    if known is None and name.casefold() not in {n.casefold() for n in conn.execute(sa.select(f.filename).where(f.workspace_id == ws).distinct()).scalars()}:
        _set(conn, ws, name, fid)
        return set()
    return set() if known == fid else put(conn, ws, [name], fid, by, role)


def choose(conn: Connection, ws: str, lid: str, chosen: list[str]) -> None:
    """The folders that a label covers from now on. The caller has taken its turn."""
    for fid in sorted(set(chosen)):
        _here(conn, ws, fid)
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


def listed(conn: Connection, ws: str) -> list[dict]:
    """The folders with the names of the labels on them, for the tree on the page, and how many files lie directly in each."""
    f, at = T.files.c, places(conn, ws)
    names = {n.casefold() for n in conn.execute(sa.select(f.filename).where(f.workspace_id == ws, f.deleted_at.is_(None)).distinct()).scalars()} if at else set()
    many = Counter(fid for n, fid in at.items() if n in names)
    on = defaultdict(list)
    for fid, name in conn.execute(sa.select(ON.folder_id, T.labels.c.name).join(T.labels, T.labels.c.id == ON.label_id).where(
            T.labels.c.workspace_id == ws).order_by(T.labels.c.name)):
        on[fid].append(name)
    return [{"id": r.id, "name": r.name, "parent_id": r.parent_id, "labels": on[r.id], "files": many[r.id]} for r in conn.execute(
        sa.select(F.id, F.name, F.parent_id).where(F.workspace_id == ws).order_by(F.name))]

"""Notes to people in the app: something waits for them, their request was decided, an action tells them something, or a
pull needs a look.

A note is kept with the change that caused it, in the same transaction. Whether its reader may see it is asked each time
they look, not when it is written, so hiding a property or taking a member out also hides the notes that would tell.
``note_emails`` can also send an email that says how many wait.
"""
from __future__ import annotations

import hashlib
import re
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import db as T
from . import lists
from .pipeline import jsonable
from .visibility import View

if TYPE_CHECKING:
    from .actions import ActionDefinition

LISTED = 50
LONGEST = 1_000
WAITS = "waiting:"  # how the subject of a note about requests to approve starts
FILES = "file:"  # and of one about an uploaded file
QUESTIONS = "questions"  # about checked questions whose answer is wrong
SLOT = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
ALWAYS = {"record", "by"}  # what a message can name besides the inputs and lookups of its action
N = T.notices


def unknown_slots(d: ActionDefinition) -> set[str]:
    """What the messages of an action name that it does not have."""
    known = ALWAYS | {p.name for p in d.parameters} | {k.name for k in d.lookups}
    return {s for n in d.notify for s in SLOT.findall(n.message)} - known


def _members(conn: Connection, ws: str) -> dict[str, tuple[str, str]]:
    """The email address and role of each member, by user id."""
    m, u = T.memberships.c, T.users.c
    return {r.id: (r.email, r.role) for r in conn.execute(sa.select(u.id, u.email, m.role).join(
        T.users, u.id == m.user_id).where(m.workspace_id == ws, u.is_active.is_(True)))}


def not_members(conn: Connection, ws: str, emails: set[str]) -> set[str]:
    return emails - {email.casefold() for email, _ in _members(conn, ws).values()}


def _add(conn: Connection, ws: str, to: set[str], about: str, title: str, text: str, run_id: str | None, object_id: str | None,
         source_id: str | None = None) -> None:
    """One unread note for each person and subject. The same thing again raises its count instead of filling the list."""
    if not to:
        return
    same = sa.and_(N.c.workspace_id == ws, N.c.about == about, N.c.read_at.is_(None), N.c.user_id.in_(to))
    seen = set(conn.execute(sa.select(N.c.user_id).where(same)).scalars())
    if seen:
        conn.execute(N.update().where(same).values(count=N.c.count + 1, created_at=T.now(), title=title[:400], text=text[:LONGEST],
                                                   run_id=run_id, object_id=object_id))
    if new := sorted(to - seen):
        conn.execute(N.insert(), [{"id": T.new_id("nt"), "workspace_id": ws, "user_id": uid, "about": about, "title": title[:400],
                                   "text": text[:LONGEST], "run_id": run_id, "object_id": object_id, "source_id": source_id, "count": 1,
                                   "created_at": T.now(), "read_at": None} for uid in new])


def _message(conn: Connection, ws: str, message: str, given: dict, record: str, by: str) -> str:
    ids = [v for v in lists.flat(given.values()) if isinstance(v, str) and v.startswith("obj_")]
    titles = {r.id: r.title for r in conn.execute(sa.select(T.objects.c.id, T.objects.c.title).where(
        T.objects.c.workspace_id == ws, T.objects.c.id.in_(ids)))} if ids else {}
    values = {**given, "record": record, "by": by}

    def fill(m: re.Match) -> str:
        v = values.get(m[1])
        if isinstance(v, list):
            return ", ".join(titles.get(str(x), str(x)) for x in v)
        return "–" if v in (None, "") else {True: "yes", False: "no"}[v] if isinstance(v, bool) else titles.get(str(v), str(v))
    return SLOT.sub(fill, message)


def applied(conn: Connection, ws: str, d: ActionDefinition, run: Any, given: dict, by: str, by_id: str | None) -> None:
    """Tell the people that the action names. ``given`` holds its inputs and what its lookups found."""
    if not d.notify:
        return
    members = _members(conn, ws)
    # As it is after the action, which may be the one that says whose record this is.
    row = conn.execute(sa.select(T.objects.c.title, T.objects.c.properties).where(T.objects.c.id == run["object_id"])).first()
    record, now = (row.title, row.properties or {}) if row else ("", {})
    from . import actions as AX  # it builds on this module
    key = run["idempotency_key"] or ""
    one = key.split(":")[1] if key.startswith(AX.MANY_KEY) else run["id"]  # one note for an action on many objects
    for i, n in enumerate(d.notify):
        to = {uid for uid, (email, role) in members.items() if (
            email.casefold() in n.members or uid != by_id and (role == "owner" and n.to in ("owners", "editors") or role == "editor" and n.to == "editors"))}
        if n.to == "submitted_by" and run["submitted_by_id"] in members:
            to.add(run["submitted_by_id"])
        if n.property:  # a value that is not the address of a member tells nobody
            named = str(now.get(n.property) or "").strip().casefold()
            to |= {uid for uid, (email, _) in members.items() if email.casefold() == named and uid != by_id}
        _add(conn, ws, to, f"action:{one}:{i}", d.title, _message(conn, ws, n.message, given, record, by), run["id"], run["object_id"])


def waiting(conn: Connection, ws: str, d: ActionDefinition, title: str, run_id: str, object_id: str | None, by: str, by_id: str | None) -> None:
    """Tell those who can approve a request that there is one."""
    can = {uid for uid, (_, role) in _members(conn, ws).items() if role == "owner" or role == d.required_role}
    _add(conn, ws, can - {by_id}, f"{WAITS}{d.name}", f"To approve: {title}", f"{by} asks for this.", run_id, object_id)


def decided(conn: Connection, ws: str, run: Any, title: str, approved: bool, by: str, by_id: str) -> None:
    """Tell the person who asked."""
    if run["submitted_by_id"] in (None, by_id) or run["submitted_by_id"] not in _members(conn, ws):
        return
    _add(conn, ws, {run["submitted_by_id"]}, f"decided:{run['review_task_id']}", f"{'Approved' if approved else 'Rejected'}: {title}",
         f"{by} {'approved' if approved else 'rejected'} your request.", run["id"], run["object_id"])


def pulled(conn: Connection, ws: str, source_id: str, name: str, status: str, message: str) -> None:
    """Tell the owners that a pull was held or failed, or that a check found something."""
    title = {"held": f"{name} was held", "failed": f"{name} could not be read"}.get(status, f"{name}: a check found something")
    _add(conn, ws, {uid for uid, (_, role) in _members(conn, ws).items() if role == "owner"}, f"source:{source_id}", title,
         message + (". The earlier data is still in use." if status == "held" else ""), None, None, source_id)


def _file_key(filename: str) -> str:
    """One subject for each name. A long one is told from others like it by its hash."""
    key = FILES + filename
    return key if len(key) <= 200 else FILES + hashlib.sha256(filename.encode()).hexdigest()


def file_checked(conn: Connection, ws: str, file: Any, message: str, held: bool) -> None:
    """Tell the owners, and the person who uploaded it, what the checks say of a file."""
    to = {uid for uid, (_, role) in _members(conn, ws).items() if role == "owner" or uid == file.uploaded_by and role == "editor"}
    _add(conn, ws, to, _file_key(file.filename), f"{file.filename} was held" if held else f"{file.filename}: a check found something",
         f"{message}.", None, None)


def questions_wrong(conn: Connection, ws: str, some: list[str], count: int) -> None:
    """Tell the owners which checked questions have a wrong answer now. What the answer should be is not repeated."""
    more = f", and {count - len(some)} more" if count > len(some) else ""
    _add(conn, ws, {uid for uid, (_, role) in _members(conn, ws).items() if role == "owner"}, QUESTIONS,
         "A checked question has a wrong answer" if count == 1 else f"{count} checked questions have a wrong answer",
         ", ".join(f"“{q}”" for q in some) + more, None, None)


def listed(conn: Connection, ws: str, view: View, user_id: str) -> dict:
    """The latest notes of one member that they may see, and how many of those are unread.

    A note about waiting requests says how many wait now, and is gone once none does."""
    from . import actions as AX  # it builds on this module
    rows = conn.execute(sa.select(N).where(N.c.workspace_id == ws, N.c.user_id == user_id).order_by(
        N.c.read_at.is_not(None), N.c.created_at.desc(), N.c.id).limit(LISTED)).mappings().all()
    runs = {r["id"]: r for r in AX.seen_runs(conn, ws, view, T.action_runs.c.id.in_({n["run_id"] for n in rows if n["run_id"]}))} if rows else {}
    r = T.action_runs.c
    left = {f"{WAITS}{x.action_name}": x.n for x in conn.execute(sa.select(
        r.action_name, sa.func.count(sa.distinct(r.review_task_id)).label("n")).where(
        r.workspace_id == ws, r.status == "waiting").group_by(r.action_name))}
    # Only owners see sources, so a note about one is gone for a person who is no longer an owner.
    s = T.data_sources.c
    role = _members(conn, ws).get(user_id, ("", ""))[1]
    owner = role == "owner"
    places = {x.id: "datasets" if x.config["kind"] == "tables" else "integrations" for x in conn.execute(
        sa.select(s.id, s.config).where(s.workspace_id == ws))} if owner and any(n["source_id"] for n in rows) else {}
    closed = {_file_key(x) for x in conn.execute(sa.select(T.files.c.filename).where(T.files.c.id.in_(view.files))).scalars()} if view.files else set()
    items = []
    for n in rows:
        about_file = n["about"].startswith(FILES) and role in ("owner", "editor")
        about_questions = owner and n["about"] == QUESTIONS
        if about_file or about_questions or n["source_id"] in places:
            # A check can repeat a value, and a label may keep this owner out of it.
            items.append({**{k: n[k] for k in ("id", "title", "text", "object_id", "created_at", "count")},
                          **({"text": ""} if (owner and view) or n["about"] in closed else {}), "read": n["read_at"] is not None, "waits": False, "status": "", "place": "uploads" if about_file else "search" if about_questions else places[n["source_id"]]})
            continue
        waits = n["about"].startswith(WAITS)
        if n["run_id"] in runs and (not waits or n["about"] in left):
            items.append({**{k: n[k] for k in ("id", "title", "text", "object_id", "created_at")}, "read": n["read_at"] is not None,
                          "waits": waits, "count": left[n["about"]] if waits else n["count"], "status": runs[n["run_id"]]["status"]})
    return {"items": jsonable(sorted(items, key=lambda n: n["created_at"], reverse=True)), "unread": sum(not n["read"] for n in items)}


def read(conn: Connection, ws: str, user_id: str, ids: list[str] | None) -> int:
    """Mark these notes, or all of them, as read."""
    q = N.update().where(N.c.workspace_id == ws, N.c.user_id == user_id, N.c.read_at.is_(None))
    return conn.execute((q if ids is None else q.where(N.c.id.in_(ids))).values(read_at=T.now())).rowcount

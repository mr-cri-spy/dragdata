"""Web pages of a customer's own where members sign in with their DataGram account, such as a page for the sales team.

A program on a server has a token that sees what the token sees (``programs.py``). A page in a browser cannot keep one: whoever
opens the page could read it. So nothing secret is in the page. It sends the person to DataGram, which asks them, and gets a session
that is theirs: it reads what they may see, and an action is theirs too.

* **An owner registers the page**: its name, the addresses that people come back to, and the types, actions, functions and
  metrics that it may use. It never gets more than that, and never more than the person has.
* **The person decides each time**, on DataGram's own page, about what they were shown: if an owner changes the page in between, they are
  asked again. PKCE with S256 is required, and a code works once, within two minutes.
* **A session ends** after ``SESSION_HOURS``, when the person says so, changes their password or leaves the workspace, and when an
  owner changes or closes the page. Refresh tokens are replaced at each use, and one that comes back later ends the session.
* **Browsers are told which sites may ask** (``OtherSites``): only those of registered pages, only ``/api/dg/v1`` and the token
  address, and never with the cookie of DataGram itself.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import urllib.parse
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from typing import Annotated, Any

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.engine import Connection, Engine
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import db as T
from .agent_access import Chosen
from .auth import SESSION_HOURS, require_csrf, require_role, token_digest, user_from_request
from .oauth import ACCESS_SECONDS, GRACE, AskBody, OAuthError, _redirect, check_shape
from .pipeline import jsonable
from .runtime import Runtime

PREFIX, SESSION = "wpg_", "pgs_"  # ids of pages and of sessions
ACCESS, REFRESH = "dgpa_", "dgpr_"
MAX_PAGES = 20
PATHS = ("/api/dg/v1/", "/api/dg/oauth/token")
P, S, K = T.own_pages, T.page_sessions, T.page_tokens


class PageBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=60, pattern=r"^[\w .:@/-]*\w[\w .:@/-]*$")
    returns: list[Annotated[str, Field(min_length=1, max_length=500)]] = Field(min_length=1, max_length=10)
    only: Chosen


# --------------------------------------------------------------------------- where a page is
def origin_of(url: str) -> str:
    """The site of an address as a browser says it in ``Origin``: without the port if it is the usual one."""
    u = urllib.parse.urlsplit(url)
    host = f"[{u.hostname}]" if ":" in (u.hostname or "") else u.hostname
    usual = {"https": 443, "http": 80}.get(u.scheme)
    return f"{u.scheme}://{host}" + (f":{u.port}" if u.port and u.port != usual else "")


def known_origin(engine: Engine, origin: str) -> bool:
    """Whether a registered page is there. What it may read is still decided by its token."""
    w = T.workspaces.c
    with engine.connect() as conn:
        rows = conn.execute(sa.select(P.c.returns).join(T.workspaces, w.id == P.c.workspace_id).where(P.c.closed_at.is_(None), w.deleted_at.is_(None))).scalars()
        return any(origin_of(url) == origin for returns in rows for url in returns)


class OtherSites:
    """Answers a browser that asks whether a page of another site may call. ASGI, because it must also mark refusals."""

    def __init__(self, app: ASGIApp, engine: Engine):
        self.app, self.engine = app, engine

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith(PATHS):
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        origin = headers.get("origin")
        if origin is None or not await run_in_threadpool(known_origin, self.engine, origin):
            return await self.app(scope, receive, send)
        if scope["method"] == "OPTIONS" and "access-control-request-method" in headers:
            return await Response(status_code=204, headers={
                "access-control-allow-origin": origin, "vary": "Origin", "access-control-allow-methods": "GET, POST",
                "access-control-allow-headers": "authorization, content-type", "access-control-max-age": "600"})(scope, receive, send)

        async def marked(message: Message) -> None:
            if message["type"] == "http.response.start":
                out = MutableHeaders(scope=message)
                out["access-control-allow-origin"] = origin
                out.add_vary_header("Origin")
            await send(message)
        await self.app(scope, receive, marked)


# --------------------------------------------------------------------------- signing in
def _live(conn: Connection, page_id: str) -> dict | None:
    w = T.workspaces.c
    row = conn.execute(sa.select(P, w.name.label("workspace")).join(T.workspaces, w.id == P.c.workspace_id).where(
        P.c.id == page_id, P.c.closed_at.is_(None), w.deleted_at.is_(None))).mappings().first()
    return dict(row) if row else None


def hold(conn: Connection, page_id: str, user_id: str) -> None:
    """Until this transaction ends, the page and the person's place in its workspace stay as they are, so whoever changes one of them
    then finds, and ends, what is made here. A person is locked before a page, and a page before a member and a code."""
    ws, m = conn.execute(sa.select(P.c.workspace_id).where(P.c.id == page_id).with_for_update(read=True)).scalar(), T.memberships.c
    conn.execute(sa.select(m.role).where(m.workspace_id == ws, m.user_id == user_id).with_for_update(read=True)).first()


def mark(page: dict) -> str:
    """What a person says yes to, in short: another name, address or part of the workspace gives another mark."""
    return hashlib.sha256(json.dumps([page["name"], page["returns"], page["chosen"]], sort_keys=True).encode()).hexdigest()


def asked(conn: Connection, a: AskBody, user: dict) -> dict:
    """The page that sent this person here. Somebody who is not a member learns nothing about it."""
    page, m = _live(conn, a.client_id), T.memberships.c
    if page is None or conn.execute(sa.select(m.role).where(m.workspace_id == page["workspace_id"], m.user_id == user["id"])).first() is None:
        raise OAuthError("invalid_client", "This page is not known, or it belongs to a workspace that you are not a member of")
    # The whole address, also for one on this computer: a page knows where it is.
    if a.redirect_uri not in page["returns"]:
        raise OAuthError("invalid_request", "The return address is not one that was registered for this page")
    check_shape(a)
    return page


def shown(conn: Connection, page: dict, redirect_uri: str, user: dict) -> dict:
    """What the person is asked, with the names of nothing that is closed to them."""
    from .programs import for_person  # it builds on this module
    m, ws = T.memberships.c, page["workspace_id"]
    role = conn.execute(sa.select(m.role).where(m.workspace_id == ws, m.user_id == user["id"])).scalar_one()
    what = for_person(conn, {"workspace_id": ws, "only": Chosen.model_validate(page["chosen"]), "user": user, "role": role})
    return {"page": True, "seen": mark(page), "name": page["name"], "returns_to": urllib.parse.urlsplit(redirect_uri).netloc, "workspace": page["workspace"], "email": user["email"], "hours": SESSION_HOURS,
            "types": sorted(x["name"] for x in what["types"]), "actions": [a["title"] for a in what["actions"]], "others": len(what["functions"]) + len(what["metrics"])}


def _issue(conn: Connection, session_id: str, until: Any) -> dict:
    now, end = T.now(), T.aware(until)
    conn.execute(K.delete().where(K.c.session_id == session_id, K.c.expires_at < now))
    access, refresh_with = ACCESS + secrets.token_urlsafe(32), REFRESH + secrets.token_urlsafe(32)
    soon = min(now + timedelta(seconds=ACCESS_SECONDS), end)
    for kind, token, expires in (("access", access, soon), ("refresh", refresh_with, end)):
        conn.execute(K.insert().values(id=T.new_id("pgt"), session_id=session_id, kind=kind, token_hash=token_digest(token), created_at=now, expires_at=expires))
    return {"access_token": access, "token_type": "Bearer", "expires_in": max(1, int((soon - now).total_seconds())), "refresh_token": refresh_with, "scope": "read"}


def start(conn: Connection, page_id: str, user_id: str, session_id: str) -> dict | None:
    """The session that a code gives, if everything is still as it was when the person said yes."""
    page = _live(conn, page_id)
    if page is None:
        return None
    now = T.now()
    until = now + timedelta(hours=SESSION_HOURS)
    conn.execute(S.delete().where(S.c.workspace_id == page["workspace_id"], S.c.expires_at < now - timedelta(days=30)))
    conn.execute(S.insert().values(id=session_id, workspace_id=page["workspace_id"], page_id=page_id, user_id=user_id, created_at=now, expires_at=until))
    if _session(conn, S.c.id == session_id) is None:
        return None
    conn.execute(T.audit_events.insert().values(workspace_id=page["workspace_id"], actor_id=user_id, action="web_page.signed_in", target=page_id,
                                                detail={"name": page["name"]}, created_at=now))
    return _issue(conn, session_id, until)


def _session(conn: Connection, which: sa.ColumnElement[bool]) -> dict | None:
    """A session that counts now. Everything it rests on is looked at each time."""
    m, u, w = T.memberships, T.users, T.workspaces
    r = conn.execute(sa.select(S.c.id, S.c.workspace_id, S.c.page_id, S.c.expires_at, P.c.name, P.c.returns, P.c.chosen, m.c.role, u.c.id.label("user_id"), u.c.email,
                               u.c.name.label("person")).select_from(
        S.join(P, P.c.id == S.c.page_id).join(w, w.c.id == S.c.workspace_id).join(u, u.c.id == S.c.user_id)
        .join(m, sa.and_(m.c.workspace_id == S.c.workspace_id, m.c.user_id == S.c.user_id))).where(
        which, S.c.ended_at.is_(None), S.c.expires_at > T.now(), P.c.closed_at.is_(None), w.c.deleted_at.is_(None), u.c.is_active.is_(True))).mappings().first()
    if r is None:
        return None
    return {"id": r["id"], "workspace_id": r["workspace_id"], "name": r["name"], "page_id": r["page_id"], "returns": r["returns"], "expires_at": r["expires_at"], "role": r["role"],
            "scopes": ["read", "propose"], "only": Chosen.model_validate(r["chosen"]), "user": {"id": r["user_id"], "email": r["email"], "name": r["person"]}}


def authenticate(conn: Connection, token: str) -> dict | None:
    """The session behind an access token, in the shape of an agent's grant, and with ``user`` and ``role``."""
    sid = conn.execute(sa.select(K.c.session_id).where(K.c.token_hash == token_digest(token), K.c.kind == "access", K.c.expires_at > T.now())).scalar()
    found = _session(conn, S.c.id == sid) if sid else None
    if found:
        conn.execute(S.update().where(S.c.id == sid).values(last_used_at=T.now()))
    return found


def refresh(conn: Connection, token: str, page_id: str) -> dict | str:
    bad = "The session has ended. Sign in again"
    row = conn.execute(sa.select(K).where(K.c.token_hash == token_digest(token), K.c.kind == "refresh")).mappings().first()
    found = _session(conn, S.c.id == row["session_id"]) if row else None
    if row is None or found is None or found["page_id"] != page_id:
        return bad
    if not conn.execute(K.update().where(K.c.id == row["id"], K.c.used_at.is_(None)).values(used_at=T.now())).rowcount:
        used = conn.execute(sa.select(K.c.used_at).where(K.c.id == row["id"])).scalar()
        if used is None or T.now() - T.aware(used) > GRACE:
            end(conn, row["session_id"])
            return bad
    return _issue(conn, row["session_id"], found["expires_at"])


def end(conn: Connection, session_id: str) -> None:
    _end(conn, S.c.id == session_id)


def end_all(conn: Connection, user_id: str) -> None:
    """Every session of a person, on every page, and what they agreed to a moment ago."""
    C = T.oauth_codes.c
    conn.execute(T.oauth_codes.delete().where(C.user_id == user_id, C.client_id.startswith(PREFIX, autoescape=True), C.used_at.is_(None)))
    _end(conn, S.c.user_id == user_id)


def leave(conn: Connection, ws: str, user_id: str) -> None:
    """The same for one workspace, when the person is taken out of it. Coming back does not bring a session back."""
    C = T.oauth_codes.c
    conn.execute(T.oauth_codes.delete().where(C.workspace_id == ws, C.user_id == user_id, C.client_id.startswith(PREFIX, autoescape=True), C.used_at.is_(None)))
    _end(conn, sa.and_(S.c.workspace_id == ws, S.c.user_id == user_id))


def _end_page(conn: Connection, page_id: str) -> None:
    conn.execute(T.oauth_codes.delete().where(T.oauth_codes.c.client_id == page_id, T.oauth_codes.c.used_at.is_(None)))
    _end(conn, S.c.page_id == page_id)


def _end(conn: Connection, which: sa.ColumnElement[bool]) -> None:
    conn.execute(S.update().where(which, S.c.ended_at.is_(None)).values(ended_at=T.now()))


# --------------------------------------------------------------------------- the pages of a workspace
def one(conn: Connection, ws: str, pid: str) -> dict:
    page = _live(conn, pid)
    if page is None or page["workspace_id"] != ws:
        raise HTTPException(404, "There is no web page with that id")
    return page


def check_owner(conn: Connection, ws: str, user_id: str) -> None:
    """An owner whom a label keeps from a whole kind of record cannot say what a page may read, nor learn its names there."""
    from .row_limits import Rows
    if Rows.load(conn, ws, user_id, "owner").limited:
        raise HTTPException(409, "A label closes a kind of record to you, so somebody who holds it looks after the web pages")


def _checked(conn: Connection, ws: str, user: dict, body: PageBody) -> dict:
    from .programs import check_chosen  # it builds on this module
    from .visibility import View
    try:
        for url in body.returns:
            _redirect(url)
    except OAuthError as exc:
        raise HTTPException(422, str(exc)) from exc
    check_owner(conn, ws, user["id"])
    check_chosen(conn, ws, body.only, True, View.load(conn, ws, "owner", user["id"]))
    return {"name": body.name.strip(), "returns": list(dict.fromkeys(body.returns)), "chosen": body.only.model_dump()}


def build_page_router(rt: Runtime) -> APIRouter:
    from .visibility import guard
    router = APIRouter(prefix="/api/dg/workspaces/{ws}", tags=["DataGram web pages"], dependencies=[Depends(guard(rt.engine))])

    def current_user(request: Request) -> dict:
        require_csrf(request)
        return user_from_request(rt.engine, request)

    @contextmanager
    def owned(ws: str, user: dict) -> Iterator[Connection]:
        with rt.engine.begin() as conn:
            require_role(conn, ws, user, "owner")
            yield conn

    def audit(conn: Connection, ws: str, user: dict, what: str, target: str, detail: dict) -> None:
        conn.execute(T.audit_events.insert().values(workspace_id=ws, actor_id=user["id"], action=f"web_page.{what}", target=target, detail=jsonable(detail), created_at=T.now()))

    @router.get("/web-pages")
    def pages(ws: str, user: dict = Depends(current_user)) -> dict:
        now = T.now()
        with owned(ws, user) as conn:
            people = {r.page_id: r.n for r in conn.execute(sa.select(S.c.page_id, sa.func.count(sa.distinct(S.c.user_id)).label("n")).where(
                S.c.workspace_id == ws, S.c.ended_at.is_(None), S.c.expires_at > now).group_by(S.c.page_id))}
            rows = conn.execute(sa.select(P).where(P.c.workspace_id == ws, P.c.closed_at.is_(None)).order_by(P.c.name, P.c.id)).mappings().all()
        # Without its public address DataGram cannot say where people sign in.
        return jsonable({"possible": bool(rt.settings.public_url), "items": [
            {"id": r["id"], "name": r["name"], "returns": r["returns"], "only": r["chosen"], "created_at": r["created_at"], "people": people.get(r["id"], 0)} for r in rows]})

    @router.post("/web-pages")
    def add(ws: str, body: PageBody, user: dict = Depends(current_user)) -> dict:
        if not rt.settings.public_url:
            raise HTTPException(409, "This server does not know its public address, so nobody could sign in. Set DATAGRAM_PUBLIC_URL first")
        with owned(ws, user) as conn:
            if conn.execute(sa.select(sa.func.count()).select_from(P).where(P.c.workspace_id == ws, P.c.closed_at.is_(None))).scalar_one() >= MAX_PAGES:
                raise HTTPException(409, f"This workspace already has {MAX_PAGES} web pages. Close one first")
            row = {"id": T.new_id(PREFIX.rstrip("_")), "workspace_id": ws, "created_by": user["id"], "created_at": T.now(), **_checked(conn, ws, user, body)}
            conn.execute(P.insert().values(**row))
            audit(conn, ws, user, "added", row["id"], {k: row[k] for k in ("name", "returns", "chosen")})
        return {"id": row["id"]}

    @router.put("/web-pages/{pid}")
    def change(ws: str, pid: str, body: PageBody, user: dict = Depends(current_user)) -> dict:
        """People said yes to what the page was, so everybody signs in again."""
        with owned(ws, user) as conn:
            one(conn, ws, pid)
            now = _checked(conn, ws, user, body)
            conn.execute(P.update().where(P.c.id == pid).values(**now))
            _end_page(conn, pid)
            audit(conn, ws, user, "changed", pid, now)
        return {"ok": True}

    @router.delete("/web-pages/{pid}")
    def close(ws: str, pid: str, user: dict = Depends(current_user)) -> dict:
        with owned(ws, user) as conn:
            page = one(conn, ws, pid)
            conn.execute(P.update().where(P.c.id == pid).values(closed_at=T.now()))
            _end_page(conn, pid)
            audit(conn, ws, user, "closed", pid, {"name": page["name"]})
        return {"ok": True}

    return router

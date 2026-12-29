"""Hosted MCP: agents reach one workspace over HTTPS with a scoped token that expires.

``POST /api/dg/mcp`` is the Model Context Protocol's Streamable HTTP transport in its simplest
allowed form: stateless, one JSON-RPC message per request, one JSON answer, no event stream.
It serves the 2026-07-28 protocol, which has no handshake, and the older ones that do.

* **The token chooses the workspace.** No URL, header or tool argument can name another one.
* **Scopes.** ``read`` opens the read tools. ``propose`` adds the two tools that put a change in the
  review queue. No scope can change the graph: a person always approves.
* **Expiry is required** (at most a year), an owner can revoke at once, and a token stops working
  when the person who created it leaves the workspace or is no longer an owner.
* **A token for chosen parts** is for programs only. It has a prefix of its own and opens the types, actions, functions and
  metrics that the owner picked, through ``programs.py``. It opens nothing here, where one question can touch everything.
* Only the SHA-256 digest is stored. The token is random (256 bits), so it needs no slow hash.
"""
from __future__ import annotations

import json
import secrets
import urllib.parse
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import timedelta
from typing import Annotated, Any, Literal

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from . import db as T
from .auth import require_csrf, require_role, token_digest, user_from_request
from .mcp_server import (META, MODERN_VERSIONS, PROTOCOL_VERSIONS, WRITE_TOOLS, DataGramMCP, _error, is_modern,
                         unsupported_version)
from .pipeline import jsonable
from .runtime import Runtime
from .visibility import guard

PREFIX = "dgat_"
CHOSEN_PREFIX = "dgpt_"  # for programs, and only what an owner picked
SIGN_IN_PREFIX = "dgoa_"  # from oauth.py: short-lived, and renewed by the app itself
MAX_BODY = 256 * 1024
MAX_ACTIVE = 25


Said = Annotated[str, Field(min_length=1, max_length=80)]


class Chosen(BaseModel):
    """The parts of a workspace that a program may use. What is not named here is refused as if it were not there."""
    model_config = ConfigDict(extra="forbid")
    types: list[Said] = Field(min_length=1, max_length=200)  # ids
    actions: list[Said] = Field(default_factory=list, max_length=200)  # these and the others by their name
    functions: list[Said] = Field(default_factory=list, max_length=200)
    metrics: list[Said] = Field(default_factory=list, max_length=200)


class TokenBody(BaseModel):
    name: str = Field(min_length=1, max_length=60, pattern=r"^[\w .:@/-]+$")
    scopes: list[Literal["read", "propose"]] = Field(min_length=1, max_length=2)
    expires_in_days: int = Field(default=30, ge=1, le=365)
    only: Chosen | None = None


def check_room(conn, ws: str) -> None:
    t = T.agent_tokens
    active = conn.execute(sa.select(sa.func.count()).select_from(t).where(
        t.c.workspace_id == ws, t.c.revoked_at.is_(None), t.c.expires_at > T.now())).scalar()
    if active >= MAX_ACTIVE:
        raise HTTPException(409, f"This workspace already has {MAX_ACTIVE} active tokens. Revoke one first")


def add_grant(conn, ws: str, user: dict, gid: str, name: str, scopes: list, days: int, digest: str, hint: str) -> dict:
    check_room(conn, ws)
    row = {"id": gid, "workspace_id": ws, "name": name, "token_hash": digest, "hint": hint,
           "scopes": sorted({"read", *scopes}), "created_by": user["id"], "created_at": T.now(),
           "expires_at": T.now() + timedelta(days=days), "calls": 0}
    conn.execute(T.agent_tokens.insert().values(**row))
    return row


def create_token(conn, ws: str, user: dict, body: TokenBody) -> dict:
    if body.only:
        from .programs import check_chosen  # it builds on this module
        check_chosen(conn, ws, body.only, "propose" in body.scopes)
    token = (CHOSEN_PREFIX if body.only else PREFIX) + secrets.token_urlsafe(32)
    row = add_grant(conn, ws, user, T.new_id("agt"), body.name.strip(), list(body.scopes), body.expires_in_days,
                    token_digest(token), token[-4:])
    if body.only:
        conn.execute(T.agent_token_reach.insert().values(token_id=row["id"], chosen=body.only.model_dump()))
    return {"id": row["id"], "token": token, "scopes": row["scopes"], "expires_at": row["expires_at"]}


def authenticate(conn, token: str) -> dict | None:
    """The grant behind a token, or None. Every condition is checked on every request. ``only`` is what it is limited to."""
    if token.startswith((PREFIX, CHOSEN_PREFIX)):
        grant = live_grant(conn, T.agent_tokens.c.token_hash == token_digest(token))
        if grant is None or (grant["only"] is not None) != token.startswith(CHOSEN_PREFIX):
            return None
        return grant
    if not token.startswith(SIGN_IN_PREFIX):
        return None
    k = T.oauth_tokens
    gid = conn.execute(sa.select(k.c.grant_id).where(k.c.token_hash == token_digest(token), k.c.kind == "access",
                                                     k.c.expires_at > T.now())).scalar()
    return live_grant(conn, T.agent_tokens.c.id == gid) if gid else None


def live_grant(conn, which: sa.ColumnElement[bool]) -> dict | None:
    t, m = T.agent_tokens, T.memberships
    row = conn.execute(sa.select(t).select_from(
        t.join(T.workspaces, T.workspaces.c.id == t.c.workspace_id).join(T.users, T.users.c.id == t.c.created_by)
        .join(m, sa.and_(m.c.workspace_id == t.c.workspace_id, m.c.user_id == t.c.created_by))).where(
        which, t.c.revoked_at.is_(None), t.c.expires_at > T.now(),
        T.workspaces.c.deleted_at.is_(None), T.users.c.is_active.is_(True), m.c.role == "owner")).mappings().first()
    return {**row, "only": reach_of(conn, row["id"])} if row else None


def reach_of(conn, grant_id: str) -> Chosen | None:
    r = T.agent_token_reach.c
    chosen = conn.execute(sa.select(r.chosen).where(r.token_id == grant_id)).scalar()
    return None if chosen is None else Chosen.model_validate(chosen)


def _refuse(status: int, message: str, challenge: str | None = None, base: str = "") -> JSONResponse:
    if challenge is not None and base:  # tells an app where to send the person to sign in
        challenge += f', resource_metadata="{base}/.well-known/oauth-protected-resource/api/dg/mcp"'
    return JSONResponse(_error(None, -32600, message), status,
                        headers={"www-authenticate": f'Bearer realm="datagram"{challenge}'} if challenge is not None else None)


def _header_mismatch(msg: dict, headers: Mapping[str, str]) -> str | None:
    """Since 2026-07-28 headers repeat parts of the body for proxies. A difference could mislead one."""
    params = msg.get("params") or {}
    expected = {"mcp-protocol-version": (params.get("_meta") or {}).get(META + "protocolVersion"),
                "mcp-method": msg["method"]}
    if msg["method"] == "tools/call":
        expected["mcp-name"] = params.get("name")
    return next((name for name, value in expected.items() if headers.get(name) != value), None)


def answer(rt: Runtime, token: str, raw: bytes, headers: Mapping[str, str]) -> Response:
    """Everything after the headers were checked. Runs in a worker thread: it uses the database."""
    with rt.engine.connect() as conn:
        grant = authenticate(conn, token)
    if grant is None:
        return _refuse(401, "The token is not valid, has expired or was revoked", ', error="invalid_token"', rt.settings.public_url)
    if grant["only"] is not None:
        return _refuse(403, "This token opens chosen parts of the workspace, for programs only. Ask a workspace owner for one for an agent",
                       ', error="insufficient_scope"', rt.settings.public_url)
    try:
        msg: Any = json.loads(raw)
    except (ValueError, RecursionError):
        return JSONResponse(_error(None, -32700, "Parse error"), 400)
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("params", {}), dict):
        return _refuse(400, "Send one JSON-RPC 2.0 message per request")
    if "method" not in msg or msg.get("id") is None:
        return Response(status_code=202)  # a notification or a response: nothing to answer
    version = headers.get("mcp-protocol-version")
    modern = is_modern(msg) or version in MODERN_VERSIONS
    if not modern and version is not None and version not in PROTOCOL_VERSIONS:
        return JSONResponse(unsupported_version(msg["id"], version), 400)
    if modern and not is_modern(msg):
        return JSONResponse(_error(msg["id"], -32602, f"params._meta needs {META}protocolVersion"), 400)
    if modern and isinstance(msg.get("params", {}).get("_meta"), dict) and (wrong := _header_mismatch(msg, headers)):
        return JSONResponse(_error(msg["id"], -32020, f"Header mismatch: {wrong} does not match the body"), 400)
    tool = msg.get("params", {}).get("name") if msg["method"] == "tools/call" else None
    can_write = "propose" in grant["scopes"]
    if isinstance(tool, str) and tool in WRITE_TOOLS and not can_write:
        return _refuse(403, "This token can only read. Ask a workspace owner for one that may propose changes",
                       ', error="insufficient_scope", scope="read propose"', rt.settings.public_url)
    server = DataGramMCP(rt.engine, grant["workspace_id"], rt.settings, actor=f"agent:{grant['name']}",
                         read_only=not can_write)
    result = server.handle(msg)
    with rt.engine.begin() as conn:
        t = T.agent_tokens
        conn.execute(t.update().where(t.c.id == grant["id"]).values(last_used_at=T.now(), calls=t.c.calls + 1))
    code = (result or {}).get("error", {}).get("code")
    return JSONResponse(result, {-32601: 404, -32602: 400, -32022: 400}.get(code, 200) if modern else 200)


def build_agent_router(rt: Runtime) -> APIRouter:
    router = APIRouter(prefix="/api/dg", tags=["DataGram agents"], dependencies=[Depends(guard(rt.engine))])

    def current_user(request: Request) -> dict:
        require_csrf(request)
        return user_from_request(rt.engine, request)

    @contextmanager
    def owned(ws: str, user: dict) -> Iterator[sa.Connection]:
        with rt.engine.begin() as conn:
            require_role(conn, ws, user, "owner")
            yield conn

    def audit(conn, ws: str, user: dict, action: str, target: str, detail: dict) -> None:
        conn.execute(T.audit_events.insert().values(workspace_id=ws, actor_id=user["id"], action=action, target=target,
                                                    detail=jsonable(detail), created_at=T.now()))

    @router.get("/workspaces/{ws}/agent-tokens")
    def tokens(ws: str, user: dict = Depends(current_user)) -> dict:
        t = T.agent_tokens
        with owned(ws, user) as conn:
            rows = conn.execute(sa.select(t.c.id, t.c.name, t.c.hint, t.c.scopes, t.c.created_at, t.c.expires_at,
                                          t.c.revoked_at, t.c.last_used_at, t.c.calls, T.users.c.name.label("created_by"),
                                          sa.select(sa.func.min(T.oauth_tokens.c.client_id)).where(
                                              T.oauth_tokens.c.grant_id == t.c.id).scalar_subquery().label("client_id"),
                                          T.agent_token_reach.c.chosen.label("only"))
                                .select_from(t.outerjoin(T.users, T.users.c.id == t.c.created_by)
                                             .outerjoin(T.agent_token_reach, T.agent_token_reach.c.token_id == t.c.id))
                                .where(t.c.workspace_id == ws).order_by(t.c.created_at.desc()).limit(100)).mappings().all()
        base = rt.settings.public_url
        return jsonable({"sign_in_url": f"{base}/api/dg/mcp" if base else None, "items": [
            {**r, "signed_in_from": urllib.parse.urlsplit(r["client_id"]).hostname if r["client_id"] else None, "status": "revoked" if r["revoked_at"] else
             "expired" if T.aware(r["expires_at"]) <= T.now() else "active"} for r in rows]})

    @router.post("/workspaces/{ws}/agent-tokens")
    def add_token(ws: str, body: TokenBody, user: dict = Depends(current_user)) -> dict:
        """The token is returned here once and never again."""
        with owned(ws, user) as conn:
            made = create_token(conn, ws, user, body)
            audit(conn, ws, user, "agent_token.created", made["id"],
                  {"name": body.name, "scopes": made["scopes"], "expires_at": made["expires_at"],
                   **({"only": body.only.model_dump()} if body.only else {})})
        return jsonable(made)

    @router.delete("/workspaces/{ws}/agent-tokens/{tid}")
    def revoke(ws: str, tid: str, user: dict = Depends(current_user)) -> dict:
        t = T.agent_tokens
        with owned(ws, user) as conn:
            if not conn.execute(t.update().where(t.c.workspace_id == ws, t.c.id == tid, t.c.revoked_at.is_(None))
                                .values(revoked_at=T.now())).rowcount:
                raise HTTPException(404, "No active token with that id")
            audit(conn, ws, user, "agent_token.revoked", tid, {})
        return {"ok": True}

    # GET and DELETE answer 405, as the transport asks of a server with no event stream or sessions.
    @router.post("/mcp")
    async def mcp(request: Request) -> Response:
        origin = request.headers.get("origin")
        if origin is not None and urllib.parse.urlsplit(origin).netloc.lower() != request.headers.get("host", "").lower():
            return _refuse(403, "Requests from other web pages are not accepted")
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            return _refuse(401, "Send an agent token as: Authorization: Bearer <token>", ', scope="read propose"' if rt.settings.public_url else "",
                           rt.settings.public_url)
        if request.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
            return _refuse(415, "Content-Type must be application/json")
        raw = b""
        async for part in request.stream():
            raw += part
            if len(raw) > MAX_BODY:
                return _refuse(413, "The message is too large")
        return await run_in_threadpool(answer, rt, token.strip(), raw, request.headers)

    return router

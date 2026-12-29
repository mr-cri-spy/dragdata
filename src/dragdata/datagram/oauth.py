"""Sign-in for agents: OAuth 2.1 as the Model Context Protocol asks for it (2026-07-28).

An app such as Claude is given only the address of ``/api/dg/mcp``. It finds this server from the
metadata, sends the person to ``/app/connect``, and a workspace owner chooses the workspace, what the
app may do and for how long. The result is an ordinary agent token row (``agent_access``), so it is
listed, counted and revoked in the same place, and stops when that person is no longer an owner.

* **Off until the public address is known** (``DATAGRAM_PUBLIC_URL``, or Render's own variable). It is
  never taken from the request, which the caller controls.
* **Apps are identified by an address they own** (a Client ID Metadata Document). Nothing is registered
  here, so nobody without an account can write to the database.
* **Public clients only**: PKCE with S256 is required, codes work once, and refresh tokens are replaced
  at each use. A code or refresh token that comes back later ends the whole connection.
* Codes and tokens are random and stored only as SHA-256 digests.
* **A web page of a workspace's own** (``own_pages.py``) sends people through the same doors. It is known by the id that an owner
  got for it, any member may use it, and what comes out is a session with that person's own rights, not an agent's token.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import json
import re
import secrets
import socket
import threading
import time
import urllib.parse
from datetime import timedelta
from typing import Any, Literal

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.engine import Connection
from starlette.concurrency import run_in_threadpool

from . import agent_access as AA
from . import db as T
from .auth import hold_user, require_csrf, require_role, still_signed_in, token_digest, user_from_request
from .pipeline import jsonable
from .runtime import Runtime
from .webhooks import WebhookError, _PinnedConnection, check_url, resolve

RESOURCE_PATH = "/api/dg/mcp"
METADATA_PATH = "/.well-known/oauth-protected-resource" + RESOURCE_PATH
SCOPES = ("read", "propose")
CODE_SECONDS, ACCESS_SECONDS = 120, 3600
GRACE = timedelta(seconds=30)  # a client may ask twice when an answer was lost or two of its processes race
MAX_DOCUMENT, FETCH_SECONDS, CACHE_SECONDS = 16 * 1024, 8, 300
LOOPBACK = {"localhost", "127.0.0.1", "::1"}
C, K = T.oauth_codes, T.oauth_tokens


class OAuthError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


# --------------------------------------------------------------------------- the app that asks
def _redirect(url: str) -> urllib.parse.SplitResult:
    """A usable return address: HTTPS, or plain HTTP to this same computer."""
    try:
        u = urllib.parse.urlsplit(url)
        _ = u.port
    except ValueError as exc:
        raise OAuthError("invalid_request", "The return address is not valid") from exc
    if not url.isascii() or any(c <= " " or c == "\\" for c in url) or u.username or u.password or "#" in url or not u.hostname:
        raise OAuthError("invalid_request", "The return address is not valid")
    if u.scheme != "https" and not (u.scheme == "http" and u.hostname in LOOPBACK):
        raise OAuthError("invalid_request", "The return address must use HTTPS")
    return u


def redirect_allowed(asked: str, registered: list[str]) -> bool:
    """Exact match. A program on the person's own computer may use any port, because it cannot know one ahead."""
    u = _redirect(asked)
    if asked in registered:
        return True
    if u.scheme != "http":
        return False

    def shape(url: str) -> tuple | None:
        try:
            r = urllib.parse.urlsplit(url)
            return r.scheme, r.hostname, r.path, r.query
        except ValueError:
            return None
    return shape(asked) in {shape(r) for r in registered}


def fetch_document(url: str) -> bytes:
    """Read a client's metadata. Public HTTPS only, no redirects, small and quick."""
    u = check_url(url)
    host = u.hostname or ""
    conn = _PinnedConnection(host, resolve(host))

    def cut() -> None:
        if conn.sock is not None:
            conn.sock.shutdown(socket.SHUT_RDWR)
    timer = threading.Timer(FETCH_SECONDS, cut)
    timer.daemon = True
    timer.start()
    try:
        conn.request("GET", urllib.parse.urlunsplit(("", "", u.path, u.query, "")), headers={
            "user-agent": "DataGram-OAuth/1", "accept": "application/json", "accept-encoding": "identity"})
        r = conn.getresponse()
        if r.status != 200:
            raise WebhookError(f"it answered {r.status}")
        body = r.read(MAX_DOCUMENT + 1)
    except (OSError, http.client.HTTPException) as exc:
        raise WebhookError("it could not be reached") from exc
    finally:
        timer.cancel()
        conn.close()
    if len(body) > MAX_DOCUMENT:
        raise WebhookError("it is too large")
    return body


class Clients:
    """Reads and briefly remembers client metadata documents."""

    def __init__(self) -> None:
        self._seen: dict[str, tuple[float, dict]] = {}
        self._lock = threading.Lock()

    def get(self, client_id: str) -> dict:
        with self._lock:
            at, known = self._seen.get(client_id, (0.0, {}))
        if known and time.monotonic() - at < CACHE_SECONDS:
            return known
        path = urllib.parse.urlsplit(client_id).path if client_id.startswith("https://") else ""
        if path in ("", "/") or "#" in client_id or {".", ".."} & set(path.split("/")) or len(client_id) > 500:
            raise OAuthError("invalid_client", "The app must identify itself with the address of its metadata document")
        try:
            doc: Any = json.loads(fetch_document(client_id))
        except WebhookError as exc:
            raise OAuthError("invalid_client", f"The app's metadata could not be read: {exc}") from exc
        except (ValueError, RecursionError) as exc:
            raise OAuthError("invalid_client", "The app's metadata is not valid JSON") from exc
        if not isinstance(doc, dict) or doc.get("client_id") != client_id:
            raise OAuthError("invalid_client", "The app's metadata does not name the same address")
        name, uris = doc.get("client_name"), doc.get("redirect_uris")
        if not isinstance(name, str) or not name.strip() or not isinstance(uris, list) or not all(isinstance(x, str) for x in uris):
            raise OAuthError("invalid_client", "The app's metadata has no name or no return address")
        if doc.get("token_endpoint_auth_method", "none") != "none":
            raise OAuthError("invalid_client", "The app expects a kind of sign-in that DataGram does not offer")
        # The name is chosen by the app, so it is cut to plain characters that an audit log can carry.
        found = {"client_id": client_id, "name": " ".join(re.sub(r"[^\w.:@/-]+", " ", name).split())[:60].strip() or "App",
                 "host": urllib.parse.urlsplit(client_id).hostname, "redirect_uris": uris[:50]}
        with self._lock:
            if len(self._seen) >= 200:
                self._seen.clear()
            self._seen[client_id] = (time.monotonic(), found)
        return found


# --------------------------------------------------------------------------- what is asked
class AskBody(BaseModel):
    """The query of the authorization request, as the app wrote it."""
    response_type: str = Field(default="", max_length=20)
    client_id: str = Field(default="", max_length=500)
    redirect_uri: str = Field(default="", max_length=1000)
    code_challenge: str = Field(default="", max_length=128)
    code_challenge_method: str = Field(default="", max_length=20)
    resource: str = Field(default="", max_length=500)
    scope: str = Field(default="", max_length=500)
    state: str | None = Field(default=None, max_length=4000)


class DecisionBody(AskBody):
    approve: bool
    seen: str = Field(default="", max_length=64)  # for a page: what it was when the person was asked
    workspace_id: str = Field(default="", max_length=40)
    scopes: list[Literal["read", "propose"]] = Field(default_factory=list, max_length=2)
    expires_in_days: int = Field(default=30, ge=1, le=365)


def _check_resource(resource: str, base: str) -> None:
    if resource and resource.rstrip("/") != base + RESOURCE_PATH:
        raise OAuthError("invalid_target", "The app asked for access to another server")


def check_ask(clients: Clients, base: str, a: AskBody) -> tuple[dict, list[str]]:
    """The app and the scopes it may be given. The return address is checked before anything else is said."""
    client = clients.get(a.client_id)
    if not redirect_allowed(a.redirect_uri, client["redirect_uris"]):
        raise OAuthError("invalid_request", "The return address is not one that the app has published")
    check_shape(a)
    _check_resource(a.resource, base)
    asked = set(a.scope.split())
    return client, [s for s in SCOPES if not asked or s in asked or s == "read"]


def check_shape(a: AskBody) -> None:
    if a.response_type != "code":
        raise OAuthError("unsupported_response_type", "The app asked for a kind of answer that is not supported")
    if a.code_challenge_method != "S256" or not re.fullmatch(r"[A-Za-z0-9_-]{43}", a.code_challenge):
        raise OAuthError("invalid_request", "The app did not send the S256 code challenge that is required")


def _return_to(a: AskBody, base: str, **answer: str) -> str:
    u = urllib.parse.urlsplit(a.redirect_uri)
    extra = {**answer, **({"state": a.state} if a.state is not None else {}), "iss": base}
    return urllib.parse.urlunsplit(u._replace(query="&".join(x for x in (u.query, urllib.parse.urlencode(extra)) if x)))


# --------------------------------------------------------------------------- codes and tokens
def _revoke(conn: Connection, grant_id: str) -> None:
    from . import own_pages as OP  # it builds on this module
    if grant_id.startswith(OP.SESSION):
        return OP.end(conn, grant_id)
    t = T.agent_tokens
    conn.execute(t.update().where(t.c.id == grant_id, t.c.revoked_at.is_(None)).values(revoked_at=T.now()))


def _issue(conn: Connection, grant: dict, client_id: str) -> dict:
    now = T.now()
    conn.execute(K.delete().where(K.c.grant_id == grant["id"], K.c.expires_at < now))
    access, refresh = AA.SIGN_IN_PREFIX + secrets.token_urlsafe(32), "dgrt_" + secrets.token_urlsafe(32)
    end = T.aware(grant["expires_at"])
    until = min(now + timedelta(seconds=ACCESS_SECONDS), end)
    for kind, token, expires in (("access", access, until), ("refresh", refresh, end)):
        conn.execute(K.insert().values(id=T.new_id("oat"), workspace_id=grant["workspace_id"], grant_id=grant["id"], kind=kind,
                                       token_hash=token_digest(token), client_id=client_id, created_at=now, expires_at=expires))
    return {"access_token": access, "token_type": "Bearer", "expires_in": max(1, int((until - now).total_seconds())),
            "refresh_token": refresh, "scope": " ".join(s for s in SCOPES if s in grant["scopes"])}


def exchange_code(conn: Connection, f: dict[str, str]) -> dict | str:
    """New tokens, or why not. A reason is returned, not raised, so that a revocation is kept."""
    row = conn.execute(sa.select(C).where(C.c.code_hash == token_digest(f.get("code", "")))).mappings().first()
    bad = "The code is not valid, has expired or was already used"
    if row is None or row["client_id"] != f.get("client_id") or row["redirect_uri"] != f.get("redirect_uri", row["redirect_uri"]):
        return bad
    challenge = base64.urlsafe_b64encode(hashlib.sha256(f.get("code_verifier", "").encode()).digest()).rstrip(b"=").decode()
    if not hmac.compare_digest(challenge, row["code_challenge"]):
        return bad
    from . import own_pages as OP  # it builds on this module
    of_page = row["client_id"].startswith(OP.PREFIX)
    if of_page:  # before the code, in the order in which a new password or a change of the page takes them
        hold_user(conn, row["user_id"])
        OP.hold(conn, row["client_id"], row["user_id"])
    grant_id = T.new_id(OP.SESSION.rstrip("_") if of_page else "agt")
    if not conn.execute(C.update().where(C.c.id == row["id"], C.c.used_at.is_(None), C.c.expires_at > T.now()).values(
            used_at=T.now(), grant_id=grant_id)).rowcount:
        # Read again: the first use may have finished while this one waited for it.
        if used := conn.execute(sa.select(C.c.grant_id).where(C.c.id == row["id"])).scalar():
            _revoke(conn, used)
        return bad
    if of_page:
        return OP.start(conn, row["client_id"], row["user_id"], grant_id) or bad
    user = {"id": row["user_id"]}
    try:
        require_role(conn, row["workspace_id"], user, "owner")
        AA.add_grant(conn, row["workspace_id"], user, grant_id, row["client_name"], row["scopes"], row["grant_days"],
                     token_digest(secrets.token_urlsafe(32)), "")
    except HTTPException as exc:
        return str(exc.detail)
    grant = AA.live_grant(conn, T.agent_tokens.c.id == grant_id)
    if grant is None:
        return bad
    conn.execute(T.audit_events.insert().values(
        workspace_id=row["workspace_id"], actor_id=row["user_id"], action="agent_token.created", target=grant_id, created_at=T.now(),
        detail=jsonable({"name": row["client_name"], "scopes": grant["scopes"], "expires_at": grant["expires_at"],
                         "signed_in_from": row["client_id"]})))
    return _issue(conn, grant, row["client_id"])


def refresh(conn: Connection, f: dict[str, str]) -> dict | str:
    from . import own_pages as OP  # it builds on this module
    if f.get("refresh_token", "").startswith(OP.REFRESH):
        return OP.refresh(conn, f["refresh_token"], f.get("client_id", ""))
    row = conn.execute(sa.select(K).where(K.c.token_hash == token_digest(f.get("refresh_token", "")),
                                          K.c.kind == "refresh")).mappings().first()
    bad = "The refresh token is not valid, has expired or was revoked. Connect again"
    if row is None or row["client_id"] != f.get("client_id"):
        return bad
    grant = AA.live_grant(conn, T.agent_tokens.c.id == row["grant_id"])
    if grant is None:
        return bad
    first = conn.execute(K.update().where(K.c.id == row["id"], K.c.used_at.is_(None)).values(used_at=T.now())).rowcount
    if not first:
        used = conn.execute(sa.select(K.c.used_at).where(K.c.id == row["id"])).scalar()
        if used is None or T.now() - T.aware(used) > GRACE:
            _revoke(conn, row["grant_id"])
            return bad
    return _issue(conn, grant, row["client_id"])


# --------------------------------------------------------------------------- routes
def build_oauth_router(rt: Runtime) -> APIRouter:
    """Nothing is served unless the deployment knows its own public address."""
    router = APIRouter(tags=["DataGram agent sign-in"])
    base = rt.settings.public_url
    if not base:
        return router
    from . import own_pages as OP  # it builds on this module
    known = Clients()

    @router.get(METADATA_PATH)
    @router.get("/.well-known/oauth-protected-resource")
    def resource() -> dict:
        return {"resource": base + RESOURCE_PATH, "authorization_servers": [base], "scopes_supported": list(SCOPES),
                "bearer_methods_supported": ["header"], "resource_name": "DataGram"}

    @router.get("/.well-known/oauth-authorization-server")
    def server() -> dict:
        return {"issuer": base, "authorization_endpoint": base + "/app/connect", "token_endpoint": base + "/api/dg/oauth/token",
                "response_types_supported": ["code"], "response_modes_supported": ["query"],
                "grant_types_supported": ["authorization_code", "refresh_token"],
                "code_challenge_methods_supported": ["S256"], "token_endpoint_auth_methods_supported": ["none"],
                "scopes_supported": list(SCOPES), "client_id_metadata_document_supported": True,
                "authorization_response_iss_parameter_supported": True}

    def current_user(request: Request) -> dict:
        require_csrf(request)
        return user_from_request(rt.engine, request)

    def checked(a: AskBody) -> tuple[dict, list[str]]:
        try:
            return check_ask(known, base, a)
        except OAuthError as exc:
            raise HTTPException(422, str(exc)) from exc

    def page_asked(conn: Connection, a: AskBody, user: dict) -> dict:
        try:
            return OP.asked(conn, a, user)
        except OAuthError as exc:
            raise HTTPException(422, str(exc)) from exc

    def new_code(conn: Connection, ws: str, a: AskBody, user: dict, name: str, scopes: list[str], days: int) -> str:
        code = secrets.token_urlsafe(32)
        conn.execute(C.delete().where(C.c.expires_at < T.now() - timedelta(days=1)))
        conn.execute(C.insert().values(
            id=T.new_id("oac"), workspace_id=ws, code_hash=token_digest(code), user_id=user["id"], client_id=a.client_id, client_name=name,
            redirect_uri=a.redirect_uri, code_challenge=a.code_challenge, scopes=scopes, grant_days=days, created_at=T.now(),
            expires_at=T.now() + timedelta(seconds=CODE_SECONDS)))
        return code

    @router.post("/api/dg/oauth/request")
    def ask(body: AskBody, user: dict = Depends(current_user)) -> dict:
        """What the consent page shows. Only someone signed in can make this server read an app's document."""
        if body.client_id.startswith(OP.PREFIX):
            with rt.engine.connect() as conn:
                return OP.shown(conn, page_asked(conn, body, user), body.redirect_uri, user)
        client, scopes = checked(body)
        back = urllib.parse.urlsplit(body.redirect_uri).hostname
        w, m = T.workspaces, T.memberships
        with rt.engine.connect() as conn:
            rows = conn.execute(sa.select(w.c.id, w.c.name).select_from(w.join(m, m.c.workspace_id == w.c.id)).where(
                m.c.user_id == user["id"], m.c.role == "owner", w.c.deleted_at.is_(None)).order_by(w.c.name)).mappings()
            return {"name": client["name"], "host": client["host"], "returns_to": back, "this_computer": back in LOOPBACK,
                    "scopes": scopes, "workspaces": [dict(r) for r in rows], "email": user["email"]}

    @router.post("/api/dg/oauth/decision")
    def decide(body: DecisionBody, request: Request, user: dict = Depends(current_user)) -> dict:
        if body.client_id.startswith(OP.PREFIX):
            with rt.engine.begin() as conn:
                still_signed_in(conn, request, user)
                OP.hold(conn, body.client_id, user["id"])
                page = page_asked(conn, body, user)
                if not body.approve:
                    return {"redirect_to": _return_to(body, base, error="access_denied")}
                if not hmac.compare_digest(body.seen.encode(), OP.mark(page).encode()):
                    raise HTTPException(409, "An owner has just changed what this page may use. Reload to see it, then decide")
                return {"redirect_to": _return_to(body, base, code=new_code(conn, page["workspace_id"], body, user, page["name"], ["read"], 1))}
        client, scopes = checked(body)
        if not body.approve:
            return {"redirect_to": _return_to(body, base, error="access_denied")}
        with rt.engine.begin() as conn:
            require_role(conn, body.workspace_id, user, "owner")
            AA.check_room(conn, body.workspace_id)
            code = new_code(conn, body.workspace_id, body, user, client["name"], [s for s in scopes if s == "read" or s in body.scopes], body.expires_in_days)
        return {"redirect_to": _return_to(body, base, code=code)}

    def answer(raw: bytes) -> JSONResponse:
        def refuse(code: str, message: str) -> JSONResponse:
            return JSONResponse({"error": code, "error_description": message}, 400, headers={"cache-control": "no-store"})
        try:
            pairs = urllib.parse.parse_qsl(raw.decode("ascii"), keep_blank_values=True, max_num_fields=30)
        except ValueError:
            return refuse("invalid_request", "The form could not be read")
        form = dict(pairs)
        if len(form) != len(pairs):
            return refuse("invalid_request", "A field was sent twice")
        kind = {"authorization_code": exchange_code, "refresh_token": refresh}.get(form.get("grant_type", ""))
        if kind is None:
            return refuse("unsupported_grant_type", "Use authorization_code or refresh_token")
        try:
            _check_resource(form.get("resource", ""), base)
        except OAuthError as exc:
            return refuse(exc.code, str(exc))
        with rt.engine.begin() as conn:
            made = kind(conn, form)
        if isinstance(made, str):
            return refuse("invalid_grant", made)
        return JSONResponse(made, headers={"cache-control": "no-store", "pragma": "no-cache"})

    @router.post("/api/dg/oauth/token")
    async def token(request: Request) -> JSONResponse:
        raw = b""
        async for part in request.stream():
            raw += part
            if len(raw) > MAX_DOCUMENT:
                return JSONResponse({"error": "invalid_request", "error_description": "The form is too large"}, 413)
        return await run_in_threadpool(answer, raw)

    return router

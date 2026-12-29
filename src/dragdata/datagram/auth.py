"""Identity, sessions and workspace authorization.

- Passwords: scrypt (N=2^14, r=8, p=1) with a per-user random salt.
- Sessions: a random 256-bit token in an HttpOnly, SameSite=Lax cookie; only its SHA-256
  digest is stored, so a database read does not yield usable sessions.
- CSRF: every state-changing request must carry ``X-DataGram-Client: web``. Browsers cannot
  add that header cross-site without a CORS preflight, which this API never approves.
- Authorization: every workspace route checks membership and role on the server. A workspace
  the caller cannot see answers 404, so identifiers do not reveal what exists.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import threading
import time
from datetime import timedelta

import sqlalchemy as sa
from fastapi import HTTPException, Request

from . import db as T

COOKIE = "dg_session"
SESSION_HOURS = 12
ROLES = {"viewer": 1, "editor": 2, "owner": 3}
CSRF_HEADER = "x-datagram-client"


def hash_password(password: str) -> str:
    if len(password) < 10:
        raise ValueError("Password must be at least 10 characters")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return "scrypt$16384$8$1$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(digest).decode()


def verify_password(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, digest = stored.split("$")
        calc = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p),
                              dklen=32)
        return hmac.compare_digest(calc, base64.b64decode(digest))
    except Exception:
        return False


_DUMMY_HASH = None


def dummy_verify() -> None:
    """Spend the same time as a real check when the email is unknown."""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password("not-a-real-password")
    verify_password("x" * 12, _DUMMY_HASH)


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(conn, user_id: str, user_agent: str) -> str:
    token = secrets.token_urlsafe(32)
    conn.execute(T.sessions.insert().values(
        id=T.new_id("ses"), user_id=user_id, token_hash=token_digest(token), created_at=T.now(),
        expires_at=T.now() + timedelta(hours=SESSION_HOURS), user_agent=user_agent[:300]))
    conn.execute(T.users.update().where(T.users.c.id == user_id).values(last_login_at=T.now()))
    return token


class LoginThrottle:
    """At most 8 failed logins per email or client per 10 minutes (in-process)."""

    def __init__(self, limit: int = 8, window: float = 600) -> None:
        self.limit, self.window = limit, window
        self._fails: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def blocked(self, *keys: str) -> bool:
        now = time.monotonic()
        with self._lock:
            for k in keys:
                hits = [t for t in self._fails.get(k, []) if now - t < self.window]
                self._fails[k] = hits
                if len(hits) >= self.limit:
                    return True
        return False

    def fail(self, *keys: str) -> None:
        with self._lock:
            for k in keys:
                self._fails.setdefault(k, []).append(time.monotonic())

    def reset(self, *keys: str) -> None:
        with self._lock:
            for k in keys:
                self._fails.pop(k, None)


def user_from_request(engine, request: Request):
    with engine.connect() as conn:
        return _signed_in(conn, request)


def _signed_in(conn, request: Request) -> dict:
    token = request.cookies.get(COOKIE)
    if not token:
        raise HTTPException(401, "Sign in required")
    row = conn.execute(
        sa.select(T.users).select_from(T.sessions.join(T.users, T.users.c.id == T.sessions.c.user_id))
        .where(T.sessions.c.token_hash == token_digest(token), T.sessions.c.revoked_at.is_(None),
               T.sessions.c.expires_at > T.now(), T.users.c.is_active.is_(True))).mappings().first()
    if row is None:
        raise HTTPException(401, "Session expired; sign in again")
    return dict(row)


def hold_user(conn, user_id: str) -> None:
    """Until this transaction ends, the person's password stays as it is and nobody switches the account off. SQLite has no lock on a
    row, and a read there does not even begin a transaction, so a write that changes nothing takes its one lock."""
    u = T.users
    if conn.dialect.name == "sqlite":
        conn.execute(u.update().where(u.c.id == user_id).values(id=u.c.id))
    else:
        conn.execute(sa.select(u.c.id).where(u.c.id == user_id).with_for_update(read=True)).first()


def still_signed_in(conn, request: Request, user: dict) -> None:
    """Refuse whoever was signed out since the request began, for what outlives the sign-in that it is given to."""
    hold_user(conn, user["id"])
    _signed_in(conn, request)  # read after the lock, so that it sees what the lock waited for


def require_csrf(request: Request) -> None:
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.headers.get(CSRF_HEADER) != "web":
        raise HTTPException(403, "Missing client header")


def membership(conn, ws_id: str, user: dict) -> str | None:
    row = conn.execute(sa.select(T.memberships.c.role).select_from(
        T.memberships.join(T.workspaces, T.workspaces.c.id == T.memberships.c.workspace_id))
        .where(T.memberships.c.workspace_id == ws_id, T.memberships.c.user_id == user["id"],
               T.workspaces.c.deleted_at.is_(None))).scalar()
    return row


def require_role(conn, ws_id: str, user: dict, minimum: str = "viewer") -> str:
    role = membership(conn, ws_id, user)
    if role is None:
        raise HTTPException(404, "Workspace not found")
    if ROLES[role] < ROLES[minimum]:
        raise HTTPException(403, f"This action needs the {minimum} role")
    return role

"""DataGram HTTP API, mounted under ``/api/dg`` when ``DATAGRAM_ENABLED=true``."""
from __future__ import annotations

import asyncio
import csv
import hashlib
import hmac
import io
import json
import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime
from typing import Annotated, Literal

import sqlalchemy as sa
from sqlalchemy.engine import Connection
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse, StreamingResponse
from pydantic import BaseModel, Field, model_validator
from starlette.concurrency import run_in_threadpool

from . import EXTRACTION_VERSION
from . import db as T
from . import ask_model
from . import assistant as A
from . import actions as AX
from . import graphops as G
from . import groups as GP
from . import measures as M
from . import proposals as P
from . import directory as DIR
from . import drafts as DR
from . import dashboards as DB
from . import attached, attached_text, code_functions, detailed_links, file_checks, folders, formulas, impact, knowledge, labels, link_limits, linked, matching, merging, own_pages, row_limits, shared_properties, value_links, working
from . import search as S
from . import valid_time as V
from .ai import ask_question, provider_status
from .auth import (COOKIE, SESSION_HOURS, LoginThrottle, create_session, dummy_verify, hash_password,
                   membership, require_csrf, require_role, token_digest, user_from_request, verify_password)
from .combine import changed
from .extract import FORMATS, ExtractionError, detect_format
from .flow import flow
from .interfaces import list_interfaces
from .interfaces import target as interface_target
from .pipeline import ACTIVE_STATES, TERMINAL, came_too_late, earlier_file, emit, jsonable, recompute_objects, remove_file
from .row_limits import Rows
from .runtime import Runtime
from .storage import LocalObjectStore, StorageError
from .visibility import EVERYTHING, HIDDEN, View, guard, no_title

_safe_name = attached.safe_name


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=4000)


class AssistantChat(BaseModel):
    workspace_id: str | None = Field(default=None, max_length=40)
    page: str = Field(default="", max_length=40)
    messages: list[ChatMessage] = Field(min_length=1, max_length=40)
    share_summary: bool = False


class AssistantKey(BaseModel):
    api_key: str = Field(min_length=20, max_length=300, pattern=r"^sk-ant-[A-Za-z0-9_\-]+$")


class LoginBody(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=200)


class PasswordBody(BaseModel):
    current: str = Field(max_length=200)
    new: str = Field(max_length=200)


class SignupBody(LoginBody):
    name: str = Field(min_length=1, max_length=200)


class NewUserBody(SignupBody):
    is_admin: bool = False


class WorkspaceBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)


class WorkspacePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    settings: dict | None = None


class SwitchBody(BaseModel):
    is_active: bool


class MemberBody(BaseModel):
    email: str = Field(max_length=320)
    role: Literal["viewer", "editor", "owner"]
    group_id: str | None = Field(default=None, max_length=40)


class SeesType(BaseModel):
    object_type_id: str = Field(max_length=40)
    property: str | None = Field(default=None, max_length=120)
    values: list[str] = Field(default=[], max_length=row_limits.MAX_VALUES)


class MemberLimitBody(BaseModel):
    """``sees`` null lifts the limit. ``measures`` names the metrics and rules they get over what they see."""
    sees: list[SeesType] | None = Field(max_length=100)
    measures: list[str] = Field(default=[], max_length=50)


log = logging.getLogger("dragdata.datagram")
_OF_MEASURES = ("metric.", "rule.", "measure.")  # what the audit log calls what happened to a metric or rule
SHOWN_AT_ONCE = 300  # review tasks on a page
NOT_KEPT = "The file of this old version was not kept. What it said is still in the history of the records"


class LabelledProperty(BaseModel):
    object_type_id: str = Field(max_length=40)
    property: str = Field(max_length=120)


class LabelBody(BaseModel):
    """``id`` null makes a new label. ``kinds`` are kinds of content that it covers by itself. With ``keepers``, only those
    owners can change it, and owners who are not among ``people`` do not see what it covers. ``files`` are the names of files
    that it covers as a whole, in every version. ``types`` are ids of the kinds of records that it covers with their names, or
    "*" for all of them. ``folders`` are ids of folders whose files it covers. With ``reason_hours`` it opens for that long to someone who says why."""
    id: str | None = Field(default=None, max_length=40)
    name: str = Field(max_length=60)
    kinds: list[str] = Field(default=[], max_length=20)
    properties: list[LabelledProperty] = Field(default=[], max_length=500)
    people: list[str] = Field(default=[], max_length=500)
    keepers: list[str] | None = Field(default=None, max_length=50)
    files: list[Annotated[str, Field(min_length=1, max_length=300)]] | None = Field(default=None, max_length=200)
    reason_hours: int | None = Field(default=None, ge=0, le=labels.MOST_HOURS)
    types: list[Annotated[str, Field(min_length=1, max_length=40)]] | None = Field(default=None, max_length=500)
    folders: list[Annotated[str, Field(min_length=1, max_length=40)]] | None = Field(default=None, max_length=folders.MOST)


class WorkBody(BaseModel):
    """``id`` null makes a new kind of work. ``labels`` are ids of the security labels that stay open during it."""
    id: str | None = Field(default=None, max_length=40)
    name: str = Field(min_length=1, max_length=60)
    labels: list[Annotated[str, Field(min_length=1, max_length=40)]] = Field(default=[], max_length=200)


class WorkChoice(BaseModel):
    """``id`` null goes back to everything that this person may see."""
    id: str | None = Field(max_length=40)


class WorkRule(BaseModel):
    must: Literal["nobody", "members", "everyone"]


class FolderBody(BaseModel):
    """``id`` null makes a new folder. ``parent_id`` null puts it at the top."""
    id: str | None = Field(default=None, max_length=40)
    name: str = Field(min_length=1, max_length=80)
    parent_id: str | None = Field(default=None, max_length=40)


class ToFolder(BaseModel):
    """``folder_id`` null takes the files out."""
    files: list[Annotated[str, Field(max_length=40)]] = Field(min_length=1, max_length=500)
    folder_id: str | None = Field(max_length=40)


class ActionToFolder(BaseModel):
    """``folder_id`` null takes the action out."""
    action_type_id: str = Field(max_length=40)
    folder_id: str | None = Field(max_length=40)


class BoardToFolder(BaseModel):
    """``folder_id`` null takes the dashboard out."""
    dashboard_id: str = Field(max_length=40)
    folder_id: str | None = Field(max_length=40)


class TypeToFolder(BaseModel):
    """``folder_id`` null takes the kind of record out."""
    object_type_id: str = Field(max_length=40)
    folder_id: str | None = Field(max_length=40)


class MeasureToFolder(BaseModel):
    """``folder_id`` null takes the metric or rule out."""
    name: str = Field(max_length=120)
    folder_id: str | None = Field(max_length=40)


class TeamBody(BaseModel):
    """``people`` are ids of members. With ``only_team`` nobody else but an owner changes what is in the folder."""
    people: list[Annotated[str, Field(max_length=40)]] = Field(max_length=200)
    only_team: bool = False


class ReasonBody(BaseModel):
    reason: str = Field(max_length=500)


class DirectoryRule(BaseModel):
    """``role`` is never owner. ``group_id`` is a group of limited members, ``labels`` are ids of security labels."""
    directory_group: str = Field(max_length=200)
    note: str = Field(default="", max_length=200)
    role: Literal["viewer", "editor"]
    group_id: str | None = Field(default=None, max_length=40)
    labels: list[str] = Field(default=[], max_length=50)


class DirectoryBody(BaseModel):
    rules: list[DirectoryRule] = Field(max_length=200)


class GroupBody(BaseModel):
    """Everyone in ``members`` sees the same. ``id`` null makes a new group."""
    id: str | None = Field(default=None, max_length=40)
    name: str = Field(min_length=1, max_length=120)
    sees: list[SeesType] = Field(max_length=100)
    measures: list[str] = Field(default=[], max_length=50)
    members: list[str] = Field(default=[], max_length=500)


class BatchBody(BaseModel):
    name: str = Field(default="", max_length=200)


class UploadFile(BaseModel):
    filename: str = Field(min_length=1, max_length=300)
    size: int = Field(ge=0)
    content_type: str = Field(default="application/octet-stream", max_length=120)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    dataset_name: str | None = Field(default=None, max_length=200)


class UploadInit(BaseModel):
    batch_id: str | None = Field(default=None, max_length=40)
    folder_id: str | None = Field(default=None, max_length=40)
    files: list[UploadFile] = Field(min_length=1, max_length=200)


class PropertyEdit(BaseModel):
    property: str = Field(min_length=1, max_length=120)
    # or the values of a list, or its groups, such as the contacts of a customer
    value: str | float | int | bool | None | Annotated[list[dict[str, str | float | int | bool | None]], Field(max_length=500)] | Annotated[list[str], Field(max_length=500)] = None
    without: str | None = Field(default=None, min_length=1, max_length=1000)  # instead of a value: one that is taken out of those that are there
    note: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def _one_of_them(self) -> PropertyEdit:
        if ("value" in self.model_fields_set) == (self.without is not None):
            raise ValueError("Give a value, or say which one to take out")
        return self


class PropertiesEdit(BaseModel):
    values: dict[Annotated[str, Field(min_length=1, max_length=120)], str | float | int | bool | None] = Field(min_length=1, max_length=20)
    note: str = Field(default="", max_length=500)


class VisibilityBody(BaseModel):
    property: str = Field(min_length=1, max_length=120)
    visible_to: Literal["viewer", "editor", "owner"]


class LinkBody(BaseModel):
    source_id: str = Field(max_length=40)
    target_id: str = Field(max_length=40)
    name: str = Field(default="related to", min_length=1, max_length=120)


class MergeBody(BaseModel):
    other_id: str = Field(max_length=40)


class ResolveBody(BaseModel):
    decision: Literal["approve", "reject"]
    value_index: int | None = None
    survivor_id: str | None = None
    note: str = Field(default="", max_length=500)
    seen: str | None = Field(default=None, max_length=64)  # which changes of a draft were looked at


class AskBody(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    use_ai: bool = False


def build_router(rt: Runtime) -> APIRouter:
    router = APIRouter(prefix="/api/dg", tags=["DataGram"], dependencies=[Depends(guard(rt.engine)), Depends(P.only_drafted)])
    engine, store, settings = rt.engine, rt.store, rt.settings
    throttle = LoginThrottle()

    def audit(conn, ws: str | None, user: dict | None, action: str, target: str | None = None, detail=None):
        conn.execute(T.audit_events.insert().values(
            workspace_id=ws, actor_id=user["id"] if user else None, action=action, target=target,
            detail=jsonable(detail or {}), created_at=T.now()))

    def current_user(request: Request) -> dict:
        require_csrf(request)
        return user_from_request(engine, request)

    def admin_user(user: dict = Depends(current_user)) -> dict:
        if not user["is_admin"]:
            raise HTTPException(403, "Administrator only")
        return user

    def public_user(u: dict) -> dict:
        return {"id": u["id"], "email": u["email"], "name": u["name"], "is_admin": u["is_admin"]}

    def ws_guard(conn, ws: str, user: dict, minimum: str = "viewer") -> str:
        return require_role(conn, ws, user, minimum)

    def may_use_password(u: dict) -> bool:
        return bool(u["password_hash"]) and (u["is_admin"] or not settings.oidc_only)

    # ---------------------------------------------------------------- auth
    @router.post("/auth/login")
    def login(body: LoginBody, request: Request, response: Response) -> dict:
        require_csrf(request)
        email = body.email.strip().lower()
        client = request.client.host if request.client else "?"
        if throttle.blocked(f"e:{email}", f"c:{client}"):
            raise HTTPException(429, "Too many failed sign-in attempts; try again later")
        with engine.begin() as conn:
            u = conn.execute(sa.select(T.users).where(T.users.c.email == email)).mappings().first()
            if u is None or not u["password_hash"]:  # the latter has only a company account
                dummy_verify()
            if u is None or not u["is_active"] or not verify_password(body.password, u["password_hash"]):
                throttle.fail(f"e:{email}", f"c:{client}")
                audit(conn, None, None, "auth.login_failed", None, {"email_hash": hashlib.sha256(email.encode()).hexdigest()[:16]})
                raise HTTPException(401, "Email or password is incorrect")
            if settings.oidc_only and not u["is_admin"]:
                raise HTTPException(403, f"Sign in with {settings.oidc_name}. Only administrators use a password")
            # Whoever changes the password waits for this sign-in and then ends it, or was first, and then the old one no longer counts.
            # The lock is not a shared one: the session writes to this row, and two sign-ins at once would wait for each other.
            if conn.execute(sa.select(T.users.c.password_hash).where(T.users.c.id == u["id"]).with_for_update()).scalar() != u["password_hash"]:
                raise HTTPException(401, "Email or password is incorrect")
            token = create_session(conn, u["id"], request.headers.get("user-agent", ""))
            audit(conn, None, dict(u), "auth.login")
        throttle.reset(f"e:{email}")
        response.set_cookie(COOKIE, token, max_age=SESSION_HOURS * 3600, httponly=True, secure=settings.cookie_secure,
                            samesite="lax", path="/")
        return {"user": public_user(dict(u))}

    @router.post("/auth/signup")
    def signup(body: SignupBody, request: Request, response: Response) -> dict:
        require_csrf(request)
        if not settings.signup_open:
            raise HTTPException(403, "Self sign-up is disabled; ask an administrator for an account")
        email = body.email.strip().lower()
        if "@" not in email:
            raise HTTPException(422, "Enter a valid email")
        try:
            pw = hash_password(body.password)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        with engine.begin() as conn:
            if conn.execute(sa.select(T.users.c.id).where(T.users.c.email == email)).first():
                raise HTTPException(409, "An account with this email exists")
            uid = T.new_id("usr")
            conn.execute(T.users.insert().values(id=uid, email=email, name=body.name.strip(), password_hash=pw,
                                                 is_admin=False, is_active=True, created_at=T.now()))
            token = create_session(conn, uid, request.headers.get("user-agent", ""))
            audit(conn, None, {"id": uid}, "auth.signup")
        response.set_cookie(COOKIE, token, max_age=SESSION_HOURS * 3600, httponly=True, secure=settings.cookie_secure,
                            samesite="lax", path="/")
        return {"user": {"id": uid, "email": email, "name": body.name.strip(), "is_admin": False}}

    @router.post("/auth/logout")
    def logout(request: Request, response: Response) -> dict:
        require_csrf(request)
        token = request.cookies.get(COOKIE)
        if token:
            with engine.begin() as conn:
                conn.execute(T.sessions.update().where(T.sessions.c.token_hash == token_digest(token))
                             .values(revoked_at=T.now()))
        response.delete_cookie(COOKIE, path="/")
        return {"ok": True}

    @router.post("/auth/password")
    def change_password(body: PasswordBody, request: Request, user: dict = Depends(current_user)) -> dict:
        """Someone's own password. The old one is asked for, so an open browser is not enough, and every other sign-in ends."""
        key, client = f"e:{user['email']}", f"c:{request.client.host if request.client else '?'}"
        if throttle.blocked(key, client):
            raise HTTPException(429, "Too many failed attempts; try again later")
        if not may_use_password(user):
            raise HTTPException(409, "This account signs in with a company account and has no password here")
        try:
            pw = hash_password(body.new)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if body.new == body.current:
            raise HTTPException(422, "The new password is the same as the old one")
        with engine.begin() as conn:
            now = conn.execute(sa.select(T.users.c.password_hash).where(T.users.c.id == user["id"]).with_for_update()).scalar_one()
            right = verify_password(body.current, now)
            if right:
                conn.execute(T.users.update().where(T.users.c.id == user["id"]).values(password_hash=pw))
                ended = conn.execute(T.sessions.update().where(
                    T.sessions.c.user_id == user["id"], T.sessions.c.revoked_at.is_(None), T.sessions.c.expires_at > T.now(),
                    T.sessions.c.token_hash != token_digest(request.cookies.get(COOKIE, ""))).values(revoked_at=T.now())).rowcount
                own_pages.end_all(conn, user["id"])
            audit(conn, None, user, "auth.password_changed" if right else "auth.password_change_failed")
        if not right:
            throttle.fail(key, client)
            raise HTTPException(403, "The current password is not right")
        throttle.reset(key)
        return {"ok": True, "others_signed_out": ended}

    @router.get("/auth/me")
    def me(user: dict = Depends(current_user)) -> dict:
        return {"user": {**public_user(user), "has_password": may_use_password(user)}, "signup_enabled": settings.signup_open}

    @router.get("/auth/config")
    def auth_config() -> dict:
        return {"signup_enabled": settings.signup_open, "directory": settings.oidc_name or None}

    def directory_problem(code: str) -> RedirectResponse:
        out = RedirectResponse(f"/app/login?problem={code}", 303)
        out.delete_cookie(DIR.FLOW_COOKIE, path="/api/dg/auth/directory")
        return out

    @router.get("/auth/directory/start", include_in_schema=False)
    def directory_start(to: str = Query(default="/app/", max_length=2000)) -> RedirectResponse:
        if not settings.oidc_issuer:
            raise HTTPException(404, "No company directory is connected")
        try:
            page, cookie = DIR.start(settings, to)
        except DIR.DirectoryError as exc:
            log.warning("company directory: %s", exc)
            return directory_problem(exc.code)
        out = RedirectResponse(page, 303)
        out.set_cookie(DIR.FLOW_COOKIE, cookie, max_age=DIR.FLOW_SECONDS, httponly=True, secure=settings.cookie_secure,
                       samesite="lax", path="/api/dg/auth/directory")
        return out

    @router.get("/auth/directory/callback", include_in_schema=False)
    def directory_callback(request: Request, state: str = "", code: str = "", error: str = "") -> RedirectResponse:
        if not settings.oidc_issuer:
            raise HTTPException(404, "No company directory is connected")
        try:
            if error or not code:
                raise DIR.DirectoryError("cancelled")
            who, to = DIR.finish(settings, request.cookies.get(DIR.FLOW_COOKIE, ""), state, code)
            with engine.begin() as conn:
                u = DIR.account(conn, settings, who, lambda ws, action, detail: audit(conn, ws, None, action, detail["user"], detail))
                token = create_session(conn, u["id"], request.headers.get("user-agent", ""))
                audit(conn, None, u, "auth.directory_login")
        except DIR.DirectoryError as exc:
            log.warning("company directory: %s", exc)
            return directory_problem(exc.code)
        out = RedirectResponse(to, 303)
        out.delete_cookie(DIR.FLOW_COOKIE, path="/api/dg/auth/directory")
        out.set_cookie(COOKIE, token, max_age=SESSION_HOURS * 3600, httponly=True, secure=settings.cookie_secure,
                       samesite="lax", path="/")
        return out

    # ---------------------------------------------------------------- admin
    @router.get("/admin/users")
    def list_users(user: dict = Depends(admin_user)) -> dict:
        with engine.connect() as conn:
            rows = conn.execute(sa.select(T.users.c.id, T.users.c.email, T.users.c.name, T.users.c.is_admin,
                                          T.users.c.is_active, T.users.c.created_at, T.users.c.last_login_at)
                                .order_by(T.users.c.created_at)).mappings().all()
        return {"items": [dict(r) for r in rows]}

    @router.post("/admin/users")
    def create_user(body: NewUserBody, user: dict = Depends(admin_user)) -> dict:
        email = body.email.strip().lower()
        try:
            pw = hash_password(body.password)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        with engine.begin() as conn:
            if conn.execute(sa.select(T.users.c.id).where(T.users.c.email == email)).first():
                raise HTTPException(409, "An account with this email exists")
            uid = T.new_id("usr")
            conn.execute(T.users.insert().values(id=uid, email=email, name=body.name, password_hash=pw,
                                                 is_admin=body.is_admin, is_active=True, created_at=T.now()))
            audit(conn, None, user, "admin.user_created", uid, {"is_admin": body.is_admin})
        return {"id": uid, "email": email}

    @router.patch("/admin/users/{uid}")
    def switch_user(uid: str, body: SwitchBody, user: dict = Depends(admin_user)) -> dict:
        """Switch an account off or on. Off, its open sessions and the agents it connected stop at once."""
        if uid == user["id"]:
            raise HTTPException(409, "You cannot switch off your own account")
        with engine.begin() as conn:
            if not conn.execute(T.users.update().where(T.users.c.id == uid).values(is_active=body.is_active)).rowcount:
                raise HTTPException(404, "Account not found")
            if not body.is_active:
                conn.execute(T.sessions.delete().where(T.sessions.c.user_id == uid))
                own_pages.end_all(conn, uid)
            audit(conn, None, user, "admin.user_switched_on" if body.is_active else "admin.user_switched_off", uid)
        return {"ok": True}

    @router.get("/system/health")
    def system_health(user: dict = Depends(current_user)) -> dict:
        db_ok = True
        try:
            with engine.connect() as conn:
                conn.execute(sa.text("SELECT 1"))
                version = conn.execute(sa.select(sa.func.max(T.schema_migrations.c.version))).scalar()
        except Exception:
            db_ok, version = False, None
        return {"database": {"ok": db_ok, "dialect": engine.dialect.name, "schema_version": version},
                "storage": store.health(), "worker": rt.worker.status() if rt.worker else {"alive": False},
                "ai": provider_status(settings), "extraction_version": EXTRACTION_VERSION,
                "limits": {"max_file_bytes": settings.max_file_bytes, "workspace_quota_bytes": settings.workspace_quota_bytes,
                           "max_rows_per_file": settings.max_rows_per_file,
                           "max_files_per_request": settings.max_files_per_request},
                "formats": FORMATS}

    @router.get("/system/metrics", include_in_schema=False)
    def system_metrics(request: Request) -> dict:
        """Aggregate, content-free operational metrics for an external monitor.

        Off unless DATAGRAM_METRICS_TOKEN is set; then only a matching bearer token is accepted.
        """
        expected = settings.metrics_token
        given = request.headers.get("authorization", "")
        if not expected or len(expected) < 24:
            raise HTTPException(404, "Not found")
        if not hmac.compare_digest(given.encode(), f"Bearer {expected}".encode()):
            raise HTTPException(401, "A valid metrics token is required")
        from .observability import ops_metrics
        return ops_metrics(engine, rt.worker.status() if rt.worker else None)

    # ---------------------------------------------------------------- workspaces
    @router.get("/workspaces")
    def list_workspaces(user: dict = Depends(current_user)) -> dict:
        with engine.connect() as conn:
            rows = conn.execute(sa.select(T.workspaces, T.memberships.c.role).select_from(
                T.workspaces.join(T.memberships, T.memberships.c.workspace_id == T.workspaces.c.id))
                .where(T.memberships.c.user_id == user["id"], T.workspaces.c.deleted_at.is_(None))
                .order_by(T.workspaces.c.created_at.desc())).mappings().all()
            out = []
            for r in rows:
                if Rows.load(conn, r["id"], user["id"], r["role"]).limited:
                    out.append({"id": r["id"], "name": r["name"], "description": r["description"], "role": r["role"], "limited": True,
                                "created_at": r["created_at"], "settings": r["settings"] if r["role"] == "owner" else {},  # Administration is still theirs
                                "files": None, "objects": None, "links": None})
                    continue
                counts = {
                    "files": conn.execute(sa.select(sa.func.count()).select_from(T.files).where(
                        T.files.c.workspace_id == r["id"], T.files.c.deleted_at.is_(None))).scalar(),
                    "objects": conn.execute(sa.select(sa.func.count()).select_from(T.objects).where(
                        T.objects.c.workspace_id == r["id"], T.objects.c.status == "active")).scalar(),
                    "links": conn.execute(sa.select(sa.func.count()).select_from(T.links).where(
                        T.links.c.workspace_id == r["id"], T.links.c.status == "active")).scalar(),
                }
                out.append({"id": r["id"], "name": r["name"], "description": r["description"], "role": r["role"],
                            "created_at": r["created_at"], "settings": r["settings"], "limited": False, **counts})
        return {"items": out}

    @router.post("/workspaces")
    def create_workspace(body: WorkspaceBody, user: dict = Depends(current_user)) -> dict:
        wid = T.new_id("ws")
        with engine.begin() as conn:
            conn.execute(T.workspaces.insert().values(
                id=wid, name=body.name.strip(), description=body.description, created_by=user["id"],
                settings={"auto_apply_deterministic": True, "external_ai": False}, created_at=T.now()))
            conn.execute(T.memberships.insert().values(workspace_id=wid, user_id=user["id"], role="owner",
                                                       created_at=T.now()))
            audit(conn, wid, user, "workspace.created", wid, {"name": body.name})
        return {"id": wid, "name": body.name}

    @router.get("/workspaces/{ws}")
    def get_workspace(ws: str, user: dict = Depends(current_user)) -> dict:
        with engine.connect() as conn:
            role = ws_guard(conn, ws, user)
            w = conn.execute(sa.select(T.workspaces).where(T.workspaces.c.id == ws)).mappings().first()
            rows = Rows.load(conn, ws, user["id"], role)
            types = G._type_map(conn, ws) if rows.limited else {}
        seen = [types[s["object_type_id"]] for s in rows.sees if s["object_type_id"] in types]
        return {**dict(w), "role": role, "limited": rows.limited, "sees": [{"id": t["id"], "name": t["name"]} for t in seen]}

    @router.patch("/workspaces/{ws}")
    def patch_workspace(ws: str, body: WorkspacePatch, user: dict = Depends(current_user)) -> dict:
        with engine.begin() as conn:
            ws_guard(conn, ws, user, "owner")
            values = {k: v for k, v in body.model_dump().items() if v is not None}
            if "settings" in values:
                allowed = {"auto_apply_deterministic", "external_ai", ask_model.SETTING, P.SETTING}
                cur = conn.execute(sa.select(T.workspaces.c.settings).where(T.workspaces.c.id == ws)).scalar() or {}
                values["settings"] = {**cur, **{k: bool(v) for k, v in values["settings"].items() if k in allowed}}
            if values:
                conn.execute(T.workspaces.update().where(T.workspaces.c.id == ws).values(**values))
            audit(conn, ws, user, "workspace.updated", ws, values)
        return {"ok": True}

    @router.delete("/workspaces/{ws}")
    def delete_workspace(ws: str, user: dict = Depends(current_user)) -> dict:
        with engine.begin() as conn:
            ws_guard(conn, ws, user, "owner")
            files = sum(conn.execute(sa.select(sa.func.count()).select_from(t).where(t.c.workspace_id == ws)).scalar_one() for t in (T.files, T.attached_files))
            conn.execute(T.source_runs.delete().where(T.source_runs.c.workspace_id == ws))
            conn.execute(T.cashflow_feeds.delete().where(T.cashflow_feeds.c.workspace_id == ws))
            conn.execute(T.source_readings.delete().where(T.source_readings.c.workspace_id == ws))
            conn.execute(T.source_checks.delete().where(T.source_checks.c.workspace_id == ws))
            conn.execute(T.file_checks.delete().where(T.file_checks.c.workspace_id == ws))
            conn.execute(T.notices.delete().where(T.notices.c.workspace_id == ws))
            conn.execute(T.note_emails.delete().where(T.note_emails.c.workspace_id == ws))
            conn.execute(T.data_sources.delete().where(T.data_sources.c.workspace_id == ws))  # and their passwords
            conn.execute(T.workspaces.update().where(T.workspaces.c.id == ws).values(deleted_at=T.now()))
            audit(conn, ws, user, "workspace.deleted", ws, {"files": files})
        left = attached.erase_workspaces(engine, store, ws)  # the worker goes on with those that the storage did not delete
        return {"ok": True, "deleted_files": files - left, "files_left": left}

    @router.get("/workspaces/{ws}/members")
    def members(ws: str, user: dict = Depends(current_user)) -> dict:
        with engine.connect() as conn:
            role = ws_guard(conn, ws, user)
            limits = row_limits.of_members(conn, ws) if role == "owner" else {}
            given = M.granted(conn, ws) if limits else {}
            groups = GP.of_members(conn, ws) if limits else {}
            ruled = DIR.members(conn, ws)
            view = View.load(conn, ws, role, user["id"]) if limits else EVERYTHING
            rows = conn.execute(sa.select(T.users.c.id, T.users.c.email, T.users.c.name, T.memberships.c.role)
                                .select_from(T.memberships.join(T.users, T.users.c.id == T.memberships.c.user_id))
                                .where(T.memberships.c.workspace_id == ws)).mappings().all()
        return {"items": [{**r, "sees": None if r["role"] == "owner" else view.criteria(limits.get(r["id"])),
                           "measures": given.get(r["id"], []), "group": groups.get(r["id"]),
                           "from_directory": r["id"] in ruled} for r in rows]}

    @router.get("/workspaces/{ws}/directory")
    def directory_rules(ws: str, user: dict = Depends(current_user)) -> dict:
        """What the groups of the company directory give here."""
        with engine.connect() as conn:
            ws_guard(conn, ws, user, "owner")
            return {"connected": settings.oidc_name or None, "rules": DIR.rules(conn, ws)}

    @router.put("/workspaces/{ws}/directory")
    def save_directory_rules(ws: str, body: DirectoryBody, user: dict = Depends(current_user)) -> dict:
        """Replace the rules, and apply them at once to everyone who has signed in with a company account."""
        with engine.begin() as conn:
            ws_guard(conn, ws, user, "owner")
            wanted = [{**r.model_dump(), "directory_group": r.directory_group.strip(), "note": r.note.strip()} for r in body.rules]
            audit(conn, ws, user, "workspace.directory_rules_saved", ws, {"rules": wanted})
            try:
                DIR.save_rules(conn, settings.oidc_issuer, ws, wanted, lambda w, action, detail: audit(conn, w, user, action, detail["user"], detail),
                               user["id"])
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            return {"ok": True, "people": len(DIR.members(conn, ws))}

    def _may_choose_by(conn: Connection, ws: str, user: dict, sees: list[dict]) -> None:
        """How many objects someone sees would tell how many have a value that a label hides from this owner."""
        view = View.load(conn, ws, "owner", user["id"])
        if any(view.hides_values(s["object_type_id"], s["property"]) for s in sees):
            raise HTTPException(403, labels.refusal(conn, ws, user["id"], "owner") or labels.KEPT_OUT)

    @router.put("/workspaces/{ws}/members/{uid}/limit")
    def limit_member(ws: str, uid: str, body: MemberLimitBody, user: dict = Depends(current_user)) -> dict:
        """Show a member only some objects. They then read those, and nothing else in the workspace."""
        with engine.begin() as conn:
            ws_guard(conn, ws, user, "owner")
            sees = None if body.sees is None else [s.model_dump() for s in body.sees]
            _may_choose_by(conn, ws, user, sees or [])
            try:
                row_limits.save(conn, ws, uid, sees)
                M.give(conn, ws, uid, [] if sees is None else M.may_give(conn, ws, body.measures))
                GP.leave(conn, ws, uid)
            except LookupError as exc:
                raise HTTPException(404, str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            audit(conn, ws, user, "workspace.member_limited", uid, {"sees": sees, "measures": body.measures})
            shown = conn.execute(sa.select(sa.func.count()).select_from(T.objects).where(
                T.objects.c.workspace_id == ws, T.objects.c.status == "active", Rows(sees).where())).scalar()
        return {"ok": True, "objects": shown}

    @router.get("/workspaces/{ws}/groups")
    def member_groups(ws: str, user: dict = Depends(current_user)) -> dict:
        with engine.connect() as conn:
            ws_guard(conn, ws, user, "owner")
            view = View.load(conn, ws, "owner", user["id"])
            return {"items": [{**g, "sees": view.criteria(g["sees"])} for g in GP.listed(conn, ws)]}

    @router.put("/workspaces/{ws}/groups")
    def save_group(ws: str, body: GroupBody, user: dict = Depends(current_user)) -> dict:
        """Give several members one limit. People taken out of a group keep the limit they had."""
        with engine.begin() as conn:
            ws_guard(conn, ws, user, "owner")
            name, sees = body.name.strip(), [s.model_dump() for s in body.sees]
            if not name:
                raise HTTPException(422, "Give the group a name")
            _may_choose_by(conn, ws, user, sees)
            try:
                gid = GP.save(conn, ws, body.id, name, sees, body.measures, body.members)
            except LookupError as exc:
                raise HTTPException(404, str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            audit(conn, ws, user, "workspace.group_saved", gid,
                  {"name": name, "sees": sees, "measures": body.measures, "members": body.members})
        return {"id": gid}

    @router.delete("/workspaces/{ws}/groups/{gid}")
    def delete_group(ws: str, gid: str, user: dict = Depends(current_user)) -> dict:
        """Its members keep the limit they have."""
        with engine.begin() as conn:
            ws_guard(conn, ws, user, "owner")
            if used := DIR.used_by(conn, ws, gid):
                raise HTTPException(409, f"The directory group {used} puts people in this group. Change that rule first")
            name = GP.delete(conn, ws, gid)
            if name is None:
                raise HTTPException(404, "That group does not exist")
            audit(conn, ws, user, "workspace.group_deleted", gid, {"name": name})
        return {"ok": True}

    @router.get("/workspaces/{ws}/labels")
    def security_labels(ws: str, user: dict = Depends(current_user)) -> dict:
        with engine.connect() as conn:
            ws_guard(conn, ws, user, "owner")
            return labels.listed(conn, ws, user["id"])

    def _covers(conn: Connection, ws: str, changed_labels: set[str]) -> None:
        """These labels cover something else now."""
        if changed_labels:  # the types are held, so that a file that is being loaded is there before this or sees it
            conn.execute(sa.select(T.object_types.c.id).where(T.object_types.c.workspace_id == ws).order_by(T.object_types.c.id).with_for_update()).all()
            whole, covered = labels.whole(conn, ws), labels.covered(conn, ws)
            for lid in sorted(changed_labels):
                for tid, prop in sorted(covered[lid]):
                    no_title(conn, tid, prop, whole.get(lid, set()))
            changed(conn, ws)

    @contextmanager
    def _said_plainly() -> Iterator[None]:
        try:
            yield
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.get("/workspaces/{ws}/folders")
    def list_folders(ws: str, user: dict = Depends(current_user)) -> dict:
        with engine.connect() as conn:
            return {"items": folders.listed(conn, ws, user["id"], ws_guard(conn, ws, user))}

    @router.put("/workspaces/{ws}/folders")
    def save_folder(ws: str, body: FolderBody, user: dict = Depends(current_user)) -> dict:
        """Make a folder for files, or rename or move one."""
        with engine.begin() as conn, _said_plainly():
            role = ws_guard(conn, ws, user, "editor")
            did, touched = folders.save(conn, ws, body.id, body.name, body.parent_id, user["id"], role)
            _covers(conn, ws, touched)
            audit(conn, ws, user, "folder.saved", did, {"name": body.name, "parent_id": body.parent_id, "labels": sorted(touched)})
        return {"id": did}

    @router.delete("/workspaces/{ws}/folders/{did}")
    def delete_folder(ws: str, did: str, user: dict = Depends(current_user)) -> dict:
        """The files in it stay, in the folder around it."""
        with engine.begin() as conn, _said_plainly():
            role = ws_guard(conn, ws, user, "editor")
            name, touched = folders.delete(conn, ws, did, user["id"], role)
            _covers(conn, ws, touched)
            audit(conn, ws, user, "folder.deleted", did, {"name": name, "labels": sorted(touched)})
        return {"ok": True}

    @router.post("/workspaces/{ws}/folders/files")
    def move_files(ws: str, body: ToFolder, user: dict = Depends(current_user)) -> dict:
        """Move files, with every version of them, or take them out of their folder."""
        with engine.begin() as conn, _said_plainly():
            role = ws_guard(conn, ws, user)  # the team of a folder may more there
            f = T.files.c
            found = dict(conn.execute(sa.select(f.id, f.filename).where(f.workspace_id == ws, f.id.in_(body.files), f.deleted_at.is_(None))).all())
            if set(body.files) - found.keys():
                raise HTTPException(404, "File not found")
            names = sorted(set(found.values()))
            touched = folders.put(conn, ws, names, body.folder_id, user["id"], role)
            _covers(conn, ws, touched)
            audit(conn, ws, user, "folder.files_moved", body.folder_id, {"files": names, "labels": sorted(touched)})
        return {"ok": True}

    @router.post("/workspaces/{ws}/folders/dashboards")
    def move_dashboard(ws: str, body: BoardToFolder, user: dict = Depends(current_user)) -> dict:
        """Put a dashboard in a folder, or take it out."""
        with engine.begin() as conn, _said_plainly(), P.answering():
            role = ws_guard(conn, ws, user)  # the team of a folder may more there
            name, touched = DB.move(conn, ws, body.dashboard_id, body.folder_id, View.load(conn, ws, role, user["id"]), user["id"], role)
            audit(conn, ws, user, "dashboard.moved", body.dashboard_id, {"name": name, "folder_id": body.folder_id, "labels": sorted(touched)})
        return {"ok": True}

    @router.post("/workspaces/{ws}/folders/types")
    def move_type(ws: str, body: TypeToFolder, user: dict = Depends(current_user)) -> dict:
        """Put a kind of record in a folder, or take it out. A label on the folder covers its records with their names."""
        with engine.begin() as conn, _said_plainly():
            role, t = ws_guard(conn, ws, user), T.object_types.c
            folders.in_turn(conn, ws)
            here = T.hold(conn, T.object_types, t.workspace_id == ws, t.id == body.object_type_id)
            if not here or body.object_type_id in View.load(conn, ws, role, user["id"]).closed:
                raise HTTPException(404, "Object type not found")
            touched = folders.put_in(conn, ws, T.folder_types, body.object_type_id, body.folder_id, user["id"], role)
            _covers(conn, ws, touched)
            name = conn.execute(sa.select(t.name).where(t.id == body.object_type_id)).scalar_one()
            audit(conn, ws, user, "type.moved", body.object_type_id, {"name": name, "folder_id": body.folder_id, "labels": sorted(touched)})
        return {"ok": True}

    @router.post("/workspaces/{ws}/folders/measures")
    def move_measure(ws: str, body: MeasureToFolder, user: dict = Depends(current_user)) -> dict:
        """Put a metric or rule in a folder, or take it out."""
        with engine.begin() as conn, _said_plainly():
            role, m = ws_guard(conn, ws, user), T.measures.c
            folders.in_turn(conn, ws)
            here = T.hold(conn, T.measures, m.workspace_id == ws, m.name == body.name)
            if not here or body.name in View.load(conn, ws, role, user["id"]).measures:
                raise HTTPException(404, "Metric or rule not found")
            mid = conn.execute(sa.select(m.id).where(m.workspace_id == ws, m.name == body.name)).scalar_one()
            touched = folders.put_in(conn, ws, T.folder_measures, mid, body.folder_id, user["id"], role)
            audit(conn, ws, user, "measure.moved", mid, {"name": body.name, "folder_id": body.folder_id, "labels": sorted(touched)})
        return {"ok": True}

    @router.post("/workspaces/{ws}/folders/actions")
    def move_action(ws: str, body: ActionToFolder, user: dict = Depends(current_user)) -> dict:
        """Put an action in a folder, or take it out. For owners, as its folder decides who may ask for a change of it."""
        with engine.begin() as conn, _said_plainly():
            role, a = ws_guard(conn, ws, user), T.action_types.c
            folders.in_turn(conn, ws)
            here = T.hold(conn, T.action_types, a.workspace_id == ws, a.id == body.action_type_id, a.status == "active")
            if not here or body.action_type_id in View.load(conn, ws, role, user["id"]).actions:
                raise HTTPException(404, "Action not found")
            if role != "owner":  # its folder says who may ask for a change of it
                raise HTTPException(403, "Only an owner can move an action")
            touched = folders.put_in(conn, ws, T.folder_actions, body.action_type_id, body.folder_id, user["id"], role)
            name = conn.execute(sa.select(a.name).where(a.id == body.action_type_id)).scalar_one()
            audit(conn, ws, user, "action_type.moved", body.action_type_id, {"name": name, "folder_id": body.folder_id, "labels": sorted(touched)})
        return {"ok": True}

    @router.put("/workspaces/{ws}/folders/{did}/team")
    def save_team(ws: str, did: str, body: TeamBody, user: dict = Depends(current_user)) -> dict:
        """Say who may change what is in a folder, whatever their role in the workspace."""
        with engine.begin() as conn, _said_plainly():
            ws_guard(conn, ws, user, "owner")
            name = folders.set_team(conn, ws, did, body.people, body.only_team)
            audit(conn, ws, user, "folder.team_saved", did, {"name": name, "people": sorted(set(body.people)), "only_team": body.only_team})
        return {"ok": True}

    @router.put("/workspaces/{ws}/labels")
    def save_label(ws: str, body: LabelBody, user: dict = Depends(current_user)) -> dict:
        """Say what a security label covers and who holds it. Everyone else below owner stops seeing those values."""
        with engine.begin() as conn:
            ws_guard(conn, ws, user, "owner")
            try:
                lid = labels.save(conn, ws, body.id, body.name.strip(), body.kinds,
                                  shared_properties.with_shared(conn, ws, body.id, [(p.object_type_id, p.property) for p in body.properties]), body.people, user["id"], body.keepers,
                                  None if body.files is None else [_safe_name(n) for n in body.files], body.reason_hours, body.types, body.folders)
            except PermissionError as exc:
                raise HTTPException(403, str(exc)) from exc
            except LookupError as exc:
                raise HTTPException(404, str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            if body.kinds:
                labels.look(conn, ws)
            _covers(conn, ws, {lid})
            audit(conn, ws, user, "workspace.label_saved", lid, {**body.model_dump(exclude={"id"}), "keepers": labels.keepers_of(conn, ws, lid)})
        return {"id": lid}

    @router.get("/workspaces/{ws}/labels/mine")
    def labels_to_open(ws: str, user: dict = Depends(current_user)) -> dict:
        """The labels that ask this person why they need what is covered."""
        with engine.connect() as conn:
            return {"items": labels.to_open(conn, ws, user["id"], ws_guard(conn, ws, user))}

    @router.post("/workspaces/{ws}/labels/{lid}/open")
    def open_label(ws: str, lid: str, body: ReasonBody, user: dict = Depends(current_user)) -> dict:
        """Say why, and see what the label covers until its hours are over."""
        with engine.begin() as conn:
            try:
                name, until = labels.say_why(conn, ws, user["id"], ws_guard(conn, ws, user), lid, body.reason)
            except LookupError as exc:
                raise HTTPException(404, str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            audit(conn, ws, user, "label.opened", lid, {"name": name, "until": until, "keepers": labels.keepers_of(conn, ws, lid)})  # the reason is for those who change the label
        return {"open_until": until}

    @router.post("/workspaces/{ws}/labels/{lid}/close")
    def close_label(ws: str, lid: str, user: dict = Depends(current_user)) -> dict:
        with engine.begin() as conn:
            ws_guard(conn, ws, user)
            labels.shut_again(conn, ws, user["id"], lid)
            audit(conn, ws, user, "label.closed", lid, {"keepers": labels.keepers_of(conn, ws, lid)})
        return {"ok": True}

    @router.get("/workspaces/{ws}/work/mine")
    def work_to_choose(ws: str, user: dict = Depends(current_user)) -> dict:
        """The kinds of work this person can choose, and what they chose."""
        with engine.connect() as conn:
            role = ws_guard(conn, ws, user)
            return working.mine(conn, ws, user["id"], role, labels.may_open(conn, ws, user["id"], role))

    @router.post("/workspaces/{ws}/work/choose")
    def choose_work(ws: str, body: WorkChoice, user: dict = Depends(current_user)) -> dict:
        """See only what one kind of work leaves open, or everything again."""
        with engine.begin() as conn, _said_plainly():
            role = ws_guard(conn, ws, user)
            name = working.choose(conn, ws, user["id"], role, body.id, labels.may_open(conn, ws, user["id"], role))
            opens = sorted(working.left_open(conn, ws, user["id"], role) or ())
            audit(conn, ws, user, "work.chosen", body.id or ws, {"name": name, "labels": opens, "keepers": {x: labels.keepers_of(conn, ws, x) for x in opens}})
        return {"ok": True}

    @router.get("/workspaces/{ws}/work")
    def kinds_of_work(ws: str, user: dict = Depends(current_user)) -> dict:
        with engine.connect() as conn:
            ws_guard(conn, ws, user, "owner")
            return working.listed(conn, ws)

    @router.put("/workspaces/{ws}/work")
    def save_work(ws: str, body: WorkBody, user: dict = Depends(current_user)) -> dict:
        """Name a kind of work and say which labels stay open during it."""
        with engine.begin() as conn, _said_plainly():
            ws_guard(conn, ws, user, "owner")
            wid = working.save(conn, ws, body.id, body.name, body.labels, user["id"])
            audit(conn, ws, user, "work.saved", wid, {"name": body.name.strip(), "labels": sorted(set(body.labels))})
        return {"id": wid}

    @router.put("/workspaces/{ws}/work/rule")
    def save_work_rule(ws: str, body: WorkRule, user: dict = Depends(current_user)) -> dict:
        """Say who has to choose what they work on before any label opens to them."""
        with engine.begin() as conn, _said_plainly():
            ws_guard(conn, ws, user, "owner")
            working.ask(conn, ws, body.must)
            audit(conn, ws, user, "work.rule_saved", ws, {"must": body.must})
        return {"ok": True}

    @router.delete("/workspaces/{ws}/work/{kid}")
    def delete_work(ws: str, kid: str, user: dict = Depends(current_user)) -> dict:
        with engine.begin() as conn, _said_plainly():
            ws_guard(conn, ws, user, "owner")
            audit(conn, ws, user, "work.deleted", kid, {"name": working.delete(conn, ws, kid)})
        return {"ok": True}

    @router.delete("/workspaces/{ws}/labels/{lid}")
    def delete_label(ws: str, lid: str, user: dict = Depends(current_user)) -> dict:
        """Everyone sees again what only this label covered."""
        with engine.begin() as conn:
            ws_guard(conn, ws, user, "owner")
            try:
                name = labels.delete(conn, ws, lid, user["id"])
            except PermissionError as exc:
                raise HTTPException(403, str(exc)) from exc
            if name is None:
                raise HTTPException(404, "That label does not exist")
            changed(conn, ws)
            audit(conn, ws, user, "workspace.label_deleted", lid, {"name": name})
        return {"ok": True}

    @router.get("/workspaces/{ws}/ontology/types/{tid}/values")
    def property_values(ws: str, tid: str, property: str = Query(max_length=120), user: dict = Depends(current_user)) -> dict:
        """The values a property has, to choose from when limiting a member."""
        with engine.connect() as conn:
            if View.load(conn, ws, ws_guard(conn, ws, user, "owner"), user["id"]).hides_values(tid, property):
                raise HTTPException(403, labels.refusal(conn, ws, user["id"], "owner") or labels.KEPT_OUT)
            return {"items": row_limits.values_of(conn, ws, tid, property)}

    def _stops_owning(conn: Connection, ws: str, uid: str) -> None:
        try:
            labels.no_longer_owner(conn, ws, uid)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.post("/workspaces/{ws}/members")
    def add_member(ws: str, body: MemberBody, user: dict = Depends(current_user)) -> dict:
        with engine.begin() as conn:
            ws_guard(conn, ws, user, "owner")
            uid = conn.execute(sa.select(T.users.c.id).where(T.users.c.email == body.email.strip().lower())).scalar()
            if uid is None:
                raise HTTPException(404, "No user with that email; an administrator must create the account first")
            if body.role != "owner":
                _stops_owning(conn, ws, uid)
            conn.execute(T.memberships.delete().where(T.memberships.c.workspace_id == ws, T.memberships.c.user_id == uid))
            conn.execute(T.memberships.insert().values(workspace_id=ws, user_id=uid, role=body.role, created_at=T.now()))
            if body.group_id:  # in the same transaction, so that they never see more than the group does
                try:
                    GP.join(conn, ws, body.group_id, uid)
                except LookupError as exc:
                    raise HTTPException(404, str(exc)) from exc
                except ValueError as exc:
                    raise HTTPException(422, str(exc)) from exc
            DIR.by_hand(conn, ws, uid)
            audit(conn, ws, user, "workspace.member_set", uid, {"role": body.role, "group": body.group_id})
        return {"ok": True}

    @router.delete("/workspaces/{ws}/members/{uid}")
    def remove_member(ws: str, uid: str, user: dict = Depends(current_user)) -> dict:
        with engine.begin() as conn:
            ws_guard(conn, ws, user, "owner")
            if uid == user["id"]:
                raise HTTPException(422, "Owners cannot remove themselves")
            if uid in DIR.members(conn, ws):
                raise HTTPException(409, "A rule for a directory group lets them in, and would do so again. Change the rule, "
                                         "or take them out of that group in the company directory")
            _stops_owning(conn, ws, uid)
            conn.execute(T.memberships.delete().where(T.memberships.c.workspace_id == ws, T.memberships.c.user_id == uid))
            labels.leave(conn, ws, uid)
            own_pages.leave(conn, ws, uid)
            audit(conn, ws, user, "workspace.member_removed", uid)
        return {"ok": True}

    @router.get("/workspaces/{ws}/overview")
    def overview(ws: str, user: dict = Depends(current_user)) -> dict:
        with engine.connect() as conn:
            ws_guard(conn, ws, user)

            def count(table, *where):
                return conn.execute(sa.select(sa.func.count()).select_from(table).where(table.c.workspace_id == ws, *where)).scalar()
            storage = conn.execute(sa.select(sa.func.coalesce(sa.func.sum(T.files.c.size_bytes), 0)).where(
                T.files.c.workspace_id == ws, T.files.c.deleted_at.is_(None), T.files.c.duplicate_of.is_(None))).scalar()
            recent = conn.execute(sa.select(T.job_events).where(T.job_events.c.workspace_id == ws)
                                  .order_by(T.job_events.c.id.desc()).limit(12)).mappings().all()
            stats = G.graph_stats(conn, ws)
            return {
                "datasets": count(T.datasets), "files": count(T.files, T.files.c.deleted_at.is_(None)),
                "objects": stats["objects"], "links": stats["links"], "stubs": stats["stubs"],
                "object_types": count(T.object_types), "link_types": count(T.link_types),
                "records": count(T.records),
                "failed_jobs": count(T.jobs, T.jobs.c.state == "FAILED"),
                "active_jobs": count(T.jobs, T.jobs.c.state.in_(ACTIVE_STATES)),
                "pending_reviews": count(T.review_tasks, T.review_tasks.c.status == "open"),
                "conflicted_objects": count(T.objects, T.objects.c.status == "active",
                                            sa.cast(T.objects.c.conflicts, sa.String) != "[]"),
                "storage_bytes": int(storage) + attached.used(conn, ws), "quota_bytes": settings.workspace_quota_bytes,
                "objects_by_type": stats["objects_by_type"], "links_by_type": stats["links_by_type"],
                "recent_events": [dict(r) for r in recent],
            }

    # ---------------------------------------------------------------- uploads
    @router.post("/workspaces/{ws}/batches")
    def create_batch(ws: str, body: BatchBody, user: dict = Depends(current_user)) -> dict:
        bid = T.new_id("bat")
        name = body.name.strip() or f"Upload {datetime.now().strftime('%d %b %Y %H:%M')}"
        with engine.begin() as conn:
            if ws_guard(conn, ws, user) == "viewer" and not folders.in_a_team(conn, ws, user["id"]):
                ws_guard(conn, ws, user, "editor")
            conn.execute(T.batches.insert().values(id=bid, workspace_id=ws, name=name, created_by=user["id"],
                                                   created_at=T.now()))
        return {"id": bid, "name": name}

    @router.get("/workspaces/{ws}/batches")
    def list_batches(ws: str, user: dict = Depends(current_user)) -> dict:
        with engine.connect() as conn:
            ws_guard(conn, ws, user)
            rows = conn.execute(sa.select(T.batches).where(T.batches.c.workspace_id == ws)
                                .order_by(T.batches.c.created_at.desc()).limit(100)).mappings().all()
            counts = conn.execute(sa.select(T.files.c.batch_id, T.files.c.status, sa.func.count())
                                  .where(T.files.c.workspace_id == ws).group_by(T.files.c.batch_id, T.files.c.status)).all()
        by = {}
        for b, s, n in counts:
            by.setdefault(b, {})[s] = n
        return {"items": [{**dict(r), "status_counts": by.get(r["id"], {})} for r in rows]}

    @router.post("/workspaces/{ws}/uploads")
    def init_upload(ws: str, body: UploadInit, user: dict = Depends(current_user)) -> dict:
        if len(body.files) > settings.max_files_per_request:
            raise HTTPException(422, f"At most {settings.max_files_per_request} files per request")
        out = []
        touched: set[str] = set()
        with engine.begin() as conn:
            role = ws_guard(conn, ws, user)
            if body.folder_id and body.folder_id not in folders.inside(conn, ws):
                raise HTTPException(404, "That folder does not exist")
            if not (rights := folders.Rights(conn, ws, user["id"], role)).may(body.folder_id):
                if body.folder_id:
                    raise HTTPException(403, folders.NOT_YOURS)
                ws_guard(conn, ws, user, "editor")
            if body.batch_id and conn.execute(sa.select(T.batches.c.id).where(
                    T.batches.c.id == body.batch_id, T.batches.c.workspace_id == ws)).first() is None:
                raise HTTPException(404, "Batch not found")
            attached.in_turn(conn, ws)
            used = attached.stored(conn, ws)
            for f in body.files:
                name = _safe_name(f.filename)
                fmt = detect_format(name)
                fid = T.new_id("fil")
                base = {"client_name": f.filename, "file_id": fid, "filename": name}
                if fmt is None:
                    out.append({**base, "status": "REJECTED", "error": "Unsupported file type. Supported: "
                                + ", ".join(sorted({e for m in FORMATS.values() for e in m["extensions"]}))})
                    continue
                if f.size == 0:
                    out.append({**base, "status": "REJECTED", "error": "The file is empty"})
                    continue
                if f.size > settings.max_file_bytes:
                    out.append({**base, "status": "REJECTED",
                                "error": f"File is larger than the {settings.max_file_bytes // (1024 * 1024)} MB limit"})
                    continue
                if used + f.size > settings.workspace_quota_bytes:
                    out.append({**base, "status": "REJECTED", "error": "Workspace storage quota would be exceeded"})
                    continue
                if (there := folders.place(conn, ws, name)) and not rights.may(there):  # its next version would replace the one there
                    out.append({**base, "status": "REJECTED", "error": f"There is a file with this name in another folder. {folders.NOT_YOURS}"})
                    continue
                dup, replaced = earlier_file(conn, ws, name, f.sha256)
                key = f"ws/{ws}/files/{fid}/{name}"
                values = dict(id=fid, workspace_id=ws, batch_id=body.batch_id, filename=name, format=fmt,
                              content_type=f.content_type[:120], size_bytes=f.size, declared_sha256=f.sha256,
                              storage_key=key, uploaded_by=user["id"], dataset_name=f.dataset_name, summary={},
                              created_at=T.now(), updated_at=T.now())
                if dup:
                    conn.execute(T.files.insert().values(**values, status="DUPLICATE", sha256=f.sha256,
                                                         duplicate_of=dup.id))
                    conn.execute(T.job_events.insert().values(
                        workspace_id=ws, file_id=fid, state="DUPLICATE", created_at=T.now(),
                        message=f"{name} has the same content as {dup.filename}; not processed again",
                        detail={"duplicate_of": dup.id}))
                    out.append({**base, "status": "DUPLICATE", "duplicate_of": dup.id,
                                "message": f"Identical content already uploaded as {dup.filename}" + (
                                    ", which is not in this folder" if body.folder_id and folders.place(conn, ws, dup.filename) != body.folder_id else "")})
                    continue
                if body.folder_id:
                    try:  # before it is there, so that a label on the folder covers it from the start
                        touched |= folders.uploaded(conn, ws, name, body.folder_id, user["id"], role)
                    except PermissionError as exc:
                        out.append({**base, "status": "REJECTED", "error": f"There is a file with this name in another place. {exc}"})
                        continue
                    except LookupError as exc:  # it was deleted just now
                        raise HTTPException(404, str(exc)) from exc
                if replaced:
                    values["supersedes"] = replaced.id
                conn.execute(T.files.insert().values(**values, status="CREATED"))
                signed = store.presign_put(key, f.content_type)
                used += f.size
                conn.execute(T.job_events.insert().values(
                    workspace_id=ws, file_id=fid, state="CREATED", created_at=T.now(),
                    message=f"{name}: upload authorised ({f.size} bytes)",
                    detail={"supersedes": values.get("supersedes")}))
                out.append({**base, "status": "CREATED", "format": fmt, "supersedes": values.get("supersedes"),
                            "upload": {"method": signed.method, "url": signed.url, "headers": signed.headers,
                                       "expires_in": signed.expires_in}})
            _covers(conn, ws, touched)
            audit(conn, ws, user, "upload.authorised", body.batch_id,
                  {**({"folder_id": body.folder_id} if body.folder_id else {}), "files": [(o["filename"], o["status"]) for o in out]})
        return {"items": out}

    @router.post("/workspaces/{ws}/uploads/preview")
    async def preview_upload(ws: str, request: Request, filename: str = Query(max_length=300),
                             user: dict = Depends(current_user)) -> dict:
        """What uploading the file in the request body would change. Nothing is stored."""
        def allowed() -> None:
            with engine.connect() as conn:
                ws_guard(conn, ws, user, "editor")
        await run_in_threadpool(allowed)
        name = _safe_name(filename)
        if detect_format(name) is None:
            raise HTTPException(422, "Unsupported file type")
        buf = bytearray()
        async for chunk in request.stream():
            buf += chunk
            if len(buf) > impact.MAX_BYTES:
                raise HTTPException(413, f"A preview takes files up to {impact.MAX_BYTES // (1024 * 1024)} MB. "
                                         "You can still upload this one")
        if not buf:
            raise HTTPException(422, "The file is empty")
        try:
            seen = await run_in_threadpool(impact.with_file, engine, ws, name, bytes(buf), user["id"], settings.max_rows_per_file)
        except impact.Busy as exc:
            raise HTTPException(409, str(exc)) from exc
        except ExtractionError as exc:
            raise HTTPException(422, exc.message) from exc
        await run_in_threadpool(allowed)  # again: they may have lost the role, or the sight of a property, meanwhile
        await run_in_threadpool(guard(engine), request)
        return jsonable(seen)

    def _file(conn, ws: str, fid: str):
        f = conn.execute(sa.select(T.files).where(T.files.c.id == fid, T.files.c.workspace_id == ws,
                                                  T.files.c.deleted_at.is_(None))).first()
        if f is None:
            raise HTTPException(404, "File not found")
        return f

    def _to_change(conn, ws: str, fid: str, user: dict):
        """The file, for someone who may change what is in its folder."""
        role = ws_guard(conn, ws, user)
        rights = folders.Rights(conn, ws, user["id"], role)
        if role == "viewer" and not rights.team:
            ws_guard(conn, ws, user, "editor")
        f = _file(conn, ws, fid)
        if not rights.may(at := folders.place(conn, ws, f.filename)):
            raise HTTPException(403, folders.NOT_YOURS if at else "This action needs the editor role")
        return f

    def _queue(conn, ws: str, fid: str, kind: str = "ingest") -> str:
        active = conn.execute(sa.select(T.jobs.c.id).where(T.jobs.c.file_id == fid,
                                                           T.jobs.c.state.in_(ACTIVE_STATES))).scalar()
        if active:
            raise HTTPException(409, "This file is already being processed")
        jid = T.new_id("job")
        conn.execute(T.jobs.insert().values(id=jid, workspace_id=ws, file_id=fid, kind=kind, state="QUEUED",
                                            attempts=0, max_attempts=3, cancel_requested=False, stats={},
                                            created_at=T.now()))
        return jid

    @router.post("/workspaces/{ws}/files/{fid}/finalize")
    def finalize(ws: str, fid: str, user: dict = Depends(current_user)) -> dict:
        with engine.begin() as conn:
            f = _to_change(conn, ws, fid, user)
            if f.status not in ("CREATED", "UPLOADED"):
                raise HTTPException(409, f"File is already {f.status}")
            if f.uploaded_by != user["id"]:
                raise HTTPException(403, "Only the uploader can finalize this upload")
        emit(engine, ws, None, fid, "UPLOADED", f"{f.filename}: upload received; verifying", job_state=False)
        try:
            data = store.read(f.storage_key, settings.max_file_bytes)
        except FileNotFoundError as exc:
            emit(engine, ws, None, fid, "CREATED", f"{f.filename}: no uploaded object found yet", job_state=False)
            raise HTTPException(409, "The upload has not reached storage") from exc
        except StorageError as exc:
            emit(engine, ws, None, fid, "FAILED", f"{f.filename}: {exc}", job_state=False)
            store.delete(f.storage_key)
            raise HTTPException(422, str(exc)) from exc
        digest = hashlib.sha256(data).hexdigest()
        if len(data) != f.size_bytes or digest != f.declared_sha256:
            store.delete(f.storage_key)
            with engine.begin() as conn:
                conn.execute(T.files.update().where(T.files.c.id == fid).values(
                    status="FAILED", error="Size or checksum mismatch: the stored object was discarded"))
            emit(engine, ws, None, fid, "FAILED", f"{f.filename}: size or checksum mismatch", job_state=False)
            raise HTTPException(422, "Size or checksum mismatch")
        full = "The workspace's storage is full. Delete old files to go on"
        with engine.begin() as conn:
            folders.in_turn(conn, ws)  # what was free when the upload was allowed can be taken since
            _to_change(conn, ws, fid, user)  # and the file can be moved to a folder that is not theirs, or be deleted
            conn.execute(T.files.update().where(T.files.c.id == fid).values(sha256=digest, status="STORED",
                                                                           updated_at=T.now()))
            fits = attached.stored(conn, ws) <= settings.workspace_quota_bytes
            if fits:
                conn.execute(T.job_events.insert().values(workspace_id=ws, file_id=fid, state="STORED", created_at=T.now(),
                                                          message=f"{f.filename}: stored privately (sha256 {digest[:12]}…)",
                                                          detail={"sha256": digest, "bytes": len(data)}))
                jid = _queue(conn, ws, fid)
                conn.execute(T.files.update().where(T.files.c.id == fid).values(status="QUEUED"))
                conn.execute(T.job_events.insert().values(workspace_id=ws, file_id=fid, job_id=jid, state="QUEUED",
                                                          created_at=T.now(), message=f"{f.filename}: queued for processing",
                                                          detail={}))
                audit(conn, ws, user, "upload.finalized", fid, {"sha256": digest})
            else:
                conn.execute(T.files.update().where(T.files.c.id == fid).values(status="FAILED", error=full))
        if not fits:
            store.delete(f.storage_key)
            emit(engine, ws, None, fid, "FAILED", f"{f.filename}: {full}", job_state=False)
            raise HTTPException(409, full)
        if rt.worker:
            rt.worker.notify()
        return {"file_id": fid, "job_id": jid, "status": "QUEUED", "sha256": digest}

    @router.post("/workspaces/{ws}/files/{fid}/cancel")
    def cancel(ws: str, fid: str, user: dict = Depends(current_user)) -> dict:
        with engine.begin() as conn:
            f = _to_change(conn, ws, fid, user)
            job = conn.execute(sa.select(T.jobs).where(T.jobs.c.file_id == fid, T.jobs.c.state.in_(ACTIVE_STATES))).first()
            if job is None and f.status in ("CREATED", "UPLOADED"):
                conn.execute(T.files.update().where(T.files.c.id == fid).values(status="CANCELLED"))
                conn.execute(T.job_events.insert().values(workspace_id=ws, file_id=fid, state="CANCELLED",
                                                          created_at=T.now(), message=f"{f.filename}: upload cancelled", detail={}))
                cancelled_now = True
            elif job is None:
                raise HTTPException(409, "Nothing to cancel")
            elif job.state == "QUEUED":
                conn.execute(T.jobs.update().where(T.jobs.c.id == job.id).values(state="CANCELLED", finished_at=T.now(),
                                                                                cancel_requested=True))
                conn.execute(T.files.update().where(T.files.c.id == fid).values(status="CANCELLED"))
                conn.execute(T.job_events.insert().values(workspace_id=ws, file_id=fid, job_id=job.id, state="CANCELLED",
                                                          created_at=T.now(), message=f"{f.filename}: cancelled before processing", detail={}))
                cancelled_now = True
            else:
                conn.execute(T.jobs.update().where(T.jobs.c.id == job.id).values(cancel_requested=True))
                cancelled_now = False
            audit(conn, ws, user, "file.cancel", fid)
        return {"ok": True, "cancelled": cancelled_now, "note": None if cancelled_now else
                "Cancellation requested; the job stops at the next stage boundary"}

    @router.post("/workspaces/{ws}/files/{fid}/retry")
    def retry(ws: str, fid: str, user: dict = Depends(current_user)) -> dict:
        return _requeue(ws, fid, user, ("FAILED", "CANCELLED", "HELD"), "file.retry")

    @router.post("/workspaces/{ws}/files/{fid}/load-anyway")
    def load_anyway(ws: str, fid: str, user: dict = Depends(current_user)) -> dict:
        """Load a file that a check held. The checks stay, and the next version is held again if it breaks them."""
        return _requeue(ws, fid, user, ("HELD",), "file.load_anyway", "owner", file_checks.ANYWAY)

    @router.post("/workspaces/{ws}/files/{fid}/reprocess")
    def reprocess(ws: str, fid: str, user: dict = Depends(current_user)) -> dict:
        return _requeue(ws, fid, user, ("COMPLETED", "PARTIALLY_COMPLETED", "NEEDS_REVIEW", "FAILED", "CANCELLED"),
                        "file.reprocess")

    def _requeue(ws, fid, user, allowed, action, role="editor", kind="ingest") -> dict:
        doing = action.split(".")[1].replace("_", " ")
        with engine.begin() as conn:
            if role == "owner":
                ws_guard(conn, ws, user, role)
            f = _to_change(conn, ws, fid, user)
            if f.status not in allowed:
                raise HTTPException(409, f"Cannot {doing} a file that is {f.status}")
            if not f.sha256:
                raise HTTPException(409, "The upload never completed; upload the file again")
            if not f.storage_key:
                raise HTTPException(409, NOT_KEPT)
            if came_too_late(conn, ws, f, on_its_way=True):
                raise HTTPException(409, "A newer version of this file was uploaded since. To go back to this one, upload it again")
            jid = _queue(conn, ws, fid, kind)
            conn.execute(T.files.update().where(T.files.c.id == fid).values(status="QUEUED", error=None))
            conn.execute(T.job_events.insert().values(workspace_id=ws, file_id=fid, job_id=jid, state="QUEUED",
                                                      created_at=T.now(), message=f"{f.filename}: queued ({doing})",
                                                      detail={}))
            audit(conn, ws, user, action, fid)
        if rt.worker:
            rt.worker.notify()
        return {"job_id": jid}

    @router.delete("/workspaces/{ws}/files/{fid}")
    def delete_file(ws: str, fid: str, user: dict = Depends(current_user)) -> dict:
        with engine.begin() as conn:
            ws_guard(conn, ws, user, "owner")
            f = _file(conn, ws, fid)
            touched = remove_file(conn, ws, fid, f"file {f.filename} deleted")
            file_checks.forget_unused(conn, ws)
            changed(conn, ws, f.filename)
            audit(conn, ws, user, "file.deleted", fid, {"objects_affected": len(touched)})
        if f.storage_key:  # not for an old version whose file is gone already
            store.delete(f.storage_key)
        return {"ok": True, "objects_affected": len(touched)}

    @router.get("/workspaces/{ws}/files/{fid}/impact")
    def file_impact(ws: str, fid: str, request: Request, user: dict = Depends(current_user)) -> dict:
        """What deleting the file would change. For owners, who alone can delete it."""
        if request.headers.get("sec-fetch-site", "same-origin") != "same-origin":
            raise HTTPException(403, "Open this from the app")  # it holds locks for a while, so no other site may start it
        with engine.connect() as conn:
            view = View.load(conn, ws, ws_guard(conn, ws, user, "owner"), user["id"])
            if view.closed:  # it names the records that would go
                raise HTTPException(403, labels.refusal(conn, ws, user["id"], "owner") or labels.KEPT_OUT)
            _file(conn, ws, fid)
        try:
            return jsonable(impact.without_file(engine, ws, fid, view))
        except impact.Busy as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.get("/workspaces/{ws}/files")
    def list_files(ws: str, batch_id: str | None = None, folder_id: str | None = None, user: dict = Depends(current_user)) -> dict:
        with engine.connect() as conn, _said_plainly():
            ws_guard(conn, ws, user)
            q = sa.select(T.files).where(T.files.c.workspace_id == ws, T.files.c.deleted_at.is_(None))
            if batch_id:
                q = q.where(T.files.c.batch_id == batch_id)
            if folder_id:  # with those inside it, before the limit
                q = q.where(T.files.c.id.in_(folders.files_in(conn, ws, folder_id, 500)))
            rows = conn.execute(q.order_by(T.files.c.created_at.desc()).limit(500)).mappings().all()
            where = folders.places(conn, ws)
        return {"items": [{**{k: v for k, v in dict(r).items() if k != "storage_key"}, "folder_id": where.get(r["filename"].casefold())} for r in rows], "folder_id": folder_id}

    @router.get("/workspaces/{ws}/files/{fid}")
    def get_file(ws: str, fid: str, user: dict = Depends(current_user)) -> dict:
        with engine.connect() as conn:
            ws_guard(conn, ws, user)
            f = _file(conn, ws, fid)
            jobs = conn.execute(sa.select(T.jobs).where(T.jobs.c.file_id == fid).order_by(T.jobs.c.created_at.desc())).mappings().all()
            events = conn.execute(sa.select(T.job_events).where(T.job_events.c.file_id == fid)
                                  .order_by(T.job_events.c.id)).mappings().all()
            dss = conn.execute(sa.select(T.datasets.c.id, T.datasets.c.name, T.datasets.c.kind, T.datasets.c.row_count)
                               .where(T.datasets.c.file_id == fid)).mappings().all()
        return {"file": {k: v for k, v in f._mapping.items() if k != "storage_key"},
                "jobs": [dict(j) for j in jobs], "events": [dict(e) for e in events], "datasets": [dict(d) for d in dss]}

    @router.get("/workspaces/{ws}/files/{fid}/download")
    def download(ws: str, fid: str, user: dict = Depends(current_user)) -> dict:
        with engine.begin() as conn:
            role = ws_guard(conn, ws, user)
            view = View.load(conn, ws, role, user["id"])
            f = _file(conn, ws, fid)
            # Until a file is read, nobody knows whether it holds a hidden column, or content that a label covers.
            unread = f.status not in ("COMPLETED", "NEEDS_REVIEW")
            if unread and labels.closes_unread(conn, ws, role, user["id"]):
                raise HTTPException(403, (labels.refusal(conn, ws, user["id"], role) if role == "owner" else None) or HIDDEN)
            if fid in view.files:
                raise HTTPException(403, labels.refusal(conn, ws, user["id"], role) or labels.CLOSED_FILE)
            if view and (unread or view.columns.keys() & set(conn.execute(
                    sa.select(T.datasets.c.id).where(T.datasets.c.file_id == fid)).scalars())):
                raise HTTPException(403, HIDDEN)
            if not f.sha256 or f.duplicate_of:
                raise HTTPException(409, "No stored copy for this file")
            if not f.storage_key:
                raise HTTPException(409, NOT_KEPT)
            audit(conn, ws, user, "file.download_url", fid)
        signed = store.presign_get(f.storage_key, f.filename, 120)
        return {"url": signed.url, "expires_in": signed.expires_in}

    @router.get("/workspaces/{ws}/jobs")
    def list_jobs(ws: str, user: dict = Depends(current_user)) -> dict:
        with engine.connect() as conn:
            ws_guard(conn, ws, user)
            rows = conn.execute(sa.select(T.jobs, T.files.c.filename).select_from(
                T.jobs.join(T.files, T.files.c.id == T.jobs.c.file_id)).where(T.jobs.c.workspace_id == ws)
                .order_by(T.jobs.c.created_at.desc()).limit(200)).mappings().all()
        return {"items": [dict(r) for r in rows]}

    @router.get("/workspaces/{ws}/events")
    def events(ws: str, after: int = 0, limit: int = Query(200, le=500), user: dict = Depends(current_user)) -> dict:
        with engine.connect() as conn:
            ws_guard(conn, ws, user)
            rows = conn.execute(sa.select(T.job_events).where(T.job_events.c.workspace_id == ws, T.job_events.c.id > after)
                                .order_by(T.job_events.c.id).limit(limit)).mappings().all()
        return {"items": [dict(r) for r in rows]}

    @router.get("/workspaces/{ws}/events/stream")
    async def event_stream(ws: str, request: Request, after: int = 0) -> StreamingResponse:
        user = await run_in_threadpool(user_from_request, engine, request)

        def check():
            with engine.connect() as conn:
                ws_guard(conn, ws, user)
                if after == 0:
                    return conn.execute(sa.select(sa.func.coalesce(sa.func.max(T.job_events.c.id), 0))
                                        .where(T.job_events.c.workspace_id == ws)).scalar()
                return after
        start = await run_in_threadpool(check)

        def fetch(last: int):
            with engine.connect() as conn:
                role = membership(conn, ws, user)
                if role is None or Rows.load(conn, ws, user["id"], role).limited:
                    return None  # taken out or limited since the stream opened
                return [dict(r) for r in conn.execute(sa.select(T.job_events).where(
                    T.job_events.c.workspace_id == ws, T.job_events.c.id > last).order_by(T.job_events.c.id).limit(200)).mappings()]

        async def gen():
            last = start
            idle = 0.0
            yield f"event: ready\ndata: {json.dumps({'after': last})}\n\n"
            for _ in range(2400):  # ~30 minutes, then the browser reconnects
                if await request.is_disconnected():
                    break
                rows = await run_in_threadpool(fetch, last)
                if rows is None:
                    break
                for r in rows:
                    last = r["id"]
                    yield f"id: {r['id']}\nevent: job\ndata: {json.dumps(jsonable(r))}\n\n"
                idle = 0 if rows else idle + 0.75
                if idle >= 15:
                    idle = 0
                    yield ": keep-alive\n\n"
                await asyncio.sleep(0.75)
        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"cache-control": "no-store", "x-accel-buffering": "no"})

    # Local development storage (the S3 backend signs URLs on the bucket instead).
    if isinstance(store, LocalObjectStore):
        @router.put("/local-store/{token}", include_in_schema=False)
        async def local_put(token: str, request: Request) -> dict:
            try:
                payload = store.verify_token(token, "PUT")
            except StorageError as exc:
                raise HTTPException(403, str(exc)) from exc
            buf = bytearray()
            async for chunk in request.stream():
                buf.extend(chunk)
                if len(buf) > settings.max_file_bytes:
                    raise HTTPException(413, "Object larger than allowed")
            await run_in_threadpool(store.write, payload["k"], bytes(buf), "")
            return {"ok": True}

        @router.get("/local-store/{token}", include_in_schema=False)
        def local_get(token: str) -> Response:
            try:
                payload = store.verify_token(token, "GET")
            except StorageError as exc:
                raise HTTPException(403, str(exc)) from exc
            data = store.read(payload["k"], settings.max_file_bytes)
            name = re.sub(r"[^A-Za-z0-9._ -]", "_", payload.get("f", "download"))
            return Response(data, media_type="application/octet-stream",
                            headers={"content-disposition": f'attachment; filename="{name}"'})

    # ---------------------------------------------------------------- datasets
    @router.get("/workspaces/{ws}/datasets")
    def list_datasets(ws: str, user: dict = Depends(current_user)) -> dict:
        with engine.connect() as conn:
            view = View.load(conn, ws, ws_guard(conn, ws, user), user["id"])
            rows = conn.execute(sa.select(T.datasets.c.id, T.datasets.c.name, T.datasets.c.kind, T.datasets.c.row_count,
                                          T.datasets.c.columns, T.datasets.c.quality, T.datasets.c.schema_version,
                                          T.datasets.c.updated_at, T.datasets.c.file_id, T.datasets.c.object_type_id,
                                          T.files.c.filename, T.object_types.c.name.label("object_type"))
                                .select_from(T.datasets.outerjoin(T.files, T.files.c.id == T.datasets.c.file_id)
                                             .outerjoin(T.object_types, T.object_types.c.id == T.datasets.c.object_type_id))
                                .where(T.datasets.c.workspace_id == ws, sa.or_(T.files.c.deleted_at.is_(None),
                                                                              T.datasets.c.file_id.is_(None)))
                                .order_by(T.datasets.c.updated_at.desc())).mappings().all()
        return {"items": [{**r, "columns": view.columns_of(r["id"], r["columns"]), "quality": view.about_table(r["id"], r["quality"]),
                           "closed": r["id"] in view.tables} for r in rows]}

    def _dataset(conn, ws, did):
        d = conn.execute(sa.select(T.datasets).where(T.datasets.c.id == did, T.datasets.c.workspace_id == ws)).mappings().first()
        if d is None:
            raise HTTPException(404, "Dataset not found")
        return d

    @router.get("/workspaces/{ws}/datasets/{did}")
    def get_dataset(ws: str, did: str, user: dict = Depends(current_user)) -> dict:
        with engine.connect() as conn:
            role = ws_guard(conn, ws, user)
            view = View.load(conn, ws, role, user["id"])
            d = _dataset(conn, ws, did)
            maps = conn.execute(sa.select(T.mappings, T.object_types.c.name.label("object_type")).select_from(
                T.mappings.outerjoin(T.object_types, T.object_types.c.id == T.mappings.c.object_type_id))
                .where(T.mappings.c.dataset_id == did)).mappings().all()
            versions = conn.execute(sa.select(T.schema_versions).where(T.schema_versions.c.dataset_id == did)
                                    .order_by(T.schema_versions.c.version)).mappings().all()
            f = conn.execute(sa.select(T.files.c.id, T.files.c.filename, T.files.c.sha256, T.files.c.created_at)
                             .where(T.files.c.id == d["file_id"])).mappings().first()
            combined = conn.execute(sa.select(T.made_files.c.file_id).where(T.made_files.c.file_id == d["file_id"])).first() is not None
            checks = {"checks": file_checks.brief_of(conn, ws, did)} if role == "owner" and did not in view.tables and file_checks.may_have(conn, ws, did) else {}
        return {"dataset": {**d, **checks, "combined": combined, "columns": view.columns_of(did, d["columns"]),
                            "quality": view.about_table(did, d["quality"]), "closed": did in view.tables,
                            "profile": view.row(did, d["profile"])},
                "mappings": [view.mapping(m) for m in maps],
                "schema_versions": [{**v, "columns": view.columns_of(did, v["columns"])} for v in versions],
                "file": dict(f) if f else None}

    @router.get("/workspaces/{ws}/datasets/{did}/rows")
    def dataset_rows(ws: str, did: str, page: int = Query(1, ge=1), size: int = Query(50, ge=1, le=500),
                     q: str = Query("", max_length=200), sort: str = Query("", max_length=200),
                     direction: Literal["asc", "desc"] = "asc", filter_column: str = Query("", max_length=200),
                     filter_value: str = Query("", max_length=200), user: dict = Depends(current_user)) -> dict:
        with engine.connect() as conn:
            view = View.load(conn, ws, ws_guard(conn, ws, user), user["id"])
            d = _dataset(conn, ws, did)
            rows = conn.execute(sa.select(T.records.c.id, T.records.c.row_number, T.records.c.location, T.records.c.data,
                                          T.records.c.normalized, T.records.c.object_id)
                                .where(T.records.c.dataset_id == did).order_by(T.records.c.row_number)
                                .limit(settings.max_rows_per_file + 10)).mappings().all()
        items = [{**r, "data": view.row(did, r["data"]), "normalized": view.row(did, r["normalized"])} for r in rows]
        if q:
            items = [r for r in items if S.row_has(r["data"], S.terms(q))]
        if filter_column and filter_value:
            fv = filter_value.lower()
            items = [r for r in items if fv in str(r["data"].get(filter_column, "")).lower()]
        if sort and any(c["name"] == sort for c in d["columns"]):
            def k(r):
                v = r["normalized"].get(sort)
                return (v is None, (0, v) if isinstance(v, (int, float)) else (1, str(v)))
            items.sort(key=k, reverse=direction == "desc")
        total = len(items)
        start = (page - 1) * size
        return {"total": total, "page": page, "size": size, "columns": view.columns_of(did, d["columns"]),
                "items": items[start:start + size]}

    @router.get("/workspaces/{ws}/datasets/{did}/export.csv")
    def export_dataset(ws: str, did: str, user: dict = Depends(current_user)) -> Response:
        with engine.begin() as conn:
            view = View.load(conn, ws, ws_guard(conn, ws, user), user["id"])
            d = _dataset(conn, ws, did)
            rows = conn.execute(sa.select(T.records.c.data).where(T.records.c.dataset_id == did)
                                .order_by(T.records.c.row_number)).scalars().all()
            audit(conn, ws, user, "dataset.exported", did, {"rows": len(rows)})
        buf = io.StringIO()
        cols = [c["name"] for c in view.columns_of(did, d["columns"]) if not c.get("hidden")]
        w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            # Neutralise spreadsheet formula injection in exported cells.
            w.writerow({k: ("'" + v if isinstance(v, str) and v[:1] in "=+-@" else v) for k, v in r.items()})
        safe = re.sub(r"[^A-Za-z0-9._-]", "_", d["name"])[:80]
        return Response(buf.getvalue(), media_type="text/csv",
                        headers={"content-disposition": f'attachment; filename="{safe}.csv"'})

    # ---------------------------------------------------------------- ontology
    @router.get("/workspaces/{ws}/ontology")
    def ontology(ws: str, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        with DR.reading(engine, ws, user, draft) if draft else engine.connect() as conn:
            role = ws_guard(conn, ws, user)
            view = View.load(conn, ws, role, user["id"])
            at, rights = folders.within(conn, ws, T.folder_types), folders.Rights(conn, ws, user["id"], role)
            metrics, sees_all = set(conn.execute(sa.select(T.measures.c.name).where(T.measures.c.workspace_id == ws)).scalars()), labels.sees_all(conn, ws, user["id"], role)
            types = conn.execute(sa.select(T.object_types).where(T.object_types.c.workspace_id == ws)
                                 .order_by(T.object_types.c.created_at)).mappings().all()
            counts = dict(conn.execute(sa.select(T.objects.c.object_type_id, sa.func.count()).where(
                T.objects.c.workspace_id == ws, T.objects.c.status == "active").group_by(T.objects.c.object_type_id)).all())
            ltypes = conn.execute(sa.select(T.link_types).where(T.link_types.c.workspace_id == ws)).mappings().all()
            lcounts = dict(conn.execute(sa.select(T.links.c.link_type_id, sa.func.count()).where(
                T.links.c.workspace_id == ws, T.links.c.status == "active").group_by(T.links.c.link_type_id)).all())
            maps = conn.execute(sa.select(T.mappings, T.datasets.c.name.label("dataset")).select_from(
                T.mappings.join(T.datasets, T.datasets.c.id == T.mappings.c.dataset_id))
                .where(T.mappings.c.workspace_id == ws)).mappings().all()
            limits: dict[str, dict[str, str]] = {}
            for v in conn.execute(sa.select(T.property_visibility).where(T.property_visibility.c.workspace_id == ws)):
                limits.setdefault(v.object_type_id, {})[v.property] = v.visible_to
            labelled = labels.on_properties(conn, ws)
            interfaces, shared = list_interfaces(conn, ws), shared_properties.listed(conn, ws)
            calculated, written = formulas.listed(conn, ws), code_functions.own(conn, ws)
            for_a_record = code_functions.for_a_record(conn, ws)
            goals = value_links.goals(conn, ws)
            sizes, detailed = link_limits.summary(conn, ws), detailed_links.listed(conn, ws)
            by_id = {t["id"]: dict(t) for t in types}
            changes = conn.execute(sa.select(T.ontology_changes).where(T.ontology_changes.c.workspace_id == ws)
                                    .order_by(T.ontology_changes.c.version.desc()).limit(200)).mappings().all()
            versions = [{**v, "change": {**c, "updated": P.unnamed(conn, ws, view, c["updated"])} if (c := v["change"] or {}).get("updated") else c} for v in changes]
        return {"object_types": [{**t, "object_count": counts.get(t["id"], 0), "folder_id": at.get(t["id"]), "may_change": rights.may(at.get(t["id"])), "properties": [
                    {**p, "visible_to": limits.get(t["id"], {}).get(p["name"], "viewer"),
                     "labels": labelled.get((t["id"], p["name"]), [])} for p in view.described(t["id"], t["properties"])],
                                  "formulas": calculated.get(t["id"], []), "linked": linked.names(linked.ends(by_id, ltypes, t["id"]))}
                                 for t in types],
                "interfaces": interfaces, "shared_properties": shared,
                "formula_functions": [{"use": use, "what": what} for _, use, what in {**formulas.FUNCTIONS, **written}.values()]
                + [{"use": use, "what": what} for use, what in linked.FUNCTIONS.values()] + for_a_record,
                "detailed_links": detailed,
                "link_types": [{**dict(lk), "link_count": lcounts.get(lk["id"], 0), "target_property": goals.get(lk["id"]), "one_target": False, "one_source": False,
                                "most_targets": 0, "most_sources": 0, "over_limit": 0, **sizes.get(lk["id"], {})} for lk in ltypes],
                "mappings": [view.mapping(m) for m in maps], "versions": [{**v, "change": P.FM.history(v["change"], types, view)} for v in versions
                                                                                    if P.M.told(v["change"], metrics, view, sees_all)]}

    @router.put("/workspaces/{ws}/ontology/types")
    def add_type(ws: str, body: P.MD.NewType, folder_id: str | None = Query(None, max_length=40), user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """Write down an object type before there is a file about it. ``folder_id`` is where it is made."""
        return P.ask(engine, ws, user, "save_type", body, folder_id or "", draft=draft)

    @router.delete("/workspaces/{ws}/ontology/types/{tid}")
    def delete_type(ws: str, tid: str, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """Take away a type that never had a record and that nothing uses."""
        return P.ask(engine, ws, user, "delete_type", P.Named(name=_called(ws, user, T.object_types, tid, draft)), tid, draft=draft)

    @router.put("/workspaces/{ws}/ontology/types/{tid}/properties")
    def save_property(ws: str, tid: str, body: P.MD.AnyProperty, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """Add a property to a type, or change what it means."""
        return P.ask(engine, ws, user, "save_property", body, tid, draft=draft)

    @router.delete("/workspaces/{ws}/ontology/types/{tid}/properties/{name}")
    def delete_property(ws: str, tid: str, name: str, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """Take a property off a type that never had a value for it."""
        return P.ask(engine, ws, user, "delete_property", P.Named(name=name), tid, draft=draft)

    @router.put("/workspaces/{ws}/ontology/types/{tid}/property-groups")
    def group_properties(ws: str, tid: str, body: P.TG.PropertyGroup, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """Say which properties belong together, so that their values never come from sources that disagree."""
        return P.ask(engine, ws, user, "save_property_group", body, tid, draft=draft)

    @router.delete("/workspaces/{ws}/ontology/types/{tid}/property-groups/{name:path}")
    def ungroup_properties(ws: str, tid: str, name: str, was: list[str] | None = Query(default=None, max_length=20),
                           user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """``was`` is what the group had when the person opened it, so that nobody's later change is lost."""
        return P.ask(engine, ws, user, "delete_property_group", P.TG.Ungroup(name=name, was=was), tid, draft=draft)

    @router.put("/workspaces/{ws}/ontology/links")
    def add_link_type(ws: str, body: P.MD.NewLink, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """Write down that records of two types can be linked, and which column of a file says so."""
        return P.ask(engine, ws, user, "save_link", body, draft=draft)

    @router.get("/workspaces/{ws}/ontology/links/suggestions")
    def suggested_links(ws: str, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """Properties whose values are what identifies the records of another type, for a person to make links of."""
        with DR.reading(engine, ws, user, draft) if draft else engine.connect() as conn:
            ws_guard(conn, ws, user, "editor")
            return {"items": value_links.suggestions(conn, ws)}

    @router.delete("/workspaces/{ws}/ontology/links/{lid}")
    def delete_link_type(ws: str, lid: str, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """Take away a link that never joined two records."""
        return P.ask(engine, ws, user, "delete_link", P.Named(name=_called(ws, user, T.link_types, lid, draft)), lid, draft=draft)

    def _called(ws: str, user: dict, table: sa.Table, rid: str, draft: str | None) -> str:
        """The name of a type or link, which the review task and the audit log then show."""
        with DR.reading(engine, ws, user, draft) if draft else engine.connect() as conn:
            P.may_ask(conn, ws, user)
            name = conn.execute(sa.select(table.c.name).where(table.c.workspace_id == ws, table.c.id == rid)).scalar()
        if name is None:
            raise HTTPException(404, "Not found")
        return name

    @router.patch("/workspaces/{ws}/ontology/types/{tid}")
    def patch_type(ws: str, tid: str, body: P.TypePatch, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        return P.ask(engine, ws, user, "update_type", body, tid, draft=draft)

    @router.get("/workspaces/{ws}/flow")
    def data_flow(ws: str, user: dict = Depends(current_user)) -> dict:
        """Where data comes in, what is made from it and what uses it. For readers from whom nothing is hidden."""
        with engine.connect() as conn:
            role = ws_guard(conn, ws, user)
            return jsonable(flow(conn, ws, role, View.load(conn, ws, role, user["id"])))

    @router.get("/workspaces/{ws}/ontology/types/{tid}/usage")
    def type_usage(ws: str, tid: str, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """What feeds each property of a type, and what would notice if it changed."""
        with DR.reading(engine, ws, user, draft) if draft else engine.connect() as conn:
            role = ws_guard(conn, ws, user)
            found = impact.usage(conn, ws, tid, role, View.load(conn, ws, role, user["id"]))
        if found is None:
            raise HTTPException(404, "Object type not found")
        return found

    @router.post("/workspaces/{ws}/ontology/types/{tid}/rename-property")
    def rename(ws: str, tid: str, body: P.RenameBody, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """Rename a property on the type and in everything that uses it."""
        return P.ask(engine, ws, user, "rename_property", body, tid, draft=draft)

    @router.put("/workspaces/{ws}/ontology/types/{tid}/format")
    def format_property(ws: str, tid: str, body: P.FM.PropertyFormat, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """Choose how the values of a property are shown. The values themselves stay as they are."""
        return P.ask(engine, ws, user, "format_property", body, tid, draft=draft)

    @router.get("/workspaces/{ws}/ontology/formats")
    def list_formats(ws: str, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """How values are shown: object type or interface, then property, then its format."""
        with DR.reading(engine, ws, user, draft) if draft else engine.connect() as conn:
            role = ws_guard(conn, ws, user)
            return {"formats": P.FM.listed(conn, ws, View.load(conn, ws, role, user["id"]))}

    @router.put("/workspaces/{ws}/ontology/types/{tid}/visibility")
    def set_visibility(ws: str, tid: str, body: VisibilityBody, user: dict = Depends(current_user)) -> dict:
        """Choose the lowest role that sees one property's values. Agents and webhooks count as viewers."""
        with engine.begin() as conn:
            ws_guard(conn, ws, user, "owner")
            try:
                also = shared_properties.hide(conn, ws, tid, body.property, body.visible_to)
            except LookupError as exc:
                raise HTTPException(404, str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            changed(conn, ws)
            audit(conn, ws, user, "ontology.visibility_set", tid, {**body.model_dump(), **({"also": also} if also else {})})
        return {"ok": True, **({"also": also} if also else {})}

    @router.get("/workspaces/{ws}/ontology/types/{tid}/matching")
    def how_matched(ws: str, tid: str, user: dict = Depends(current_user)) -> dict:
        """How duplicates of this type are found, and what people's decisions would teach."""
        with engine.connect() as conn, P.answering():
            role = ws_guard(conn, ws, user, "owner")
            return matching.shown(conn, ws, tid, View.load(conn, ws, role, user["id"]))

    @router.put("/workspaces/{ws}/ontology/types/{tid}/matching")
    def set_matching(ws: str, tid: str, body: matching.Matching, user: dict = Depends(current_user)) -> dict:
        """Change how they are found, and compare all records again soon. Saving without a change only compares again."""
        with engine.begin() as conn, P.answering():
            role = ws_guard(conn, ws, user, "owner")
            matching.save(conn, ws, tid, body, View.load(conn, ws, role, user["id"]), user)
            audit(conn, ws, user, "ontology.matching_set", tid, {"ask": body.ask, "learn": body.learn})
        return {"ok": True}

    @router.get("/workspaces/{ws}/ontology/types/{tid}/duplicates")
    def many_duplicates(ws: str, tid: str, at_least: float = Query(0.99, ge=0.9, le=1), alike: bool = True, user: dict = Depends(current_user)) -> dict:
        """How many open suggestions are this certain, some of them, and what was merged like this before."""
        with engine.connect() as conn, P.answering():
            ws_guard(conn, ws, user, "owner")
            return merging.shown(conn, ws, tid, merging.Many(at_least=at_least, alike=alike), user)

    @router.post("/workspaces/{ws}/ontology/types/{tid}/duplicates")
    def merge_many(ws: str, tid: str, body: merging.Many, user: dict = Depends(current_user)) -> dict:
        """Merge all pairs that are this certain, in the background."""
        with engine.begin() as conn, P.answering():
            ws_guard(conn, ws, user, "owner")
            run = merging.start(conn, ws, tid, body, user)
            audit(conn, ws, user, "review.merge_many", tid, {**body.model_dump(), **run})
        return run

    @router.post("/workspaces/{ws}/ontology/types/{tid}/duplicates/{mrid}/undo")
    def unmerge_many(ws: str, tid: str, mrid: str, user: dict = Depends(current_user)) -> dict:
        with engine.begin() as conn, P.answering():
            ws_guard(conn, ws, user, "owner")
            merging.take_back(conn, ws, tid, mrid, user)
            audit(conn, ws, user, "review.unmerge_many", tid, {"id": mrid})
        return {"ok": True}

    @router.put("/workspaces/{ws}/ontology/links/{lid}/limit")
    def limit_link(ws: str, lid: str, body: P.LinkLimitBody, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """Say that a record may have only one link of this type, at either end or both."""
        return P.ask(engine, ws, user, "limit_link", body, lid, draft=draft)

    @router.get("/workspaces/{ws}/ontology/links/{lid}/over")
    def over_limit(ws: str, lid: str, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """The records that have more links than the limit allows."""
        with DR.reading(engine, ws, user, draft) if draft else engine.connect() as conn:
            ws_guard(conn, ws, user)
            try:
                return link_limits.over(conn, ws, lid)
            except LookupError as exc:
                raise HTTPException(404, str(exc)) from exc

    @router.put("/workspaces/{ws}/ontology/detailed-links")
    def save_detailed_link(ws: str, body: detailed_links.DetailedLink, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """Name the link between two types that the records in between make, or change the one with this name."""
        return P.ask(engine, ws, user, "save_detailed_link", body, draft=draft)

    @router.delete("/workspaces/{ws}/ontology/detailed-links/{name}")
    def delete_detailed_link(ws: str, name: str, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        return P.ask(engine, ws, user, "delete_detailed_link", P.Named(name=name), draft=draft)

    @router.put("/workspaces/{ws}/ontology/shared-properties")
    def save_shared_property(ws: str, body: shared_properties.SharedProperty, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """Give several types one property with one name and meaning, or change the one with this name."""
        return P.ask(engine, ws, user, "save_shared_property", body, draft=draft)

    @router.delete("/workspaces/{ws}/ontology/shared-properties/{name}")
    def delete_shared_property(ws: str, name: str, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """Each type keeps the property as one of its own."""
        return P.ask(engine, ws, user, "delete_shared_property", P.Named(name=name), draft=draft)

    @router.patch("/workspaces/{ws}/ontology/mappings/{mid}")
    def patch_mapping(ws: str, mid: str, body: P.MappingPatch, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        return P.ask(engine, ws, user, "update_mapping", body, mid, draft=draft)

    # ---------------------------------------------------------------- objects & graph
    @router.get("/workspaces/{ws}/objects")
    def list_objects(ws: str, type_id: str | None = None, q: str = Query("", max_length=200),
                     page: int = Query(1, ge=1), size: int = Query(50, ge=1, le=200),
                     include_stubs: bool = True, user: dict = Depends(current_user)) -> dict:
        """``type_id`` may also name an interface. Each object then carries ``shared``, its values under the interface's names."""
        with engine.connect() as conn:
            role = ws_guard(conn, ws, user)
            view, seen_rows = View.load(conn, ws, role, user["id"]), Rows.load(conn, ws, user["id"], role)
            shape = interface_target(conn, ws, type_id) if type_id and type_id.startswith("if_") else None
            base, order = sa.select(T.objects).where(T.objects.c.workspace_id == ws, T.objects.c.status == "active"), []
            if type_id:
                base = base.where(T.objects.c.object_type_id.in_(shape.type_ids if shape else [type_id]))
            if seen_rows.limited:
                base = base.where(seen_rows.where())
            if not include_stubs:
                base = base.where(T.objects.c.is_stub.is_(False))
            if q:
                matches, order = S.objects(conn, ws, q, view)
                base = base.where(matches)
            total = conn.execute(sa.select(sa.func.count()).select_from(base.subquery())).scalar_one()
            rows = list(conn.execute(base.order_by(*(order or [T.objects.c.title, T.objects.c.id]))
                                     .offset((page - 1) * size).limit(size)))
            types = G._type_map(conn, ws)
        items = []
        for r in rows:
            seen = view.props(r.object_type_id, r.properties)
            items.append({**G.node_view(r, types), "properties": seen, "updated_at": r.updated_at,
                          **({"shared": shape.read(r.object_type_id, seen)} if shape else {})})
        return {"total": total, "items": items}

    @router.get("/workspaces/{ws}/objects/{oid}")
    def get_object(ws: str, oid: str, user: dict = Depends(current_user)) -> dict:
        with engine.connect() as conn:
            role = ws_guard(conn, ws, user)
            view, rows = View.load(conn, ws, role, user["id"]), Rows.load(conn, ws, user["id"], role)
            d = G.object_detail(conn, ws, oid, view, rows)
            if d is None:
                raise HTTPException(404, "Object not found")
            try:
                d["calculated"] = formulas.on_object(conn, ws, d, view, rows)
            except AX.ActionError as exc:  # code over very many linked records
                raise HTTPException(exc.status, str(exc)) from exc
            d["detailed_links"] = detailed_links.on_object(conn, ws, oid, d["object"]["type_id"], view, rows)
        return d

    @router.get("/workspaces/{ws}/objects/{oid}/timeline")
    def object_timeline(ws: str, oid: str, on: date | None = None, known: date | None = None,
                        user: dict = Depends(current_user)) -> dict:
        """The dated rows about an object, and with ``on`` the values and links that were true that day.

        With ``known`` too, the values are the ones DataGram held at the end of that day."""
        if known and not on:
            raise HTTPException(422, "Give the day it is about in 'on' as well")
        with engine.connect() as conn:
            role = ws_guard(conn, ws, user)
            rows = Rows.load(conn, ws, user["id"], role)
            if rows.limited and known:  # it may have been merged with an object they cannot see
                raise HTTPException(403, row_limits.CLOSED)
            d = V.timeline(conn, ws, oid, on and on.isoformat(), View.load(conn, ws, role, user["id"]), known, rows)
        if d is None:
            raise HTTPException(404, "Object not found")
        return d

    @router.get("/workspaces/{ws}/objects/{oid}/lineage")
    def object_lineage(ws: str, oid: str, property: str | None = None, user: dict = Depends(current_user)) -> dict:
        with engine.connect() as conn:
            d = G.lineage(conn, ws, oid, property, View.load(conn, ws, ws_guard(conn, ws, user), user["id"]))
        if not d:
            raise HTTPException(404, "Object not found")
        return d

    @router.post("/workspaces/{ws}/objects/{oid}/properties")
    def edit_property(ws: str, oid: str, body: PropertyEdit, user: dict = Depends(current_user)) -> dict:
        with engine.begin() as conn:
            view = View.load(conn, ws, ws_guard(conn, ws, user, "editor"), user["id"])
            if view and view.hides(conn.execute(sa.select(T.objects.c.object_type_id).where(
                    T.objects.c.id == oid, T.objects.c.workspace_id == ws)).scalar(), body.property):
                raise HTTPException(403, HIDDEN)
            try:
                effect = AX.set_property(conn, ws, oid, body.property, body.value, user["email"], body.note, without=body.without)
            except AX.ActionError as exc:
                raise HTTPException(exc.status, str(exc)) from exc
            run_id = AX.record_edit(conn, ws, oid, effect, user, body.note)
            audit(conn, ws, user, "action.update_property", oid, {"property": body.property, "note": body.note})
        return {"ok": True, "run_id": run_id}

    @router.post("/workspaces/{ws}/objects/{oid}/properties/together")
    def edit_properties(ws: str, oid: str, body: PropertiesEdit, user: dict = Depends(current_user)) -> dict:
        """Change several properties of a record as one edit, which is undone as one too."""
        with engine.begin() as conn:
            view = View.load(conn, ws, ws_guard(conn, ws, user, "editor"), user["id"])
            type_id = conn.execute(sa.select(T.objects.c.object_type_id).where(T.objects.c.id == oid, T.objects.c.workspace_id == ws)).scalar()
            if any(view.hides(type_id, p) for p in body.values):
                raise HTTPException(403, HIDDEN)
            try:
                effects = [AX.set_property(conn, ws, oid, p, v, user["email"], body.note) for p, v in body.values.items()]
            except AX.ActionError as exc:
                raise HTTPException(exc.status, str(exc)) from exc
            run_id = AX.record_edit(conn, ws, oid, effects[0], user, body.note, also=effects[1:])
            audit(conn, ws, user, "action.update_property", oid, {"property": ", ".join(body.values), "note": body.note})
        return {"ok": True, "run_id": run_id}

    # ------------------------------------------------ files attached to a record
    def _attached(conn, ws: str, oid: str, user: dict, role: str) -> tuple[View, Rows, list[dict]]:
        """The files of a record that this person may see."""
        view, rows = View.load(conn, ws, role, user["id"]), Rows.load(conn, ws, user["id"], role)
        o = conn.execute(sa.select(T.objects).where(T.objects.c.id == oid, T.objects.c.workspace_id == ws)).first()
        if o is None or not rows.among(conn, ws, {oid}):
            raise HTTPException(404, "Object not found")
        # A limited member sees what the record says now, and none of its history.
        return view, rows, [a for a in attached.of(conn, ws, oid) if not view.hides(o.object_type_id, a["property"]) and (
            not rows.limited or a["id"] in attached.numbers((o.properties or {}).get(a["property"])))]

    def _one_attached(found: list[dict], aid: str) -> dict:
        a = next((a for a in found if a["id"] == aid), None)
        if a is None:
            raise HTTPException(404, "This record has no such file")
        if a["deleted_at"]:
            raise HTTPException(410, f"{a['filename']} was deleted for good")
        return a

    async def _file_in(request: Request) -> bytes:
        try:
            return await attached.taken_in(request.stream(), settings.max_file_bytes)
        except attached.AttachError as exc:
            raise HTTPException(exc.status, str(exc)) from exc

    def _store(aid: str, key: str, body: bytes) -> None:
        try:
            attached.put(engine, store, aid, key, body)
        except attached.AttachError as exc:
            raise HTTPException(exc.status, str(exc)) from exc

    def _clear_away(ws: str) -> None:
        attached.clear_away(engine, store, ws)

    @router.post("/workspaces/{ws}/action-files")
    async def upload_for_action(ws: str, request: Request, filename: str = Query(max_length=300), user: dict = Depends(current_user)) -> dict:
        """Upload a file for an input of an action. The value that this returns is what the action is given. Only the person
        who uploaded it can use it, once, and without an action it is deleted after a day."""
        def allowed(conn, size: int) -> None:
            try:
                attached.room(conn, ws, size, settings.workspace_quota_bytes)
            except attached.AttachError as exc:
                raise HTTPException(exc.status, str(exc)) from exc

        def before() -> None:
            with engine.connect() as conn:
                ws_guard(conn, ws, user, "editor")
            _clear_away(ws)  # first, as it can be what makes room
            with engine.connect() as conn:
                allowed(conn, 0)
        await run_in_threadpool(before)
        name, body = attached.clean_name(filename), await _file_in(request)

        def save() -> dict:
            def again(conn, size: int) -> None:
                ws_guard(conn, ws, user, "editor")
                allowed(conn, size)
            try:
                return attached.wait_for_action(engine, store, ws, name, body, user["email"], again,
                                                lambda conn, aid: audit(conn, ws, user, "action.file_uploaded", aid, {"size": len(body)}))
            except attached.AttachError as exc:
                raise HTTPException(exc.status, str(exc)) from exc
        return await run_in_threadpool(save)

    @router.get("/workspaces/{ws}/action-runs/{rid}/files/{aid}")
    def waiting_file(ws: str, rid: str, aid: str, user: dict = Depends(current_user)) -> dict:
        """A link to a file that waits for approval with an action, for whoever decides. It works for two minutes."""
        with engine.begin() as conn:
            role = ws_guard(conn, ws, user)
            seen = AX.seen_runs(conn, ws, View.load(conn, ws, role, user["id"]), T.action_runs.c.id == rid)
            a = attached.held(conn, ws, rid, aid) if seen else None
            if a is None:
                raise HTTPException(404, "No such file waits here. Once an action is applied, its file is on the record")
            if labels.closes_unread(conn, ws, role, user["id"]):
                raise HTTPException(403, HIDDEN)
            audit(conn, ws, user, "object.file_downloaded", rid, {"property": a["property"], "attachment": aid})
        signed = store.presign_get(a["storage_key"], _safe_name(a["filename"]), 120)
        return {"url": signed.url, "expires_in": signed.expires_in}

    @router.get("/workspaces/{ws}/objects/{oid}/attachments")
    def list_attached(ws: str, oid: str, user: dict = Depends(current_user)) -> dict:
        """The files that the record has, and those it had."""
        with engine.connect() as conn:
            _, _, found = _attached(conn, ws, oid, user, ws_guard(conn, ws, user))
            words = attached_text.states(conn, [a["id"] for a in found])
        return {"items": [{**{k: a[k] for k in ("id", "property", "filename", "size_bytes", "uploaded_by", "created_at", "deleted_at", "current")},
                           "words": words.get(a["id"], "waiting")} for a in found],
                "max_bytes": min(settings.max_file_bytes, attached.MAX_BYTES)}

    @router.post("/workspaces/{ws}/objects/{oid}/attachments")
    async def attach_file(ws: str, oid: str, request: Request, filename: str = Query(max_length=300), property: str = Query(max_length=120),
                          note: str = Query(default="", max_length=1000), user: dict = Depends(current_user)) -> dict:
        """Attach the file in the request body to a property of a record. It is kept as it is and never read."""
        def allowed(conn, size: int) -> None:
            view = View.load(conn, ws, ws_guard(conn, ws, user, "editor"), user["id"])
            o = conn.execute(sa.select(T.objects.c.object_type_id, T.objects.c.status).where(T.objects.c.id == oid, T.objects.c.workspace_id == ws)).first()
            if o is None or o.status != "active":
                raise HTTPException(404, "Object not found")
            if view.hides(o.object_type_id, property):
                raise HTTPException(403, HIDDEN)
            t = conn.execute(sa.select(T.object_types.c.properties).where(T.object_types.c.id == o.object_type_id)).scalar() or []
            if not any(p["name"] == property and attached.holds(p.get("type")) for p in t):
                raise HTTPException(422, f"{property} does not hold a file. Choose that kind for it under Ontology first")
            try:
                attached.room(conn, ws, size, settings.workspace_quota_bytes)
            except attached.AttachError as exc:
                raise HTTPException(exc.status, str(exc)) from exc

        def before() -> None:
            with engine.connect() as conn:
                allowed(conn, 0)
        await run_in_threadpool(before)
        name = attached.clean_name(filename)
        body = await _file_in(request)

        def save() -> dict:
            aid = T.new_id("at")
            key = attached.stored_as(ws, aid, name)
            with engine.begin() as conn:  # again, now that its size is known, and before anything is stored
                allowed(conn, len(body))
                attached.keep(conn, ws, aid, "", "", name, body, key, user["email"])
            _store(aid, key, body)
            try:
                with engine.begin() as conn:
                    allowed(conn, 0)
                    try:
                        effect = AX.set_property(conn, ws, oid, property, attached.value(name, aid), user["email"], note, attaching=True)
                    except AX.ActionError as exc:
                        raise HTTPException(exc.status, str(exc)) from exc
                    if not attached.put_on(conn, aid, oid, property):
                        raise HTTPException(409, "The upload took too long. Try again")
                    run_id = AX.record_edit(conn, ws, oid, effect, user, note)
                    audit(conn, ws, user, "object.file_attached", oid, {"property": property, "attachment": aid, "size": len(body)})
            except BaseException:  # nothing says this file, so it is not kept
                attached.give_up(engine, aid)
                _clear_away(ws)
                raise
            return {"id": aid, "value": effect["value"], "run_id": run_id}
        return await run_in_threadpool(save)

    @router.get("/workspaces/{ws}/objects/{oid}/attachments/{aid}")
    def attached_url(ws: str, oid: str, aid: str, user: dict = Depends(current_user)) -> dict:
        """A link to the file that works for two minutes."""
        with engine.begin() as conn:
            role = ws_guard(conn, ws, user)
            a = _one_attached(_attached(conn, ws, oid, user, role)[2], aid)
            if labels.closes_unread(conn, ws, role, user["id"]):  # nobody looks for what a label covers in it
                raise HTTPException(403, HIDDEN)
            audit(conn, ws, user, "object.file_downloaded", oid, {"property": a["property"], "attachment": aid})
        signed = store.presign_get(a["storage_key"], _safe_name(a["filename"]), 120)
        return {"url": signed.url, "expires_in": signed.expires_in}

    @router.get("/workspaces/{ws}/objects/{oid}/attachments/{aid}/picture")
    def attached_picture(ws: str, oid: str, aid: str, user: dict = Depends(current_user)) -> Response:
        """A picture for the page of the record. Whoever cannot download the file cannot see it here either."""
        with engine.begin() as conn:
            role = ws_guard(conn, ws, user)
            a = _one_attached(_attached(conn, ws, oid, user, role)[2], aid)
            if labels.closes_unread(conn, ws, role, user["id"]):
                raise HTTPException(403, HIDDEN)
            if a["size_bytes"] > attached.MAX_SHOWN:
                raise HTTPException(413, f"A picture is shown up to {attached.MAX_SHOWN // (1024 * 1024)} MB. Download this one")
            audit(conn, ws, user, "object.file_shown", oid, {"property": a["property"], "attachment": aid})
        try:
            body = store.read(a["storage_key"], attached.MAX_SHOWN)
        except (StorageError, OSError) as exc:
            raise HTTPException(502, "The picture could not be read. Try again") from exc
        if (kind := attached.picture(body)) is None:
            raise HTTPException(415, "This file is not a picture that can be shown. Download it")
        return Response(body, media_type=kind, headers={
            "content-disposition": "inline", "cache-control": "private, no-store", "cross-origin-resource-policy": "same-origin",
            "content-security-policy": "default-src 'none'; sandbox"})

    @router.delete("/workspaces/{ws}/objects/{oid}/attachments/{aid}")
    def delete_attached(ws: str, oid: str, aid: str, user: dict = Depends(current_user)) -> dict:
        """Delete a file for good that the record no longer has. Its name stays in the history."""
        with engine.begin() as conn:
            role = ws_guard(conn, ws, user, "editor")
            conn.execute(sa.select(T.objects.c.id).where(T.objects.c.id == oid, T.objects.c.workspace_id == ws).with_for_update())  # no edit puts it back meanwhile
            a = _one_attached(_attached(conn, ws, oid, user, role)[2], aid)
            if a["current"]:
                raise HTTPException(409, f"The record still has {a['filename']}. Take it off first")
            conn.execute(T.attached_files.update().where(T.attached_files.c.id == aid).values(deleted_at=T.now()))
            attached_text.forget(conn, aid)
            audit(conn, ws, user, "object.file_deleted", oid, {"property": a["property"], "attachment": aid})
            try:
                store.delete(a["storage_key"])  # before the commit: it says deleted only once it is
            except (StorageError, OSError) as exc:
                raise HTTPException(502, "The file could not be deleted. Try again") from exc
        return {"ok": True}

    @router.post("/workspaces/{ws}/links")
    def create_link(ws: str, body: LinkBody, user: dict = Depends(current_user)) -> dict:
        with engine.begin() as conn:
            ws_guard(conn, ws, user, "editor")
            try:
                effect = AX.add_link(conn, ws, body.source_id, body.target_id, body.name, user["email"])
            except AX.ActionError as exc:
                raise HTTPException(exc.status, str(exc)) from exc
            lid = effect["link_id"]
            run_id = AX.record_edit(conn, ws, body.source_id, effect, user)
            audit(conn, ws, user, "action.create_link", lid, {"name": body.name})
        return {"id": lid, "run_id": run_id}

    @router.post("/workspaces/{ws}/links/{lid}/remove")
    def remove_link(ws: str, lid: str, user: dict = Depends(current_user)) -> dict:
        with engine.begin() as conn:
            ws_guard(conn, ws, user, "editor")
            try:
                effect = AX.remove_link(conn, ws, lid)
            except AX.ActionError as exc:
                raise HTTPException(exc.status, str(exc)) from exc
            run_id = AX.record_edit(conn, ws, effect["source_id"], effect, user)
            audit(conn, ws, user, "action.remove_link", lid, {"name": effect["name"]})
        return {"ok": True, "run_id": run_id}

    @router.post("/workspaces/{ws}/objects/{oid}/delete")
    def delete_object(ws: str, oid: str, user: dict = Depends(current_user)) -> dict:
        with engine.begin() as conn:
            ws_guard(conn, ws, user, "editor")
            try:
                effect = AX.delete_object(conn, ws, oid, user["email"])
            except AX.ActionError as exc:
                raise HTTPException(exc.status, str(exc)) from exc
            run_id = AX.record_edit(conn, ws, oid, effect, user)
            audit(conn, ws, user, "action.delete_object", oid, {"type": effect["type"]})
        return {"ok": True, "run_id": run_id}

    @router.post("/workspaces/{ws}/objects/{oid}/merge")
    def merge(ws: str, oid: str, body: MergeBody, user: dict = Depends(current_user)) -> dict:
        with engine.begin() as conn:
            ws_guard(conn, ws, user, "editor")
            try:
                res = G.merge_objects(conn, ws, oid, body.other_id, user["id"])
            except LookupError as exc:
                raise HTTPException(404, str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            audit(conn, ws, user, "action.merge", oid, res)
        return res

    @router.post("/workspaces/{ws}/merges/{mid}/undo")
    def unmerge(ws: str, mid: str, user: dict = Depends(current_user)) -> dict:
        with engine.begin() as conn:
            ws_guard(conn, ws, user, "editor")
            try:
                res = G.undo_merge(conn, ws, mid)
            except LookupError as exc:
                raise HTTPException(404, str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
            audit(conn, ws, user, "action.unmerge", mid, res)
        return res

    @router.get("/workspaces/{ws}/merges")
    def list_merges(ws: str, user: dict = Depends(current_user)) -> dict:
        with engine.connect() as conn:
            ws_guard(conn, ws, user)
            rows = conn.execute(sa.select(T.merges).where(T.merges.c.workspace_id == ws)
                                .order_by(T.merges.c.created_at.desc()).limit(1000)).mappings().all()
        return {"items": [{k: v for k, v in dict(r).items() if k != "undo"} for r in rows]}

    @router.get("/workspaces/{ws}/graph")
    def graph(ws: str, types: str = Query("", max_length=2000), limit: int = Query(250, ge=1, le=600),
              as_of: datetime | None = None, true_on: date | None = None, user: dict = Depends(current_user)) -> dict:
        if as_of and true_on:
            raise HTTPException(422, "Choose either what DataGram knew at a time, or what was true on a date")
        with engine.connect() as conn:
            rows = Rows.load(conn, ws, user["id"], ws_guard(conn, ws, user))
            if rows.limited and (as_of or true_on):  # what they see is decided by the values now
                raise HTTPException(403, row_limits.CLOSED)
            return G.graph_view(conn, ws, [t for t in types.split(",") if t] or None, limit, as_of, true_on and true_on.isoformat(), rows)

    @router.get("/workspaces/{ws}/graph/neighbors/{oid}")
    def graph_neighbors(ws: str, oid: str, depth: int = Query(1, ge=1, le=3), user: dict = Depends(current_user)) -> dict:
        with engine.connect() as conn:
            rows = Rows.load(conn, ws, user["id"], ws_guard(conn, ws, user))
            if conn.execute(sa.select(T.objects.c.id).where(T.objects.c.id == oid, T.objects.c.workspace_id == ws, rows.where())).first() is None:
                raise HTTPException(404, "Object not found")
            return G.neighbors(conn, ws, oid, depth, rows=rows)

    @router.get("/workspaces/{ws}/graph/path")
    def graph_path(ws: str, source: str, target: str, user: dict = Depends(current_user)) -> dict:
        with engine.connect() as conn:
            view = View.load(conn, ws, ws_guard(conn, ws, user), user["id"])
            return G.shortest_path(conn, ws, source, target, view)

    @router.get("/workspaces/{ws}/graph/stats")
    def stats(ws: str, user: dict = Depends(current_user)) -> dict:
        with engine.connect() as conn:
            ws_guard(conn, ws, user)
            return G.graph_stats(conn, ws)

    @router.get("/workspaces/{ws}/graph/export")
    def graph_export(ws: str, format: Literal["json", "graphml"] = "json", user: dict = Depends(current_user)) -> Response:
        with engine.begin() as conn:
            role = ws_guard(conn, ws, user)
            body, media = G.export_graph(conn, ws, format, View.load(conn, ws, role, user["id"]))
            audit(conn, ws, user, "graph.exported", ws, {"format": format})
        return Response(body, media_type=media, headers={
            "content-disposition": f'attachment; filename="datagram-{ws}.{"graphml" if format == "graphml" else "json"}"'})

    @router.get("/workspaces/{ws}/ontology/export")
    def ontology_export(ws: str, format: Literal["ttl", "okf"] = "ttl", instances: bool = False,
                        user: dict = Depends(current_user)) -> Response:
        """Open-standard projections: OWL + SHACL as Turtle (optionally with instances), or an OKF bundle."""
        from . import semantic_export as SX
        with engine.begin() as conn:
            view = View.load(conn, ws, ws_guard(conn, ws, user), user["id"])
            if format == "okf":
                body: str | bytes = SX.okf_zip(SX.okf_bundle(conn, ws, view))
                media, ext = "application/zip", "okf.zip"
            else:
                body = SX.ontology_turtle(conn, ws, instances=instances, view=view)
                media, ext = "text/turtle", "ttl"
            audit(conn, ws, user, "ontology.exported", ws, {"format": format, "instances": instances})
        return Response(body, media_type=media,
                        headers={"content-disposition": f'attachment; filename="datagram-{ws}.{ext}"'})

    # ---------------------------------------------------------------- review queue
    @router.get("/workspaces/{ws}/reviews")
    def reviews(ws: str, status: str = "open", kind: str = Query("", max_length=30), skip: int = Query(0, ge=0, le=1_000_000),
                user: dict = Depends(current_user)) -> dict:
        """What waits for a decision, the newest first and duplicates last. Of ``duplicate`` alone, the most certain ones first. ``more`` says that there are others after these."""
        with engine.connect() as conn:
            role = ws_guard(conn, ws, user)
            view = View.load(conn, ws, role, user["id"])
            t = T.review_tasks.c
            these = [t.workspace_id == ws, t.status.notin_(T.UNSUBMITTED), *([t.status == status] if status != "all" else [])]
            q = sa.select(T.review_tasks).where(*these)
            counts = {} if view or view.folders else dict(conn.execute(sa.select(t.kind, sa.func.count()).where(*these).group_by(t.kind)).all())
            if kind:
                q = q.where(t.kind.in_(("agent_proposal", "action_run")) if kind == "approval" else t.kind == kind)
            # A long list can bring a hundred thousand possible duplicates, and they must not keep the rest from being seen.
            first = [t.payload["score"].as_float().desc()] if kind == "duplicate" else [sa.case((t.kind == "duplicate", 1), else_=0)]
            rows, more = view.page(conn, ws, q.order_by(*first, t.created_at.desc(), t.id), skip, SHOWN_AT_ONCE)
            pairs = [r["payload"] for r in rows if r["kind"] == "duplicate" and r["status"] == "open"]
            now = merging.stands_for(conn, {i for p in pairs for i in p["object_ids"]})
            for p in pairs:  # one of them may have been merged into another one since
                p["object_ids"] = [now[i] for i in p["object_ids"]]
            items = []
            types = G._type_map(conn, ws)
            for r in rows:
                item = P.told_all(conn, ws, dict(r), role, view, user["id"])
                ids = r["payload"].get("object_ids") or ([r["payload"]["object_id"]] if r["payload"].get("object_id") else [])
                ids = [*ids, *(x for part in r["payload"].get("linked") or [] for x in part), *filter(None, r["payload"].get("fits") or [])]
                if ids:
                    objs = conn.execute(sa.select(T.objects).where(T.objects.c.id.in_(ids))).all()
                    item["objects"] = [{**G.node_view(o, types), "properties": view.props(o.object_type_id, o.properties)}
                                       for o in objs]
                if r["kind"] == "action_run":
                    item["names"] = AX.chosen(conn, ws, [r["payload"].get("parameters")])[0]
                items.append(item)
        return {"items": items, "more": more, "counts": counts}

    @router.get("/workspaces/{ws}/reviews/{rid}/effect")
    def review_effect(ws: str, rid: str, user: dict = Depends(current_user)) -> dict:
        """What approving a change to a definition would change. Nothing is kept."""
        return P.effect(engine, ws, user, rid, settings)

    @router.post("/workspaces/{ws}/reviews/{rid}/resolve")
    def resolve(ws: str, rid: str, body: ResolveBody, user: dict = Depends(current_user)) -> dict:
        with ask_model.noted(engine, user["id"]), engine.begin() as conn:
            role = ws_guard(conn, ws, user)
            merging.one_at_a_time(conn, ws, rid)
            r = conn.execute(sa.select(T.review_tasks).where(T.review_tasks.c.id == rid, T.review_tasks.c.workspace_id == ws)).mappings().first()
            if r is None or body.decision == "approve" or r["kind"] != P.KIND or r["payload"]["by"] != user["id"]:
                ws_guard(conn, ws, user, "editor")  # whoever is in the team of a folder can ask without that role, and take it back
            if r is None:
                raise HTTPException(404, "Review task not found")
            if not View.load(conn, ws, role, user["id"]).allows_task(conn, r):
                raise HTTPException(403, HIDDEN)
            if r["status"] != "open":
                raise HTTPException(409, "This task is already resolved")
            result: dict = {"decision": body.decision, "note": body.note}
            if body.decision == "approve" and r["kind"] == "duplicate":
                now = merging.stands_for(conn, r["payload"]["object_ids"])
                a, b = now.values()
                survivor = now.get(body.survivor_id or a, body.survivor_id or a)
                if survivor not in (a, b):
                    raise HTTPException(422, "Survivor must be one of the two objects")
                matching.decided(conn, ws, a)
                if a != b:  # else other decisions made them one already
                    try:
                        result["merge"] = G.merge_objects(conn, ws, survivor, b if survivor == a else a, user["id"], rid)
                    except (LookupError, ValueError) as exc:
                        raise HTTPException(409, str(exc)) from exc
            elif body.decision == "approve" and r["kind"] == "conflict":
                values = r["payload"]["values"]
                if body.value_index is None or not 0 <= body.value_index < len(values):
                    raise HTTPException(422, "Choose which value is correct")
                chosen = values[body.value_index]
                keep = {s["assertion_id"] for s in chosen["sources"]}
                oid, prop = r["payload"]["object_id"], r["payload"]["property"]
                obj = conn.execute(sa.select(T.objects).where(T.objects.c.id == oid, T.objects.c.workspace_id == ws)).one()
                try:
                    beside = P.TG.before_a_choice(conn, ws, obj, prop, chosen["value"], View.load(conn, ws, role, user["id"]))
                except AX.ActionError as exc:
                    raise HTTPException(exc.status, str(exc)) from exc
                knowledge.stop(conn, ws, T.assertions.c.object_id == oid, T.assertions.c.property == prop,
                               T.assertions.c.id.notin_(keep))
                conn.execute(T.assertions.insert().values(
                    id=T.new_id("as"), workspace_id=ws, object_id=oid, original_object_id=oid, property=prop,
                    value=jsonable(chosen["value"]), record_id=None, file_id=None, source_column=None,
                    transform="review_decision", location={"review_task": rid, "actor": user["email"], **beside}, active=True,
                    created_at=T.now()))
                recompute_objects(conn, ws, {oid}, None, f"conflict resolved by {user['email']}")
                result["chosen"] = chosen["value"]
            elif r["kind"] == "duplicate":
                if len(set(merging.stands_for(conn, r["payload"]["object_ids"]).values())) == 1:
                    raise HTTPException(409, "They are one record already, through other pairs. Undo that merge first if they are different things")
                matching.decided(conn, ws, r["payload"]["object_ids"][0])
            elif r["kind"] in ("agent_proposal", "action_run", P.KIND):
                # Claim the task first, so two people approving at once cannot apply it twice.
                if not conn.execute(T.review_tasks.update().where(
                        T.review_tasks.c.id == rid, T.review_tasks.c.status == "open").values(status="deciding")).rowcount:
                    raise HTTPException(409, "This task is already resolved")
                # Only now nobody can take it back and send something else under the same id.
                r = conn.execute(sa.select(T.review_tasks).where(T.review_tasks.c.id == rid)).mappings().one()
                try:
                    if r["kind"] == P.KIND:
                        if body.decision == "approve" and "steps" in r["payload"] and body.seen != P.mark(r):
                            raise HTTPException(409, "This draft was changed since you opened it. Look at it again before you approve it" if body.seen
                                                else "Say which changes you looked at: \u201cseen\u201d of this task in the list of reviews")
                        with P.answering():
                            result.update(P.decide(conn, ws, dict(r), body.decision == "approve", user, role))
                    elif r["kind"] == "action_run":
                        result.update(AX.decide(conn, ws, dict(r), body.decision == "approve", user, role))
                    elif body.decision == "approve":
                        result.update(AX.apply_proposal(conn, ws, dict(r), user))
                except AX.ActionError as exc:
                    raise HTTPException(exc.status, str(exc)) from exc
            conn.execute(T.review_tasks.update().where(T.review_tasks.c.id == rid).values(
                status="approved" if body.decision == "approve" else "rejected", resolution=jsonable(result),
                resolved_by=user["id"], resolved_at=T.now()))
            audit(conn, ws, user, f"review.{body.decision}", rid, {"kind": r["kind"]})
        if body.decision != "approve" and r["kind"] == "action_run":
            _clear_away(ws)
        return {"ok": True, **jsonable(result)}

    # ---------------------------------------------------------------- search & ask
    @router.get("/workspaces/{ws}/search")
    def search(ws: str, q: str = Query(min_length=1, max_length=200), user: dict = Depends(current_user)) -> dict:
        words = S.terms(q)
        with engine.connect() as conn:
            role = ws_guard(conn, ws, user)
            view = View.load(conn, ws, role, user["id"])
            types = G._type_map(conn, ws)
            objs = S.find(conn, ws, q, view, 50)
            dss = S.named(conn, T.datasets, T.datasets.c.name, q, 20, T.datasets.c.workspace_id == ws)
            fls = S.named(conn, T.files, T.files.c.filename, q, 20, T.files.c.workspace_id == ws, T.files.c.deleted_at.is_(None))
            onto = [t for t in types.values() if S.has(" ".join([t["name"], *(p["name"] for p in t["properties"])]), words)]
            blocks, recs = S.passages(conn, ws, q, view, 20), S.records(conn, ws, q, view, 20)
            inside = attached_text.find(conn, ws, q, view, role, user["id"], 20)
            nothing = not (objs or dss or fls or onto or blocks or recs or inside)
            instead = S.did_you_mean(conn, ws, q) if nothing else None
        return {"query": q, "terms": words, "did_you_mean": instead,
                "objects": [{**G.node_view(o, types), "properties": view.props(o.object_type_id, o.properties)} for o in objs],
                "datasets": [{k: d[k] for k in ("id", "name", "row_count")} for d in dss],
                "files": [{k: f[k] for k in ("id", "filename", "status")} for f in fls],
                "ontology": [{"id": t["id"], "name": t["name"], "properties": [p["name"] for p in t["properties"]]} for t in onto],
                "documents": blocks, "attached": inside, "records": recs}

    @router.post("/workspaces/{ws}/ask")
    def ask(ws: str, body: AskBody, user: dict = Depends(current_user)) -> dict:
        with engine.connect() as conn:
            view = View.load(conn, ws, ws_guard(conn, ws, user), user["id"])
            wsrow = conn.execute(sa.select(T.workspaces.c.settings).where(T.workspaces.c.id == ws)).scalar() or {}
            return ask_question(conn, ws, body.question, settings, allow_external=bool(wsrow.get("external_ai")) and body.use_ai,
                                view=view)

    # ---------------------------------------------------------------- actions, audit, packs
    @router.get("/workspaces/{ws}/actions")
    def actions(ws: str, user: dict = Depends(current_user)) -> dict:
        with engine.connect() as conn:
            role = ws_guard(conn, ws, user)
            counts = dict(conn.execute(sa.select(T.audit_events.c.action, sa.func.count()).where(
                T.audit_events.c.workspace_id == ws).group_by(T.audit_events.c.action)).all())
        catalogue = [
            ("approve_match", "Approve an entity match", "editor", "review.approve", "Merges the two objects; reversible with Undo merge"),
            ("reject_match", "Reject an entity match", "editor", "review.reject", "Records the decision; objects stay separate"),
            ("merge_objects", "Merge duplicate objects", "editor", "action.merge", "Moves evidence and links to the survivor; reversible"),
            ("undo_merge", "Undo a merge", "editor", "action.unmerge", "Restores the merged object, its evidence and links"),
            ("resolve_conflict", "Choose a value for a conflict", "editor", "review.approve", "Other values stay as inactive history"),
            ("update_property", "Update a permitted property", "editor", "action.update_property", "Adds a manual assertion; source evidence is kept; Undo in the action history"),
            ("create_link", "Create a relationship", "editor", "action.create_link", "Typed manual link with the actor recorded; Undo in the action history"),
            ("remove_link", "Remove a relationship", "editor", "action.remove_link", "Stays removed when a file states it again; Undo in the action history"),
            ("delete_object", "Delete an object", "editor", "action.delete_object", "Hidden with its links; files do not bring it back; Undo in the action history"),
            ("correct_mapping", "Correct a field mapping", "editor", "ontology.mapping_updated", "Renames the property on that dataset's evidence"),
            ("reprocess_file", "Reprocess a file", "editor", "file.reprocess", "Deterministic identities: no duplicates are created"),
            ("export_dataset", "Export a dataset", "viewer", "dataset.exported", "CSV with formula-injection protection"),
            ("export_graph", "Export the graph", "viewer", "graph.exported", "JSON or GraphML"),
            ("delete_file", "Delete a file and its evidence", "owner", "file.deleted", "Removes stored bytes, records and assertions"),
        ]
        from .auth import ROLES
        return {"role": role, "items": [{"id": i, "name": n, "required_role": r, "allowed": ROLES[role] >= ROLES[r],
                                          "audit_action": a, "rollback": rb, "times_used": counts.get(a, 0)}
                                         for i, n, r, a, rb in catalogue]}

    @router.get("/workspaces/{ws}/audit")
    def audit_log(ws: str, user: dict = Depends(current_user)) -> dict:
        with engine.connect() as conn:
            role = ws_guard(conn, ws, user)
            view = View.load(conn, ws, role, user["id"])
            rows = conn.execute(sa.select(T.audit_events, T.users.c.email).select_from(
                T.audit_events.outerjoin(T.users, T.users.c.id == T.audit_events.c.actor_id))
                .where(T.audit_events.c.workspace_id == ws).order_by(T.audit_events.c.id.desc()).limit(300)).mappings().all()
            told = labels.audited(conn, ws, user["id"], role)
            seen = [x for r in rows if (x := told(dict(r)))]
            m = T.measures.c
            named = {i: n for i, n in conn.execute(sa.select(m.id, m.name).where(m.workspace_id == ws))}
            # Nobody can tell any more which folder a deleted dashboard or metric was in, and so not which label covered it.
            lost = set() if role == "owner" and labels.sees_all(conn, ws, user["id"], role) else {
                r["target"] for r in seen if str(r["action"]).startswith(("dashboard.", *_OF_MEASURES))} - set(conn.execute(sa.select(T.dashboards.c.id).where(
                    T.dashboards.c.workspace_id == ws)).scalars()) - named.keys()
            kept = view.actions | view.boards | {i for i, n in named.items() if n in view.measures} | view.measures | lost
        # A deleted metric is known there by its name.
        return {"items": [{**r, "detail": {}, **({"target": None} if r["action"] == "measure.deleted" else {})} if r["target"] in kept or (r["detail"] or {}).get("action") in view.actions
                          else {**r, "detail": {}} if view else r for r in seen]}

    @router.get("/domain-packs")
    def domain_packs(user: dict = Depends(current_user)) -> dict:
        from .domain_packs import list_packs
        return {"items": list_packs()}

    @router.post("/workspaces/{ws}/domain-packs/{pack}/import")
    def import_pack(ws: str, pack: str, user: dict = Depends(current_user)) -> dict:
        from .domain_packs import import_pack as do_import
        with engine.begin() as conn:
            if ws_guard(conn, ws, user, "editor") != "owner" and P.reviewed(conn, ws):
                raise HTTPException(403, "In this workspace an owner decides about new types, so an owner must import the pack")
            try:
                res = do_import(conn, ws, pack)
            except KeyError as exc:
                raise HTTPException(404, "Unknown domain pack") from exc
            audit(conn, ws, user, "domain_pack.imported", pack, res)
        return res

    # ---------------------------------------------------------------- Pip, the assistant
    pip_throttle = A.Throttle()

    @router.get("/assistant/status")
    def assistant_status(workspace_id: str | None = Query(default=None, max_length=40),
                         page: str = Query(default="", max_length=40), user: dict = Depends(current_user)) -> dict:
        with engine.connect() as conn:
            if workspace_id and Rows.load(conn, workspace_id, user["id"], ws_guard(conn, workspace_id, user)).limited:
                workspace_id = None  # Pip then helps without the workspace's numbers
            status = A.key_status(conn, settings, workspace_id)
            status["tips"] = A.guide_tips(A.workspace_summary(conn, workspace_id) if workspace_id else None, page)
        return status

    @router.post("/assistant/chat")
    def assistant_chat(body: AssistantChat, user: dict = Depends(current_user)) -> dict:
        with engine.connect() as conn:
            if body.workspace_id and Rows.load(conn, body.workspace_id, user["id"], ws_guard(conn, body.workspace_id, user)).limited:
                body.workspace_id = None
            if A.key_status(conn, settings, body.workspace_id)["mode"] == "claude" and not pip_throttle.allow(user["id"]):
                raise HTTPException(429, "Pip needs a short break: too many messages in the last few minutes")
            try:
                out = A.chat(conn, settings, body.workspace_id, [m.model_dump() for m in body.messages], body.page,
                             # The summary names every kind of record, and nobody holds a label for an AI service.
                             body.share_summary and not (body.workspace_id and labels.closed_types(conn, body.workspace_id, None)))
            except A.AssistantError as exc:
                raise HTTPException(502, str(exc)) from exc
        if out["mode"] == "claude" and body.workspace_id:
            with engine.begin() as conn:
                audit(conn, body.workspace_id, user, "assistant.claude_call", None,
                      {"shared": out["shared"], "source": out.get("source"), "model": out.get("model")})
        return out

    @router.put("/workspaces/{ws}/assistant/key")
    def put_assistant_key(ws: str, body: AssistantKey, user: dict = Depends(current_user)) -> dict:
        with engine.begin() as conn:
            ws_guard(conn, ws, user, "owner")
            status = A.save_key(conn, settings, ws, user["id"], body.api_key.strip())
            audit(conn, ws, user, "assistant.key_saved", None, {})
        return status

    @router.delete("/workspaces/{ws}/assistant/key")
    def delete_assistant_key(ws: str, user: dict = Depends(current_user)) -> dict:
        with engine.begin() as conn:
            ws_guard(conn, ws, user, "owner")
            A.delete_key(conn, ws)
            audit(conn, ws, user, "assistant.key_removed", None, {})
            return A.key_status(conn, settings, ws)

    # ---------------------------------------------------------------- synthetic sample packs
    @router.get("/samples")
    def samples(user: dict = Depends(current_user)) -> dict:
        from .samples import PACKS
        about = {"batch1": "Customers CSV, orders workbook, order lines JSON and a service agreement PDF",
                 "batch2": "A customer update with one changed city and a near-duplicate, payments JSONL, review notes DOCX",
                 "banking": "Accounts, transactions and transaction items (Account 1001 to Product ABC)"}
        return {"items": [{"id": p, "description": about[p], "url": f"/api/dg/samples/{p}.zip"} for p in PACKS]}

    @router.get("/samples/{pack}.zip")
    def sample_zip(pack: str, user: dict = Depends(current_user)) -> Response:
        from .samples import pack_zip
        try:
            data = pack_zip(pack)
        except KeyError as exc:
            raise HTTPException(404, "Unknown sample pack") from exc
        return Response(data, media_type="application/zip",
                        headers={"content-disposition": f'attachment; filename="datagram-{pack}.zip"'})

    @router.get("/formats")
    def formats() -> dict:
        return {"items": FORMATS, "terminal_states": sorted(TERMINAL), "pipeline": list(ACTIVE_STATES)}

    return router

"""Workspace-scoped API for configurable actions and their run history."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from . import actions as AX
from . import db as T
from .auth import require_csrf, require_role, user_from_request
from .pipeline import jsonable
from .runtime import Runtime


class RunBody(BaseModel):
    object_id: str = Field(max_length=40)
    parameters: dict[str, Any] = Field(default_factory=dict, max_length=20)
    note: str = Field(default="", max_length=500)
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=120)


def build_actions_router(rt: Runtime) -> APIRouter:
    router = APIRouter(prefix="/api/dg", tags=["DataGram actions"])

    def current_user(request: Request) -> dict:
        require_csrf(request)
        return user_from_request(rt.engine, request)

    @contextmanager
    def change() -> Iterator[sa.Connection]:
        """One transaction: a refused action leaves nothing behind."""
        try:
            with rt.engine.begin() as conn:
                yield conn
        except AX.ActionError as exc:
            raise HTTPException(exc.status, str(exc)) from exc
        except sa.exc.IntegrityError as exc:
            raise HTTPException(409, "The same change was submitted twice at once. Reload and check the result") from exc

    def audit(conn, ws: str, user: dict, action: str, target: str, detail: dict) -> None:
        conn.execute(T.audit_events.insert().values(workspace_id=ws, actor_id=user["id"], action=action, target=target,
                                                    detail=jsonable(detail), created_at=T.now()))

    @router.get("/workspaces/{ws}/action-types")
    def action_types(ws: str, object_type_id: str | None = Query(default=None, max_length=40),
                     user: dict = Depends(current_user)) -> dict:
        with rt.engine.connect() as conn:
            role = require_role(conn, ws, user, "viewer")
            return {"role": role, "items": AX.list_action_types(conn, ws, object_type_id)}

    @router.put("/workspaces/{ws}/action-types")
    def save(ws: str, body: AX.ActionDefinition, user: dict = Depends(current_user)) -> dict:
        with change() as conn:
            require_role(conn, ws, user, "owner")
            aid = AX.save_action_type(conn, ws, body, user)
            audit(conn, ws, user, "action_type.saved", aid, {"name": body.name})
        return {"id": aid}

    @router.delete("/workspaces/{ws}/action-types/{aid}")
    def retire(ws: str, aid: str, user: dict = Depends(current_user)) -> dict:
        """Retire an action. Its history stays, and its applied runs can still be undone."""
        with change() as conn:
            require_role(conn, ws, user, "owner")
            if not conn.execute(T.action_types.update().where(
                    T.action_types.c.workspace_id == ws, T.action_types.c.id == aid,
                    T.action_types.c.status == "active").values(status="retired", updated_at=T.now())).rowcount:
                raise HTTPException(404, "Action not found")
            audit(conn, ws, user, "action_type.retired", aid, {})
        return {"ok": True}

    @router.post("/workspaces/{ws}/action-types/{name}/runs")
    def submit(ws: str, name: str, body: RunBody, user: dict = Depends(current_user)) -> dict:
        with change() as conn:
            role = require_role(conn, ws, user, "editor")
            run = AX.submit(conn, ws, name, body.object_id, body.parameters, submitted_by=user["email"], user=user,
                            role=role, note=body.note, idempotency_key=body.idempotency_key)
            if not run["repeated"]:
                audit(conn, ws, user, f"action_run.{run['status']}", run["id"], {"action": name, "object_id": body.object_id})
        return jsonable(run)

    @router.get("/workspaces/{ws}/action-runs")
    def runs(ws: str, object_id: str | None = Query(default=None, max_length=40),
             user: dict = Depends(current_user)) -> dict:
        with rt.engine.connect() as conn:
            require_role(conn, ws, user, "viewer")
            return {"items": jsonable(AX.list_runs(conn, ws, object_id))}

    @router.post("/workspaces/{ws}/action-runs/{rid}/undo")
    def undo(ws: str, rid: str, user: dict = Depends(current_user)) -> dict:
        with change() as conn:
            role = require_role(conn, ws, user, "editor")
            run = AX.undo_run(conn, ws, rid, user, role)
            audit(conn, ws, user, "action_run.undone", rid, {"action": run["action_name"]})
        return jsonable(run)

    return router

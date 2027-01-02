"""Workspace-scoped API for configurable actions and their run history."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from datetime import date
from typing import Annotated, Any, Literal

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field, TypeAdapter, ValidationError, field_validator, model_validator

from . import actions as AX
from . import ask_model
from . import automations as AU
from . import cashflow_feed as F
from . import checked as CQ
from . import combine as X
from . import creation as CR
from . import dashboards as DB
from . import db as T
from . import drafts as DR
from . import explorations as KE
from . import explore as E
from . import file_checks as FC
from . import folders
from . import forms as FO
from . import asking as ASK
from . import code_functions as CF
from . import formulas as FX
from . import function_cases as FCS
from . import intake
from . import interfaces as I
from . import lookups as LU
from . import many as MA
from . import measures as M
from . import note_emails as NE
from . import notices as NT
from . import outside
from . import own_server
from . import proposals as P
from . import question_rounds as QR
from . import source_reading as R
from . import source_checks as K
from . import sources as S
from . import saved_sql as SQ
from . import sql as Q
from . import table_drafts as TD
from . import webhooks as W
from .auth import require_csrf, require_role, user_from_request
from .extract import ExtractionError
from .pipeline import jsonable
from .storage import StorageError
from .row_limits import CLOSED, Rows
from .runtime import Runtime
from .visibility import HIDDEN, View, guard


class RunBody(BaseModel):
    object_id: str | None = Field(default=None, max_length=40)  # none for an action that starts from nothing
    parameters: dict[str, Any] = Field(default_factory=dict, max_length=20)
    note: str = Field(default="", max_length=500)
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=120)
    linked: list[list[Annotated[str, Field(max_length=40)]]] | None = Field(default=None, max_length=20)  # as shown
    worked_out: dict[str, Any] | None = Field(default=None, max_length=AX.MAX_LOOKUPS + 20)  # as shown
    fits: list[Annotated[str, Field(max_length=40)] | None] | None = Field(default=None, max_length=20)  # as shown


class LookBeforeBody(BaseModel):
    object_id: str | None = Field(default=None, max_length=40)  # none for an action that starts from nothing
    parameters: dict[str, Any] = Field(default_factory=dict, max_length=20)


class FormBody(LookBeforeBody):
    for_rule: bool = False  # a rule will ask for the action, so what depends on who asks does not hold


class ChoicesBody(LookBeforeBody):
    parameter: str = Field(max_length=60)
    q: str = Field(default="", max_length=200)


class ReadBody(BaseModel):
    ids: list[str] | None = Field(default=None, max_length=200)  # none: all of them


class EmailBody(BaseModel):
    on: bool


class WebhookBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    url: str = Field(min_length=9, max_length=1000)
    events: list[Literal["action.applied", "action.undone", "cashflow.follow_up"]] = Field(min_length=1, max_length=3)


class LookBody(BaseModel):
    config: S.Config
    secret: str = Field(default="", max_length=16_000)

    @model_validator(mode="after")
    def _one_line(self) -> LookBody:
        """A password is one line. Only a private key for SFTP has several."""
        if self.config.kind == "sftp":
            self.secret = self.secret.replace("\r\n", "\n")
        elif len(self.secret) > 4000:
            raise ValueError("the password or key is too long")
        if any(ch < " " and not (ch == "\n" and self.config.kind == "sftp") for ch in self.secret):
            raise ValueError("the password or key holds a line break or another sign that cannot be in one")
        return self


class SourceBody(LookBody):
    name: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9][A-Za-z0-9 _-]*$")
    every: Literal["arrival", "hour", "day", "week"] | None = "day"

    @model_validator(mode="after")
    def _arrives(self) -> SourceBody:
        if self.every == "arrival" and self.config.kind != "folder":
            raise ValueError("only files in a folder of this computer can be loaded when they arrive")
        return self


class ScheduleBody(BaseModel):
    # change: only for a table made from others. arrival: only for one that rows are sent to, or a folder
    every: Literal["change", "arrival", "hour", "day", "week"] | None


class PushBody(BaseModel):
    name: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9][A-Za-z0-9 _-]*$")
    key: list[str] = Field(min_length=1, max_length=3)  # the columns that tell rows apart
    every: Literal["arrival", "hour", "day", "week"] | None = "arrival"

    @field_validator("key")
    @classmethod
    def _names(cls, v: list[str]) -> list[str]:
        v = [x.strip() for x in v]
        if any(not x or len(x) > 200 or not x.isprintable() for x in v) or len(set(v)) < len(v):
            raise ValueError("name one to three different columns")
        return v


class CombineBody(BaseModel):
    config: X.Tables
    every: X.Every = "change"


class NewCombineBody(CombineBody):
    name: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9][A-Za-z0-9 _-]*$")


class PullBody(BaseModel):
    accept_changes: bool = False
    everything: bool = False  # also of a source that reads only what changed


def build_actions_router(rt: Runtime) -> APIRouter:
    router = APIRouter(prefix="/api/dg", tags=["DataGram actions"], dependencies=[Depends(guard(rt.engine)), Depends(P.only_drafted)])

    def current_user(request: Request) -> dict:
        require_csrf(request)
        return user_from_request(rt.engine, request)

    @contextmanager
    def change(asks: dict | None = None) -> Iterator[sa.Connection]:
        """One transaction: a refused action leaves nothing behind. ``asks`` is who runs or tries an action, whose function may ask a model."""
        try:
            with ask_model.noted(rt.engine, asks["id"]) if asks else nullcontext(), rt.engine.begin() as conn:
                yield conn
        except AX.ActionError as exc:
            raise HTTPException(exc.status, str(exc)) from exc
        except (W.WebhookError, S.SourceError, F.FeedError, FC.NotForFile) as exc:
            raise HTTPException(422, str(exc)) from exc
        except sa.exc.IntegrityError as exc:
            raise HTTPException(409, "The same change was submitted twice at once. Reload and check the result") from exc

    @contextmanager
    def one_moment() -> Iterator[sa.Connection]:
        try:
            with T.one_moment(rt.engine) as conn:
                yield conn
        except AX.ActionError as exc:
            raise HTTPException(exc.status, str(exc)) from exc

    def reading(ws: str, user: dict, draft: str | None) -> AbstractContextManager[sa.Connection]:
        """What is there now, or as the person's draft would have it."""
        return DR.reading(rt.engine, ws, user, draft) if draft else change()

    def _rows(conn: sa.Connection, ws: str, user: dict, role: str, draft: str | None) -> Rows:
        rows = Rows.load(conn, ws, user["id"], role)
        if rows.limited and draft:  # it could hold a formula or a type from before they were limited
            raise HTTPException(403, CLOSED)
        return rows

    def _named(ws: str, user: dict, table: sa.Table, rid: str, draft: str | None) -> str:
        """How something that is about to be deleted is called."""
        with reading(ws, user, draft) as conn:
            P.may_ask(conn, ws, user)
            name = conn.execute(sa.select(table.c.name).where(table.c.id == rid, table.c.workspace_id == ws)).scalar()
        if name is None:
            raise HTTPException(404, "Not found")
        return name

    def asks(conn: sa.Connection, ws: str, user: dict) -> dict:
        return AX.who_asks(conn, ws, user["email"], user["id"])

    def audit(conn, ws: str, user: dict, action: str, target: str, detail: dict) -> None:
        conn.execute(T.audit_events.insert().values(workspace_id=ws, actor_id=user["id"], action=action, target=target,
                                                    detail=jsonable(detail), created_at=T.now()))

    @router.get("/workspaces/{ws}/action-types")
    def action_types(ws: str, object_type_id: str | None = Query(default=None, max_length=40),
                     user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        with reading(ws, user, draft) as conn:
            role = require_role(conn, ws, user, "viewer")
            at, rights = folders.within(conn, ws, T.folder_actions), folders.Rights(conn, ws, user["id"], role)
            covered = set().union(*folders.labelled_in(conn, ws, T.folder_actions).values())  # nobody asks for a change to these, as others could read it
            return {"role": role, "items": [{**x, "folder_id": at.get(x["id"]), "may_change": role == "owner",
                                             "may_ask": role != "owner" and x["id"] not in covered and rights.in_team(at.get(x["id"]))}
                                            for x in AX.list_action_types(conn, ws, View.load(conn, ws, role, user["id"]), object_type_id)]}

    @router.put("/workspaces/{ws}/action-types")
    def save(ws: str, body: AX.ActionDefinition, folder_id: str | None = Query(None, max_length=40),
             user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """``folder_id`` is where a new one is made. What somebody from the team of that folder sends waits for an owner."""
        return P.ask(rt.engine, ws, user, "save_action", body, folder_id or "", draft=draft)

    @router.delete("/workspaces/{ws}/action-types/{aid}")
    def retire(ws: str, aid: str, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """Retire an action. Its history stays, and its applied runs can still be undone."""
        return P.ask(rt.engine, ws, user, "retire_action", P.Named(name=_named(ws, user, T.action_types, aid, draft)), aid, draft=draft)

    @router.post("/workspaces/{ws}/action-types/{name}/runs")
    def submit(ws: str, name: str, body: RunBody, user: dict = Depends(current_user)) -> dict:
        with change(asks=user) as conn:
            role = require_role(conn, ws, user, "editor")
            run = AX.submit(conn, ws, name, body.object_id, body.parameters, submitted_by=user["email"], user=user,
                            role=role, view=View.load(conn, ws, role, user["id"]), note=body.note, idempotency_key=body.idempotency_key,
                            expected=body.linked, worked_out=body.worked_out, fits=body.fits)
            if not run["repeated"]:
                audit(conn, ws, user, f"action_run.{run['status']}", run["id"], {"action": name, "object_id": body.object_id})
        return jsonable(run)

    @router.get("/workspaces/{ws}/action-types/{name}/linked")
    def linked(ws: str, name: str, object_id: str = Query(max_length=40),
               given: list[str] = Query(default=[], max_length=20), user: dict = Depends(current_user)) -> dict:
        """The linked records that running the action on this object would change now. ``given`` names the optional inputs filled in."""
        with change() as conn:
            view = View.load(conn, ws, require_role(conn, ws, user, "viewer"), user["id"])
            return {"items": AX.linked_records(conn, ws, name, object_id, view, given)}

    @router.post("/workspaces/{ws}/action-types/{name}/worked-out")
    def worked_out(ws: str, name: str, body: LookBeforeBody, user: dict = Depends(current_user)) -> dict:
        """What the saved queries of the action find for these inputs, and why it would be refused, if so. Changes nothing."""
        with change(asks=user) as conn:
            view = View.load(conn, ws, require_role(conn, ws, user, "viewer"), user["id"])
            return jsonable(LU.shown(conn, ws, name, body.object_id, body.parameters, view, asks(conn, ws, user)))

    @router.post("/workspaces/{ws}/action-types/{name}/fits")
    def fits(ws: str, name: str, body: LookBeforeBody, user: dict = Depends(current_user)) -> dict:
        """Which records the action would change because they are there already, and not create. Changes nothing."""
        with change() as conn:
            view = View.load(conn, ws, require_role(conn, ws, user, "viewer"), user["id"])
            return jsonable(CR.shown(conn, ws, name, body.object_id, body.parameters, view, asks(conn, ws, user)))

    @router.post("/workspaces/{ws}/action-types/{name}/form")
    def form(ws: str, name: str, body: FormBody, user: dict = Depends(current_user)) -> dict:
        """Which inputs to ask this person for, with these filled in so far, and what each starts with. Changes nothing."""
        with change() as conn:
            view = View.load(conn, ws, require_role(conn, ws, user, "viewer"), user["id"])
            return jsonable(FO.shown(conn, ws, name, body.object_id, body.parameters, view, {} if body.for_rule else asks(conn, ws, user)))

    @router.post("/workspaces/{ws}/action-types/{name}/choices")
    def choices(ws: str, name: str, body: ChoicesBody, user: dict = Depends(current_user)) -> dict:
        """The records that can be chosen for one input. Changes nothing."""
        with change() as conn:
            view = View.load(conn, ws, require_role(conn, ws, user, "viewer"), user["id"])
            return jsonable(FO.choices(conn, ws, name, body.object_id, body.parameters, body.parameter, body.q, view, asks(conn, ws, user)))

    @router.get("/workspaces/{ws}/action-runs")
    def runs(ws: str, object_id: str | None = Query(default=None, max_length=40),
             user: dict = Depends(current_user)) -> dict:
        with rt.engine.connect() as conn:
            view = View.load(conn, ws, require_role(conn, ws, user, "viewer"), user["id"])
            return {"items": jsonable(AX.list_runs(conn, ws, view, object_id))}

    @router.post("/workspaces/{ws}/action-runs/{rid}/undo")
    def undo(ws: str, rid: str, user: dict = Depends(current_user)) -> dict:
        with change() as conn:
            role = require_role(conn, ws, user, "editor")
            view = View.load(conn, ws, role, user["id"])
            run = AX.undo_run(conn, ws, rid, user, role)
            if not view.allows_effects(conn, run):
                raise HTTPException(403, HIDDEN)  # and the undo is rolled back
            audit(conn, ws, user, "action_run.undone", rid, {"action": run["action_name"]})
        return jsonable(run)

    # ---------------------------------------------------------------- notes to people
    @router.get("/workspaces/{ws}/notices")
    def notices(ws: str, user: dict = Depends(current_user)) -> dict:
        with rt.engine.connect() as conn:
            return NT.listed(conn, ws, View.load(conn, ws, require_role(conn, ws, user, "viewer"), user["id"]), user["id"])

    @router.post("/workspaces/{ws}/notices/read")
    def read_notices(ws: str, body: ReadBody, user: dict = Depends(current_user)) -> dict:
        """Mark some of your notes as read, or all of them."""
        with change() as conn:
            require_role(conn, ws, user, "viewer")
            return {"read": NT.read(conn, ws, user["id"], body.ids)}

    @router.get("/workspaces/{ws}/notices/email")
    def note_email(ws: str, user: dict = Depends(current_user)) -> dict:
        with rt.engine.connect() as conn:
            require_role(conn, ws, user, "viewer")
            return NE.wanted(conn, rt.settings, ws, user)

    @router.put("/workspaces/{ws}/notices/email")
    def want_note_email(ws: str, body: EmailBody, user: dict = Depends(current_user)) -> dict:
        """Ask for an email when notes wait for you, or stop it."""
        with change() as conn:
            require_role(conn, ws, user, "viewer")
            if body.on and not rt.settings.emails:
                raise HTTPException(409, "This DataGram does not send email")
            NE.want(conn, ws, user["id"], body.on)
            return NE.wanted(conn, rt.settings, ws, user)

    # ---------------------------------------------------------------- metrics and rules
    @router.get("/workspaces/{ws}/measures")
    def measures(ws: str, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        with reading(ws, user, draft) as conn:
            role = require_role(conn, ws, user, "viewer")
            view, rows = View.load(conn, ws, role, user["id"]), Rows.load(conn, ws, user["id"], role)
            if rows.limited:
                return {"items": jsonable(M.for_member(conn, ws, user["id"], view, rows))}
            at, rights = folders.within(conn, ws, T.folder_measures), folders.Rights(conn, ws, user["id"], role)
            return {"items": jsonable([{**m, "folder_id": at.get(m["id"]), "may_change": rights.may(at.get(m["id"]))} for m in M.list_measures(conn, ws, view)])}

    # ---------------------------------------------------------------- drafts of several changes
    @router.get("/workspaces/{ws}/drafts")
    def drafts(ws: str, user: dict = Depends(current_user)) -> dict:
        """The unfinished drafts of this person."""
        return {"items": DR.listed(rt.engine, ws, user)}

    @router.post("/workspaces/{ws}/drafts")
    def start_draft(ws: str, body: DR.Named, user: dict = Depends(current_user)) -> dict:
        return DR.start(rt.engine, ws, user, body.name)

    @router.get("/workspaces/{ws}/drafts/{rid}")
    def draft_details(ws: str, rid: str, user: dict = Depends(current_user)) -> dict:
        return jsonable(DR.show(rt.engine, ws, user, rid))

    @router.delete("/workspaces/{ws}/drafts/{rid}")
    def discard_draft(ws: str, rid: str, user: dict = Depends(current_user)) -> dict:
        DR.discard(rt.engine, ws, user, rid)
        return {"ok": True}

    @router.delete("/workspaces/{ws}/drafts/{rid}/changes/{sid}")
    def remove_from_draft(ws: str, rid: str, sid: str, user: dict = Depends(current_user)) -> dict:
        DR.remove(rt.engine, ws, user, rid, sid)
        return {"ok": True}

    @router.post("/workspaces/{ws}/drafts/{rid}/finish")
    def finish_draft(ws: str, rid: str, body: DR.Finished | None = None, user: dict = Depends(current_user)) -> dict:
        """Make every change at once, or ask an owner to."""
        return DR.finish(rt.engine, ws, user, rid, body.seen if body else None)

    @router.post("/workspaces/{ws}/drafts/{rid}/share")
    def share_draft(ws: str, rid: str, body: DR.Shared, user: dict = Depends(current_user)) -> dict:
        """Let the other editors and the owners work in it too, or stop that."""
        DR.share(rt.engine, ws, user, rid, body.shared)
        return {"ok": True}

    @router.post("/workspaces/{ws}/drafts/{rid}/take-back")
    def take_draft_back(ws: str, rid: str, user: dict = Depends(current_user)) -> dict:
        DR.take_back(rt.engine, ws, user, rid)
        return {"ok": True}

    # ---------------------------------------------------------------- interfaces
    @router.get("/workspaces/{ws}/ontology/interfaces/suggestion")
    def suggest_interface(ws: str, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """A starting point read off the property names, or null. It holds no values."""
        with reading(ws, user, draft) as conn:
            require_role(conn, ws, user, "viewer")
            return {"suggestion": I.suggest(conn, ws)}

    @router.put("/workspaces/{ws}/ontology/interfaces")
    def save_interface(ws: str, body: I.InterfaceDefinition, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        return P.ask(rt.engine, ws, user, "save_interface", body, draft=draft)

    @router.delete("/workspaces/{ws}/ontology/interfaces/{name}")
    def delete_interface(ws: str, name: str, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        return P.ask(rt.engine, ws, user, "delete_interface", P.Named(name=name), draft=draft)

    # ---------------------------------------------------------------- dashboards
    @router.get("/workspaces/{ws}/dashboards")
    def dashboards(ws: str, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        with reading(ws, user, draft) as conn:
            role = require_role(conn, ws, user, "viewer")
            return {"items": DB.listed(conn, ws, View.load(conn, ws, role, user["id"]), user["id"], role, _rows(conn, ws, user, role, draft))}

    @router.get("/workspaces/{ws}/dashboards/{board}")
    def dashboard(ws: str, board: str, on: date | None = None, only: str = Query("[]", max_length=4000),
                  page: int = Query(0, ge=0), of: str = Query("{}", max_length=1000), user: dict = Depends(current_user),
                  draft: P.Draft = None) -> dict:
        """One page of the dashboard, worked out for this reader. ``only`` is a JSON list of ``{property, value}`` to filter by,
        and ``of`` a JSON object with the chosen record of each type."""
        try:
            chosen = TypeAdapter(Annotated[list[DB.Chosen], Field(max_length=5)]).validate_json(only)
            records = TypeAdapter(Annotated[dict[str, str], Field(max_length=10)]).validate_json(of)
        except ValidationError as exc:
            raise HTTPException(422, "The filters cannot be read") from exc
        with DR.reading(rt.engine, ws, user, draft) if draft else one_moment() as conn:  # its tiles agree with each other, also when one works several records out
            role = require_role(conn, ws, user, "viewer")
            view, rows = View.load(conn, ws, role, user["id"]), _rows(conn, ws, user, role, draft)
            return jsonable(DB.show(conn, ws, board, view, chosen, on, page, records, rows))

    def _keep(ws: str, board: str | None, body: DB.DashboardBody, user: dict, draft: str | None, folder: str | None = None) -> dict:
        """``folder`` is where it goes: an empty one is none, and None leaves it where it is."""
        if draft:
            if folder is not None:
                raise HTTPException(409, "A draft makes a dashboard outside the folders, and does not move one. Move it when the draft is done")
            return P.ask(rt.engine, ws, user, "save_dashboard", body, board or "", draft=draft)
        with change() as conn:
            role = require_role(conn, ws, user, "viewer")  # the team of a folder may more there
            view = View.load(conn, ws, role, user["id"])
            if board and folder is not None:  # with what is in it, or not at all
                try:
                    name, touched = DB.move(conn, ws, board, folder or None, view, user["id"], role)
                except PermissionError as exc:
                    raise HTTPException(403, str(exc)) from exc
                except LookupError as exc:
                    raise HTTPException(404, str(exc)) from exc
                audit(conn, ws, user, "dashboard.moved", board, {"name": name, "folder_id": folder or None, "labels": sorted(touched)})
            board = DB.save(conn, ws, board, body, view, user, role, None if board else folder or None)
            audit(conn, ws, user, "dashboard.saved", board, {"name": body.name})
        return {"id": board}

    @router.post("/workspaces/{ws}/dashboards")
    def new_dashboard(ws: str, body: DB.DashboardBody, folder_id: str | None = Query(None, max_length=40),
                      user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        return _keep(ws, None, body, user, draft, folder_id)

    @router.put("/workspaces/{ws}/dashboards/{board}")
    def save_dashboard(ws: str, board: str, body: DB.DashboardBody, folder_id: str | None = Query(None, max_length=40),
                       user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """``folder_id`` also moves it, and an empty one takes it out of its folder."""
        return _keep(ws, board, body, user, draft, folder_id)

    @router.delete("/workspaces/{ws}/dashboards/{board}")
    def delete_dashboard(ws: str, board: str, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        if draft:
            return P.ask(rt.engine, ws, user, "delete_dashboard", P.Named(name=_named(ws, user, T.dashboards, board, draft)), board, draft=draft)
        with change() as conn:
            role = require_role(conn, ws, user, "viewer")
            audit(conn, ws, user, "dashboard.deleted", board, {"name": DB.delete(conn, ws, board, View.load(conn, ws, role, user["id"]), user["id"], role)})
        return {"ok": True}

    # ---------------------------------------------------------------- explore
    @router.post("/workspaces/{ws}/explore")
    def explore(ws: str, body: E.Exploration, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """The objects that the steps lead to, with charts of their values. It changes nothing."""
        with DR.reading(rt.engine, ws, user, draft) if draft else one_moment() as conn:  # the charts, the list and what someone may see agree
            role = require_role(conn, ws, user, "viewer")
            view, rows = View.load(conn, ws, role, user["id"]), _rows(conn, ws, user, role, draft)
            return jsonable(E.run(conn, ws, body, view, rows))

    @router.post("/workspaces/{ws}/explore/export.csv")
    def export_explored(ws: str, body: E.Exploration, user: dict = Depends(current_user), draft: P.Draft = None) -> Response:
        with reading(ws, user, draft) as conn:
            view = View.load(conn, ws, require_role(conn, ws, user, "viewer"), user["id"])
            text, rows = E.export(conn, ws, body, view)
            audit(conn, ws, user, "objects.exported", body.steps[-1].object_type_id, {"rows": rows})
        return Response(text, media_type="text/csv", headers={"content-disposition": 'attachment; filename="objects.csv"'})

    @router.get("/workspaces/{ws}/sql/tables")
    def sql_tables(ws: str, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        with reading(ws, user, draft) as conn:
            return {"items": Q.listed(conn, ws, View.load(conn, ws, require_role(conn, ws, user, "viewer"), user["id"]))}

    def answered(question: Q.Question, **limits: int) -> dict:
        with question:  # the workspace's database is not kept waiting while it runs
            try:
                return question.answer(**limits)
            except AX.ActionError as exc:
                raise HTTPException(exc.status, str(exc)) from exc

    def asked(ws: str, body: Q.SqlBody, user: dict, draft: str | None, **limits: int) -> dict:
        with reading(ws, user, draft) as conn:
            question = Q.Question(conn, ws, body.query, View.load(conn, ws, require_role(conn, ws, user, "viewer"), user["id"]), body.inputs)
        return answered(question, **limits)

    @router.post("/workspaces/{ws}/sql")
    def sql(ws: str, body: Q.SqlBody, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """The answer to one read-only query over the objects. It changes nothing."""
        return asked(ws, body, user, draft)

    @router.post("/workspaces/{ws}/sql/export.csv")
    def export_sql(ws: str, body: Q.SqlBody, user: dict = Depends(current_user), draft: P.Draft = None) -> Response:
        found = asked(ws, body, user, draft, rows=E.MAX_EXPORT, chars=20_000_000)
        if found["more"]:
            raise HTTPException(422, f"These are more than {E.MAX_EXPORT:,} rows, or very long ones. Add a condition first")
        with change() as conn:
            audit(conn, ws, user, "objects.exported", "sql", {"rows": len(found["rows"])})
        return Response(Q.as_csv(found), media_type="text/csv", headers={"content-disposition": 'attachment; filename="answer.csv"'})

    @router.get("/workspaces/{ws}/sql/saved")
    def saved_queries(ws: str, user: dict = Depends(current_user)) -> dict:
        """The saved ones that this reader may run."""
        with rt.engine.connect() as conn:
            role = require_role(conn, ws, user, "viewer")
            return {"items": jsonable(SQ.listed(conn, ws, View.load(conn, ws, role, user["id"]), editor=role != "viewer"))}

    @router.put("/workspaces/{ws}/sql/saved")
    def save_query(ws: str, body: SQ.Saved, user: dict = Depends(current_user)) -> dict:
        with change() as conn:
            role = require_role(conn, ws, user, "editor")
            qid = SQ.save(conn, ws, body, View.load(conn, ws, role, user["id"]), user, owner=role == "owner")
            audit(conn, ws, user, "query.saved", qid, {"name": body.name})
        return {"id": qid}

    @router.delete("/workspaces/{ws}/sql/saved/{qid}")
    def delete_query(ws: str, qid: str, user: dict = Depends(current_user)) -> dict:
        with change() as conn:
            role = require_role(conn, ws, user, "editor")
            gone = SQ.delete(conn, ws, qid, View.load(conn, ws, role, user["id"]), owner=role == "owner")
            audit(conn, ws, user, "query.deleted", qid, {"name": gone})
        return {"ok": True}

    @router.post("/workspaces/{ws}/sql/saved/{qid}/run")
    def run_query(ws: str, qid: str, body: SQ.Filled, user: dict = Depends(current_user)) -> dict:
        """The answer of a saved query for these inputs, for other programs. It changes nothing."""
        with reading(ws, user, None) as conn:
            question = SQ.question(conn, ws, View.load(conn, ws, require_role(conn, ws, user, "viewer"), user["id"]), qid, body.inputs)
        return answered(question)

    @router.get("/workspaces/{ws}/functions")
    def code_functions(ws: str, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """The functions written in code, with their examples and earlier versions. They hold no value of any object."""
        with reading(ws, user, draft) as conn:
            require_role(conn, ws, user, "viewer")
            return {"items": jsonable(CF.listed(conn, ws))}

    @router.post("/workspaces/{ws}/functions/try")
    def try_function(ws: str, body: CF.TryBody, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """What the code gives for its examples. No object is read, and nothing is saved."""
        with reading(ws, user, draft) as conn:
            require_role(conn, ws, user, "owner")
            return CF.attempt(conn, ws, body)

    @router.post("/workspaces/{ws}/functions/run")
    def run_function(ws: str, body: ASK.RunBody, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """What a function that is being written does with these inputs, line by line. It changes nothing."""
        with ask_model.noted(rt.engine, user["id"]), DR.reading(rt.engine, ws, user, draft) if draft else one_moment() as conn:
            role = require_role(conn, ws, user, "owner")
            return ASK.run(conn, ws, body, View.load(conn, ws, role, user["id"]))

    @router.post("/workspaces/{ws}/functions/{name}/ask")
    def ask_function(ws: str, name: str, body: ASK.AskBody, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """What a function answers for these inputs, read as the person who asks. It changes nothing."""
        with ask_model.noted(rt.engine, user["id"]), DR.reading(rt.engine, ws, user, draft) if draft else one_moment() as conn:
            role = require_role(conn, ws, user, "viewer")
            return ASK.ask(conn, ws, name, body.inputs, View.load(conn, ws, role, user["id"]), models=True)

    @router.get("/workspaces/{ws}/functions/{name}/cases")
    def function_cases(ws: str, name: str, user: dict = Depends(current_user)) -> dict:
        """What the function has to give for some inputs, and how often each version did."""
        with one_moment() as conn:
            role = require_role(conn, ws, user, "owner")
            return jsonable(FCS.listed(conn, ws, name, View.load(conn, ws, role, user["id"])))

    @router.post("/workspaces/{ws}/functions/{name}/cases")
    def new_function_case(ws: str, name: str, body: FCS.Case, user: dict = Depends(current_user)) -> dict:
        with change() as conn:
            role = require_role(conn, ws, user, "owner")
            cid = FCS.save(conn, ws, name, body, user, View.load(conn, ws, role, user["id"]))
            audit(conn, ws, user, "function_case.saved", name, {"case": cid})
        return {"id": cid}

    @router.put("/workspaces/{ws}/functions/{name}/cases/{cid}")
    def change_function_case(ws: str, name: str, cid: str, body: FCS.Case, user: dict = Depends(current_user)) -> dict:
        with change() as conn:
            role = require_role(conn, ws, user, "owner")
            FCS.save(conn, ws, name, body, user, View.load(conn, ws, role, user["id"]), cid)
            audit(conn, ws, user, "function_case.saved", name, {"case": cid})
        return {"id": cid}

    @router.delete("/workspaces/{ws}/functions/{name}/cases/{cid}")
    def delete_function_case(ws: str, name: str, cid: str, user: dict = Depends(current_user)) -> dict:
        with change() as conn:
            require_role(conn, ws, user, "owner")
            FCS.delete(conn, ws, name, cid)
            audit(conn, ws, user, "function_case.deleted", name, {"case": cid})
        return {"ok": True}

    @router.post("/workspaces/{ws}/functions/{name}/cases/{cid}/try")
    def try_function_case(ws: str, name: str, cid: str, version: int | None = None, user: dict = Depends(current_user)) -> dict:
        """Run it now with the newest version or an earlier one. It changes no record, and only whether it came out right is kept."""
        with ask_model.noted(rt.engine, user["id"]), one_moment() as conn:
            role = require_role(conn, ws, user, "owner")
            out = FCS.tried(conn, ws, name, cid, version, View.load(conn, ws, role, user["id"]))
        with change() as conn:
            FCS.note(conn, ws, cid, out)
        return jsonable({k: v for k, v in out.items() if k != "of"})

    @router.put("/workspaces/{ws}/functions")
    def save_function(ws: str, body: CF.CodeBody, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        if draft:
            return P.ask(rt.engine, ws, user, "save_function", body, draft=draft)
        with change() as conn:
            require_role(conn, ws, user, "owner")
            saved = CF.save(conn, ws, body, user)
            audit(conn, ws, user, "function.saved", saved["name"], {"version": saved["version"]})
        return saved

    @router.delete("/workspaces/{ws}/functions/{name}")
    def delete_function(ws: str, name: str, version: int, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        if draft:
            return P.ask(rt.engine, ws, user, "delete_function", P.OneVersion(name=name, version=version), draft=draft)
        with change() as conn:
            require_role(conn, ws, user, "owner")
            CF.delete(conn, ws, name, version, user)
            audit(conn, ws, user, "function.deleted", name, {})
        return {"ok": True}

    @router.get("/workspaces/{ws}/explorations")
    def explorations(ws: str, user: dict = Depends(current_user)) -> dict:
        """The saved ones that this reader may open."""
        with rt.engine.connect() as conn:
            role = require_role(conn, ws, user, "viewer")
            return {"items": jsonable(KE.listed(conn, ws, View.load(conn, ws, role, user["id"]), editor=role != "viewer"))}

    @router.put("/workspaces/{ws}/explorations")
    def save_exploration(ws: str, body: KE.Saved, user: dict = Depends(current_user)) -> dict:
        with change() as conn:
            view = View.load(conn, ws, require_role(conn, ws, user, "editor"), user["id"])
            xid = KE.save(conn, ws, body, view, user)
            audit(conn, ws, user, "exploration.saved", xid, {"name": body.name})
        return {"id": xid}

    @router.delete("/workspaces/{ws}/explorations/{xid}")
    def delete_exploration(ws: str, xid: str, user: dict = Depends(current_user)) -> dict:
        with change() as conn:
            view = View.load(conn, ws, require_role(conn, ws, user, "editor"), user["id"])
            audit(conn, ws, user, "exploration.deleted", xid, {"name": KE.delete(conn, ws, xid, view)})
        return {"ok": True}

    @router.get("/workspaces/{ws}/checked-questions")
    def checked_questions(ws: str, user: dict = Depends(current_user)) -> dict:
        with rt.engine.connect() as conn:
            require_role(conn, ws, user, "owner")
            return jsonable(QR.overview(conn, ws))

    @router.post("/workspaces/{ws}/checked-questions")
    def new_checked_question(ws: str, body: CQ.Check, user: dict = Depends(current_user)) -> dict:
        with change() as conn:
            require_role(conn, ws, user, "owner")
            cid = CQ.save(conn, ws, body, user)
            audit(conn, ws, user, "checked_question.saved", cid, {})  # every member reads this list, so not what it asks
        return {"id": cid}

    @router.put("/workspaces/{ws}/checked-questions/{cid}")
    def change_checked_question(ws: str, cid: str, body: CQ.Check, user: dict = Depends(current_user)) -> dict:
        with change() as conn:
            require_role(conn, ws, user, "owner")
            CQ.save(conn, ws, body, user, cid)
            audit(conn, ws, user, "checked_question.saved", cid, {})
        return {"id": cid}

    @router.delete("/workspaces/{ws}/checked-questions/{cid}")
    def delete_checked_question(ws: str, cid: str, user: dict = Depends(current_user)) -> dict:
        with change() as conn:
            require_role(conn, ws, user, "owner")
            CQ.delete(conn, ws, cid)
            audit(conn, ws, user, "checked_question.deleted", cid, {})
        return {"ok": True}

    @router.put("/workspaces/{ws}/question-schedule")
    def schedule_questions(ws: str, body: QR.Schedule, user: dict = Depends(current_user)) -> dict:
        with change() as conn:
            require_role(conn, ws, user, "owner")
            QR.schedule(conn, ws, body.every, user)
            audit(conn, ws, user, "checked_question.scheduled", ws, {"every": body.every})
        return {"ok": True}

    @router.post("/workspaces/{ws}/checked-questions/{cid}/ask")
    def ask_checked_question(ws: str, cid: str, user: dict = Depends(current_user)) -> dict:
        """Ask it now and say whether the answer is as it should be. It changes nothing."""
        with change() as conn:
            require_role(conn, ws, user, "owner")
            at = T.now().isoformat()  # before the data is read, as a round notes it
            return jsonable({**CQ.ask_again(conn, ws, rt.settings, cid), "at": at})

    @router.post("/workspaces/{ws}/explore/actions/{name}/plan")
    def plan_many(ws: str, name: str, body: MA.Many, user: dict = Depends(current_user)) -> dict:
        """What the action would change on each object found, and which it would leave out. It changes nothing."""
        with change(asks=user) as conn:
            role = require_role(conn, ws, user, "editor")
            return jsonable(MA.plan(conn, ws, name, body, View.load(conn, ws, role, user["id"]), user, role))

    @router.post("/workspaces/{ws}/explore/actions/{name}/runs")
    def run_many(ws: str, name: str, body: MA.RunMany, user: dict = Depends(current_user)) -> dict:
        """Run the action on all of them, or ask for approval of all of them."""
        with change(asks=user) as conn:
            role = require_role(conn, ws, user, "editor")
            out = MA.run(conn, ws, name, body, View.load(conn, ws, role, user["id"]), user, role)
            if not out["repeated"]:
                audit(conn, ws, user, f"action_runs.{'waiting' if out['waiting'] else 'applied'}", body.together,
                      {"action": name, "objects": out["objects"]})
        return out

    @router.post("/workspaces/{ws}/action-runs/undo")
    def undo_many(ws: str, body: MA.Together, user: dict = Depends(current_user)) -> dict:
        """Undo every run of one action on several objects."""
        with change() as conn:
            role = require_role(conn, ws, user, "editor")
            out = MA.undo(conn, ws, body.together, View.load(conn, ws, role, user["id"]), user, role)
            audit(conn, ws, user, "action_runs.undone", body.together, out)
        return out

    # ---------------------------------------------------------------- calculated properties
    @router.post("/workspaces/{ws}/ontology/types/{tid}/formulas/preview")
    def try_formula(ws: str, tid: str, body: FX.FormulaBody, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """What a formula gives on a few objects. Nothing is saved."""
        with reading(ws, user, draft) as conn:
            return jsonable(FX.preview(conn, ws, tid, body, View.load(conn, ws, P.may_ask(conn, ws, user), user["id"])))

    @router.put("/workspaces/{ws}/ontology/types/{tid}/formulas")
    def save_formula(ws: str, tid: str, body: FX.FormulaBody, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        return P.ask(rt.engine, ws, user, "save_formula", body, tid, draft=draft)

    @router.delete("/workspaces/{ws}/ontology/types/{tid}/formulas/{name}")
    def delete_formula(ws: str, tid: str, name: str, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        return P.ask(rt.engine, ws, user, "delete_formula", P.Named(name=name), tid, draft=draft)

    @router.get("/workspaces/{ws}/measures/suggestions")
    def suggestions(ws: str, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        with reading(ws, user, draft) as conn:
            view = View.load(conn, ws, require_role(conn, ws, user, "viewer"), user["id"])
            return {"items": jsonable(M.suggest(conn, ws, view))}

    @router.get("/workspaces/{ws}/measures/{name}")
    def measure(ws: str, name: str, on: date | None = None, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """One measure with up to 200 of the objects behind its value, now or at the end of the day ``on``."""
        with reading(ws, user, draft) as conn:
            view = View.load(conn, ws, require_role(conn, ws, user, "viewer"), user["id"])
            found = M.list_measures(conn, ws, view, name, sample=200, day=on)
            if not found:
                raise HTTPException(404, "Metric or rule not found")
            return jsonable(found[0])

    @router.get("/workspaces/{ws}/measures/{name}/history")
    def measure_history(ws: str, name: str, days: int = Query(30, ge=2, le=730), user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """How the value moved, worked out from what was known at the end of each day."""
        with reading(ws, user, draft) as conn:
            view = View.load(conn, ws, require_role(conn, ws, user, "viewer"), user["id"])
            found = M.history(conn, ws, name, view, days)
            if found is None:
                raise HTTPException(404, "Metric or rule not found")
            return jsonable(found)

    @router.put("/workspaces/{ws}/measures")
    def save_measure(ws: str, body: M.MeasureDefinition, folder_id: str | None = Query(None, max_length=40),
                     user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """``folder_id`` is where a new one is made. One that is there stays where it is."""
        return P.ask(rt.engine, ws, user, "save_measure", body, folder_id or "", draft=draft)

    @router.delete("/workspaces/{ws}/measures/{name}")
    def delete_measure(ws: str, name: str, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        return P.ask(rt.engine, ws, user, "delete_measure", P.Named(name=name), draft=draft)

    # ---------------------------------------------------------------- automatic requests (owners only)
    @router.get("/workspaces/{ws}/automations")
    def automations(ws: str, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        with reading(ws, user, draft) as conn:
            require_role(conn, ws, user, "owner")
            return {"items": jsonable(AU.overview(conn, ws, (view := View.load(conn, ws, "owner", user["id"])).measures, view.actions))}

    @router.post("/workspaces/{ws}/automations/preview")
    def preview_automation(ws: str, body: AU.AutomationBody, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """How many objects it would ask about today. Nothing is stored."""
        with reading(ws, user, draft) as conn:
            require_role(conn, ws, user, "owner")
            return AU.preview(conn, ws, body.rule, body.action, body.parameters, View.load(conn, ws, "owner", user["id"]).actions)

    @router.post("/workspaces/{ws}/automations")
    def add_automation(ws: str, body: AU.AutomationBody, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        if draft:
            return P.ask(rt.engine, ws, user, "save_automation", body, draft=draft)
        with change() as conn:
            require_role(conn, ws, user, "owner")
            aid = AU.create(conn, ws, body.rule, body.action, body.parameters, user, View.load(conn, ws, "owner", user["id"]).actions)
            audit(conn, ws, user, "automation.created", aid, {"rule": body.rule, "action": body.action})
        return {"id": aid}

    @router.patch("/workspaces/{ws}/automations/{aid}")
    def switch_automation(ws: str, aid: str, body: AU.ActiveBody, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        if draft:
            return P.ask(rt.engine, ws, user, "switch_automation", body, aid, draft=draft)
        with change() as conn:
            require_role(conn, ws, user, "owner")
            AU.switch(conn, ws, aid, body.active)
            audit(conn, ws, user, f"automation.{body.kind}", aid, {})
        return {"ok": True}

    @router.post("/workspaces/{ws}/automations/{aid}/check")
    def check_automation(ws: str, aid: str, user: dict = Depends(current_user)) -> dict:
        """Check now instead of within 15 minutes."""
        with change() as conn:
            require_role(conn, ws, user, "owner")
            if AU.now(conn, ws, aid) is None:
                raise HTTPException(404, AU.GONE)
            if not AU.wake(conn, ws, aid):
                raise HTTPException(409, "It is paused. Resume it first")
        return {"ok": True}

    @router.delete("/workspaces/{ws}/automations/{aid}")
    def delete_automation(ws: str, aid: str, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """Stops new requests. Those already waiting stay in the review queue."""
        if draft:
            return P.ask(rt.engine, ws, user, "delete_automation", P.Named(name=aid), aid, draft=draft)
        with change() as conn:
            require_role(conn, ws, user, "owner")
            AU.delete(conn, ws, aid)
            audit(conn, ws, user, "automation.deleted", aid, {})
        return {"ok": True}

    # ---------------------------------------------------------------- systems that a function asks (owners only)
    @router.get("/workspaces/{ws}/outside-systems")
    def outside_systems(ws: str, user: dict = Depends(current_user)) -> dict:
        with rt.engine.connect() as conn:
            require_role(conn, ws, user, "owner")
            return {"items": jsonable(outside.listed(conn, ws))}

    @router.put("/workspaces/{ws}/outside-systems")
    def save_outside_system(ws: str, body: outside.SaveBody, user: dict = Depends(current_user)) -> dict:
        """What a function can ask by its name. The key is never returned."""
        with change() as conn:
            require_role(conn, ws, user, "owner")
            name = outside.save(conn, ws, body, user)
            audit(conn, ws, user, "outside_system.saved", name, {"host": outside.host(body), "for_programs": body.for_programs})
        return {"name": name}

    @router.post("/workspaces/{ws}/outside-systems/try")
    def try_outside_system(ws: str, body: outside.TryBody, user: dict = Depends(current_user)) -> dict:
        """Ask it once with these values. Nothing is saved."""
        with change() as conn:
            require_role(conn, ws, user, "owner")
            ask = outside.attempt(conn, ws, body)
        try:
            return ask()
        except AX.ActionError as exc:
            raise HTTPException(exc.status, str(exc)) from exc

    @router.delete("/workspaces/{ws}/outside-systems/{name}")
    def delete_outside_system(ws: str, name: str, user: dict = Depends(current_user)) -> dict:
        with change() as conn:
            require_role(conn, ws, user, "owner")
            outside.delete(conn, ws, name)
            audit(conn, ws, user, "outside_system.deleted", name, {})
        return {"ok": True}

    # ---------------------------------------------------------------- functions on a server of the owner's own (owners only)
    def on_server(ws: str, user: dict, body: own_server.LookBody) -> tuple[str, list]:
        with change() as conn:
            require_role(conn, ws, user, "owner")
            key, ask = own_server.look(conn, ws, body)
        try:
            return key, ask()
        except AX.ActionError as exc:
            raise HTTPException(exc.status, str(exc)) from exc

    @router.get("/workspaces/{ws}/function-server/file")
    def function_server_file(ws: str, user: dict = Depends(current_user)) -> Response:
        """The file that serves functions. It is the same for everyone and holds no key."""
        with rt.engine.connect() as conn:
            require_role(conn, ws, user, "owner")
        return PlainTextResponse(own_server.file(), headers={"content-disposition": f'attachment; filename="{own_server.FILE}"', "x-content-type-options": "nosniff"})

    @router.post("/workspaces/{ws}/function-server/look")
    def look_at_function_server(ws: str, body: own_server.LookBody, user: dict = Depends(current_user)) -> dict:
        """Which functions the server has, and which of them are here already. Nothing is saved."""
        _, found = on_server(ws, user, body)
        with rt.engine.connect() as conn:
            require_role(conn, ws, user, "owner")
            return {"items": own_server.shown(conn, ws, body.url, found)}

    @router.post("/workspaces/{ws}/function-server/add")
    def add_from_function_server(ws: str, body: own_server.AddBody, user: dict = Depends(current_user)) -> dict:
        key, found = on_server(ws, user, body)
        with change() as conn:
            require_role(conn, ws, user, "owner")
            items = own_server.add(conn, ws, body, key, found, user)
            for x in items:
                audit(conn, ws, user, "function.from_server", x["name"], {"version": x["version"], "host": body.host, "for_programs": x["for_programs"]})
        return {"items": items}

    # ---------------------------------------------------------------- webhooks (owners only)
    @router.get("/workspaces/{ws}/webhooks")
    def webhooks(ws: str, user: dict = Depends(current_user)) -> dict:
        d = T.webhook_deliveries
        with rt.engine.connect() as conn:
            require_role(conn, ws, user, "owner")
            hooks = conn.execute(sa.select(T.webhooks.c.id, T.webhooks.c.name, T.webhooks.c.url, T.webhooks.c.events,
                                           T.webhooks.c.created_at).where(T.webhooks.c.workspace_id == ws)
                                 .order_by(T.webhooks.c.created_at)).mappings().all()
            sent = conn.execute(sa.select(d.c.id, d.c.webhook_id, d.c.event, d.c.status, d.c.attempts, d.c.last_status,
                                          d.c.last_error, d.c.created_at, d.c.next_attempt_at, d.c.delivered_at).where(
                d.c.workspace_id == ws).order_by(d.c.created_at.desc()).limit(50)).mappings().all()
        return jsonable({"items": [dict(h) for h in hooks], "deliveries": [dict(s) for s in sent]})

    @router.post("/workspaces/{ws}/webhooks")
    def add_webhook(ws: str, body: WebhookBody, user: dict = Depends(current_user)) -> dict:
        """The signing secret is returned here once and never again."""
        with change() as conn:
            require_role(conn, ws, user, "owner")
            made = W.create(conn, rt.settings, ws, body.name, body.url, list(body.events), user)
            audit(conn, ws, user, "webhook.created", made["id"], {"name": body.name, "events": body.events})
        return made

    def own_webhook(conn, ws: str, wid: str) -> None:
        if conn.execute(sa.select(T.webhooks.c.id).where(T.webhooks.c.workspace_id == ws,
                                                         T.webhooks.c.id == wid)).first() is None:
            raise HTTPException(404, "Webhook not found")

    @router.delete("/workspaces/{ws}/webhooks/{wid}")
    def delete_webhook(ws: str, wid: str, user: dict = Depends(current_user)) -> dict:
        with change() as conn:
            require_role(conn, ws, user, "owner")
            own_webhook(conn, ws, wid)
            conn.execute(T.webhook_deliveries.delete().where(T.webhook_deliveries.c.webhook_id == wid))
            conn.execute(T.webhooks.delete().where(T.webhooks.c.id == wid))
            audit(conn, ws, user, "webhook.deleted", wid, {})
        return {"ok": True}

    @router.post("/workspaces/{ws}/webhooks/{wid}/test")
    def test_webhook(ws: str, wid: str, user: dict = Depends(current_user)) -> dict:
        with change() as conn:
            require_role(conn, ws, user, "owner")
            own_webhook(conn, ws, wid)
            return {"id": W.queue_test(conn, ws, wid)}

    # ---------------------------------------------------------------- scheduled pulls (owners only)
    def own_source(conn, ws: str, sid: str, made: bool | None = None, kinds: tuple[str, ...] = ()) -> str:
        """Its name. ``made`` says that it must be a table made from others, or must not be. ``kinds``: those that it can be."""
        s = T.data_sources.c
        row = conn.execute(sa.select(s.name, s.config).where(s.workspace_id == ws, s.id == sid)).first()
        if row is None or made not in (None, row.config["kind"] == "tables") or kinds and row.config["kind"] not in kinds:
            raise HTTPException(404, "Source not found")
        return row.name

    @router.get("/workspaces/{ws}/sources")
    def sources(ws: str, user: dict = Depends(current_user)) -> dict:
        with rt.engine.connect() as conn:
            require_role(conn, ws, user, "owner")
            return {"items": S.overview(conn, ws), "tally": rt.settings.tally, "folder": rt.settings.folder}

    @router.post("/workspaces/{ws}/sources/look")
    def look(ws: str, body: LookBody, user: dict = Depends(current_user)) -> dict:
        """Try a connection before saving it. Nothing is stored."""
        with rt.engine.begin() as conn:
            require_role(conn, ws, user, "owner")
            audit(conn, ws, user, "source.checked", ws, {"kind": body.config.kind, "host": S.host_of(body.config)})
        try:
            return S.look(body.config, body.secret, rt.settings)
        except (S.SourceError, W.WebhookError) as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.post("/workspaces/{ws}/sources")
    def add_source(ws: str, body: SourceBody, user: dict = Depends(current_user)) -> dict:
        with change() as conn:
            require_role(conn, ws, user, "owner")
            sid = S.create(conn, rt.settings, ws, body.name.strip(), body.config, body.secret, body.every, user)
            audit(conn, ws, user, "source.created", sid, {"name": body.name, "every": body.every})
        return {"id": sid}

    @router.post("/workspaces/{ws}/sources/push")
    def add_pushed(ws: str, body: PushBody, user: dict = Depends(current_user)) -> dict:
        """A table that another system sends rows to. The token is returned here once and never again."""
        with change() as conn:
            require_role(conn, ws, user, "owner")
            made = intake.create(conn, rt.settings, ws, body.name.strip(), body.key, body.every, user)
            audit(conn, ws, user, "source.created", made["id"], {"name": body.name, "every": body.every, "key": body.key})
        return {**made, "path": intake.PATH}

    @router.post("/workspaces/{ws}/sources/{sid}/token")
    def renew_token(ws: str, sid: str, user: dict = Depends(current_user)) -> dict:
        """A new token for the system that sends rows. The one before it stops at once."""
        with change() as conn:
            require_role(conn, ws, user, "owner")
            name = own_source(conn, ws, sid, kinds=("push",))
            token = intake.renew(conn, sid, user)
            audit(conn, ws, user, "source.token_renewed", sid, {"name": name})
        return {"id": sid, "token": token, "path": intake.PATH}

    @router.patch("/workspaces/{ws}/sources/{sid}")
    def schedule_source(ws: str, sid: str, body: ScheduleBody, user: dict = Depends(current_user)) -> dict:
        with change() as conn:
            require_role(conn, ws, user, "owner")
            name = own_source(conn, ws, sid, made=True if body.every == "change" else None, kinds=("push", "folder") if body.every == "arrival" else ())
            S.schedule(conn, ws, sid, body.every)
            audit(conn, ws, user, "source.scheduled", sid, {"name": name, "every": body.every})
        return {"ok": True}

    @router.post("/workspaces/{ws}/sources/{sid}/pull")
    def pull_source(ws: str, sid: str, body: PullBody, user: dict = Depends(current_user)) -> dict:
        with change() as conn:
            require_role(conn, ws, user, "owner")
            name = own_source(conn, ws, sid)
            S.pull_now(conn, ws, sid, body.accept_changes)
            if body.everything:
                R.read_whole(conn, sid)
            audit(conn, ws, user, "source.pulled", sid, {"name": name, "accept_changes": body.accept_changes, "everything": body.everything})
        return {"ok": True}

    def try_reading(ws: str, sid: str, body: R.Reading, user: dict, action: str) -> dict:
        with change() as conn:
            require_role(conn, ws, user, "owner")
            name = own_source(conn, ws, sid, made=False)
            config, secret = R.config_of(conn, rt.settings, ws, sid)
            own, offered = CF.own_for_rows(conn, ws), CF.offered_for_rows(conn, ws)
            audit(conn, ws, user, action, sid, {"name": name, "steps": len(body.steps), "only_changes": bool(body.key)})
        try:  # outside the transaction: the other system may be slow
            return {**R.try_out(config, secret, rt.settings, body, own), "functions": offered}
        except (S.SourceError, W.WebhookError) as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.post("/workspaces/{ws}/sources/{sid}/reading/preview")
    def preview_reading(ws: str, sid: str, body: R.Reading, user: dict = Depends(current_user)) -> dict:
        """What these cleaning steps do to the rows of the source as they are now. Changes nothing."""
        return try_reading(ws, sid, body, user, "source.reading_tried")

    @router.put("/workspaces/{ws}/sources/{sid}/reading")
    def save_reading(ws: str, sid: str, body: R.Reading, user: dict = Depends(current_user)) -> dict:
        """Clean the rows like this from now on, starting with a pull of everything."""
        kinds = try_reading(ws, sid, body, user, "source.reading_checked")["kinds"] if body.steps or body.key else {}
        with change() as conn:
            require_role(conn, ws, user, "owner")
            name = own_source(conn, ws, sid, made=False)
            CF.hold_for_rows(conn, ws, body.steps)
            S.pull_now(conn, ws, sid)  # first, because it waits for a pull that is just storing its file
            R.save(conn, ws, sid, body, kinds)
            audit(conn, ws, user, "source.reading_saved", sid, {"name": name, "reading": body.model_dump(mode="json")})
        return {"ok": True}

    # ---------------------------------------------------------------- what must be true of the rows (owners only)
    def looked_at(ws: str, sid: str, body: K.Checks, user: dict) -> tuple[list[dict], dict]:
        with change() as conn:
            require_role(conn, ws, user, "owner")
            own_source(conn, ws, sid)
            _, t, _ = S.last_pull(conn, rt.store, rt.settings, ws, sid)
            own = CF.own_for_rows(conn, ws)
        try:
            return K.look(body, t, own)
        except R.CleaningError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.get("/workspaces/{ws}/sources/{sid}/checks")
    def checks(ws: str, sid: str, user: dict = Depends(current_user)) -> dict:
        """The columns there are, the checks, and some that the rows of the last good pull suggest."""
        with change() as conn:
            require_role(conn, ws, user, "owner")
            own_source(conn, ws, sid)
            _, t, _ = S.last_pull(conn, rt.store, rt.settings, ws, sid)
            saved, offered = K.of(conn, sid), CF.offered_for_rows(conn, ws)
        columns, rows, _ = K.cells(t)
        kinds = K.kinds_of(columns, rows)
        return {"columns": [{"name": n, "kind": kinds[n].kind} for n in columns], "rows": len(rows), "checks": saved.checks if saved else [],
                "suggested": K.suggest(columns, rows, kinds), "functions": offered}

    @router.post("/workspaces/{ws}/sources/{sid}/checks/preview")
    def preview_checks(ws: str, sid: str, body: K.Checks, user: dict = Depends(current_user)) -> dict:
        """What these checks say of the rows of the last good pull. Changes nothing."""
        return {"results": looked_at(ws, sid, body, user)[0]}

    @router.put("/workspaces/{ws}/sources/{sid}/checks")
    def save_checks(ws: str, sid: str, body: K.Checks, user: dict = Depends(current_user)) -> dict:
        """Check every pull like this from now on. What is loaded already stays."""
        results, kinds = looked_at(ws, sid, body, user)
        with change() as conn:
            require_role(conn, ws, user, "owner")
            name = own_source(conn, ws, sid)
            CF.hold_for_rows(conn, ws, body.checks)
            K.save(conn, ws, sid, body, kinds)
            audit(conn, ws, user, "source.checks_saved", sid, {"name": name, "checks": body.model_dump(mode="json")["checks"]})
        return {"results": results}

    # ---------------------------------------------------------------- the same for uploaded files (owners only)
    def uploaded(ws: str, did: str, user: dict) -> tuple[FC.Place, Any]:
        """Which table of which file this is, and its rows, read again from storage."""
        with change() as conn:
            require_role(conn, ws, user, "owner")
            f = FC.file_of(conn, ws, did)
        try:
            return FC.read(rt.store, rt.settings, f)
        except (ExtractionError, StorageError, FileNotFoundError) as exc:
            raise HTTPException(422, "The stored file could not be read") from exc

    def judged(ws: str, body: K.Checks, t: Any) -> tuple[list[dict], dict]:
        with rt.engine.connect() as conn:
            own = CF.own_for_rows(conn, ws)
        try:
            return K.look(body, t, own)
        except R.CleaningError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.get("/workspaces/{ws}/datasets/{did}/checks")
    def file_checks(ws: str, did: str, user: dict = Depends(current_user)) -> dict:
        """The checks for the next version of this file, and some that the rows there are now suggest."""
        at, t = uploaded(ws, did, user)
        with change() as conn:
            saved, astray = FC.set_of(conn, ws, at), FC.astray(conn, ws, at)
            offered = CF.offered_for_rows(conn, ws)
        columns, rows, _ = K.cells(t)
        kinds = K.kinds_of(columns, rows)
        return {"columns": [{"name": n, "kind": kinds[n].kind} for n in columns], "rows": len(rows), "checks": saved.checks if saved else [],
                "suggested": K.suggest(columns, rows, kinds), "files": saved.files if saved else at.filename, "filename": at.filename,
                "functions": offered,
                "astray": [{"id": r.id, "files": r.files, "part": r.part or r.sheet, "checks": r.checks} for r in astray]}

    @router.post("/workspaces/{ws}/datasets/{did}/checks/preview")
    def preview_file_checks(ws: str, did: str, body: FC.FileChecks, user: dict = Depends(current_user)) -> dict:
        """What these checks say of the rows there are now. Changes nothing."""
        return {"results": judged(ws, body, uploaded(ws, did, user)[1])[0]}

    @router.put("/workspaces/{ws}/datasets/{did}/checks")
    def save_file_checks(ws: str, did: str, body: FC.FileChecks, user: dict = Depends(current_user)) -> dict:
        """Check every later file of this name like this. What is loaded already stays."""
        at, t = uploaded(ws, did, user)
        results, kinds = judged(ws, body, t)
        with change() as conn:
            require_role(conn, ws, user, "owner")
            CF.hold_for_rows(conn, ws, body.checks)
            files = FC.save(conn, ws, at, body, kinds)
            audit(conn, ws, user, "file.checks_saved", did, {"files": files, "part": at.part, "checks": body.model_dump(mode="json")["checks"]})
        return {"results": results}

    # ---------------------------------------------------------------- tables made from other tables (owners only)
    @router.get("/workspaces/{ws}/combined")
    def combined(ws: str, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """The tables that can be combined. Those already made are among the sources, and in a draft here, as it would have them."""
        with reading(ws, user, draft) as conn:
            require_role(conn, ws, user, "owner")
            steps = TD.drafted(conn, draft) if draft else []
            return {"tables": TD.choices(conn, ws, steps) if draft else X.choices(conn, ws), "functions": CF.offered_for_rows(conn, ws),
                    "made": TD.listed(conn, ws, steps) if draft else None}

    def in_draft(ws: str, user: dict, draft: str, config: X.Tables) -> dict:
        with reading(ws, user, draft) as conn:
            require_role(conn, ws, user, "owner")
            try:
                return TD.try_out(conn, rt.settings, ws, config, TD.drafted(conn, draft))
            except S.SourceError as exc:
                raise HTTPException(422, str(exc)) from exc

    @router.post("/workspaces/{ws}/combined/preview")
    def preview_combined(ws: str, body: X.Tables, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """What these steps give with the tables as they are now. Changes nothing."""
        if draft:
            return in_draft(ws, user, draft, body)
        with rt.engine.connect() as conn:
            require_role(conn, ws, user, "owner")
        try:
            return X.try_out(rt.engine, rt.settings, ws, body)
        except S.SourceError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.post("/workspaces/{ws}/combined")
    def add_combined(ws: str, body: NewCombineBody, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        if draft:
            seen = in_draft(ws, user, draft, body.config)
            return P.ask(rt.engine, ws, user, TD.SAVE, TD.TableBody(name=body.name, config=body.config, every=body.every, gives=TD.given(seen)), draft=draft)
        with change() as conn:
            require_role(conn, ws, user, "owner")
            X.check(conn, ws, body.name.strip(), body.config)
            CF.hold_for_rows(conn, ws, body.config.steps)
            sid = S.create(conn, rt.settings, ws, body.name.strip(), body.config, "", body.every, user)
            audit(conn, ws, user, "combined.created", sid, {"name": body.name, "every": body.every, "steps": len(body.config.steps)})
        return {"id": sid}

    @router.put("/workspaces/{ws}/combined/{sid}")
    def save_combined(ws: str, sid: str, body: CombineBody, user: dict = Depends(current_user), draft: P.Draft = None) -> dict:
        """Make it like this from now on, starting now."""
        if draft:
            seen = in_draft(ws, user, draft, body.config)
            with reading(ws, user, draft) as conn:
                name = own_source(conn, ws, sid, made=True)
            return P.ask(rt.engine, ws, user, TD.SAVE, TD.TableBody(name=name, config=body.config, every=body.every, gives=TD.given(seen)), sid, draft)
        with change() as conn:
            require_role(conn, ws, user, "owner")
            name = own_source(conn, ws, sid, made=True)
            X.check(conn, ws, name, body.config, sid)
            CF.hold_for_rows(conn, ws, body.config.steps)
            conn.execute(T.data_sources.update().where(T.data_sources.c.id == sid).values(
                config=body.config.model_dump(mode="json"), every=body.every))
            S.pull_now(conn, ws, sid, accept_changes=True)  # the owner has seen what it gives
            audit(conn, ws, user, "combined.saved", sid, {"name": name, "every": body.every, "steps": len(body.config.steps)})
        return {"ok": True}

    @router.get("/workspaces/{ws}/records/{rid}/origins")
    def record_origins(ws: str, rid: str, user: dict = Depends(current_user)) -> dict:
        """The rows of other tables that a row of a combined table was made from."""
        with rt.engine.connect() as conn:
            view = View.load(conn, ws, require_role(conn, ws, user), user["id"])
            try:
                found = X.origins_of(conn, ws, rid, view)
            except PermissionError:
                raise HTTPException(403, HIDDEN) from None
        if found is None:
            raise HTTPException(404, "Row not found")
        return jsonable(found)

    def feed_rows(conn, ws: str, sid: str, feed: F.Feed):
        F.C.lock(conn, ws)
        name, t, fid = S.last_pull(conn, rt.store, rt.settings, ws, sid)
        if closed := X.closed_to_cashflow(feed.mapping, X.not_for_keys(conn, ws, fid) or ()):
            raise F.FeedError(closed)
        return name, t, *F.read_rows(sid, name, feed, t.columns, t.rows, t.locations)

    @router.get("/workspaces/{ws}/sources/{sid}/cashflow")
    def feed_columns(ws: str, sid: str, user: dict = Depends(current_user)) -> dict:
        """The columns and first rows of the last pull, to choose from."""
        with change() as conn:
            require_role(conn, ws, user, "owner")
            own_source(conn, ws, sid)
            _, t, _ = S.last_pull(conn, rt.store, rt.settings, ws, sid)
            return {"columns": t.columns, "total": len(t.rows), "rows": jsonable(t.rows[:5])}

    @router.post("/workspaces/{ws}/sources/{sid}/cashflow/preview")
    def preview_feed(ws: str, sid: str, body: F.Feed, user: dict = Depends(current_user)) -> dict:
        """How many rows CashFlow could use with this choice of columns. Changes nothing."""
        with change() as conn:
            require_role(conn, ws, user, "owner")
            own_source(conn, ws, sid)
            _, t, records, skipped = feed_rows(conn, ws, sid, body)
            return {"total": len(t.rows), "ready": len(records), "skipped": [{"reason": k, "rows": n} for k, n in skipped.most_common()],
                    "others": F.others(conn, ws, sid, body.record_type)}

    @router.put("/workspaces/{ws}/sources/{sid}/cashflow")
    def connect_feed(ws: str, sid: str, body: F.Feed, user: dict = Depends(current_user)) -> dict:
        """Use this source in CashFlow from now on, starting with the last pull."""
        with change() as conn:
            require_role(conn, ws, user, "owner")
            own_source(conn, ws, sid)
            name, _, records, _ = feed_rows(conn, ws, sid, body)
            if not records:
                raise F.FeedError("CashFlow cannot use any row with this choice of columns")
            F.connect(conn, ws, sid, body, user)
            audit(conn, ws, user, "source.cashflow_connected", sid, {"name": name, "record_type": body.record_type})
            return {"message": F.replace(conn, ws, sid, name, records)}

    @router.delete("/workspaces/{ws}/sources/{sid}/cashflow")
    def disconnect_feed(ws: str, sid: str, remove_records: bool = False, user: dict = Depends(current_user)) -> dict:
        """Later pulls no longer reach CashFlow. Its records stay unless the owner says to remove them."""
        with change() as conn:
            require_role(conn, ws, user, "owner")
            name = own_source(conn, ws, sid)
            conn.execute(T.cashflow_feeds.delete().where(T.cashflow_feeds.c.source_id == sid))
            audit(conn, ws, user, "source.cashflow_disconnected", sid, {"name": name, "remove_records": remove_records})
            return {"message": F.replace(conn, ws, sid, name, []) if remove_records else "CashFlow keeps its records"}

    @router.delete("/workspaces/{ws}/sources/{sid}")
    def delete_source(ws: str, sid: str, user: dict = Depends(current_user)) -> dict:
        """Stops the pulls. What they loaded stays."""
        with change() as conn:
            require_role(conn, ws, user, "owner")
            name = own_source(conn, ws, sid)
            conn.execute(T.source_runs.delete().where(T.source_runs.c.source_id == sid))
            conn.execute(T.cashflow_feeds.delete().where(T.cashflow_feeds.c.source_id == sid))
            conn.execute(T.source_readings.delete().where(T.source_readings.c.source_id == sid))
            conn.execute(T.source_checks.delete().where(T.source_checks.c.source_id == sid))
            conn.execute(T.notices.delete().where(T.notices.c.source_id == sid))
            conn.execute(T.data_sources.delete().where(T.data_sources.c.id == sid))
            audit(conn, ws, user, "source.deleted", sid, {"name": name})
        return {"ok": True}

    @router.post("/workspaces/{ws}/webhook-deliveries/{mid}/retry")
    def retry(ws: str, mid: str, user: dict = Depends(current_user)) -> dict:
        d = T.webhook_deliveries
        with change() as conn:
            require_role(conn, ws, user, "owner")
            if not conn.execute(d.update().where(d.c.workspace_id == ws, d.c.id == mid, d.c.status == "failed").values(
                    status="pending", attempts=0, next_attempt_at=T.now())).rowcount:
                raise HTTPException(409, "Only a failed delivery can be sent again")
        return {"ok": True}

    return router

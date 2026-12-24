"""Questions with an answer that a team relies on, asked again to see whether it still holds. Like Evals in Foundry.

An owner keeps a question together with what its answer must say, which objects it must find and what must never be in it.
Nothing calls a model: the question goes the way that ``ask`` and the agents' tool go. It is asked either as an agent, who
sees what no role or label is needed for, or as an owner. So a check can also prove that something hidden stays hidden.
Only owners see checks, since what one expects can itself be a value that others may not see.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from time import monotonic
from typing import Annotated, Any, Literal

import sqlalchemy as sa
from pydantic import Field, model_validator
from sqlalchemy.engine import Connection

from . import db as T
from .actions import ActionError, _Strict
from .ai import OutOfTime, ask_question
from .config import Settings
from .visibility import View

C = T.checked_questions
MAX_PER_WORKSPACE = 100
SECONDS = 8.0  # that trying them may add to showing the effect of a change
Words = Annotated[str, Field(min_length=1, max_length=200)]


class Check(_Strict):
    question: str = Field(min_length=1, max_length=500)
    says: list[Words] = Field(default_factory=list, max_length=5)
    finds: list[Words] = Field(default_factory=list, max_length=10)  # titles, which stay when a file is loaded again
    never: list[Words] = Field(default_factory=list, max_length=5)
    asked_as: Literal["agent", "owner"] = "agent"

    @model_validator(mode="after")
    def _shape(self) -> Check:
        self.question = " ".join(self.question.split())
        for k in ("says", "finds", "never"):
            tidy = [" ".join(x.split()) for x in getattr(self, k)]
            if not all(_plain(x) for x in tidy):
                raise ValueError("leave out empty lines")
            setattr(self, k, list(dict.fromkeys(tidy)))
        if not self.question:
            raise ValueError("give the question")
        if not (self.says or self.finds or self.never):
            raise ValueError("say what the answer must say, must find or must never have")
        return self


# --------------------------------------------------------------------------- comparing
def _plain(text: Any) -> str:
    """Case, spacing and the commas inside a number make no difference."""
    return re.sub(r"(?<=\d),(?=\d)", "", " ".join(str(text).split()).casefold())


def _says(answer: str, words: str) -> bool:
    """Whole words and whole numbers, so that 30 is not found in 130, 30.5 or -30."""
    w = _plain(words)
    before = r"(?<![\w-])(?<!\d\.)" if w[0].isdigit() else r"(?<!\w)" if w[0].isalnum() else ""
    after = r"(?!\w)(?!\.\d)" if w[-1].isdigit() else r"(?!\w)" if w[-1].isalnum() else ""
    return re.search(before + re.escape(w) + after, _plain(answer)) is not None


_IDS = re.compile(r"(^|_)ids?$|^(source|target)$")


def _texts(x: Any) -> Iterator[str]:
    """Everything that the asker is given except internal ids, in which any few letters can turn up."""
    if isinstance(x, dict):
        for k, v in x.items():
            if not _IDS.search(k):
                yield str(k)
                yield from _texts(v)
    elif isinstance(x, (list, tuple)):
        for v in x:
            yield from _texts(v)
    elif x is not None:
        yield _plain(x)


def tried(conn: Connection, ws: str, settings: Settings, check: Check, until: float | None = None) -> dict:
    """Ask it now. ``problems`` is empty when the answer is as it should be."""
    view = View.load(conn, ws, "owner" if check.asked_as == "owner" else "viewer")
    try:
        got = ask_question(conn, ws, check.question, settings, False, view, until)
    except ActionError as exc:
        return {"passed": False, "answer": "", "problems": [f"It could not be answered: {exc}"]}
    answer = got.pop("answer")
    got.pop("question")
    problems = [f"The answer does not say “{x}”" for x in check.says if not _says(answer, x)]
    titles = {_plain(n["title"]) for n in got["nodes"]}
    problems += [f"It does not find “{x}”" for x in check.finds if _plain(x) not in titles]
    given = [_plain(answer), *_texts(got)]
    problems += [f"“{x}” is in what it gives" for x in check.never if any(_plain(x) in t for t in given)]
    return {"passed": not problems, "answer": answer, "problems": problems}


# --------------------------------------------------------------------------- keeping them
def _all(conn: Connection, ws: str) -> list[Any]:
    return list(conn.execute(sa.select(C).where(C.c.workspace_id == ws).order_by(C.c.created_at, C.c.id)))


def _check(row: Any) -> Check:
    return Check.model_validate({"question": row.question, **row.definition})


def listed(conn: Connection, ws: str) -> list[dict]:
    return [{"id": r.id, "by": r.updated_by, "at": r.updated_at, **_check(r).model_dump()} for r in _all(conn, ws)]


def save(conn: Connection, ws: str, body: Check, user: dict, cid: str | None = None) -> str:
    conn.execute(sa.select(T.workspaces.c.id).where(T.workspaces.c.id == ws).with_for_update())  # for the limit
    values = {"question": body.question, "definition": body.model_dump(exclude={"question"}), "updated_by": user["email"], "updated_at": T.now()}
    if cid:
        if not conn.execute(C.update().where(C.c.workspace_id == ws, C.c.id == cid).values(**values)).rowcount:
            raise ActionError("It is not there any more", 404)
        return cid
    if len(_all(conn, ws)) >= MAX_PER_WORKSPACE:
        raise ActionError(f"A workspace can keep {MAX_PER_WORKSPACE} of them. Delete one first", 409)
    cid = T.new_id("cq")
    conn.execute(C.insert().values(id=cid, workspace_id=ws, created_at=T.now(), **values))
    return cid


def delete(conn: Connection, ws: str, cid: str) -> None:
    if not conn.execute(C.delete().where(C.c.workspace_id == ws, C.c.id == cid)).rowcount:
        raise ActionError("It is not there any more", 404)


def ask_again(conn: Connection, ws: str, settings: Settings, cid: str) -> dict:
    row = conn.execute(sa.select(C).where(C.c.workspace_id == ws, C.c.id == cid)).first()
    if row is None:
        raise ActionError("It is not there any more", 404)
    return tried(conn, ws, settings, _check(row))


# --------------------------------------------------------------------------- before a change is made
class Around:
    """Asks the questions before and after a change that is tried out, for as long as there is time."""

    def __init__(self, conn: Connection, ws: str, settings: Settings):
        self.conn, self.ws, self.settings = conn, ws, settings
        self.checks = [_check(r) for r in _all(conn, ws)]
        self.before = self._try(self.checks)

    def _try(self, checks: list[Check]) -> list[dict]:
        out: list[dict] = []
        until = monotonic() + SECONDS / 2
        for c in checks:
            if out and monotonic() > until:
                break
            try:
                out.append(tried(self.conn, self.ws, self.settings, c, until))
            except OutOfTime:  # neither right nor wrong
                break
        return out

    def result(self) -> dict | None:
        """The ones that no longer hold, or hold now, or never did. None when there are no checks."""
        if not self.checks:
            return None
        after = self._try(self.checks[:len(self.before)])
        seen = list(zip(self.checks, self.before, after, strict=False))
        return {"of": len(self.checks), "tried": len(seen), "items": [
            {"question": c.question, "asked_as": c.asked_as, "before": b["passed"], "after": a["passed"], "answer_before": b["answer"],
             "answer": a["answer"], "problems": a["problems"]} for c, b, a in seen if not (b["passed"] and a["passed"])]}

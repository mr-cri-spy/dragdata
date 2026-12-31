"""Values that a program works out for one question, such as the open amount of each customer, without saving a formula.

A question brings its own formulas, in the language of the calculated properties (``formulas.py``). While it is answered they
stand beside the saved ones of their type, so conditions, sorting, sums and groups can use them like any property.

* **Nobody sees more this way.** A formula that reads something hidden is refused like the hidden property itself, and someone
  who sees only some records gets nothing that others went into. ``measures`` and ``explore`` look at that where they do for a saved one.
* **A token for chosen parts stays inside them.** An owner's formula works also where it reads other types, because the owner
  picked it. One that a program brings may only read types, links and functions that the token opens, and no refusal names others.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import Field
from sqlalchemy.engine import Connection

from . import formulas as F
from . import graphops as G
from . import interfaces as I
from . import linked as L
from .actions import ActionError, _Strict
from .agent_access import Chosen
from .visibility import View

if TYPE_CHECKING:
    from .programs import Set

MOST = 10  # in one question
KINDS = {"decimal": "a number", "date": "a date", "text": "a text", "boolean": "a yes or no"}


class WorkedOut(_Strict):
    object_type_id: Annotated[str, Field(min_length=1, max_length=40)]
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,79}$")
    formula: str = Field(min_length=1, max_length=F.MAX_LENGTH)
    type: Literal["decimal", "date", "text", "boolean"] | None = None  # what the program expects, so that it never reads one as another


@contextmanager
def using(conn: Connection, ws: str, q: Set, view: View, only: Chosen | None, tell_hidden: bool = False) -> Iterator[None]:
    """Everything inside knows the formulas of this question. They are checked first. ``tell_hidden``: a value that this reader may
    not see is left for the answer to name, instead of refused."""
    asked: dict[tuple[str, str], WorkedOut] = {}
    for w in (w for s in q.every() for w in s.worked_out):
        if (had := asked.setdefault((w.object_type_id, w.name.casefold()), w)) != w:
            raise ActionError(f"{had.name} is worked out in two ways in one question. Use another name for one of them", 422)
    if not asked:
        yield
        return
    if len(asked) > MOST:
        raise ActionError(f"One question can work out {MOST} values", 422)
    if odd := {t for t, _ in asked} - {s.object_type_id for one in q.every() for s in one.steps}:
        raise ActionError(f"A value is worked out for {min(odd)}, which this question is not about", 422)
    texts: dict[str, dict[str, str]] = {}
    for w in asked.values():
        texts.setdefault(w.object_type_id, {})[w.name] = w.formula
    for type_id in texts:
        about = F.target(conn, ws, type_id)
        if about is None:
            raise ActionError("Object type not found", 404)
        if about.is_interface:
            raise ActionError(f"{about.name} is an interface. Values can be worked out for the records of one type", 422)
        there = {p["name"].casefold() for p in about.properties if not about.hides(view, p["name"])}
        for name in texts[type_id]:
            if name.casefold() in there:
                raise ActionError(f"{about.name} already has a property {name}. Use another name", 422)
            if any(name.casefold() == p["name"].casefold() for p in about.properties) or about.calculated and name in about.calculated.problems:
                raise ActionError(f"The name {name} cannot be used here. Use another one", 422)
    with F.also(texts):
        for type_id, mine in texts.items():
            _check(conn, ws, type_id, mine, {w.name: w.type for w in asked.values() if w.object_type_id == type_id}, view, only, tell_hidden)
        yield


def _check(conn: Connection, ws: str, type_id: str, mine: dict[str, str], expected: dict[str, str | None], view: View, only: Chosen | None, tell_hidden: bool) -> None:
    about = F.target(conn, ws, type_id)
    assert about is not None and about.calculated is not None
    made, own = about.calculated, F.own_functions(conn, ws) if only else set()
    for name, text in mine.items():
        if only:
            for f in F.called(text) & own:
                _function(conn, ws, f, only)
        if why := made.problems.get(name):
            raise ActionError(f"{name} cannot be worked out: {_said(conn, ws, about, why, text, view, only)}", 422)
        if (gives := F.TYPES.get(made.ready[name].kind)) not in KINDS:
            raise ActionError(f"{name} cannot be worked out: it gives {made.ready[name].kind}, not one number, date, text, or yes or no", 422)
        if expected[name] not in (None, gives):
            raise ActionError(f"{name} gives {KINDS[gives]}, not {KINDS[expected[name] or gives]}", 422)
        if not tell_hidden and about.hides(view, name):
            raise ActionError(f"{name} uses something that is hidden from your role", 403)
        if only:
            _reach(conn, ws, type_id, made.linked[name], only)


def _function(conn: Connection, ws: str, name: str, only: Chosen) -> None:
    from . import programs  # it builds on this module
    programs._allow(only, "functions", name)
    programs._still_fits(conn, ws, name, only)


def _open_links(conn: Connection, ws: str, type_id: str, only: Chosen) -> set[str]:
    return {e.link_type_id for e in L.ends(G._type_map(conn, ws), G._link_type_map(conn, ws).values(), type_id) if e.type_id in only.types}


def _reach(conn: Connection, ws: str, type_id: str, reads: list, only: Chosen) -> None:
    """A formula that the program brought goes over links that the token opens, to types that it opens."""
    links = _open_links(conn, ws, type_id, only)
    for x in reads:
        if isinstance(x, L.Linked):
            fine = x.way.type_id in only.types and x.way.link_type_id in links
        else:  # a function in code that starts at the record
            fine = set(x.types) <= set(only.types)
        if not fine:
            raise ActionError("This token does not open what a formula of this question reads", 403)


def _said(conn: Connection, ws: str, about: I.Target, why: str, text: str, view: View, only: Chosen | None) -> str:
    """Why a formula cannot be used, unless that would name something that this reader does not know of."""
    types, unknown = G._type_map(conn, ws), {p for props in view.hidden.values() for p in props}
    unknown |= {types[t]["name"] for t in types if t in view.closed or only and t not in only.types}
    if only:
        links = _open_links(conn, ws, about.id, only)
        unknown |= {e.link for e in L.ends(types, G._link_type_map(conn, ws).values(), about.id) if e.link_type_id not in links} | F.own_functions(conn, ws) - set(only.functions)
    for word in unknown:
        at = re.compile(rf"(?<!\w){re.escape(word)}(?!\w)", re.I)
        if at.search(why) and not at.search(text):
            return "it names something that is not there, or in a way that is not clear"
    return why

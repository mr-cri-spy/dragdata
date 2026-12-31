"""Functions on a server of the owner's own, where they can use any library: a trained model, a solver, a register of codes.

DataGram runs only its own small Python, and never someone's program. So the owner puts ``datagram_functions.py`` next to
the functions, on a server they choose. DataGram reads there which functions exist and what goes in and out, and the owner picks some.

* **Each one becomes two things that were there before**: a system to ask (``outside``), and a function in code that asks it. All
  that holds for those holds here: the key, the limits, who may call it, and that a person sees what an action would change first.
* **The server is not trusted.** What it says about a function is checked, and becomes code only through names and kinds.
* **Nothing changes by itself.** When a function gets other inputs there, calls that do not fit fail until an owner adds it again. A function
  that is gone is an error, and never a blank.
"""
from __future__ import annotations

import json
import re
import urllib.parse
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError, model_validator
from sqlalchemy.engine import Connection

from . import code_functions as CF
from . import outside as O
from . import small_python as P
from .actions import ActionError, _Strict

FILE = "datagram_functions.py"
MOST = 200  # functions that one server can list
_ID = r"^[a-z][a-z0-9_]{0,39}$"
_CODE = re.compile(r'def (\w+)\(([^()\n]*)\) -> ([^\n]*):\n(?:    """[^\n]*"""\n)?((?:    [^\n]*\n)+)')  # each line with its end, or a long function takes minutes to be refused


def file() -> str:
    """What the owner puts next to the functions."""
    return (Path(__file__).parent / FILE).read_text("utf-8")


# --------------------------------------------------------------------------- what the server says
class _Input(BaseModel):
    name: str = Field(pattern=_ID)
    kind: Literal["number", "text", "date", "yesno"]


class _Offered(BaseModel):
    name: str = Field(pattern=_ID)
    about: str = Field(default="", max_length=1000)
    inputs: list[_Input] = Field(min_length=1, max_length=P.MAX_INPUTS)
    gives: str = Field(pattern=r"^(?:(?:number|text|date|yesno)(?: \| None)?|list\[(?:number|text|date|yesno)(?: \| None)?\])$")

    @model_validator(mode="after")
    def _once(self) -> _Offered:
        if len({i.name for i in self.inputs}) != len(self.inputs):
            raise ValueError("two inputs have the same name")
        return self

    @property
    def said(self) -> str:
        """What it is for, as it can stand in the code: on one line, and unable to end the text it is in."""
        return " ".join("".join(c if c.isprintable() else " " for c in self.about.replace("\\", "/").replace('"', "'")).split())[:200]

    @property
    def code(self) -> str:
        takes = ", ".join(f"{i.name}: {i.kind}" for i in self.inputs)
        asks = ", ".join(f"{i.name}={i.name}" for i in self.inputs)
        gives = 'found["gives"]'  # an answer without it stops the function
        if "date" in self.gives:  # which comes as text
            gives = f"[date(x) if x else None for x in {gives}]" if self.gives.startswith("list") else f"date({gives}) if {gives} else None"
        return (f"def {self.name}({takes}) -> {self.gives}:\n" + (f'    """{self.said}"""\n' if self.said else "") +
                f'    found = ask_system("{self.name}", {asks})\n    return {gives}\n')

    @property
    def body(self) -> str:
        return json.dumps({i.name: f"{{{i.name}}}" for i in self.inputs})


class _Listed(BaseModel):
    datagram_functions: Literal[1]
    functions: list[_Offered] = Field(max_length=MOST)

    @model_validator(mode="after")
    def _once(self) -> _Listed:
        if len({f.name for f in self.functions}) != len(self.functions):
            raise ValueError("two functions have the same name")
        return self


# --------------------------------------------------------------------------- what the owner asks for
class LookBody(_Strict):
    url: str = Field(min_length=9, max_length=900)
    secret: str | None = Field(default=None, max_length=4000)  # None: the one that was entered for this server

    @model_validator(mode="after")
    def _plain(self) -> LookBody:
        self.url = self.url.strip().rstrip("/")
        if any(c in self.url for c in "{}?#"):
            raise ValueError("Give the address of the server alone, without ?, # or a gap")
        _system(self.url, "")  # what is wrong with it is said here
        return self

    @property
    def host(self) -> str:
        return urllib.parse.urlsplit(self.url).hostname or ""


class AddBody(LookBody):
    names: list[str] = Field(min_length=1, max_length=CF.MAX_FUNCTIONS)
    keep_minutes: int | None = Field(default=None, ge=0, le=1440)  # None: as it is, or 10 minutes for a new one
    for_programs: bool | None = None  # None: as it is, or no for a new one


def _system(url: str, name: str, **more: Any) -> O.System:
    return O.System(name=name or "list", url=f"{url}/{name}", secret_in="bearer", **more)


def _key(conn: Connection, ws: str, body: LookBody) -> str:
    if body.secret and body.secret.strip():
        return body.secret.strip()
    for s in sorted(O.listed(conn, ws), key=lambda s: s["updated_at"], reverse=True):  # an older one can have a key from before it changed
        if s["has_secret"] and s["secret_in"] == "bearer" and s["url"] == f"{body.url}/{s['name']}":
            return O._secret(conn, O._one(conn, ws, s["name"]))
    raise ActionError("Enter the key of the server")


def look(conn: Connection, ws: str, body: LookBody) -> tuple[str, Callable[[], list[_Offered]]]:
    """The key, and what reads the list from the server, when the database is not needed any more."""
    key = _key(conn, ws, body)
    O.memory.count(ws)
    s = _system(body.url, "").model_copy(update={"name": "the server"})

    def ask() -> list[_Offered]:
        try:
            out = O._fetch(s, key, *O.question(s, {}))
        except P.CodeError as exc:
            raise ActionError(str(exc)[:1].upper() + str(exc)[1:]) from exc
        try:
            return _Listed.model_validate_json(out).functions
        except ValidationError as exc:
            raise ActionError(f"There is no list of functions at this address. Is {FILE} running there?") from exc
    return key, ask


def _there(conn: Connection, ws: str) -> tuple[dict[str, dict], dict[str, dict]]:
    return {s["name"]: s for s in O.listed(conn, ws)}, {f["name"]: f for f in CF.listed(conn, ws)}


def _made(code: str) -> _Offered | None:
    """What a server listed when this code was made from it. None for code that someone wrote or changed here."""
    if (m := _CODE.fullmatch(code.strip() + "\n")) is None:
        return None
    try:
        f = _Offered(name=m[1], gives=m[3], inputs=[_Input(name=n, kind=k) for n, _, k in (i.partition(": ") for i in m[2].split(", "))])
    except ValidationError:
        return None
    return f if f.code.split("\n", 1)[1] == m[4] else None


def _ours(f: _Offered, system: dict, function: dict | None, url: str) -> bool:
    """Whether this page made both, and nobody changed them since. What was added by hand has no other copy, so it is never replaced."""
    name = system["name"]
    if system["method"] != "POST" or system["secret_in"] != "bearer" or system["answer"] or not system["url"].endswith(f"/{name}"):
        return False
    if function:
        return (was := _made(function["code"])) is not None and system["body"] == was.body
    return system["url"] == f"{url}/{name}" and system["body"] == f.body


def _state(f: _Offered, url: str, system: dict | None, function: dict | None) -> str:
    """``new``, ``same``, ``changed``, ``elsewhere`` for one that another address serves so far, or ``taken`` by something that was made or changed here."""
    if (function and not system) or (system and not _ours(f, system, function, url)):
        return "taken"
    if system and system["url"] != f"{url}/{f.name}":
        return "elsewhere"
    return "new" if function is None else "same" if function["code"].strip() == f.code.strip() else "changed"


def shown(conn: Connection, ws: str, url: str, found: list[_Offered]) -> list[dict]:
    systems, functions = _there(conn, ws)
    out = []
    for f in found:
        try:
            P.parsed(f.code)
            problem = None
        except P.CodeError as exc:  # a name that means something else in DataGram
            problem = CF.LINE.sub("", str(exc), count=1)  # nobody wrote that line
        out.append({"name": f.name, "about": f.said, "inputs": [i.model_dump() for i in f.inputs], "gives": f.gives, "problem": problem,
                    "state": _state(f, url, systems.get(f.name), functions.get(f.name))})
    return out


def add(conn: Connection, ws: str, body: AddBody, key: str, found: list[_Offered], user: dict) -> list[dict]:
    """Save the chosen ones. All of them, or none."""
    CF._lock(conn, ws)
    offered, (systems, functions) = {f.name: f for f in found}, _there(conn, ws)
    out = []
    for name in dict.fromkeys(body.names):
        if (f := offered.get(name)) is None:
            raise ActionError(f"The server has no function {name} any more", 409)
        old = functions.get(name)
        if (state := _state(f, body.url, systems.get(name), old)) == "taken":
            raise ActionError(f"There is already something else called {name} here, or it was changed here. Delete that first, or give the function on your server another name", 409)
        was = {"keep_minutes": 10, "for_programs": False, **(systems.get(name) or {})}
        s = _system(body.url, name, about=f.said, method="POST", body=f.body, **{
            k: was[k] if (said := getattr(body, k)) is None else said for k in ("keep_minutes", "for_programs")})
        O.save(conn, ws, O.SaveBody(**s.model_dump(), secret=key), user, following=name)
        version = old["version"] if old else 0
        if old is None or old["code"].strip() != f.code.strip():
            try:
                version = CF.save(conn, ws, CF.CodeBody(code=f.code, replaces=version), user)["version"]
            except ActionError as exc:
                raise ActionError(f"{name}: {CF.LINE.sub('', str(exc), count=1)}", exc.status) from exc
        out.append({"name": name, "version": version, "was": state, "for_programs": s.for_programs})
    return out

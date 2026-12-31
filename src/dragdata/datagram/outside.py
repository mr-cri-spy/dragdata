"""Questions that a function in code asks another system: today's rate, whether a tax number is valid, how much is in stock.

An owner says once where the question goes and what is filled in, and gives the key. A function then writes
``ask_system("rates", currency="USD")`` and works on with the answer.

* **Only a question.** The same one can be asked again, for example when a person looks at a change before approving it. What
  has to happen elsewhere belongs in a webhook, which is sent once a change is made.
* **The function chooses values, never the address.** What it fills in is made safe for its place, so it cannot reach another
  host, or another part of the same one.
* **The key goes only to the host the owner typed**, is kept encrypted, and is never shown or handed to the code.
* **Only on the public internet**, as for webhooks. Redirects are not followed.
* **Nobody waits long.** An answer that takes longer than ``SECONDS`` is none, and few are asked at the same time.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import logging
import re
import socket
import ssl
import threading
import time
import urllib.parse
from collections import OrderedDict, defaultdict, deque
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

import sqlalchemy as sa
from cryptography.fernet import InvalidToken
from pydantic import Field, model_validator
from sqlalchemy.engine import Connection

from . import code_functions as CF
from . import db as T
from . import small_python as P
from .actions import ActionError, Scalar, _Strict
from .config import Settings
from .small_python import CodeError
from .webhooks import WebhookError, _PinnedConnection, check_url, resolve

log = logging.getLogger("datagram.outside")
S = T.outside_systems
SECONDS = 10
MOST = 50  # systems in one workspace
MOST_IN_A_RUN = 10  # questions of one function
MOST_IN_A_MINUTE = 60  # of one workspace
AT_ONCE = 4  # of the whole server, as each keeps a connection to the database waiting
MAX_BYTES, MAX_VALUES, MAX_INSIDE = 1024 * 1024, 5_000, 20  # of one answer: its size, the values in it, and how many are one inside the other
KEPT_BYTES = 8 * 1024 * 1024  # of all answers that are remembered
_NAME = r"^[^\x00-\x20\x7f-\uffff]*$"
_GAP = re.compile(r"\{([a-z][a-z0-9_]{0,39})\}")
_WAITS = threading.BoundedSemaphore(AT_ONCE)
_RESOLVERS = ThreadPoolExecutor(AT_ONCE, "resolve")  # looking up a host has no time limit of its own
_BY_PROGRAM: ContextVar[bool] = ContextVar("asked_by_a_program", default=False)


@contextmanager
def for_a_program() -> Iterator[None]:
    """What is worked out inside is for an agent or a program, and only systems that an owner opened to those answer."""
    before = _BY_PROGRAM.set(True)
    try:
        yield
    finally:
        _BY_PROGRAM.reset(before)


class System(_Strict):
    """``url`` and ``body`` hold gaps such as ``{currency}``, which the function fills in by their names."""
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")
    about: str = Field(default="", max_length=200)
    url: str = Field(min_length=9, max_length=1000)
    method: Literal["GET", "POST"] = "GET"
    body: str = Field(default="", max_length=4000)  # JSON. A text that is only a gap becomes the value itself, so a number stays one
    answer: str = Field(default="", max_length=200)  # where the part that matters is, such as data.rates
    secret_in: Literal["none", "bearer", "basic", "header", "address"] = "none"
    secret_name: str = Field(default="", max_length=80, pattern=_NAME)
    keep_minutes: int = Field(default=60, ge=0, le=1440)
    for_programs: bool = False

    @model_validator(mode="after")
    def _complete(self) -> System:
        from .sources import _OURS  # it builds on this module
        self.url = self.url.strip()
        bare = _GAP.sub("x", self.url)
        if "{" in bare or "}" in bare:
            raise ValueError("Write a gap in small letters, as in {currency}")
        if check_url(bare).fragment:
            raise ValueError("Leave out what comes after # in the address")
        if _GAP.search(self.url.split("://", 1)[1].split("/", 1)[0].split("?", 1)[0]):
            raise ValueError("The host cannot be a gap, because it gets your key")
        if any(_GAP.search(k) for k, _ in urllib.parse.parse_qsl(urllib.parse.urlsplit(self.url).query, keep_blank_values=True)):
            raise ValueError("In the address, only a value can be a gap, and not its name")
        if self.method == "GET" and self.body:
            raise ValueError("Only a POST has a body")
        if self.method == "POST":
            try:
                doc = _loads(self.body or "{}")
            except ValueError as exc:
                raise ValueError("The body has to be JSON, with each gap inside quotes, as in {\"currency\": \"{currency}\"}") from exc
            if any(_GAP.search(k) for k in _names(doc)):
                raise ValueError("In the body, only a value can be a gap, and not its name")
        if len(self.gaps) > P.MAX_INPUTS:
            raise ValueError(f"There can be {P.MAX_INPUTS} gaps")
        if self.secret_in in ("header", "address") and not self.secret_name:
            raise ValueError("Say what the key is called")
        if self.secret_in == "header" and (not re.fullmatch(r"[A-Za-z0-9_-]+", self.secret_name) or self.secret_name.lower() in {*_OURS, "content-type"}):
            raise ValueError(f"A key cannot be sent as {self.secret_name}")
        return self

    @property
    def gaps(self) -> list[str]:
        texts = _texts(_loads(self.body or "{}")) if self.method == "POST" else ()  # read as JSON, where { can also be written as \u007b
        return list(dict.fromkeys(g for text in (self.url, *texts) for g in _GAP.findall(text)))

    @property
    def use(self) -> str:
        return f'ask_system("{self.name}"{"".join(f", {g}=..." for g in self.gaps)})'


class SaveBody(System):
    secret: str | None = Field(default=None, max_length=4000)  # None: the one that is there stays


class TryBody(SaveBody):
    values: dict[str, Scalar] = Field(default_factory=dict, max_length=P.MAX_INPUTS)


def _texts(doc: Any) -> Iterator[str]:
    if isinstance(doc, str):
        yield doc
    for x in doc.values() if isinstance(doc, dict) else doc if isinstance(doc, list) else ():
        yield from _texts(x)


def _names(doc: Any) -> Iterator[str]:
    for x in doc.values() if isinstance(doc, dict) else doc if isinstance(doc, list) else ():
        yield from _names(x)
    if isinstance(doc, dict):
        yield from doc


# --------------------------------------------------------------------------- one question
def _text(v: Any) -> str:
    return ("true" if v else "false") if isinstance(v, bool) else P._say(v)


def _filled(doc: Any, values: dict[str, Any]) -> Any:
    if isinstance(doc, dict):
        return {k: _filled(v, values) for k, v in doc.items()}
    if isinstance(doc, list):
        return [_filled(v, values) for v in doc]
    if not isinstance(doc, str):
        return doc
    if m := _GAP.fullmatch(doc):
        return values[m[1]]
    return _GAP.sub(lambda m: _text(values[m[1]]), doc)


def _json(v: Any) -> str:
    """As JSON, with every digit of a number."""
    if isinstance(v, dict):
        return "{" + ", ".join(f"{json.dumps(k, ensure_ascii=False)}: {_json(x)}" for k, x in v.items()) + "}"
    if isinstance(v, list):
        return "[" + ", ".join(map(_json, v)) + "]"
    return P._say(v) if isinstance(v, Decimal) else json.dumps(v.isoformat() if isinstance(v, date) else v, ensure_ascii=False)


def _loads(text: str) -> Any:
    def no(what: str) -> Any:
        raise ValueError(what)
    try:
        return json.loads(text, parse_float=Decimal, parse_int=Decimal, parse_constant=no)
    except (RecursionError, InvalidOperation) as exc:
        raise ValueError("too deep, or a number that is none") from exc


def question(s: System, values: dict[str, Any]) -> tuple[str, bytes | None]:
    """The part of the address after the host, and the body."""
    in_address = set(_GAP.findall(s.url))
    for g in s.gaps:
        if values.get(g) in (None, ""):
            raise CodeError(f"{s.name} needs {g}, and got a blank")
        if P._kind(values[g]) not in P.KINDS.values():
            raise CodeError(f"{g} of {s.name} has to be a number, a text, a date or yes or no, and not {P._a(values[g])}")
        if len(_text(values[g])) > (most := 500 if g in in_address else P.MAX_TEXT):
            raise CodeError(f"{g} of {s.name} can have {most:,} characters")
    if odd := values.keys() - set(s.gaps):
        raise CodeError(f"{s.name} has no gap {min(odd)}")
    u = urllib.parse.urlsplit(s.url)
    said = {g: urllib.parse.quote(_text(values[g]), safe="") for g in s.gaps}
    path = _GAP.sub(lambda m: said[m[1]], u.path or "/")
    if any(part in (".", "..") for part in path.split("/")):  # which would lead to another part of the system
        raise CodeError(f"{s.name} cannot be asked with a dot alone")
    target = path + ("?" + _GAP.sub(lambda m: said[m[1]], u.query) if u.query else "")
    if not target.isascii() or len(target) > 4000:
        raise CodeError(f"The address of {s.name} becomes too long")
    if s.method == "GET":
        return target, None
    return target, _json(_filled(_loads(s.body or "{}"), values)).encode()


def _headers(s: System, secret: str) -> dict[str, str]:
    head = {"user-agent": "DataGram-Ask/1", "accept": "application/json", "accept-encoding": "identity"}
    if s.method == "POST":
        head["content-type"] = "application/json"
    if secret and s.secret_in in ("bearer", "basic", "header"):
        from .sources import WebApi
        from .web_pages import _headers as keyed
        return {**keyed(WebApi.model_construct(secret_in=s.secret_in, secret_name=s.secret_name), secret), **head}
    return head


def _send(s: System, secret: str, target: str, body: bytes | None) -> tuple[int, Any, bytes]:
    where = host(s)
    check_url(_GAP.sub("x", s.url))
    if secret and s.secret_in == "address":
        target += ("&" if "?" in target else "?") + urllib.parse.urlencode({s.secret_name: secret})
    until = time.monotonic() + SECONDS
    try:
        address = _RESOLVERS.submit(resolve, where).result(SECONDS)
    except TimeoutError as exc:  # the look goes on, in one of a few threads that nothing else waits for
        raise CodeError(f"{s.name} did not answer within {SECONDS} seconds") from exc
    conn = _PinnedConnection(where, address)
    conn.until = until
    late, wire = threading.Event(), conn.sock  # ``conn`` lets go of it when the other side closes after its answer

    def cut() -> None:
        late.set()
        if (open_now := wire or conn.sock) is not None:
            with suppress(OSError):
                open_now.shutdown(socket.SHUT_RDWR)
    timer = threading.Timer(max(0.0, until - time.monotonic()), cut)  # an answer that comes in drops never runs into the time limit of a single read
    timer.daemon = True
    timer.start()
    try:
        conn.connect()
        wire = conn.sock
        if late.is_set():  # the time ran out while the connection was made
            raise TimeoutError
        conn.request(s.method, target, body, _headers(s, secret))
        r = conn.getresponse()
        out = bytearray()
        while len(out) <= MAX_BYTES and (part := r.read1(65536)):
            out += part
        if late.is_set():
            raise TimeoutError
        if r.length and len(out) <= MAX_BYTES:
            raise http.client.IncompleteRead(bytes(out))
        return r.status, r.headers, bytes(out)
    except (OSError, ValueError, http.client.HTTPException) as exc:
        if late.is_set() or isinstance(exc, TimeoutError):
            raise CodeError(f"{s.name} did not answer within {SECONDS} seconds") from exc
        raise
    finally:
        timer.cancel()
        conn.close()


def _fetch(s: System, secret: str, target: str, body: bytes | None) -> bytes:
    """The answer as it came, or an empty one where the system says that there is nothing."""
    from .sources import SourceError
    if not _WAITS.acquire(timeout=SECONDS):
        raise CodeError(f"Too many are waiting for other systems. Ask {s.name} again in a moment")
    try:
        status, head, out = _send(s, secret, target, body)
    except ssl.SSLCertVerificationError as exc:
        raise CodeError(f"The certificate of {s.name} is not valid") from exc
    except (OSError, http.client.HTTPException) as exc:
        raise CodeError(f"{s.name} could not be reached") from exc
    except (WebhookError, SourceError) as exc:
        raise CodeError(f"{s.name}: {exc}") from exc
    finally:
        _WAITS.release()
    if status in (204, 404):  # how many systems say that they do not know a number
        return b""
    if status in (301, 302, 303, 307, 308):
        raise CodeError(f"The address of {s.name} leads to another one, which must not get the key")
    if status in (401, 403):
        raise CodeError(f"{s.name} answered {status}, so its key may be wrong")
    if status == 429:
        raise CodeError(f"{s.name} wants fewer questions. Try again later")
    if status != 200:
        raise CodeError(f"{s.name} answered {status}")
    if (head.get("content-encoding") or "identity").lower() != "identity":
        raise CodeError(f"{s.name} sends compressed data, which is not supported")
    if len(out) > MAX_BYTES:
        raise CodeError(f"The answer of {s.name} is larger than {MAX_BYTES // 1024} KB")
    return out


# --------------------------------------------------------------------------- the answer
def _read(s: System, body: bytes) -> Any:
    """The part that matters, in the values that a function works with."""
    if not body:
        return None
    try:
        doc = _loads(body.decode("utf-8-sig"))
    except ValueError as exc:
        raise CodeError(f"{s.name} did not answer with JSON") from exc
    from .web_pages import at
    left = [MAX_VALUES]

    def value(v: Any, deep: int) -> Any:
        left[0] -= 1
        if left[0] < 0 or deep > MAX_INSIDE:
            raise CodeError(f"The answer of {s.name} holds too much. Say where the part is that matters")
        if isinstance(v, str) and len(v) > P.MAX_TEXT or isinstance(v, list) and len(v) > P.MAX_LIST:
            raise CodeError(f"The answer of {s.name} holds a {'text' if isinstance(v, str) else 'list'} that is too long. Say where the part is that matters, "
                            "down to the single value if need be, as in info.version")
        if isinstance(v, dict):
            return {k: value(x, deep + 1) for k, x in v.items()}
        if isinstance(v, list):
            return [value(x, deep + 1) for x in v]
        return P._number(v) if isinstance(v, Decimal) else v
    return value(at(doc, s.answer), 0)


class _Memory:
    """The last answers and how often each workspace asked. It is that of one process, and gone when it starts again."""

    def __init__(self) -> None:
        self.lock, self.size = threading.Lock(), 0
        self.answers: OrderedDict[str, tuple[float, bytes]] = OrderedDict()
        self.asked: dict[str, deque[float]] = defaultdict(deque)

    def get(self, key: str) -> bytes | None:
        with self.lock:
            until, body = self.answers.get(key, (0.0, None))
            return body if until > time.monotonic() else None

    def put(self, key: str, body: bytes, minutes: int) -> None:
        with self.lock:
            self.size += len(body) - len(self.answers.pop(key, (0, b""))[1])
            self.answers[key] = time.monotonic() + minutes * 60, body
            while self.size > KEPT_BYTES or len(self.answers) > 5_000:
                self.size -= len(self.answers.popitem(last=False)[1][1])

    def count(self, ws: str) -> None:
        with self.lock:
            now, mine = time.monotonic(), self.asked[ws]
            while mine and mine[0] < now - 60:
                mine.popleft()
            if len(mine) >= MOST_IN_A_MINUTE:
                raise CodeError(f"This workspace asked other systems {MOST_IN_A_MINUTE} times within a minute. Try again in a moment")
            mine.append(now)


memory = _Memory()


def _settings(conn: Connection) -> Settings:
    if (out := conn.get_execution_options().get("datagram_settings")) is None:
        raise CodeError("No other system can be asked from here")
    return out


def _secret(conn: Connection, row: Any) -> str:
    from .assistant import _fernet
    try:
        return _fernet(_settings(conn)).decrypt(row.ciphertext.encode()).decode() if row.ciphertext else ""
    except InvalidToken as exc:
        raise CodeError(f"The key of {row.name} cannot be read any more. An owner has to enter it again") from exc


class Asker:
    """What one run of a function asks. ``said`` holds what another run was told, so that both work with the same answers."""

    def __init__(self, conn: Connection, ws: str, said: dict[str, bytes] | None = None):
        self.conn, self.ws, self.said, self.times = conn, ws, {} if said is None else said, 0

    def ask(self, name: str, values: dict[str, Any]) -> Any:
        row = self.conn.execute(sa.select(S).where(S.c.workspace_id == self.ws, S.c.name == name)).first()
        if row is None:
            raise CodeError(f"There is no other system called {name}")
        s = System.model_validate(row.definition)
        if _BY_PROGRAM.get() and not s.for_programs:
            raise CodeError(f"{name} is not open to agents and programs. An owner can open it")
        self.times += 1
        if self.times > MOST_IN_A_RUN:
            raise CodeError(f"A function can ask other systems {MOST_IN_A_RUN} times. Ask before the loop, and keep the answer")
        target, body = question(s, values)
        key = hashlib.sha256(json.dumps([row.id, row.version, target, (body or b"").decode()]).encode()).hexdigest()
        out = self.said.get(key)
        if out is None and s.keep_minutes:
            out = memory.get(key)
        if out is None:
            memory.count(self.ws)
            out = _fetch(s, _secret(self.conn, row), target, body)
            log.info("asked another system", extra={"workspace": self.ws, "system": row.id})
            found = _read(s, out)  # first, so that a page which says that the system is being repaired is not remembered
            if s.keep_minutes:
                memory.put(key, out, s.keep_minutes)
        else:
            found = _read(s, out)
        self.said[key] = out
        return found


def problem(conn: Connection, ws: str, asks: tuple[tuple[str, frozenset[str], int], ...]) -> str | None:
    """A question in the code that no system could answer."""
    if not asks:
        return None
    have = {r.name: System.model_validate(r.definition) for r in conn.execute(sa.select(S.c.name, S.c.definition).where(S.c.workspace_id == ws))}
    for name, given, line in asks:
        if name not in have:
            return f"Line {line}: There is no other system called {name}. An owner adds it under Integrations"
        if given != set(have[name].gaps):
            return f"Line {line}: Write it as {have[name].use}"
    return None


# --------------------------------------------------------------------------- the list
def listed(conn: Connection, ws: str) -> list[dict]:
    used = _users(conn, ws)
    return [{**r.definition, "id": r.id, "use": (s := System.model_validate(r.definition)).use, "gaps": s.gaps, "has_secret": bool(r.ciphertext),
             "version": r.version, "updated_at": r.updated_at, "used_by": used.get(r.name, [])}
            for r in conn.execute(sa.select(S).where(S.c.workspace_id == ws).order_by(S.c.name))]


def _users(conn: Connection, ws: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for f in CF.ready(conn, ws).values():
        for name in sorted({n for n, _, _ in f.asks}):
            out.setdefault(name, []).append(f.name)
    return out


def _ready(conn: Connection, body: SaveBody, old: Any) -> tuple[System, str]:
    """What is asked, and with which key. One that is there goes only to the host for which it was entered."""
    s = System.model_validate(body.model_dump(exclude={"secret", "values"}))
    if s.secret_in == "none":
        return s, ""
    if body.secret:
        if not (secret := body.secret.strip()):
            raise ActionError("The key holds only spaces. Enter it again, or leave it empty to keep the one that is there")
        return s, secret
    if old is None or not old.ciphertext:
        raise ActionError("Enter the key")
    was = System.model_validate(old.definition)
    if _place(was) != _place(s):
        raise ActionError("Enter the key again, because it would go to another place")
    return s, _secret(conn, old)


def host(s: System) -> str:
    return urllib.parse.urlsplit(s.url).hostname or ""


def _place(s: System) -> tuple[str, str, str]:
    return host(s), s.secret_in, s.secret_name


def _one(conn: Connection, ws: str, name: str) -> Any:
    return conn.execute(sa.select(S).where(S.c.workspace_id == ws, S.c.name == name)).first()


def save(conn: Connection, ws: str, body: SaveBody, user: dict, following: str = "") -> str:
    """``following`` is a function that the caller changes too, so it may still ask for the old gaps."""
    from .assistant import _fernet
    CF._lock(conn, ws)  # no function that asks it is saved meanwhile
    old = _one(conn, ws, body.name)
    s, secret = _ready(conn, body, old)
    if old is None and conn.execute(sa.select(sa.func.count()).select_from(S).where(S.c.workspace_id == ws)).scalar_one() >= MOST:
        raise ActionError(f"A workspace can ask {MOST} other systems. Delete one first", 409)
    if old and set(System.model_validate(old.definition).gaps) != set(s.gaps) and (used := [n for n in _users(conn, ws).get(s.name, ()) if n != following]):
        raise ActionError(f"The function {used[0]} asks {s.name}, so its gaps have to stay the same", 409)
    values = {"definition": s.model_dump(mode="json"), "updated_by": user["id"], "updated_at": T.now(),
              "ciphertext": _fernet(_settings(conn)).encrypt(secret.encode()).decode() if secret else ""}
    if old:
        conn.execute(S.update().where(S.c.id == old.id).values(**values, version=old.version + 1))
    else:
        conn.execute(S.insert().values(id=T.new_id("sys"), workspace_id=ws, name=s.name, version=1, created_by=user["id"], created_at=T.now(), **values))
    return s.name


def delete(conn: Connection, ws: str, name: str) -> None:
    CF._lock(conn, ws)
    if (old := _one(conn, ws, name)) is None:
        raise ActionError("There is no such system", 404)
    if used := _users(conn, ws).get(name):
        raise ActionError(f"The function {used[0]} asks {name}. Change or delete that one first", 409)
    conn.execute(S.delete().where(S.c.id == old.id))


def attempt(conn: Connection, ws: str, body: TryBody) -> Callable[[], dict]:
    """Ask it once, before it is saved. What is returned does so, when the database is not needed any more."""
    s, secret = _ready(conn, body, _one(conn, ws, body.name))
    from .formulas import _typed
    values = {k: _typed(P.NUMBER, v) if isinstance(v, int | float) and not isinstance(v, bool) else v for k, v in body.values.items() if v is not None}
    target, sent = question(s, values)
    memory.count(ws)

    def ask() -> dict:
        out = _read(s, _fetch(s, secret, target, sent))
        text = _json(out)
        return {"found": out is not None, "answer": text[:4000], "cut": len(text) > 4000}
    return ask

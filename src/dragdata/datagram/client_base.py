"""A library for one DataGram workspace, with a class for each of its types. DataGram wrote it: do not edit it, but load it
again when the types change. It needs Python 3.10 or later and nothing else.

    from datagram_client import DataGram

    dg = DataGram()  # reads DATAGRAM_TOKEN, and DATAGRAM_URL if the address is not in this file

Keep the token out of your code. Whoever has it can read the workspace.
"""
from __future__ import annotations

import http.client
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, ClassVar, Generic, Literal, TypeVar

R = TypeVar("R", bound="Record")
S = TypeVar("S", bound="Record")
V = TypeVar("V")
Every = Literal["hour", "day", "week", "month", "quarter", "year"]


class DataGramError(Exception):
    """What DataGram refused, and why. ``status`` is the HTTP status, or 0 if there was no answer."""

    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Days:
    """A day counted from today, in a condition: ``Days(-30)`` is thirty days ago."""
    from_today: int


@dataclass(frozen=True)
class Condition:
    said: dict[str, Any]


class _Asked(Generic[V]):
    """What a condition can be about."""

    def _about(self) -> dict[str, Any]:
        raise NotImplementedError

    def cond(self, op: str, value: Any = None) -> Condition:
        """Any comparison that DataGram knows, such as ``near`` for a place."""
        if isinstance(value, Days):
            return Condition({**self._about(), "op": op, "days_from_today": value.from_today})
        return Condition({**self._about(), "op": op, **({} if op in ("is_set", "is_empty") else {"value": _sent(value)})})

    def eq(self, value: V | Days) -> Condition:
        return self.cond("eq", value)

    def ne(self, value: V | Days) -> Condition:
        return self.cond("ne", value)

    def gt(self, value: V | Days) -> Condition:
        return self.cond("gt", value)

    def gte(self, value: V | Days) -> Condition:
        return self.cond("gte", value)

    def lt(self, value: V | Days) -> Condition:
        return self.cond("lt", value)

    def lte(self, value: V | Days) -> Condition:
        return self.cond("lte", value)

    def one_of(self, *values: V) -> Condition:
        return self.cond("in", list(values))

    def none_of(self, *values: V) -> Condition:
        return self.cond("not_in", list(values))


class Prop(_Asked[V]):
    """A property of a type, for conditions, sorting and sums."""

    def __init__(self, name: str, kind: str):
        self.name, self.kind = name, kind

    def _about(self) -> dict[str, Any]:
        return {"property": self.name}

    def is_set(self) -> Condition:
        return self.cond("is_set")

    def is_empty(self) -> Condition:
        return self.cond("is_empty")

    def like(self, shape: str) -> Condition:
        return self.cond("like", shape)


class Worked(Prop[V]):
    """A value that DataGram works out for each record of one question, with a formula as on the Ontology page:

        overdue = Worked.number("overdue", "total(Invoice, amount, due < today())")
        for c in dg.objects(Customer).work_out(overdue).where(overdue.gt(1000)):
            print(c.object_title, overdue.of(c))
    """

    def __init__(self, name: str, formula: str, kind: str):
        super().__init__(name, kind)
        self.formula = formula

    @classmethod
    def number(cls, name: str, formula: str) -> Worked[Decimal]:
        return Worked(name, formula, "decimal")

    @classmethod
    def day(cls, name: str, formula: str) -> Worked[date]:
        return Worked(name, formula, "date")

    @classmethod
    def text(cls, name: str, formula: str) -> Worked[str]:
        return Worked(name, formula, "text")

    @classmethod
    def yes_no(cls, name: str, formula: str) -> Worked[bool]:
        return Worked(name, formula, "boolean")

    def of(self, record: Record) -> V | None:
        """The value of a record that was read with it, or None if it cannot be known."""
        if self.name not in record._values:
            raise LookupError(f"{self.name} was not worked out for this record. Say .work_out() before it is read")
        out: V | None = _made(self.kind, record._values[self.name])
        return out


class Count(_Asked[int]):
    """How many records of one link a record has."""

    def __init__(self, link_id: str):
        self.link_id = link_id

    def _about(self) -> dict[str, Any]:
        return {"link_type_id": self.link_id}


class Link(Generic[S]):
    """A link of a type, which leads to records of another one."""

    def __init__(self, link_id: str, type_id: str, back: bool = False):
        self.link_id, self.type_id, self.back = link_id, type_id, back

    def count(self) -> Count:
        """How many there are, in a condition. Not for a link with details."""
        return Count(self.link_id)


@dataclass(frozen=True)
class AttachedFile:
    """A file that a record holds, such as a signed contract."""
    name: str
    file_id: str | None  # None: the property names a file that was never attached
    _record: Record = field(repr=False, compare=False)

    def read(self) -> bytes:
        """The file itself, 10 MB at most."""
        if self.file_id is None:
            raise DataGramError(f"{self.name} is only a name, no file was attached")
        r = self._record
        got: bytes = r._client._call("GET", "/".join(("objects", *(urllib.parse.quote(p, safe="") for p in (r._type_id, r.object_id)), "files", self.file_id)), raw=True)
        return got


@dataclass(frozen=True, eq=False)
class NewFile:
    """A file to give to an action, 10 MB at most."""
    name: str
    content: bytes = field(repr=False)

    @classmethod
    def of(cls, path: str | os.PathLike[str]) -> NewFile:
        with open(path, "rb") as f:
            return cls(os.path.basename(path), f.read())


class Record:
    """A record as it was read. A property is ``None`` where the record has no value, or one that is not what its type
    says, such as "to follow" for an amount: those are in ``object_unreadable``, as they were written."""
    _type_id: ClassVar[str] = ""
    _key: ClassVar[str | None] = None
    _kinds: ClassVar[dict[str, str]] = {}

    def __init__(self, client: Client, said: dict[str, Any]):
        self._client, self._values = client, said["values"]
        self.object_id: str = said["id"]
        self.object_title: str = said["title"]
        self.object_unreadable: dict[str, str] = said.get("unreadable", {})

    def _read(self, name: str) -> Any:
        if name not in self._values:
            raise LookupError(f"{name} was not among the properties that were asked for")
        kind, v = self._kinds[name], self._values[name]
        if v is not None and kind in ("file", "list of file"):
            return self._file(v) if kind == "file" else [self._file(x) for x in v]
        return _made(kind, v)

    def _file(self, v: str) -> AttachedFile:
        m = re.fullmatch(r"(.+) \[(at_[0-9a-z]+)\]", v, re.S)
        return AttachedFile(m[1], m[2], self) if m else AttachedFile(v, None, self)

    def linked(self, link: Link[S]) -> Records[S]:
        """The records that a link leads to from this one."""
        return Records(self._client, type(self), ids=[self.object_id]).to(link)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Record) and other.object_id == self.object_id

    def __hash__(self) -> int:
        return hash(self.object_id)

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {self.object_title!r}>"


@dataclass(frozen=True)
class Group(Generic[V]):
    """One group of a sum. ``name`` is None for the records without a value to split by."""
    name: str | None
    value: V | None
    records: int


@dataclass(frozen=True)
class Groups(Generic[V]):
    """The groups that DataGram shows, 50 at most, and how many more there are."""
    groups: list[Group[V]]
    hidden: int
    warning: str | None

    def __iter__(self) -> Iterator[Group[V]]:
        return iter(self.groups)

    def __len__(self) -> int:
        return len(self.groups)


@dataclass(frozen=True)
class Metric:
    """The value of a metric now, a ``datetime`` for a time. ``left_out`` says how many records it could not use, and why."""
    value: Decimal | date | datetime | None
    records: int
    left_out: dict[str, int]
    warning: str | None
    groups: Groups[Decimal | date | datetime]


@dataclass(frozen=True)
class Run:
    """An action that was asked for. A person decides, so it is ``waiting`` at first. ``possible`` is the answer to a check, and
    ``collected`` means that it is sent at the end of ``together``."""
    id: str | None
    action: str
    status: str
    object_id: str | None


@dataclass(frozen=True)
class _Way:
    steps: tuple[dict[str, Any], ...]
    ids: tuple[str, ...] | None = None
    among: dict[str, Any] | None = None
    columns: tuple[str, ...] | None = None
    sort: str | None = None
    descending: bool = False
    fixed: bool = False
    split: dict[str, Any] = field(default_factory=dict)
    worked: tuple[dict[str, str], ...] = ()


@dataclass(frozen=True)
class Change(Generic[R]):
    """What is different among watched records. ``records`` are all of them now. A record is gone when it no longer meets the
    conditions, was removed, or may no longer be seen."""
    records: list[R]
    added: list[R]
    changed: list[R]
    gone: list[R]


class Records(Generic[R]):
    """Some records of a type. Nothing is read until they are looped over, counted or added up, and each call gives a
    new set, so one can be kept and narrowed down in several ways."""

    def __init__(self, client: Client, kind: type[R], ids: Sequence[str] | None = None, _way: _Way | None = None):
        self._client, self._kind = client, kind
        self._way = _way or _Way(({"object_type_id": kind._type_id},), None if ids is None else tuple(ids))

    def _with(self, **changed: Any) -> Records[R]:
        return Records(self._client, self._kind, _way=_Way(**{**self._way.__dict__, **changed}))

    def _query(self, **more: Any) -> dict[str, Any]:
        w = self._way
        return {"steps": list(w.steps), **({} if w.ids is None else {"ids": list(w.ids)}), **({"among": w.among} if w.among else {}),
                **({"worked_out": list(w.worked)} if w.worked else {}), **more}

    def _columns(self) -> dict[str, Any]:
        w = self._way
        return {} if w.columns is None else {"columns": [*w.columns, *(x["name"] for x in w.worked if x["object_type_id"] == self._kind._type_id)]}

    # ------------------------------------------------------------ which ones
    def where(self, *conditions: Condition) -> Records[R]:
        """Those that meet every one of the conditions."""
        if not conditions:
            return self
        last = self._way.steps[-1]
        return self._with(steps=(*self._way.steps[:-1], {**last, "conditions": [*last.get("conditions", []), *(c.said for c in conditions)]}))

    def to(self, link: Link[S], *details: Condition) -> Records[S]:
        """What these are linked to, each record once. ``details`` are conditions on what is in between, for a link with details."""
        step = {"object_type_id": link.type_id, "link": link.link_id, **({"back": True} if link.back else {}),
                **({"details": [c.said for c in details]} if details else {})}
        kind: type[S] = self._client._types[link.type_id]
        return Records(self._client, kind, _way=_Way((*self._way.steps, step), self._way.ids, self._way.among, worked=self._way.worked))

    def union(self, *others: Records[R]) -> Records[R]:
        """Those that are in this set or in any of the others, each record once. At most 20 sets can be joined."""
        return self._join("union", others)

    def intersect(self, *others: Records[R]) -> Records[R]:
        """Those that are in this set and in all of the others."""
        return self._join("intersect", others)

    def subtract(self, *others: Records[R]) -> Records[R]:
        """Those that are in this set and in none of the others."""
        return self._join("subtract", others)

    def _join(self, op: str, others: tuple[Records[R], ...]) -> Records[R]:
        if not others:
            return self
        steps, w = ({"object_type_id": self._kind._type_id},), self._way
        so_far = w.among["sets"] if w.among and w.among["op"] == op and w.steps == steps and w.ids is None else [self._query()]
        return self._with(steps=steps, ids=None, among={"op": op, "sets": [*so_far, *(o._query() for o in others)]})

    def work_out(self, *values: Worked[Any]) -> Records[R]:
        """Work these out for each record, 10 at most in one question. Then conditions, sorting, sums and groups can use them too, and
        ``value.of(record)`` gives them. For the records of one type, not of an interface."""
        return self._with(worked=(*self._way.worked, *({"object_type_id": self._kind._type_id, "name": v.name, "formula": v.formula, "type": v.kind} for v in values)))

    def select(self, *props: Prop[Any]) -> Records[R]:
        """Read only these properties, which is quicker."""
        return self._with(columns=tuple(p.name for p in props))

    def order_by(self, prop: Prop[Any], descending: bool = False) -> Records[R]:
        """Records without a value come last. In a long list each page then takes as long as the whole."""
        return self._with(sort=prop.name, descending=descending)

    def fixed(self) -> Records[R]:
        """Read them as they all are when the reading starts, whatever changes meanwhile. At most 100,000 records, within 10 minutes.
        In a sort order this is also quicker, because the list is sorted once."""
        return self._with(fixed=True)

    # ------------------------------------------------------------ reading them
    def page(self, size: int = 100, after: str | None = None) -> tuple[list[R], str | None]:
        """Up to ``size`` records, 1,000 at most, and what to give as ``after`` for the next ones. There are no more when that is
        None. A page can have fewer records than you asked for and still not be the last one."""
        w = self._way
        got = self._client._call("POST", "objects", self._query(
            size=size, **({"fixed": True} if w.fixed else {}), **({"after": after} if after else {}), **self._columns(),
            **({"sort": w.sort, "descending": w.descending} if w.sort else {})))
        return [self._kind(self._client, o) for o in got["objects"]], got["next"]

    def watch(self, every: float | None = None) -> Iterator[Change[R]]:
        """Waits for changes to these records, 1,000 at most, and gives each one, usually within a second. The first is what there is
        now, all of it as ``added``. What changes and changes back at once is not seen. With ``every`` DataGram is asked only every
        so many seconds, 2 at least. While it cannot be reached the waiting goes on, up to a minute at a time. It ends when you
        leave the loop."""
        for _, change in _watch(self._client, {"": self}, every):
            yield change

    def _followed(self) -> dict[str, Any]:
        w = self._way
        return self._query(**self._columns(), **({"sort": w.sort, "descending": w.descending} if w.sort else {}))

    def __iter__(self) -> Iterator[R]:
        after = None
        while True:
            found, after = self.page(1000, after)
            yield from found
            if after is None:
                return

    def take(self, n: int) -> list[R]:
        """The first ``n`` of them."""
        out: list[R] = []
        after, these = None, self if n > 1000 else self._with(fixed=False)
        while len(out) < n:
            found, after = these.page(min(1000, n - len(out)), after)
            out += found
            if after is None:
                break
        return out

    def first(self) -> R | None:
        found = self.take(1)
        return found[0] if found else None

    def get(self, key: str | int) -> R | None:
        """The one with this key, such as an invoice number."""
        if self._kind._key is None:
            raise DataGramError(f"{self._kind.__name__} has no key that this token can see")
        return self.where(Condition({"property": self._kind._key, "op": "eq", "value": key})).first()

    def with_id(self, object_id: str) -> R | None:
        """The one among these with this DataGram id, as in ``object_id``. After a link they are looked through one by one."""
        w = self._way
        if len(w.steps) > 1:
            return next((r for r in self if r.object_id == object_id), None)
        return self._with(ids=(object_id,)).first() if w.ids is None or object_id in w.ids else None

    # ------------------------------------------------------------ adding them up
    def _sum(self, aggregate: str, prop: Prop[Any] | None = None, **more: Any) -> dict[str, Any]:
        got: dict[str, Any] = self._client._call("POST", "aggregate", self._query(aggregate=aggregate, **({"property": prop.name} if prop else {}), **self._way.split, **more))
        return got

    def _one(self, aggregate: str, prop: Prop[Any], **more: Any) -> Any:
        self._not_split()
        got = self._sum(aggregate, prop, **more)
        if got["warning"]:
            raise DataGramError(f"{got['warning']}. Narrow the records down, or split them")
        return _made(_result(aggregate, prop), got["value"])

    def _not_split(self) -> None:
        if self._way.split:
            raise DataGramError("These are split into groups. Use .groups()")

    def count(self) -> int:
        self._not_split()
        return int(self._sum("count")["value"])

    def sum(self, prop: Prop[Any]) -> Decimal | None:
        """The total, or None if no record has a value. Amounts in more than one currency are refused."""
        out: Decimal | None = self._one("sum", prop)
        return out

    def avg(self, prop: Prop[V]) -> V | Decimal | None:
        out: V | Decimal | None = self._one("avg", prop)
        return out

    def min(self, prop: Prop[V]) -> V | None:
        out: V | None = self._one("min", prop)
        return out

    def max(self, prop: Prop[V]) -> V | None:
        out: V | None = self._one("max", prop)
        return out

    def percentile(self, prop: Prop[V], percentile: int = 50) -> V | Decimal | None:
        """The value that so many of a hundred are at or below. 50 is the median."""
        out: V | Decimal | None = self._one("percentile", prop, percentile=percentile)
        return out

    def different(self, prop: Prop[Any]) -> int:
        """How many different values there are."""
        return int(self._one("count_distinct", prop))

    def split(self, prop: Prop[Any], every: Every | None = None, year_starts: int | None = None,
              bands: Sequence[int | float] = (), width: float | None = None) -> Records[R]:
        """Put them into groups: by a value, by dates (``every="month"``), by bands of a number or in steps of one width."""
        said = {"group_by": prop.name, "group_every": every, "year_starts": year_starts, "group_bands": list(bands), "group_width": width}
        return self._with(split={k: v for k, v in said.items() if v not in (None, [])})

    def groups(self, aggregate: Literal["count", "sum", "avg", "min", "max", "count_distinct"] = "count", prop: Prop[Any] | None = None) -> Groups[Any]:
        """The groups of ``split``, each with its count or with what ``prop`` adds up to."""
        if not self._way.split:
            raise DataGramError("Say first what to split by, with .split()")
        return _groups(_result(aggregate, prop), self._sum(aggregate, prop))


def _watch(client: Client, lists: Mapping[str, Records[Any]], every: float | None) -> Iterator[tuple[str, Change[Any]]]:
    """All of them with one question at a time."""
    seen: dict[str, str] = {}
    before: dict[str, dict[str, tuple[Any, Any]]] = {name: {} for name in lists}
    often = max(2.0, 5 if every is None else every)
    wait, held = often, min(25, int(client._timeout / 2)) if every is None else 0  # how long an answer may take
    while lists:
        try:
            got = client._call("POST", "watch/many", {"lists": [{**r._followed(), **({"seen": seen[name]} if name in seen else {})} for name, r in lists.items()],
                                                      **({"wait": held} if held else {})})
        except DataGramError as exc:
            if not (exc.status in (0, 429) or exc.status >= 500):
                raise
            wait = min(60.0, max(often, wait) * 2)
        else:
            wait = often if not got.get("held") else 0
            for (name, r), said in zip(lists.items(), got["lists"]):
                if "problem" in said:
                    raise DataGramError(f"{name}: {said['problem']}" if name else said["problem"], said["status"])
                if said["objects"] is None:
                    continue
                wait = wait or 0.5
                was, now = before[name], {o["id"]: (o, r._kind(client, o)) for o in said["objects"]}
                seen[name], before[name] = said["mark"], now
                yield name, Change([x for _, x in now.values()], [x for i, (_, x) in now.items() if i not in was],
                                   [x for i, (o, x) in now.items() if i in was and was[i][0] != o], [x for i, (_, x) in was.items() if i not in now])
        if wait:
            time.sleep(wait)


class Together:
    """What ``Client.together`` collects. ``runs`` has what became of each action, in the same order, once the block has ended."""

    def __init__(self, client: Client, check_only: bool):
        self.runs: list[Run] = []
        self._client, self._check_only = client, check_only
        self._asks: list[dict[str, Any]] = []

    def __enter__(self) -> Together:
        if getattr(self._client._here, "together", None) is not None:
            raise DataGramError("One block of actions cannot be inside another")
        self._client._here.together = self
        return self

    def __exit__(self, failed: Any, *_: Any) -> None:
        self._client._here.together = None
        if failed is None and self._asks:
            self.runs = self._client._send(self._asks, self._check_only, together=True)


class Client:
    """The connection to one workspace."""
    _types: ClassVar[dict[str, Any]] = {}
    _version: ClassVar[str] = ""
    _url: ClassVar[str] = ""

    def __init__(self, token: str | None = None, url: str | None = None, timeout: float = 60):
        self._token = (token or os.environ.get("DATAGRAM_TOKEN", "")).strip()
        base = (url or os.environ.get("DATAGRAM_URL") or self._url).rstrip("/")
        if not self._token:
            raise DataGramError("Set DATAGRAM_TOKEN to a token of the workspace")
        to = urllib.parse.urlsplit(base)
        if not to.hostname or to.scheme != "https" and not (to.scheme == "http" and to.hostname in ("localhost", "127.0.0.1", "::1")):
            raise DataGramError("Set DATAGRAM_URL to the address of DataGram. It starts with https://, so that nobody on the way can read the token")
        self._base, self._timeout = f"{base}/api/dg/v1/", timeout
        self._opener = urllib.request.build_opener(_NoRedirect)
        self._here = threading.local()  # so that one thread does not collect the actions of another
        self._files: dict[tuple[Any, ...], tuple[NewFile, str]] = {}  # that DataGram has, while it is not known whether an action took them

    def _call(self, method: str, path: str, body: dict[str, Any] | bytes | None = None, raw: bool = False) -> Any:
        sent = body if body is None or isinstance(body, bytes) else json.dumps(body).encode()
        ask = urllib.request.Request(self._base + path, sent, method=method, headers={
            "authorization": f"Bearer {self._token}", "content-type": "application/octet-stream" if isinstance(body, bytes) else "application/json", "accept": "application/json",
            "user-agent": f"datagram-client/{self._version or '0'}"})
        try:
            with self._opener.open(ask, timeout=self._timeout) as answer:
                return answer.read() if raw else json.load(answer)
        except urllib.error.HTTPError as exc:
            with exc:
                raise DataGramError(_why(exc.read()) or f"DataGram answered {exc.code}", exc.code) from None
        except (OSError, ValueError, http.client.HTTPException) as exc:  # also an answer that stops halfway
            raise DataGramError(f"DataGram could not be reached: {exc}") from exc

    def objects(self, kind: type[R], ids: Sequence[str] | None = None) -> Records[R]:
        """The records of a type, or those among them with these DataGram ids."""
        return Records(self, kind, ids)

    def watch(self, lists: Mapping[str, Records[Any]], every: float | None = None) -> Iterator[tuple[str, Change[Any]]]:
        """Waits for changes to several lists, 20 at most, over one connection: ``for name, change in dg.watch({"late": late, "new": new})``.
        Each is as with ``Records.watch``."""
        return _watch(self, dict(lists), every)

    def run(self, run_id: str) -> Run:
        """What became of an action that was asked for: waiting, applied, rejected, undone or withdrawn."""
        return Run(**self._call("GET", f"runs/{urllib.parse.quote(run_id, safe='')}"))

    def changed(self) -> bool:
        """Whether the types changed since this library was written."""
        return bool(self._call("GET", "ontology")["version"] != self._version)

    def _act(self, name: str, record: Record | None, given: dict[str, Any], why: str, key: str | None, check_only: bool) -> Run:
        ask: dict[str, Any] = {"action": name, "object_id": record.object_id if record else None,
               "parameters": {k: _sent(v) for k, v in given.items() if v is not None}, "why": why, "key": key}
        if (many := getattr(self._here, "together", None)) is None:
            return self._send([ask], check_only)[0]
        if check_only:
            raise DataGramError("Say check_only for all of them, with together(check_only=True)")
        many._asks.append(ask)
        return Run(None, name, "collected", ask["object_id"])

    def together(self, check_only: bool = False) -> Together:
        """Collects the actions that are asked for in the ``with`` block, 20 at most, and asks for all of them at its end, or for
        none if one is refused."""
        return Together(self, check_only)

    def _send(self, asks: list[dict[str, Any]], check_only: bool, together: bool = False) -> list[Run]:
        used, asks = [], [{**a, "parameters": {**a["parameters"]}} for a in asks]
        try:
            for n, a in enumerate(asks):
                for k, v in a["parameters"].items():
                    values = v if isinstance(v, list) else [v]
                    for i, x in enumerate(values):
                        if isinstance(x, NewFile):  # sent once, also if the program has to ask again after a lost connection
                            used.append(at := (id(x), n, a["action"], a["object_id"], k))
                            if at not in self._files:
                                self._files[at] = x, self._call("POST", f"actions/{a['action']}/files?{urllib.parse.urlencode({'filename': x.name})}", x.content)["value"]
                            values = [*values[:i], self._files[at][1], *values[i + 1:]]  # a list that is asked with again keeps its files
                    a["parameters"][k] = values if isinstance(v, list) else values[0]
            if together:
                got = self._call("POST", "batch", {"asks": asks, "check_only": check_only})["runs"]
            else:
                name = asks[0].pop("action")
                got = [self._call("POST", f"actions/{name}", {**asks[0], "check_only": check_only})]
        except DataGramError as exc:
            if exc.status and exc.status < 500:
                self._forget(used)
            raise
        if not check_only:
            self._forget(used)
        return [Run(**r) for r in got]

    def _forget(self, used: list[tuple[Any, ...]]) -> None:
        for at in used:
            self._files.pop(at, None)

    def _ask(self, name: str, given: dict[str, Any], gives: str, kind: type[Record] | None = None) -> Any:
        got = self._call("POST", f"functions/{urllib.parse.quote(name, safe='')}", {"inputs": {k: _sent(v) for k, v in given.items() if v is not None}})
        if kind is None:
            return _made(gives, got["value"])
        ids = [r["id"] for r in got["records"]]
        # So many can be asked for at once.
        found = {r.object_id: r for i in range(0, len(ids), 1000) for r in Records(self, kind, ids[i:i + 1000])}
        return [found[i] for i in ids if i in found]

    def _metric(self, name: str) -> Metric:
        got = self._call("GET", f"metrics/{name}")
        return Metric(_number_or_day(got["value"]), got["objects_used"], got["left_out"], got["warning"], _groups("", got))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would send the token to wherever it points."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def _why(raw: bytes) -> str:
    try:
        said = json.loads(raw)["detail"]
    except (ValueError, KeyError, TypeError):
        return ""
    if isinstance(said, list):  # which part of the request is wrong
        return "; ".join(f"{'.'.join(map(str, x.get('loc', [])[1:]))}: {x.get('msg')}" for x in said if isinstance(x, dict))
    return str(said)


def _sent(v: Any) -> Any:
    if isinstance(v, Record):
        return v.object_id
    if isinstance(v, (list, tuple)):
        return [_sent(x) for x in v]
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return format(v, "f") if isinstance(v, Decimal) else v


def _made(kind: str, v: Any) -> Any:
    """A value as it came, as what its property says it is."""
    if v is None:
        return None
    if kind.startswith("list of "):
        return [_made(kind[8:], x) for x in v]
    if kind in ("decimal", "number", "currency"):
        return Decimal(str(v))
    if kind == "integer":
        return int(v)
    if kind == "date":
        return date.fromisoformat(v)
    return datetime.fromisoformat(v) if kind == "datetime" else v


def _number_or_day(v: Any) -> Any:
    """What a saved metric gives, which does not say its kind: a number, a day, or a time."""
    if v is None:
        return None
    try:
        return Decimal(str(v))
    except ArithmeticError:
        return datetime.fromisoformat(v) if "T" in v else date.fromisoformat(v)


def _result(aggregate: str, prop: Prop[Any] | None) -> str:
    """What kind of value a sum gives."""
    if aggregate in ("count", "count_distinct"):
        return "integer"
    return prop.kind if prop and (aggregate in ("min", "max") or prop.kind in ("date", "datetime")) else "decimal"


def _groups(kind: str, got: dict[str, Any]) -> Groups[Any]:
    return Groups([Group(g["group"], _made(kind, g["value"]) if kind else _number_or_day(g["value"]), g["objects"]) for g in got.get("groups") or []],
                  got.get("groups_hidden") or 0, got["warning"])

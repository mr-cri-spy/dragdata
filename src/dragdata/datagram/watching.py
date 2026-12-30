"""News of changes, for programs and web pages that keep a list of records on the screen.

Whoever watches some records asks again every few seconds, and says with ``seen`` which answer they have. While nothing they may
see is different, the answer is short: the same mark and no records. Otherwise all of the records come again.

* **The mark is made of the answer itself**, so it differs only when something that this reader sees differs. A change to a
  property or a record that is closed to them shows in nothing.
* **Quiet times are cheap.** An answer is worked out again only if a record or a link of the workspace changed since (``changes``),
  or after a minute, because a condition can depend on the day, on a definition or on a right. Who may ask at all is looked at
  every time.
* **One question can be about several lists**, so that a page with many of them needs one connection. Each list counts where the
  number of open questions is limited, because each is looked at after a change.
* **A question can be left open** (``wait``) until there is news, for 25 seconds at most. It holds no worker and no connection to the
  database meanwhile, only a place in ``waking``. Who asks and what they may see is looked at again before each answer.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import threading
import time
import weakref
from collections import Counter, OrderedDict
from collections.abc import Callable
from itertools import islice
from typing import Any

import sqlalchemy as sa
from anyio import CapacityLimiter
from anyio.to_thread import run_sync
from fastapi import HTTPException, Request
from sqlalchemy.engine import Connection

from . import db as T
from . import explore as E
from . import measures as M
from . import waking
from .actions import ActionError
from .pipeline import jsonable
from .programs import Followed, columns_for, in_order, onward, record
from .row_limits import Rows
from .visibility import View

MAX_WATCHED = 1000
PAUSE = 0.5  # seconds between two looks for one reader, however many changes there are
KEPT, SECONDS = 1000, 60  # so many answers are remembered, for so long
_known: OrderedDict[str, tuple[Any, float, str]] = OrderedDict()
_lock = threading.Lock()
# After a change everybody who waits looks again. They take turns, so that others still get a worker and a connection meanwhile.
AT_ONCE = 3
_turns: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, CapacityLimiter] = weakref.WeakKeyDictionary()


def changes(conn: Connection, ws: str) -> list:
    """Something that is different after every change to a record or a link. It is not told to anyone."""
    o, k = T.objects.c, T.links.c
    active = sa.func.sum(sa.case((o.status == "active", 1), else_=0))
    return [*map(str, conn.execute(sa.select(sa.func.count(), sa.func.sum(o.version), active, sa.func.max(o.updated_at)).where(o.workspace_id == ws)).one()),
            *map(str, conn.execute(sa.select(sa.func.count(), sa.func.sum(sa.case((k.status == "active", 1), else_=0)), sa.func.max(k.updated_at)).where(k.workspace_id == ws)).one())]


def news(conn: Connection, ws: str, q: Followed, who: str, view: View, rows: Rows, tell_hidden: bool = False, moment: list | None = None) -> dict:
    """``who`` is the person or the token that asks, because the same question has another answer for each. ``moment`` is given where
    several lists are looked at together."""
    asked = hashlib.sha256(f"{ws} {who} {q.model_dump_json(exclude={'seen', 'wait'})}".encode()).hexdigest()
    now, at = moment or changes(conn, ws), time.monotonic()
    if q.seen is not None:
        with _lock:
            kept = _known.get(asked)
        if kept and kept[0] == now and at - kept[1] < SECONDS and kept[2] == q.seen:
            return {"mark": q.seen, "objects": None}
    d, about, chosen, hidden = columns_for(conn, ws, q, view, rows, tell_hidden)
    among = onward(conn, ws, q, view, rows)
    found = [*islice(M._matching(conn, ws, d, about, Counter(), also=[*chosen, *([q.sort] if q.sort else [])], seen=rows, of=None if among is None else E._Given(among)), MAX_WATCHED + 1)]
    if len(found) > MAX_WATCHED:
        raise ActionError(f"These are more than {MAX_WATCHED:,} records, too many to watch. Narrow them down", 422)
    out = jsonable({"objects": [record(o, v, chosen) for o, v in in_order(found, q)], **({"hidden": hidden} if tell_hidden else {})})
    mark = hashlib.sha256(json.dumps(out, sort_keys=True).encode()).hexdigest()[:32]
    with _lock:
        _known[asked] = (now, at, mark)
        _known.move_to_end(asked)
        while len(_known) > KEPT:
            _known.popitem(last=False)
    return {"mark": mark, **({"objects": None} if mark == q.seen else out)}


def _quiet(out: dict) -> bool:
    """Whether an answer says nothing new, about one list or about several."""
    return all("problem" not in x and x["objects"] is None for x in out.get("lists", [out]))


async def held(ask: Callable[[bool], dict], who: str, request: Request, wait: int, lists: int = 1) -> dict:
    """The first answer with news, or the last one when the time is over. ``ask`` gives the answer as it is now, and is told whether
    this is the first time. ``held`` in the answer says whether asking again at once makes sense: not if it could not be left open."""
    turns = _turns.setdefault(asyncio.get_running_loop(), CapacityLimiter(AT_ONCE))
    end = time.monotonic() + wait
    with waking.place(who, lists) as woken:  # taken before the first look, so that no change falls in between
        out = await run_sync(ask, True)
        if woken is None:
            return {**out, "held": False}
        while _quiet(out):
            looked = time.monotonic()
            if looked >= end or await request.is_disconnected():
                break
            try:
                await asyncio.wait_for(woken.wait(), min(waking.LOOK, end - looked))
                await asyncio.sleep(max(0.0, PAUSE - (time.monotonic() - looked)))
            except TimeoutError:
                pass
            woken.clear()
            try:
                out = await run_sync(ask, False, limiter=turns)
            except HTTPException as exc:
                if exc.status_code != 401:
                    raise
                break  # the token ended meanwhile. Asking again says so, or brings a new one
    return {**out, "held": True}

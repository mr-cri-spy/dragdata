"""News of changes, for programs and web pages that keep a list of records on the screen.

Whoever watches some records asks again every few seconds, and says with ``seen`` which answer they have. While nothing they may
see is different, the answer is short: the same mark and no records. Otherwise all of the records come again.

* **The mark is made of the answer itself**, so it differs only when something that this reader sees differs. A change to a
  property or a record that is closed to them shows in nothing.
* **Quiet times are cheap.** An answer is worked out again only if a record or a link of the workspace changed since (``_moment``),
  or after a minute, because a condition can depend on the day, on a definition or on a right. Who may ask at all is looked at
  every time.
* **Nobody waits on the server.** An open connection for each reader would hold one of its few workers.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import Counter, OrderedDict
from itertools import islice
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import db as T
from . import explore as E
from . import measures as M
from .actions import ActionError
from .pipeline import jsonable
from .programs import Watch, columns_for, in_order, onward, record
from .row_limits import Rows
from .visibility import View

MAX_WATCHED = 1000
KEPT, SECONDS = 1000, 60  # so many answers are remembered, for so long
_known: OrderedDict[str, tuple[Any, float, str]] = OrderedDict()
_lock = threading.Lock()


def _moment(conn: Connection, ws: str) -> list:
    """Something that is different after every change to a record or a link. It is not told to anyone."""
    o, k = T.objects.c, T.links.c
    active = sa.func.sum(sa.case((o.status == "active", 1), else_=0))
    return [*map(str, conn.execute(sa.select(sa.func.count(), sa.func.sum(o.version), active, sa.func.max(o.updated_at)).where(o.workspace_id == ws)).one()),
            *map(str, conn.execute(sa.select(sa.func.count(), sa.func.sum(sa.case((k.status == "active", 1), else_=0)), sa.func.max(k.updated_at)).where(k.workspace_id == ws)).one())]


def news(conn: Connection, ws: str, q: Watch, who: str, view: View, rows: Rows, tell_hidden: bool = False) -> dict:
    """``who`` is the person or the token that asks, because the same question has another answer for each."""
    asked = hashlib.sha256(f"{ws} {who} {q.model_dump_json(exclude={'seen'})}".encode()).hexdigest()
    now, at = _moment(conn, ws), time.monotonic()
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

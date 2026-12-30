"""Wakes whoever waits for news, as soon as a change to a record or a link is stored.

It works inside one process: the server and its worker for loads are one, so nearly every change is made there. A change by another
process is found by looking now and then (``LOOK``), as before. Nothing is asked of the database for it.
"""
from __future__ import annotations

import asyncio
import re
import threading
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from . import db as T

LOOK = 5.0  # seconds between two looks while nobody woke the waiting
MAX_WAITING, MAX_EACH = 200, 20  # lists that open requests are about, in all and for one token or person
WATCHED = (T.objects.name, T.links.name)
_WRITES = re.compile(rf'\s*(?:INSERT INTO|UPDATE|DELETE FROM)\s+"?(?:{"|".join(WATCHED)})\b', re.I)
_lock = threading.Lock()
_waiting: dict[asyncio.Event, asyncio.AbstractEventLoop] = {}
_each: Counter[str] = Counter()


def touched(conn: Connection) -> None:
    """Something of records or links is written here. It is told once the connection is given back, and so after the commit."""
    conn.info["datagram_wrote"] = True


def install(engine: Engine) -> None:
    @sa.event.listens_for(engine, "before_cursor_execute")
    def _wrote(conn: Connection, cursor: Any, statement: str, *_: Any) -> None:
        if _WRITES.match(statement):
            touched(conn)

    @sa.event.listens_for(engine, "checkin")
    def _given_back(_: Any, record: Any) -> None:  # also after a rollback, which costs one look too many
        if record.info.pop("datagram_wrote", False):
            wake()


def wake() -> None:
    with _lock:
        waiting = [*_waiting.items()]
    for event, loop in waiting:
        try:
            loop.call_soon_threadsafe(event.set)
        except RuntimeError:  # its server has stopped
            pass


@contextmanager
def place(who: str, lists: int = 1) -> Iterator[asyncio.Event | None]:
    """An event that is set after each change, or None if already enough is waited for."""
    event = asyncio.Event()
    with _lock:
        free = _each.total() + lists <= MAX_WAITING and _each[who] + lists <= MAX_EACH
        if free:
            _waiting[event] = asyncio.get_running_loop()
            _each[who] += lists
    try:
        yield event if free else None
    finally:
        if free:
            with _lock:
                del _waiting[event]
                _each[who] -= lists
                if not _each[who]:
                    del _each[who]

"""Pulls from a web API: a list of rows as JSON, often in many pages.

* **Said once, without code.** Where the rows are in the answer, how the next page is asked for, and where the key goes.
* **One pull is all pages or nothing.** A page that fails stops the pull, so a table is never half old and half new.
* **The key goes only to the host the owner typed.** A redirect, or a next page on another host, is refused.
* **A list can move while it is read,** so a row that two pages both hold counts once, if it has an ID that says it is one row.
"""
from __future__ import annotations

import base64
import http.client
import json
import re
import socket
import ssl
import threading
import time
import urllib.parse
from collections.abc import Callable, Generator, Iterator
from dataclasses import dataclass
from typing import Any

from . import sources as S
from .config import Settings
from .extract.structured import _flatten, _id_columns
from .webhooks import _PinnedConnection, check_url, resolve

MAX_PAGES = 1000
MAX_WAITS = 5
LONGEST_WAIT = 60
_PART = r'\s*;\s*([^\s=;,"<>]+)\s*(?:=\s*(?:"((?:[^"\\]|\\.)*)"|([^\s;,"]*)))?'  # a value in quotes can hold commas and semicolons
_NEXT = re.compile(rf'<([^>]*)>((?:{_PART})*)')
_ENDS = ("page", "offset", "last")  # these go on until a page is empty

Opener = Callable[[str], http.client.HTTPConnection]


@dataclass
class Page:
    rows: list[dict]
    at: str  # where the rows were in the answer
    more: bool


# --------------------------------------------------------------------------- the answer
def at(doc: Any, path: str) -> Any:
    """What is at a path such as ``data.items``. A name can have a dot in it, as in ``@odata.nextLink``. None if there is nothing."""
    if not path:
        return doc
    if not isinstance(doc, dict):
        return None
    if path in doc:
        return doc[path]
    parts = path.split(".")
    for i in range(len(parts) - 1, 0, -1):
        if (head := ".".join(parts[:i])) in doc:
            return at(doc[head], ".".join(parts[i:]))
    return None


def _lists(doc: Any, path: str = "", depth: int = 0) -> Iterator[tuple[str, list]]:
    if isinstance(doc, list):
        if all(isinstance(x, dict) for x in doc):
            yield path, doc
    elif isinstance(doc, dict) and depth < 4:
        for k, v in doc.items():
            yield from _lists(v, f"{path}.{k}" if path else k, depth + 1)


def rows_in(doc: Any, path: str) -> tuple[str, list[dict]]:
    """The rows of an answer. Without a path, the only list of records there is."""
    if path or isinstance(doc, list):
        found = at(doc, path)
        if not isinstance(found, list):
            raise S.SourceError(f"The answer has no list at {path}")
        if any(not isinstance(x, dict) for x in found):
            raise S.SourceError(f"{'What is at ' + path if path else 'The answer'} is a list of values, not of rows with names")
        return path, found
    every = list(_lists(doc))
    lists = [x for x in every if x[1]] or every
    if not lists:
        raise S.SourceError("The answer holds no list of rows")
    if len(lists) > 1:
        raise S.SourceError(f"The answer holds several lists: {', '.join(p for p, _ in lists[:8])}. Say which one holds the rows")
    return lists[0]


# --------------------------------------------------------------------------- the pages
def _with(url: str, name: str, value: str) -> str:
    """The address with one of its parts after the question mark set."""
    u = urllib.parse.urlsplit(url)
    kept = [(k, v) for k, v in urllib.parse.parse_qsl(u.query, keep_blank_values=True) if k != name]
    return urllib.parse.urlunsplit(u._replace(query=urllib.parse.urlencode([*kept, (name, value)])))


def _start(url: str, name: str, default: int) -> int:
    said = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query)).get(name, "")
    return int(said) if re.fullmatch(r"[0-9]{1,9}", said) else default


def _link(head: str) -> str | None:
    """The address in a Link header that is marked as the next one."""
    for m in _NEXT.finditer(head):
        rel = next((quoted or plain for name, quoted, plain in re.findall(_PART, m[2]) if name.lower() == "rel"), "")
        if "next" in rel.lower().split():
            return m[1]
    return None


def _following(c: S.WebApi, url: str, doc: Any, link: str, rows: list[dict], read: int, page: int) -> str | None:
    """The address of the page after this one, or None after the last."""
    if c.pages == "one" or (c.pages in _ENDS and not rows):
        return None
    if c.pages == "page":
        return _with(url, c.param, str(_start(c.url, c.param, 1) + page))
    if c.pages == "offset":
        return _with(url, c.param, str(_start(c.url, c.param, 0) + read))
    said = _link(link) if c.pages == "link" else at(rows[-1] if c.pages == "last" else doc, c.next)
    # A last row can have the id 0. As a mark, 0 is how several systems say that nothing follows.
    if said is None or said is False or said == "" or (said == 0 and c.pages != "last"):
        if c.pages == "last":
            raise S.SourceError(f"The last row of a page has no {c.next}, so the next page cannot be asked for")
        return None
    if isinstance(said, (dict, list)) or said is True:
        raise S.SourceError(f"What is at {c.next} is not {'an address' if c.pages == 'next' else 'a mark for the next page'}")
    if c.pages in ("cursor", "last"):
        return _with(url, c.param, str(said))
    there = urllib.parse.urljoin(url, str(said))
    if check_url(there).hostname != check_url(c.url).hostname:
        raise S.SourceError("The next page is on another host, which must not get your key")
    return there


def _headers(c: S.WebApi, secret: str) -> dict[str, str]:
    if c.secret_in in ("bearer", "header") and not secret.isascii():
        raise S.SourceError("The key holds characters that cannot be sent. Copy it again")
    head = {"user-agent": "DataGram-Pull/1", "accept": "application/json", "accept-encoding": "identity"}
    if secret and c.secret_in == "bearer":
        head["authorization"] = f"Bearer {secret}"
    elif secret and c.secret_in == "basic":
        head["authorization"] = "Basic " + base64.b64encode(secret.encode()).decode()
    elif secret and c.secret_in == "header":
        head[c.secret_name] = secret
    return head


def _ask(conn: http.client.HTTPConnection, target: str, head: dict[str, str], room: int,
         holds: Callable[[socket.socket | None], None] = lambda sock: None) -> tuple[int, Any, bytes]:
    """One answer. A connection that the other side closed between two pages is opened again, once."""
    for again in (True, False):
        used = conn.sock is not None
        try:
            conn.request("GET", target, headers=head)
            holds(conn.sock)
            r = conn.getresponse()
            break
        except (http.client.RemoteDisconnected, ConnectionResetError, BrokenPipeError):
            conn.close()
            if not (again and used):
                raise
    body = r.read(room + 1)
    if r.length and len(body) <= room:
        raise S.SourceError("The connection ended before the whole page arrived")
    return r.status, r.headers, body


def pages(c: S.WebApi, secret: str, settings: Settings, opener: Opener | None = None, wait: Callable[[float], None] = time.sleep) -> Generator[Page, None, None]:
    host = check_url(c.url).hostname or ""
    conn = opener(host) if opener else _PinnedConnection(host, resolve(host))
    head, end = _headers(c, secret), time.monotonic() + S.MAX_SECONDS

    wire: list[socket.socket | None] = [None]  # kept here, as ``conn`` lets go of it when the other side closes after its answer

    late = threading.Event()

    def cut() -> None:
        late.set()
        if (sock := conn.sock or wire[0]) is not None:
            sock.shutdown(socket.SHUT_RDWR)

    def holds(sock: socket.socket | None) -> None:
        wire[0] = sock
        if late.is_set() and sock is not None:  # the time ran out while the connection was made, when there was nothing to cut yet
            sock.shutdown(socket.SHUT_RDWR)
    url: str | None = c.url
    path, room, read, waits, asked, before = c.rows, settings.max_file_bytes, 0, 0, set(), None
    page = 1
    try:
        while url is not None:
            if url in asked:
                raise S.SourceError(f"Page {page} leads back to one that was already read. Check how the next page is asked for")
            if page > MAX_PAGES:
                raise S.SourceError(f"There are more than {MAX_PAGES:,} pages. Ask for more rows in one page, if the address allows it")
            u = urllib.parse.urlsplit(_with(url, c.secret_name, secret) if secret and c.secret_in == "address" else url)
            target = urllib.parse.urlunsplit(("", "", u.path or "/", u.query, ""))
            if time.monotonic() > end:
                raise S.SourceError(f"The other system took longer than {S.MAX_SECONDS // 60} minutes")
            try:
                with S._deadline(cut, max(0.1, end - time.monotonic())):
                    status, answered, body = _ask(conn, target, head, room, holds)
            except (OSError, http.client.HTTPException) as exc:
                raise S.SourceError("The server's certificate is not valid" if isinstance(exc, ssl.SSLCertVerificationError)
                                    else f"Could not connect ({type(exc).__name__})") from exc
            which = "The address" if page == 1 else f"Page {page}"
            if status in (429, 503) and waits < MAX_WAITS:
                said = answered.get("retry-after") or ""
                pause = float(said) if re.fullmatch(r"[0-9]{1,6}", said) else 2.0 ** (waits + 1)
                if pause <= LONGEST_WAIT and time.monotonic() + pause < end:
                    waits += 1
                    conn.close()
                    wait(pause)
                    continue
            if status in (301, 302, 303, 307, 308):
                raise S.SourceError(f"{which} leads to another one, which must not get your key. Use the final address")
            if status in (401, 403):
                raise S.SourceError(f"{which} answered {status}. " + (
                    "Check the key, and where it is sent" if page == 1 else "The pages before it came, so the other system may allow only so many without another key"))
            if status == 429:
                raise S.SourceError(f"{which} answered 429: it wants fewer requests. Pull less often, or ask for more rows in one page")
            if status != 200:
                raise S.SourceError(f"{which} answered {status}")
            if (answered.get("content-encoding") or "identity").lower() != "identity":
                raise S.SourceError("The address sends compressed data, which is not supported")
            if len(body) > room:
                raise S.SourceError(f"The answers are larger than {settings.max_file_bytes // (1024 * 1024)} MB together")
            room -= len(body)
            try:
                doc = json.loads(body.decode("utf-8-sig"))
            except (ValueError, RecursionError) as exc:
                raise S.SourceError(f"{which} did not answer with JSON") from exc
            path, rows = rows_in(doc, path if page == 1 else c.rows or path)
            if c.pages in _ENDS and rows and rows == before:
                raise S.SourceError(f"Page {page} holds the same rows as the one before. " + (
                    f"Check the name {c.param}" if page == 2 else f"The other system may give only its first {read:,} rows in this way. Ask for fewer in the address"))
            read += len(rows)
            if read > settings.max_rows_per_file:
                raise S.SourceError(f"There are more than {settings.max_rows_per_file:,} rows")
            asked.add(url)
            url = _following(c, url, doc, ", ".join(answered.get_all("link") or ()), rows, read, page)
            before = rows
            yield Page(rows, path, url is not None)
            page += 1
    finally:
        conn.close()


def _once(found: list[Page]) -> list[dict]:
    """The rows of all pages in an order of their own, because a list that is sorted by change comes in another order each time."""
    out: list[tuple[str, dict]] = []
    seen: set[str] = set()  # on the pages before this one
    for p in found:
        here = [(json.dumps(r, sort_keys=True, ensure_ascii=False), r) for r in p.rows]
        out += [(k, r) for k, r in here if k not in seen or not _id_columns(_flatten(r)[0])]
        seen.update(k for k, _ in here)
    return [r for _, r in sorted(out, key=lambda x: x[0])]


def read(c: S.WebApi, secret: str, settings: Settings, opener: Opener | None = None) -> tuple[bytes, str]:
    rows = _once(list(pages(c, secret, settings, opener)))
    if not rows:
        raise S.SourceError("The address answered without rows")
    body = json.dumps(rows, ensure_ascii=False).encode()
    if len(body) > settings.max_file_bytes:
        raise S.SourceError(f"The rows are larger than {settings.max_file_bytes // (1024 * 1024)} MB")
    return body, "json"


def look(c: S.WebApi, secret: str, settings: Settings, opener: Opener | None = None) -> dict:
    """The first page, and whether a second one can be asked for, before anything is saved."""
    each = pages(c, secret, settings, opener)
    try:
        first = next(each)
        second = next(each, None) if first.more else None
    finally:
        each.close()
    if not first.rows:
        raise S.SourceError("The address answered without rows")
    t = S._table(json.dumps(first.rows, ensure_ascii=False).encode(), "json", settings, pages=True)
    return {"columns": t.columns, "rows": [[S.cell(r.get(n)) for n in t.columns] for r in t.rows[:5]],
            "pages": {"rows_at": first.at, "first": len(first.rows), "second": len(second.rows) if second else 0}}

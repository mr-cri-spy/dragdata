"""Files that a person or another program leaves in one folder of the computer that DataGram runs on.

* **One folder, chosen at the computer.** ``DATAGRAM_FOLDER`` says which. An owner who is signed in says only which files of it, so nobody
  can use the browser to read the rest of the disk. A link that leads out of the folder is not followed.
* **The newest file that fits, or every one**, as for a bucket (``buckets``), which also puts the rows of several files together.
* **Soon after it arrives**, if an owner wants that: the folder is looked at every few seconds (``watch``).
* **Only whole files.** One that still changes, or that another program keeps to itself, is tried again some minutes later.
* **It only reads.** Nothing in the folder is changed, moved or deleted.
"""
from __future__ import annotations

import os
import re
import time
from collections.abc import Iterator
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from . import buckets as B
from . import db as T
from . import sources as S
from .config import Settings

OFF = "No folder is set up on this DataGram. In the program for Windows there is always one"
MAX_SEEN = 20_000  # names that one look goes through
MAX_NAMES = 200    # shown to choose from
DEPTH = 3          # folders inside each other, for those that are shown
TRIES, PAUSE = 5, 1.0
Mark = tuple[int, str, int]  # when it was changed, its name, its size


def root(settings: Settings) -> Path:
    if not settings.folder:
        raise S.SourceError(OFF)
    try:
        at = Path(settings.folder).resolve()
        if at.is_dir():
            return at
    except OSError:
        pass
    raise S.SourceError(f"The folder {settings.folder} is not there")


def _passed_over(name: str) -> bool:
    return name.startswith((".", "~$"))  # hidden, or what Excel makes beside a file that is open


def _leads_out(top: Path, e: os.DirEntry[str]) -> bool:
    try:
        return not Path(e.path).resolve().is_relative_to(top)
    except (OSError, RuntimeError):  # it went away, or a link leads to itself
        return True


def _inside(at: Path, n: list[int]) -> Iterator[os.DirEntry[str]]:
    try:
        with os.scandir(at) as found:
            for e in found:
                n[0] += 1
                if n[0] > MAX_SEEN:
                    raise S.SourceError(f"The folder holds more than {MAX_SEEN:,} files. Move old ones away, or say a folder in it")
                if not _passed_over(e.name):
                    yield e
    except (FileNotFoundError, NotADirectoryError):
        return
    except PermissionError as exc:
        raise S.SourceError(f"DataGram is not allowed to look into {at}") from exc


def fitting(c: S.Folder, settings: Settings) -> list[Mark]:
    """The files that fit, the one that was changed last at the end. Capital letters make no difference, as on Windows."""
    top = root(settings)
    n, out, places = [0], [], [(top, "")]
    parts = c.path.split("/")
    for i, part in enumerate(parts):
        fits = re.compile(".*".join(map(re.escape, part.split("*"))), re.IGNORECASE | re.DOTALL)
        last, deeper = i == len(parts) - 1, []
        for at, before in places:
            for e in _inside(at, n):
                if not fits.fullmatch(e.name) or _leads_out(top, e):
                    continue
                try:
                    if not last and e.is_dir():
                        deeper.append((Path(e.path), f"{before}{e.name}/"))
                    elif last and e.is_file() and ("*" not in c.path or _readable(e.name)):
                        s = os.stat(e.path)  # what the folder itself says of a file can be out of date on Windows
                        out.append((s.st_mtime_ns, before + e.name, s.st_size))
                except OSError:  # it went away just now, or is a link in a circle
                    continue
        places = deeper
    if not out:
        raise S.SourceError(f"No file fits {c.path}")
    return sorted(out)


def _readable(name: str) -> bool:
    try:
        return bool(B._kind(name))
    except S.SourceError:
        return False


def _whole(at: Path, name: str, most: int) -> bytes:
    """Its content once it has stopped changing."""
    last: tuple[int, int] | None = None
    for n in range(TRIES):
        if n:
            time.sleep(PAUSE)
        try:
            s = os.stat(at)
            was, last = last, (s.st_mtime_ns, s.st_size)
            if was != last and abs(time.time() - s.st_mtime) < 2 * PAUSE:
                continue  # it was written just now, perhaps not all of it
            with open(at, "rb") as f:
                body = f.read(most + 1)
            after = os.stat(at)
        except PermissionError:
            continue
        except OSError as exc:
            raise S.SourceError(f"{name} could not be read. Was it moved away?") from exc
        if len(body) > most:
            raise S.SourceError(f"{name} is larger than {most // (1024 * 1024)} MB")
        if last == (after.st_mtime_ns, after.st_size) and len(body) == after.st_size:
            return body
    raise S.NotNow(f"{name} is still being written, or another program keeps it to itself")


def read(c: S.Folder, settings: Settings) -> tuple[bytes, str]:
    if not c.path:
        raise S.SourceError("Say which file of the folder")
    top, most = root(settings), settings.max_file_bytes
    names = [name for _, name, _ in fitting(c, settings)]
    if not c.every_file:
        del names[:-1]
    if len(names) > B.MAX_FILES:
        raise S.SourceError(f"{len(names):,} files fit {c.path}, and at most {B.MAX_FILES} can be read together. Write more of the name before the *")
    c._file, c._files = names[-1], len(names)
    kinds = [B._kind(name) for name in names]

    def one(name: str, packed: bool) -> bytes:
        body = _whole(top / name, name, most)
        return B._unpacked(body, most) if packed else body
    if not c.every_file:
        return one(names[0], kinds[0][1]), kinds[0][0]
    return B._together(c, settings, ((name, one(name, packed), ext) for name, (ext, packed) in zip(names, kinds))), "json"


def names(settings: Settings) -> list[str]:
    """Files to choose from, the newest first."""
    top, n, out = root(settings), [0], []
    places = [(top, "")]
    for _ in range(DEPTH):
        deeper = []
        for at, before in places:
            for e in _inside(at, n):
                try:
                    if _leads_out(top, e):
                        continue
                    if e.is_dir():
                        deeper.append((Path(e.path), f"{before}{e.name}/"))
                    elif e.is_file() and _readable(e.name):
                        out.append((os.stat(e.path).st_mtime_ns, before + e.name))
                except OSError:  # it went away just now, or is a link in a circle
                    continue
        places = deeper
    return [name for _, name in sorted(out, reverse=True)[:MAX_NAMES]]


class Watch:
    """Asks for a pull when a file has come or changed, and stays as it was from one look to the next."""

    def __init__(self, engine: Engine, settings: Settings) -> None:
        self.engine, self.settings = engine, settings
        self.last: dict[str, tuple[str, list[Mark]]] = {}  # by source: which files it reads, and how they were at the last look
        self.taken: dict[str, tuple[str, list[Mark]]] = {}  # and when a pull was last asked for

    def look(self) -> None:
        s = T.data_sources.c
        with self.engine.connect() as conn:
            rows = conn.execute(sa.select(s.id, s.config).join(T.workspaces, T.workspaces.c.id == s.workspace_id).where(
                s.every == S.ARRIVAL, T.workspaces.c.deleted_at.is_(None))).all()
        mine = {r.id: S.Folder.model_validate(r.config) for r in rows if r.config["kind"] == "folder"}
        for seen in (self.last, self.taken):
            for gone in seen.keys() - mine.keys():
                del seen[gone]
        for sid, c in mine.items():
            try:
                found = fitting(c, self.settings)
            except S.SourceError:  # the next pull says so. Nothing has arrived
                self.last.pop(sid, None)
                continue
            now = c.path, found if c.every_file else found[-1:]
            settled, self.last[sid] = self.last.get(sid) == now, now
            had = self.taken.get(sid)
            if not settled or had == now:
                continue
            if had and not c.every_file and now[1][0] < had[1][0]:
                continue  # the newest was moved away. An older one is no news
            with self.engine.begin() as conn:
                conn.execute(T.data_sources.update().where(s.id == sid, s.every == S.ARRIVAL).values(next_run_at=T.now()))
            self.taken[sid] = now

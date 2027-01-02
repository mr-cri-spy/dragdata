"""DataGram as one program for an office computer, without Docker or a database server. See docs/DATAGRAM_ON_WINDOWS.md.

Started without anything else, it makes what is missing, asks who the first administrator is, and opens the browser. Everything is kept
in one folder of the person who is signed in to the computer, and the address answers on that computer only.

    DataGram                    start, until the window is closed
    DataGram password EMAIL     a new password for somebody who forgot theirs, or one more administrator
    DataGram folder FOLDER      load files from this folder, instead of "DataGram files" in your own one
    DataGram backup [FOLDER]    one file with everything in it
    DataGram restore FILE       put a backup in the place of what is here
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import sqlite3
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import webbrowser
import zipfile
from collections.abc import Iterator
from contextlib import closing, contextmanager, suppress
from pathlib import Path

import sqlalchemy as sa

from . import db as T
from .own_computer import APP, ROOM, make_keys, new_password

DATABASE, FILES, PORT = "datagram.db", "files", 8765
FOLDER = "folder"  # says which one files are loaded from
FILES_FROM = "DataGram files"  # unless it says another
RUNNING = "DataGram is open. Close its window first"


class Stop(Exception):
    """Said to the person as it is."""


def home() -> Path:
    if chosen := os.environ.get("DATAGRAM_HOME"):
        return Path(chosen)
    if os.name == "nt":
        return Path(os.environ["LOCALAPPDATA"]) / "DataGram"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "datagram"


@contextmanager
def alone(at: Path) -> Iterator[bool]:
    """Whether no other DataGram has this folder open. The computer itself lets go when a program ends in any way."""
    at.mkdir(parents=True, exist_ok=True, mode=0o700)
    with open(at / "lock", "a+b") as f:
        try:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)  # type: ignore[attr-defined,unused-ignore]
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
        else:
            yield True


def files_from(at: Path) -> Path:
    """Where the person leaves files to be loaded. Theirs to choose, and only here: whoever signs in with a browser cannot."""
    try:
        said = (at / FOLDER).read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        said = ""
    return Path(said) if said else (at if os.environ.get("DATAGRAM_HOME") else Path.home()) / FILES_FROM


def choose_folder(at: Path, chosen: Path) -> Path:
    try:
        chosen = chosen.resolve(strict=True)
    except OSError as exc:
        raise Stop(f"There is no folder {chosen}") from exc
    if not chosen.is_dir():
        raise Stop(f"{chosen} is a file. Say the folder that it is in")
    own = at.resolve()
    if own.is_relative_to(chosen) or chosen.is_relative_to(own) and not chosen.is_relative_to(own / FILES_FROM):
        raise Stop("DataGram keeps its own data in there. Choose a smaller folder, with only the files to load")
    at.mkdir(parents=True, exist_ok=True, mode=0o700)
    (at / FOLDER).write_text(str(chosen), encoding="utf-8")
    return chosen


def prepare(at: Path) -> None:
    """The keys, and the settings that ``load_settings`` reads. Where the data is and its keys are always these, because a backup holds these."""
    make_keys(at, (APP,))
    os.environ.update({
        **{k: v for k, v in ROOM.items() if not os.environ.get(k)}, **json.loads((at / APP).read_text(encoding="utf-8")),
        "DATAGRAM_ENABLED": "true", "DATAGRAM_TALLY": "true", "DATAGRAM_FOLDER": str(files_from(at)), "DATAGRAM_STORAGE": "local", "DATAGRAM_LOCAL_STORAGE_DIR": str(at / FILES),
        "DATABASE_URL": f"sqlite:///{(at / DATABASE).as_posix()}", "DATAGRAM_COOKIE_SECURE": "false"})  # what is sent stays on this computer


def _engine(at: Path) -> sa.Engine:
    engine = T.make_engine(f"sqlite:///{(at / DATABASE).as_posix()}")
    T.migrate(engine)
    return engine


def _password(engine: sa.Engine, email: str) -> None:
    word, new = new_password(engine, email)
    print(f"\n{'Your account was made' if new else 'The password was changed'}. Sign in with {email.strip().lower()} and this password:\n\n    {word}\n\n"
          "It is not shown again. You can choose one of your own in DataGram, under Password.\n")


def _first_person(engine: sa.Engine) -> None:
    with engine.connect() as conn:
        if conn.execute(sa.select(T.users.c.id).limit(1)).first():
            return
    print("Welcome to DataGram. Everything that you put in stays on this computer.\n")
    while True:
        try:
            return _password(engine, input("Your email address, to sign in with: "))
        except ValueError as exc:
            print(f"{exc}.")


def _listen() -> socket.socket:
    """The usual address, or the next one if another program has it."""
    for port in range(PORT, PORT + 20):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if os.name == "nt":  # or two programs could share one address there
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)  # type: ignore[attr-defined,unused-ignore]
        try:
            s.bind(("127.0.0.1", port))
            return s
        except OSError:
            s.close()
    raise Stop(f"Other programs use every address from {PORT} to {PORT + 19}")


def _open_when_ready(address: str) -> None:
    for _ in range(240):
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"{address}/health", timeout=2):
                webbrowser.open(address)
                return
        except (urllib.error.URLError, OSError):
            time.sleep(0.25)


def start(at: Path) -> None:
    with alone(at) as ours:
        if not ours:  # a second click
            address = (at / "address").read_text(encoding="utf-8") if (at / "address").exists() else ""
            print(f"DataGram is already open{f' at {address}' if address else ''}")
            if address:
                webbrowser.open(address)
            return
        prepare(at)
        with suppress(OSError):  # a disk that is not plugged in now, perhaps later
            files_from(at).mkdir(exist_ok=True)
        engine = _engine(at)
        _first_person(engine)
        engine.dispose()
        with closing(_listen()) as s:
            address = f"http://localhost:{s.getsockname()[1]}"
            os.environ.setdefault("DATAGRAM_PUBLIC_URL", address)
            (at / "address").write_text(address, encoding="utf-8")
            import uvicorn

            from ..api import app
            print(f"DataGram is open at {address}\nLeave this window open while you use it. Close it to stop.\n"
                  f"Files to load by themselves: {files_from(at)}\nYour data is in {at}", flush=True)
            threading.Thread(target=_open_when_ready, args=(address,), daemon=True).start()
            uvicorn.Server(uvicorn.Config(app, log_level="warning")).run(sockets=[s])


def backup(at: Path, to: Path) -> Path:
    """Also while DataGram is open: the database hands over one moment of itself."""
    if not (at / DATABASE).exists():
        raise Stop("There is nothing to back up yet")
    to.mkdir(parents=True, exist_ok=True)
    out = to / time.strftime("DataGram-%Y-%m-%d-%H%M%S.zip")
    part = out.with_suffix(".part")
    have: set[str] = set()

    def files(z: zipfile.ZipFile) -> None:
        for f in sorted((at / FILES).rglob("*")):
            if (name := f.relative_to(at).as_posix()) not in have and f.is_file():
                with suppress(FileNotFoundError):  # it is deleted just now
                    z.write(f, name)
                    have.add(name)
    with tempfile.TemporaryDirectory(dir=at) as tmp, zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(at / APP, APP)
        files(z)  # before and after the database: one that is deleted meanwhile is in the first part, and a new one in the second
        with closing(sqlite3.connect(at / DATABASE)) as live, closing(sqlite3.connect(Path(tmp) / DATABASE)) as copy:
            live.backup(copy)
        z.write(Path(tmp) / DATABASE, DATABASE)
        files(z)
    part.replace(out)
    return out


def restore(at: Path, file: Path) -> None:
    """All of it is read before anything changes places, and what was here is set aside in the same folder."""
    with alone(at) as ours:
        if not ours:
            raise Stop(RUNNING)
        with tempfile.TemporaryDirectory(dir=at) as tmp:
            new = Path(tmp)
            try:
                with zipfile.ZipFile(file) as z:
                    z.extractall(new)
                json.loads((new / APP).read_text(encoding="utf-8"))["DATAGRAM_SECRETS_KEY"]
                with closing(sqlite3.connect(new / DATABASE)) as conn:
                    whole = conn.execute("PRAGMA integrity_check").fetchone() == ("ok",) and conn.execute("SELECT count(*) FROM users").fetchone()
            except (OSError, zipfile.BadZipFile, ValueError, KeyError, sqlite3.DatabaseError) as exc:
                raise Stop(f"{file.name} is not a whole backup of DataGram, so nothing was changed") from exc
            if not whole:
                raise Stop(f"{file.name} is not a whole backup of DataGram, so nothing was changed")
            (new / FILES).mkdir(exist_ok=True)
            old = at / time.strftime("before-%Y-%m-%d-%H%M%S")
            old.mkdir()
            for name in (DATABASE, f"{DATABASE}-wal", f"{DATABASE}-shm", APP, FILES):
                if (at / name).exists():
                    shutil.move(at / name, old / name)
            for name in (DATABASE, APP, FILES):
                shutil.move(new / name, at / name)


def main(args: list[str] | None = None) -> int:
    args = sys.argv[1:] if args is None else args
    at = home()
    try:
        if not args:
            start(at)
        elif args[0] == "password" and len(args) == 2:
            at.mkdir(parents=True, exist_ok=True, mode=0o700)
            _password(_engine(at), args[1])
        elif args[0] == "folder" and len(args) == 2:
            print(f"Files are loaded from {choose_folder(at, Path(args[1]))}\nIf DataGram is open, close its window and start it again")
        elif args[0] == "backup" and len(args) <= 2:
            print(f"Saved as {backup(at, Path(args[1]) if len(args) == 2 else Path.cwd())}\nWhoever has this file has the data. It is not encrypted.")
        elif args[0] == "restore" and len(args) == 2:
            restore(at, Path(args[1]))
            print("Restored. Start DataGram again")
        else:
            print((__doc__ or "").split("\n\n")[-1], file=sys.stderr)
            return 2
    except (Stop, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

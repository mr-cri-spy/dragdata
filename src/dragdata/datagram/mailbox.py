"""Pulls from a mailbox: the file that a shop, a bank or a branch sends by email every day, without anybody saving and uploading it.

* **From one sender, by the name of the file.** ``report-*.csv`` from ``reports@shop.example``, or from anybody ``@shop.example``. What
  else is in the mailbox is not opened: of other mails only the sender and the subject are looked at, if the server names them at all.
* **The newest one, or every one,** for a sender that puts only the new rows in each mail, as with a bucket (``buckets``).
* **Nothing changes in the mailbox.** The folder is opened read only, and no mail is marked as read.
* **TLS with a verified certificate or nothing**, to a public address that was checked. The password is sent only after that.
* **A sender can be forged.** Whoever can put a mail into that folder can put rows into the table. So the docs advise a mailbox of its
  own, and a pull that looks wrong is held, as with any source.
"""
from __future__ import annotations

import email
import imaplib
import os
import re
import socket
import ssl
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from email.errors import HeaderParseError, InvalidBase64CharactersDefect, InvalidBase64LengthDefect, InvalidBase64PaddingDefect
from email.header import decode_header, make_header
from email.message import Message
from email.utils import getaddresses
from typing import NamedTuple

from . import buckets as B
from . import sources as S
from .config import Settings
from .webhooks import resolve

PORT = 993  # the one for TLS from the first byte
MAX_LOOKED = 2_000  # mails whose sender and subject are read
MAX_OPENED = 50  # mails from the sender, when the newest of them have no such file
MAX_PARTS = 50  # that hold others. A mail of thousands, one inside the other, would take very long to read
_AT_ONCE = 100
_UID = re.compile(rb"\bUID (\d+)")
_DAY = re.compile(rb'\bINTERNALDATE "\s?(\d{1,2})-([A-Za-z]{3})-(\d{4}) ')
_MONTHS = [b"jan", b"feb", b"mar", b"apr", b"may", b"jun", b"jul", b"aug", b"sep", b"oct", b"nov", b"dec"]
Dial = Callable[[str], tuple[socket.socket, ssl.SSLContext]]  # tests connect to a server on this computer


class _TooMuch(S.SourceError):
    pass


class _Box(imaplib.IMAP4):
    """A connection that was made already, and that takes in only so many bytes, whatever the server sends."""

    def __init__(self, host: str, wire: socket.socket, most: int) -> None:
        self._wire, self._left, self._most = wire, most, most
        super().__init__(host, PORT)

    def _create_socket(self, timeout: float | None) -> socket.socket:
        return self._wire

    def _take(self, size: int) -> None:
        self._left -= size
        if self._left < 0:
            raise _TooMuch(f"The mails are larger than {self._most // (1024 * 1024)} MB together")

    def read(self, size: int) -> bytes:
        self._take(size)  # before any of it comes
        return super().read(size)

    def readline(self) -> bytes:
        line = super().readline()
        self._take(len(line))
        return line


def _quoted(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _dial(host: str) -> tuple[socket.socket, ssl.SSLContext]:
    return socket.create_connection((resolve(host), PORT), 10), ssl.create_default_context()


def _said(exc: Exception, secret: str) -> str:
    said = exc.args[0] if exc.args else ""
    text = S._first_line(Exception(said.decode(errors="replace") if isinstance(said, bytes) else said))  # bytes before Python 3.13
    return (text.replace(secret, "…") if secret else text).rstrip(".")


_BROKEN = (InvalidBase64CharactersDefect, InvalidBase64LengthDefect, InvalidBase64PaddingDefect)  # what is cut off can still look like a table


@contextmanager
def _open(c: S.Mail, secret: str, settings: Settings, dial: Dial) -> Iterator[_Box]:
    """The folder, to read only."""
    if not secret:
        raise S.SourceError("Give the password too")
    try:
        wire, ctx = dial(c.host)
    except OSError as exc:
        raise S.SourceError(f"Could not connect ({type(exc).__name__})") from exc
    held = socket.socket(fileno=os.dup(wire.fileno()))  # TLS takes the first one over
    made: socket.socket | None = None
    try:
        with S._deadline(lambda: held.shutdown(socket.SHUT_RDWR)):
            try:
                made = ctx.wrap_socket(wire, server_hostname=c.host)
                made.settimeout(60)
                box = _Box(c.host, made, 2 * settings.max_file_bytes + 10 * 1024 * 1024)
                _sign_in(box, c.user, secret)
                _ask(box, "SELECT", box.select(_quoted(c.folder.replace("&", "&-")), readonly=True), f"There is no folder {c.folder} in the mailbox")
                yield box
            except imaplib.IMAP4.abort as exc:
                raise S.SourceError("The mail server broke off, or answered in a way that is not understood") from exc
            except imaplib.IMAP4.error as exc:  # no ValueError, which is what the deadline looks for
                raise S.SourceError(f"The mail server refused: {_said(exc, secret)}") from exc
    except ssl.SSLCertVerificationError as exc:
        raise S.SourceError(f"The server's certificate is not valid: {exc.verify_message}") from exc
    except OSError as exc:
        raise S.SourceError(f"The connection to the mail server broke ({type(exc).__name__})") from exc
    finally:
        held.close()
        (made or wire).close()


def _sign_in(box: _Box, user: str, secret: str) -> None:
    try:
        if "AUTH=PLAIN" in box.capabilities:  # takes any letter in a password
            box.authenticate("PLAIN", lambda _: f"\0{user}\0{secret}".encode())
        elif secret.isascii():
            box.login(_quoted(user), secret)  # which itself quotes only the password in some versions
        else:
            raise S.SourceError("This mail server takes only passwords without accents and other special letters")
    except imaplib.IMAP4.abort:
        raise
    except imaplib.IMAP4.error as exc:
        raise S.SourceError(f"The mail server refused the sign-in: {_said(exc, secret)}. Many providers want an app password here, not the usual one") from exc


def _ask(box: _Box, what: str, answer: tuple[str, list], why: str = "") -> list:
    status, data = answer
    if status != "OK":
        raise S.SourceError(why or f"The mail server refused {what}")
    return data


def _words(text: object) -> str:
    """A header as a person reads it."""
    try:
        return str(make_header(decode_header(str(text))))
    except (HeaderParseError, LookupError, ValueError):
        return str(text)


class _Seen(NamedTuple):
    uid: int
    day: str
    body: bytes


def _fetch(box: _Box, uids: list[int], what: str) -> dict[int, _Seen]:
    data = _ask(box, "FETCH", box.uid("FETCH", ",".join(map(str, uids)), f"(UID INTERNALDATE {what})"))
    out = {}
    for i, part in enumerate(data):
        if not isinstance(part, tuple):
            continue
        after = data[i + 1] if i + 1 < len(data) and isinstance(data[i + 1], bytes) else b""
        about = part[0] + b" " + after  # a server may say them in any order
        if uid := _UID.search(about):
            d = _DAY.search(about)
            day = f"{int(d[3]):04}-{_MONTHS.index(d[2].lower()) + 1:02}-{int(d[1]):02}" if d and d[2].lower() in _MONTHS else ""
            out[int(uid[1])] = _Seen(int(uid[1]), day, part[1])
    if missing := set(uids) - out.keys():
        raise S.SourceError(f"The mail server did not hand over {len(missing):,} of the mails. Try again")
    return out


def _is_from(c: S.Mail, head: Message) -> bool:
    found = [address.casefold() for _, address in getaddresses([str(h) for h in head.get_all("From", [])])]
    who = c.sender.casefold()
    return len(found) == 1 and (found[0] == who or who.startswith("@") and found[0].endswith(who))


def _of_sender(c: S.Mail, box: _Box) -> list[int]:
    """The mails that count, by when they came into the folder."""
    data = _ask(box, "SEARCH", box.uid("SEARCH", "UNDELETED", "FROM", f'"{c.sender}"'))
    uids = sorted({int(n) for line in data if line for n in line.split() if n.isdigit()})
    if len(uids) > MAX_LOOKED:
        if c.every_file:
            raise S.SourceError(f"The folder has {len(uids):,} mails from {c.sender}, and at most {MAX_LOOKED:,} can be looked at. Move the older ones to another folder")
        uids = uids[-MAX_LOOKED:]
    out = []
    for i in range(0, len(uids), _AT_ONCE):
        some = uids[i:i + _AT_ONCE]
        seen = _fetch(box, some, "BODY.PEEK[HEADER.FIELDS (FROM SUBJECT)]")
        for uid in some:
            head = email.message_from_bytes(seen[uid].body)
            if _is_from(c, head) and c.subject.casefold() in _words(" ".join(str(head["Subject"] or "").split())).casefold():
                out.append(uid)
    if not out:
        raise S.SourceError(f"There is no mail from {c.sender}{f' with {c.subject!r} in its subject' if c.subject else ''} in {c.folder}")
    return out


def _attached(body: bytes) -> list[tuple[str, Message]]:
    """The files of a mail by name, also those of a mail that was forwarded in it."""
    if body.lower().count(b"multipart/") > MAX_PARTS:
        raise S.SourceError("A mail has too many parts to be read")
    try:
        parts = [(part.get_filename(), part) for part in email.message_from_bytes(body).walk() if not part.is_multipart()]
    except (RecursionError, LookupError, ValueError) as exc:
        raise S.SourceError("A mail could not be read") from exc
    return sorted(((re.split(r"[\\/]", _words(name))[-1].strip(), part) for name, part in parts if name), key=lambda f: f[0])


class _File(NamedTuple):
    """A file of a mail as it came. Only one at a time is unpacked: many small ones could fill the memory."""
    name: str
    label: str
    part: Message

    def content(self, most: int) -> tuple[bytes, str]:
        ext, packed = B._kind(self.name)
        body = self.part.get_payload(decode=True)
        if not isinstance(body, bytes) or any(isinstance(d, _BROKEN) for d in self.part.defects):
            raise S.SourceError(f"{self.name} did not arrive whole")
        if len(body) > most:
            raise S.SourceError(f"{self.name} is larger than {most // (1024 * 1024)} MB")
        return B._unpacked(body, most) if packed else body, ext


def _files(c: S.Mail, box: _Box, uid: int, names: list[str]) -> list[_File]:
    """Those of one mail that fit. ``names`` gets what it has."""
    mail = _fetch(box, [uid], "BODY.PEEK[]")[uid]
    pieces, out = c.path.casefold().split("*"), []
    for name, part in _attached(mail.body):
        names.append(name)
        if B.fits(pieces, name.casefold()):
            out.append(_File(name, f"{name} of {mail.day}" if mail.day else name, part))
    return out


def read(c: S.Mail, secret: str, settings: Settings, dial: Dial | None = None) -> tuple[bytes, str]:
    most = settings.max_file_bytes
    with _open(c, secret, settings, dial or _dial) as box:
        uids = _of_sender(c, box)
        if c.every_file:
            if len(uids) > B.MAX_FILES:
                raise S.SourceError(f"{len(uids):,} mails from {c.sender} fit, and at most {B.MAX_FILES} can be read together. Move the older ones to another folder, or say what is in the subject")
            c._files = 0

            def each() -> Iterator[tuple[str, bytes, str]]:
                for uid in uids:
                    for f in _files(c, box, uid, []):
                        c._file, c._files = f.label, c._files + 1
                        if c._files > B.MAX_FILES:
                            raise S.SourceError(f"More than {B.MAX_FILES} files fit, which is the most that can be read together")
                        yield f.label, *f.content(most)
                if not c._files:
                    raise S.SourceError(f"None of the {len(uids):,} mails from {c.sender} has a file that fits {c.path}")
            return B._together(c, settings, each()), "json"
        last: list[str] = []
        for uid in reversed(uids[-MAX_OPENED:]):
            names: list[str] = []
            if found := _files(c, box, uid, names):
                c._file = found[-1].label
                return found[-1].content(most)
            last = last or names
        raise S.SourceError(f"No file in the last mails from {c.sender} fits {c.path}" + (f". The newest files there are {', '.join(n[:80] for n in last[:5])}" if last else ""))

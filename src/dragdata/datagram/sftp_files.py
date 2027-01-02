"""Pulls from an SFTP server: how banks, couriers, payment companies and older business systems hand over a file every night.

* **The newest file that fits, or every one,** as for a bucket (``buckets``), which also puts the rows of several files together.
* **The server is the one that an owner confirmed.** For a web address, others vouch with a certificate. An SFTP server only has a key
  of its own, so the owner compares its fingerprint once, and a server with another key gets no user name and no password.
* **With a password or a private key.** Both are stored encrypted, like every password of a source.
* **Only whole files.** One that still changes is tried again some minutes later.
* **It only reads.** Nothing on the server is changed, moved or deleted.
* **Bounded.** A public address that was checked, a limit on what the server may send, and the time of one pull.
"""
from __future__ import annotations

import io
import logging
import posixpath
import socket
import stat
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import NamedTuple

import paramiko

from . import buckets as B
from . import sources as S
from .config import Settings
from .webhooks import resolve

MAX_SEEN = 20_000   # names that one look goes through
MAX_FOLDERS = 400   # that a * in a folder's name can stand for
PAUSE = 2.0         # many servers tell the time of a change in whole seconds
WAIT = 20           # seconds for the two to agree, and for the sign-in
_KINDS = (("ssh-ed25519",), ("ecdsa-sha2-nistp256",), ("ecdsa-sha2-nistp384",), ("ecdsa-sha2-nistp521",),
          ("rsa-sha2-512", "rsa-sha2-256"))  # each stands for another key, and one connection shows only one
_KEYS = (paramiko.Ed25519Key, paramiko.ECDSAKey, paramiko.RSAKey)
PART = 2 * 1024 * 1024  # of a file, asked for at once
_LOG = "datagram.sftp.wire"  # the library writes a page for every key that a server does not have
logging.getLogger(_LOG).setLevel(logging.CRITICAL)
Dial = Callable[[str, int], socket.socket]  # tests connect to a server on this computer


class _Found(NamedTuple):
    changed: int
    name: str
    size: int


class _Wire(socket.socket):
    """A connection that was made already, and that takes in only so many bytes, whatever the server sends."""

    def __init__(self, made: socket.socket, most: int) -> None:
        super().__init__(made.family, made.type, made.proto, made.detach())
        self.left, self.spent = most, False

    def recv(self, size: int, flags: int = 0) -> bytes:
        got = super().recv(size, flags)
        self.left -= len(got)
        if self.left < 0:
            self.spent = True
            return b""  # as if the server had closed, which ends everything that waits for more
        return got


def _dial(host: str, port: int) -> socket.socket:
    return socket.create_connection((resolve(host), port), 10)


@contextmanager
def _met(c: S.Sftp, kinds: tuple[str, ...], most: int, dial: Dial, end: float) -> Iterator[tuple[paramiko.Transport, str] | None]:
    """A server that has shown its key, and nothing was told to it yet. None if it has no key of these kinds."""
    left = end - time.monotonic()
    if left <= 0:
        raise S.SourceError(f"The other system took longer than {S.MAX_SECONDS // 60} minutes")
    try:
        wire = _Wire(dial(c.host, c.port), most)
    except OSError as exc:
        raise S.SourceError(f"Could not connect ({type(exc).__name__})") from exc
    t: paramiko.Transport | None = None

    def cut() -> None:
        try:
            wire.shutdown(socket.SHUT_RDWR)
        except OSError:  # it is closed already
            pass
    try:
        with S._deadline(cut, left):
            try:
                t = paramiko.Transport(wire)
                t.set_log_channel(_LOG)
                t.banner_timeout = t.auth_timeout = t.channel_timeout = WAIT
                t.get_security_options().key_types = kinds
                try:
                    t.start_client(timeout=WAIT)
                    shown = t.get_remote_server_key().fingerprint
                except paramiko.IncompatiblePeer as exc:
                    if "host key" in str(exc):
                        shown = ""
                    else:
                        raise S.SourceError("The server speaks only older kinds of SSH, which are not safe any more") from exc
                yield (t, shown) if shown else None
            except (paramiko.SSHException, EOFError) as exc:
                raise S.SourceError(f"The server sent more than {most // (1024 * 1024)} MB" if wire.spent
                                    else f"The server broke off, or is no SFTP server ({S._first_line(exc)})") from exc
            except UnicodeDecodeError as exc:
                raise S.SourceError("The server has names in letters that are not understood (not UTF-8)") from exc
            except OSError as exc:
                raise S.SourceError(f"The connection to the server broke ({type(exc).__name__})") from exc
    finally:
        if t is not None:
            t.close()
        wire.close()


def shown(c: S.Sftp, dial: Dial | None = None) -> list[dict[str, str]]:
    """The keys of the server, for an owner to compare. No user name is sent."""
    out, end = [], time.monotonic() + S.MAX_SECONDS
    for kinds in _KINDS:
        with _met(c, kinds, 1024 * 1024, dial or _dial, end) as met:
            if met:
                out.append({"kind": met[0].get_remote_server_key().get_name(), "fingerprint": met[1]})
    if not out:
        raise S.SourceError("The server speaks only older kinds of SSH, which are not safe any more")
    return out


def _private(secret: str) -> paramiko.PKey:
    if "ENCRYPTED" in secret.split("\n", 3)[0]:
        raise S.SourceError("The private key is locked with a password of its own. Give one without")
    for kind in _KEYS:
        try:
            return kind.from_private_key(io.StringIO(secret.strip() + "\n"))
        except paramiko.PasswordRequiredException as exc:
            raise S.SourceError("The private key is locked with a password of its own. Give one without") from exc
        except (paramiko.SSHException, ValueError, IndexError, TypeError):  # another kind of key
            continue
    raise S.SourceError("The private key could not be read. Give all of it, from the line with BEGIN to the one with END")


def _sign_in(t: paramiko.Transport, user: str, secret: str, key: paramiko.PKey | None) -> None:
    try:
        more = t.auth_publickey(user, key) if key else t.auth_password(user, secret)
    except paramiko.BadAuthenticationType as exc:
        raise S.SourceError("The server takes no password, only a private key" if key is None and "publickey" in exc.allowed_types
                            else f"The server wants another way to sign in: {', '.join(exc.allowed_types)[:200]}") from exc
    except paramiko.AuthenticationException as exc:
        raise S.SourceError(f"The server refused the user or the {'private key' if key else 'password'}") from exc
    if more:
        raise S.SourceError("The server wants a second proof at sign-in, such as a code, which a pull cannot give")


@contextmanager
def _open(c: S.Sftp, secret: str, settings: Settings, dial: Dial) -> Iterator[paramiko.SFTPClient]:
    if not c.host_key:
        raise S.SourceError("Confirm the key of the server first")
    if not secret.strip():
        raise S.SourceError("Give the password or the private key too")
    if secret.lstrip().startswith("PuTTY"):
        raise S.SourceError("This is a key in the form of PuTTY. Export it there as an OpenSSH key and give that one")
    key = _private(secret.strip()) if secret.lstrip().startswith("-----BEGIN") else None
    end = time.monotonic() + S.MAX_SECONDS
    for kinds in _KINDS:  # the one that was confirmed can be any of them
        with _met(c, kinds, 2 * settings.max_file_bytes + 10 * 1024 * 1024, dial, end) as met:
            if met is None or met[1] != c.host_key:
                continue
            _sign_in(met[0], c.user, secret, key)
            try:
                sftp = paramiko.SFTPClient.from_transport(met[0])
            except paramiko.ChannelException as exc:
                raise S.SourceError("The server let you in, but offers no SFTP") from exc
            if sftp is None:
                raise S.SourceError("The server let you in, but offers no SFTP")
            sftp.get_channel().settimeout(60)  # type: ignore[union-attr,unused-ignore]
            yield sftp
            return
    raise S.SourceError("The server shows another key than the one you confirmed, so nothing was sent to it. Ask whoever runs it whether "
                        "the key was changed. If so, delete this source and add it again")


def _why(exc: OSError, what: str) -> S.SourceError:
    if isinstance(exc, FileNotFoundError):
        return S.SourceError(f"There is no {what}")
    if isinstance(exc, PermissionError):
        return S.SourceError(f"This user is not allowed to read {what}")
    return S.SourceError(f"The server refused {what}: {S._first_line(exc)}")


def _inside(sftp: paramiko.SFTPClient, at: str, n: list[int], sure: bool = True) -> list[paramiko.SFTPAttributes]:
    """All of them, before anything else is asked: the library loses answers of a folder that come while it waits for another one.
    Nothing if the folder is not there and nobody said that it is (``sure``)."""
    out = []
    try:
        for a in sftp.listdir_iter(at or "."):
            n[0] += 1
            if n[0] > MAX_SEEN:
                raise S.SourceError(f"The folder holds more than {MAX_SEEN:,} files. Write more of the path before the *, or have old files moved away")
            if not a.filename.startswith(".") and "/" not in a.filename and a.filename.isprintable():
                out.append(a)
    except TimeoutError:
        raise
    except FileNotFoundError as exc:
        if sure:
            raise _why(exc, f"folder {at}" if at else "folder where this login starts") from exc
    except OSError as exc:
        raise _why(exc, f"folder {at}" if at else "the folder where this login starts") from exc
    return out


def _asked(sftp: paramiko.SFTPClient, name: str) -> paramiko.SFTPAttributes | None:
    """What a name stands for, also if it is a link. None if that is not there, or is closed."""
    try:
        return sftp.stat(name)
    except TimeoutError:
        raise
    except OSError:
        return None


def _as_found(name: str, a: paramiko.SFTPAttributes) -> _Found:
    if a.st_mtime is None or a.st_size is None:
        raise S.SourceError(f"The server does not say how large {name} is, or when it was changed")
    return _Found(a.st_mtime, name, a.st_size)


def _readable(name: str) -> bool:
    try:
        return bool(B._kind(name))
    except S.SourceError:
        return False


def fitting(c: S.Sftp, sftp: paramiko.SFTPClient) -> list[_Found]:
    """The files that fit, the one that was changed last at the end. Folders are only listed where the path has a *, as a server can
    forbid it elsewhere."""
    if "*" not in c.path:
        try:
            a = sftp.stat(c.path)
        except TimeoutError:
            raise
        except OSError as exc:
            raise _why(exc, f"file {c.path}") from exc
        if stat.S_ISDIR(a.st_mode or 0):
            raise S.SourceError(f"{c.path} is a folder. Say which file of it, such as {c.path}/orders-*.csv")
        return [_as_found(c.path, a)]
    parts = c.path.removeprefix("/").split("/")
    n, out, places = [0], [], ["/" if c.path.startswith("/") else ""]
    for i, part in enumerate(parts):
        last, deeper, pieces = i == len(parts) - 1, [], part.split("*")
        for at in places:
            if len(pieces) == 1 and not last:
                deeper.append(posixpath.join(at, part))
                continue
            if len(pieces) == 1:  # one name in each of several folders
                a = _asked(sftp, name := posixpath.join(at, part))
                if a is not None and not stat.S_ISDIR(a.st_mode or 0):
                    out.append(_as_found(name, a))
                continue
            for a in _inside(sftp, at, n, sure="*" not in "".join(parts[:i])):
                if not B.fits(pieces, a.filename) or last and not _readable(a.filename):
                    continue
                name = posixpath.join(at, a.filename)
                known: paramiko.SFTPAttributes | None = a
                if a.st_mode is None or stat.S_ISLNK(a.st_mode):
                    known = _asked(sftp, name)
                mode = known.st_mode if known else None
                if known is None or mode is None:
                    continue
                if last and stat.S_ISREG(mode):
                    out.append(_as_found(name, known))
                elif not last and stat.S_ISDIR(mode):
                    deeper.append(name)
        if len(deeper) > MAX_FOLDERS:
            raise S.SourceError(f"{len(deeper):,} folders fit {c.path}, and at most {MAX_FOLDERS} can be looked at")
        places = deeper
    if not out:
        raise S.SourceError(f"No file fits {c.path}")
    return sorted(out)


def _whole(sftp: paramiko.SFTPClient, found: _Found, most: int) -> bytes:
    """Its content, if it is still as it was some seconds ago, and stays so while it is read."""
    if found.size > most:
        raise S.SourceError(f"{found.name} is larger than {most // (1024 * 1024)} MB")
    try:
        with sftp.open(found.name, "rb") as f:
            if _as_found(found.name, f.stat()) == found:
                # Part by part, as the library goes on asking for the rest of a file after the connection broke.
                body = b"".join(b"".join(f.readv([(at, min(PART, found.size - at))])) for at in range(0, found.size, PART))
                if len(body) == found.size and _as_found(found.name, f.stat()) == found:
                    return body
    except TimeoutError:
        raise
    except OSError as exc:
        raise _why(exc, f"file {found.name}") from exc
    raise S.NotNow(f"{found.name} is still being written. Try again in some minutes")


def read(c: S.Sftp, secret: str, settings: Settings, dial: Dial | None = None) -> tuple[bytes, str]:
    most = settings.max_file_bytes
    with _open(c, secret, settings, dial or _dial) as sftp:
        files = fitting(c, sftp)[0 if c.every_file else -1:]
        if len(files) > B.MAX_FILES:
            raise S.SourceError(f"{len(files):,} files fit {c.path}, and at most {B.MAX_FILES} can be read together. Write more of the name before the *")
        c._file, c._files = files[-1].name, len(files)
        kinds = [B._kind(f.name) for f in files]  # before any of them is fetched
        time.sleep(PAUSE)  # once for all of them

        def one(f: _Found, packed: bool) -> bytes:
            body = _whole(sftp, f, most)
            return B._unpacked(body, most) if packed else body
        if not c.every_file:
            return one(files[0], kinds[0][1]), kinds[0][0]
        return B._together(c, settings, ((f.name, one(f, packed), ext) for f, (ext, packed) in zip(files, kinds))), "json"

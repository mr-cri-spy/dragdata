"""Pulls of a file from an SFTP server: one made with the same library on this computer, and the real OpenSSH where it is installed."""
from __future__ import annotations

import getpass
import gzip
import io
import os
import shutil
import socket
import subprocess
import threading
import time
from types import SimpleNamespace

import paramiko
import pytest

from dragdata.datagram import sftp_files as X
from dragdata.datagram import sources as S

from .test_sources import Work

CSV = b"order_id,amount\nO1,10\nO2,20\n"
PASSWORD = 'pass "wörd\\ 1'
LIMITS = SimpleNamespace(max_file_bytes=1024 * 1024, max_rows_per_file=1000)


class Files(paramiko.SFTPServerInterface):
    """A folder, to read only. ``server.hooks`` can change what is answered."""

    def __init__(self, server, *args, **kw):
        super().__init__(server, *args, **kw)
        self.server = server

    def _at(self, path):
        return self.server.top + self.canonicalize(path)

    def _try(self, fn, *args):
        try:
            return fn(*args)
        except OSError as exc:
            return paramiko.SFTPServer.convert_errno(exc.errno)

    def list_folder(self, path):
        self.server.asked.append(("list", path))
        if self.canonicalize(path) in self.server.closed:
            return paramiko.SFTP_PERMISSION_DENIED

        def each():
            return [paramiko.SFTPAttributes.from_stat(os.lstat(os.path.join(self._at(path), n)), n) for n in sorted(os.listdir(self._at(path)))]
        return self._try(each)

    def stat(self, path):
        return self._try(lambda: paramiko.SFTPAttributes.from_stat(os.stat(self._at(path))))

    lstat = stat

    def open(self, path, flags, attr):
        self.server.asked.append(("open", path))
        assert not flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC), "a pull only reads"

        def made():
            h = paramiko.SFTPHandle(flags)
            h.readfile = open(self._at(path), "rb")
            h.stat = lambda: paramiko.SFTPAttributes.from_stat(os.fstat(h.readfile.fileno()))
            return h
        got = self._try(made)
        if self.server.on_open:
            self.server.on_open(self._at(path))
        return got


class Rules(paramiko.ServerInterface):
    def __init__(self, owner):
        self.owner = owner
        self.top, self.asked, self.closed, self.on_open = str(owner.top), owner.asked, owner.closed, owner.on_open

    def get_allowed_auths(self, username):
        return self.owner.ways

    def check_auth_password(self, username, password):
        self.asked.append(("password", username, password))
        if "password" not in self.owner.ways or (username, password) != ("acme", PASSWORD):
            return paramiko.AUTH_FAILED
        return paramiko.AUTH_PARTIALLY_SUCCESSFUL if self.owner.second else paramiko.AUTH_SUCCESSFUL

    def check_auth_publickey(self, username, key):
        self.asked.append(("key", username))
        return paramiko.AUTH_SUCCESSFUL if key == self.owner.lets_in else paramiko.AUTH_FAILED

    def check_channel_request(self, kind, chanid):
        return paramiko.OPEN_SUCCEEDED


class Server:
    def __init__(self, top, keys, ways="password,publickey", lets_in=None, second=False, sftp=True):
        self.top, self.keys, self.ways, self.lets_in, self.second, self.sftp = top, keys, ways, lets_in, second, sftp
        self.asked, self.closed, self.on_open = [], set(), None
        self.listens = socket.create_server(("127.0.0.1", 0))
        threading.Thread(target=self.run, daemon=True).start()

    def dial(self, host, port):
        return socket.create_connection(self.listens.getsockname(), 5)

    def run(self):
        while True:
            try:
                raw, _ = self.listens.accept()
            except OSError:
                return
            t = paramiko.Transport(raw)
            for k in self.keys:
                t.add_server_key(k)
            if self.sftp:
                t.set_subsystem_handler("sftp", paramiko.SFTPServer, Files)
            try:
                t.start_server(server=Rules(self), event=threading.Event())
            except (paramiko.SSHException, EOFError):
                pass


ECDSA, RSA, OTHER = paramiko.ECDSAKey.generate(), paramiko.RSAKey.generate(2048), paramiko.ECDSAKey.generate()


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(X, "PAUSE", 0)


@pytest.fixture
def server(tmp_path):
    (tmp_path / "out").mkdir()
    s = Server(tmp_path, [ECDSA, RSA])
    yield s
    s.listens.close()


def put(server, name, body=CSV, age=100):
    at = server.top / name
    at.parent.mkdir(exist_ok=True, parents=True)
    at.write_bytes(body)
    os.utime(at, (time.time() - age,) * 2)


def config(**kw):
    return S.Sftp.model_validate({"kind": "sftp", "host": "sftp.bank.example", "user": "acme", "path": "out/orders-*.csv", "host_key": ECDSA.fingerprint, **kw})


def read(server, secret=PASSWORD, limits=LIMITS, **kw):
    c = config(**kw)
    return *X.read(c, secret, limits, server.dial), c


def refused(server, *args, **kw):
    with pytest.raises(S.SourceError) as e:
        read(server, *args, **kw)
    return str(e.value)


def pem(key):
    out = io.StringIO()
    key.write_private_key(out)
    return out.getvalue()


def test_the_newest_file_that_fits_is_read(server):
    put(server, "out/orders-1.csv", b"order_id\nold\n", 500)
    put(server, "out/orders-2.csv")
    put(server, "out/orders-3.txt", age=1)
    put(server, "out/.orders-4.csv", age=1)
    put(server, "out/deeper/orders-5.csv", age=1)
    body, kind, c = read(server)
    assert (body, kind, c._file, c._files) == (CSV, "csv", "out/orders-2.csv", 1)


def test_one_file_is_read_without_looking_into_the_folder(server):
    put(server, "out/stock.csv.gz", gzip.compress(CSV))
    assert read(server, path="/out/stock.csv.gz")[:2] == (CSV, "csv")
    assert not [a for a in server.asked if a[0] == "list"]


def test_a_star_can_stand_for_a_part_of_a_folder_which_need_not_be_listed_above(server):
    server.closed.add("/")
    put(server, "out/2026/orders.csv", b"order_id\nold\n", 500)
    put(server, "out/2027/orders.csv")
    put(server, "out/2028/other.csv")
    assert read(server, path="out/20*/orders.csv")[2]._file == "out/2027/orders.csv"
    assert refused(server, path="*.csv") == "This user is not allowed to read the folder where this login starts"


def test_a_folder_that_only_some_have_is_passed_over(server):
    put(server, "clients/a/out/orders-1.csv")
    (server.top / "clients/b").mkdir()
    assert read(server, path="clients/*/out/orders-*.csv")[2]._file == "clients/a/out/orders-1.csv"
    assert refused(server, path="clients/c/orders-*.csv") == "There is no folder clients/c"


def test_a_file_of_several_parts_comes_whole(server, monkeypatch):
    body = b"order_id\n" + b"".join(b"O%d\n" % i for i in range(30_000))
    put(server, "out/orders-1.csv", body)
    for part in (len(body), 100_000, len(body) - 1):
        monkeypatch.setattr(X, "PART", part)
        assert read(server)[0] == body


def test_every_file_is_read_and_a_later_row_takes_the_place_of_an_earlier_one(server):
    put(server, "out/orders-b.csv", b"order_id,amount\nO1,10\nO2,20\n", 500)
    put(server, "out/orders-a.csv", b"order_id,amount\nO2,25\n", 100)
    body, kind, c = read(server, every_file=True, key=["order_id"])
    assert (kind, c._files, c._file) == ("json", 2, "out/orders-a.csv")
    assert b'"25"' in body and b'"20"' not in body


def test_links_are_followed_and_those_to_nowhere_are_passed_over(server):
    put(server, "store/real.csv")
    (server.top / "out/orders-1.csv").symlink_to(server.top / "store/real.csv")
    (server.top / "out/orders-2.csv").symlink_to(server.top / "store/gone.csv")
    assert read(server)[2]._file == "out/orders-1.csv"


def test_an_owner_sees_the_keys_and_nothing_else_is_sent(server):
    found = S.look  # the same way as the address of the web app
    with pytest.MonkeyPatch.context() as m:
        m.setattr(X, "_dial", server.dial)
        assert found(config(host_key=""), PASSWORD, LIMITS) == {"host_keys": [
            {"kind": "ecdsa-sha2-nistp256", "fingerprint": ECDSA.fingerprint}, {"kind": "ssh-rsa", "fingerprint": RSA.fingerprint}]}
    assert server.asked == []


@pytest.mark.parametrize("key", [ECDSA, RSA])
def test_any_key_of_the_server_can_be_the_confirmed_one(server, key):
    put(server, "out/orders-1.csv")
    assert read(server, host_key=f"2048 {key.fingerprint} bank (RSA)")[0] == CSV


def test_keys_of_two_curves_are_two_keys(server):
    put(server, "out/orders-1.csv")
    other = paramiko.ECDSAKey.generate(bits=384)
    server.keys.append(other)
    with pytest.MonkeyPatch.context() as m:
        m.setattr(X, "_dial", server.dial)
        assert {ECDSA.fingerprint, other.fingerprint} <= {k["fingerprint"] for k in S.look(config(host_key=""), "", LIMITS)["host_keys"]}
    assert read(server, host_key=other.fingerprint)[0] == CSV


def test_a_server_with_another_key_is_told_nothing(server):
    put(server, "out/orders-1.csv")
    assert "another key than the one you confirmed" in refused(server, host_key=OTHER.fingerprint)
    assert server.asked == []


@pytest.mark.parametrize("key", [ECDSA, RSA])
def test_a_private_key_signs_in(server, key):
    put(server, "out/orders-1.csv")
    server.lets_in, server.ways = key, "publickey"
    assert read(server, pem(key))[0] == CSV
    assert refused(server, pem(OTHER)) == "The server refused the user or the private key"
    assert refused(server) == "The server takes no password, only a private key"


def test_a_sign_in_that_cannot_work_says_why_without_the_password(server):
    said = refused(server, "wrong-one")
    assert said == "The server refused the user or the password"
    server.second = True
    assert "a second proof" in refused(server)
    locked = io.StringIO()
    ECDSA.write_private_key(locked, password="x")
    lines = pem(ECDSA).splitlines()
    server.asked.clear()
    for secret, why in ((locked.getvalue(), "locked with a password"), ("\n".join([lines[0], "AAAA", lines[-1]]), "could not be read"),
                        ("PuTTY-User-Key-File-3: ssh-rsa\n", "form of PuTTY"), ("", "Give the password")):
        assert why in refused(server, secret)
    assert server.asked == []  # found out before anything was sent


def test_a_server_without_sftp_says_so(server):
    server.sftp = False
    assert "SFTP" in refused(server)


def test_what_is_not_there_is_named(server):
    assert refused(server) == "No file fits out/orders-*.csv"
    assert refused(server, path="out/a.csv") == "There is no file out/a.csv"
    assert refused(server, path="gone/*.csv") == "There is no folder gone"
    assert refused(server, path="out").startswith("out is a folder")
    put(server, "out/orders-1.pdf")
    assert "not a CSV" in refused(server, path="out/orders-1.pdf")


def test_a_file_that_changes_while_it_is_read_is_tried_again_later(server):
    put(server, "out/orders-1.csv")
    c = config()
    grown = []

    def grow(at):
        if not grown:
            grown.append(1)
            with open(at, "ab") as f:
                f.write(b"O3,30\n")
    server.on_open = grow
    with pytest.raises(S.NotNow, match="still being written"):
        X.read(c, PASSWORD, LIMITS, server.dial)
    assert X.read(c, PASSWORD, LIMITS, server.dial)[0].endswith(b"O3,30\n")


def test_too_much_is_refused(server, monkeypatch):
    put(server, "out/orders-1.csv", b"x" * 2_000_000)
    assert refused(server) == "out/orders-1.csv is larger than 1 MB"
    assert not [a for a in server.asked if a[0] == "open"]
    put(server, "out/orders-2.csv.gz", gzip.compress(b"x" * 2_000_000), 1)
    assert "unpacked file is larger" in refused(server, path="out/orders-2*")
    monkeypatch.setattr(X, "MAX_SEEN", 1)
    assert "more than 1 files" in refused(server)


def test_a_server_that_sends_without_end_is_cut_off(server):
    a, b = socket.socketpair()
    with a, b:
        wire = X._Wire(a, 10)
        b.sendall(b"x" * 20)
        assert wire.recv(8) == b"x" * 8 and not wire.spent
        assert wire.recv(8) == b"" and wire.spent


def test_a_server_that_says_nothing_is_given_up(monkeypatch):
    monkeypatch.setattr(S, "MAX_SECONDS", 1)
    with socket.create_server(("127.0.0.1", 0)) as silent, pytest.raises(S.SourceError, match="took longer"):
        X.shown(config(), lambda h, p: socket.create_connection(silent.getsockname(), 5))


def test_what_is_no_sftp_server_says_so():
    with socket.create_server(("127.0.0.1", 0)) as web:
        def answer():
            s, _ = web.accept()
            s.sendall(b"HTTP/1.1 400 Bad Request\r\n\r\n")
            s.close()
        threading.Thread(target=answer, daemon=True).start()
        with pytest.raises(S.SourceError, match="is no SFTP server"):
            X.shown(config(), lambda h, p: socket.create_connection(web.getsockname(), 5))


def test_only_public_addresses():
    from dragdata.datagram.webhooks import WebhookError
    with pytest.raises(WebhookError, match="public internet"):
        X.shown(config(host="localhost"))


@pytest.mark.parametrize("wrong", [{"port": 25}, {"path": "../etc/passwd"}, {"path": "out/"}, {"host_key": "SHA256:short"}, {"path": "a.csv", "every_file": True}, {"key": ["a"]}])
def test_what_cannot_be_meant_is_refused(wrong):
    with pytest.raises(ValueError):
        config(**wrong)


def test_a_source_from_the_first_look_to_the_pull(dg, server, monkeypatch):
    monkeypatch.setattr(X, "_dial", server.dial)
    put(server, "out/orders-1.csv")
    w, c = Work(dg), config().model_dump()
    unsure = {**c, "host_key": ""}
    assert [k["fingerprint"] for k in w.call("POST", "sources/look", {"config": unsure})["host_keys"]] == [ECDSA.fingerprint, RSA.fingerprint]
    w.call("POST", "sources", {"name": "Orders", "config": unsure, "secret": PASSWORD}, 422)
    seen = w.call("POST", "sources/look", {"config": c, "secret": PASSWORD})
    assert seen["columns"] == ["order_id", "amount"] and seen["file"] == "out/orders-1.csv"
    server.lets_in = RSA
    sid = w.call("POST", "sources", {"name": "Orders", "config": c, "secret": pem(RSA).replace("\n", "\r\n")})["id"]
    assert S.pull_one(dg.rt.engine, dg.rt.store, dg.settings) == sid
    dg.drain()
    got = w.call("GET", "sources")["items"][0]
    assert got["runs"][0]["status"] == "loaded" and got["runs"][0]["message"].startswith("Read out/orders-1.csv")
    assert "PRIVATE" not in str(got)
    with dg.rt.engine.connect() as conn:
        assert "PRIVATE" not in str(conn.execute(S.sa.select(S.T.data_sources)).all())


def test_a_file_that_is_being_written_never_stops_the_source(dg, server, monkeypatch):
    monkeypatch.setattr(X, "_dial", server.dial)
    put(server, "out/orders-1.csv")
    w = Work(dg)
    sid = w.call("POST", "sources", {"name": "Orders", "config": config().model_dump(), "secret": PASSWORD, "every": "day"})["id"]
    with monkeypatch.context() as m:
        m.setattr(X, "_whole", lambda *a: (_ for _ in ()).throw(S.NotNow("out/orders-1.csv is still being written")))
        for _ in range(S.STOP_AFTER_FAILURES + 1):
            w.call("POST", f"sources/{sid}/pull", {})
            S.pull_one(dg.rt.engine, dg.rt.store, dg.settings)
        mine, = w.call("GET", "sources")["items"]
        assert mine["runs"][0]["status"] == "failed" and mine["every"] == "day" and not mine["stopped"]
    w.call("POST", f"sources/{sid}/pull", {})
    S.pull_one(dg.rt.engine, dg.rt.store, dg.settings)
    mine, = w.call("GET", "sources")["items"]
    assert mine["runs"][0]["status"] == "loaded" and mine["every"] == "day" and mine["next_run_at"]


def test_only_a_private_key_has_several_lines(dg):
    said = Work(dg).call("POST", "sources/look", {"config": {"kind": "web", "url": "https://example.com/a.csv"}, "secret": "abc\nX-Other: 1"}, 422)
    assert "line break" in str(said)


@pytest.mark.skipif(not shutil.which("sshd", path="/usr/sbin:/usr/local/sbin") or os.name == "nt", reason="needs OpenSSH")
def test_with_the_real_openssh(tmp_path):
    """As the user who runs the tests, with a key, as it takes no other without more rights."""
    sshd = shutil.which("sshd", path="/usr/sbin:/usr/local/sbin")
    for n in ("host", "mine"):
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", tmp_path / n], check=True)
    (tmp_path / "allowed").write_bytes((tmp_path / "mine.pub").read_bytes())
    with socket.create_server(("127.0.0.1", 0)) as free:
        port = free.getsockname()[1]
    (tmp_path / "conf").write_text(f"Port {port}\nListenAddress 127.0.0.1\nHostKey {tmp_path}/host\nAuthorizedKeysFile {tmp_path}/allowed\nStrictModes no\nUsePAM no\n"
                                   f"PidFile none\nPermitRootLogin yes\nSubsystem sftp internal-sftp\n")
    if os.geteuid() == 0:
        os.makedirs("/run/sshd", exist_ok=True)
    (tmp_path / "data").mkdir()
    for n in range(3):
        (tmp_path / f"data/orders-{n}.csv").write_bytes(CSV if n < 2 else CSV + b"".join(b"N%d,%d\n" % (i, i) for i in range(60_000)))
        os.utime(tmp_path / f"data/orders-{n}.csv", (1_700_000_000 + n,) * 2)
    p = subprocess.Popen([sshd, "-D", "-e", "-f", tmp_path / "conf"], stderr=subprocess.PIPE)
    try:
        for _ in range(50):
            try:
                socket.create_connection(("127.0.0.1", port), 1).close()
                break
            except OSError:
                time.sleep(0.1)

        def dial(h, n):
            return socket.create_connection(("127.0.0.1", port), 5)
        printed = subprocess.run(["ssh-keygen", "-l", "-f", tmp_path / "host.pub"], check=True, capture_output=True, text=True).stdout
        c = config(user=getpass.getuser(), path=f"{tmp_path}/data/orders-*.csv", host_key=printed)
        assert [k["fingerprint"] for k in X.shown(c, dial)] == [c.host_key]
        secret = (tmp_path / "mine").read_text()
        body, kind = X.read(c, secret, LIMITS, dial)
        assert kind == "csv" and body == (tmp_path / "data/orders-2.csv").read_bytes() and c._file.endswith("orders-2.csv")
        with pytest.raises(S.SourceError, match="larger than 0 MB"):
            X.read(c, secret, replace_limits(600_000), dial)
    finally:
        p.terminate()
        p.wait(10)


def replace_limits(size):
    return SimpleNamespace(max_file_bytes=size, max_rows_per_file=1000)

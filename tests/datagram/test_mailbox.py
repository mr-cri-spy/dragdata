"""Pulls of a file from a mailbox: from a small mail server on this computer, and from a real one if DATAGRAM_TEST_IMAP_URL names it."""
from __future__ import annotations

import base64
import gzip
import os
import re
import socket
import ssl
import subprocess
import threading
import time
from dataclasses import replace
from email.message import EmailMessage
from types import SimpleNamespace
from urllib.parse import unquote, urlsplit

import pytest

from dragdata.datagram import mailbox as M
from dragdata.datagram import sources as S

from .test_sources import Work

CSV = b"order_id,amount\nO1,10\nO2,20\n"
PASSWORD = 'pass "wörd\\ 1'


def mail(files, sender="Shop Reports <reports@shop.example>", subject="Daily report"):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = sender, "data@acme.example", subject
    m.set_content("The report is attached.\n")
    for name, body in files.items():
        m.add_attachment(body, maintype="application", subtype="octet-stream", filename=name)
    return m.as_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")


def box(**kw):
    return S.Mail.model_validate({"kind": "mail", "host": "mail.example.com", "user": "data@acme.example", "sender": "reports@shop.example", "path": "orders-*.csv", **kw})


@pytest.fixture(scope="session")
def certificate(tmp_path_factory):
    at = tmp_path_factory.mktemp("tls")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=mail.example.com", "-addext", "subjectAltName=DNS:mail.example.com",
                    "-keyout", at / "key.pem", "-out", at / "cert.pem"], check=True, capture_output=True)
    return at


class Server:
    """As much of a mail server as a pull asks for. ``asked`` is what it was told, and it knows no command that changes anything."""

    def __init__(self, at, mails, plain=True, answer=None):
        self.at, self.mails, self.plain, self.answer, self.asked = at, mails, plain, answer or {}, []
        self.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.ctx.load_cert_chain(at / "cert.pem", at / "key.pem")
        self.listens = socket.create_server(("127.0.0.1", 0))
        threading.Thread(target=self.run, daemon=True).start()

    def dial(self, host):
        return socket.create_connection(self.listens.getsockname(), 5), ssl.create_default_context(cafile=str(self.at / "cert.pem"))

    def run(self):
        while True:
            try:
                raw, _ = self.listens.accept()
            except OSError:
                return
            try:
                with self.ctx.wrap_socket(raw, server_side=True) as s, s.makefile("rwb") as f:
                    self.talk(f)
            except OSError:
                pass

    def talk(self, f):
        def say(line):
            f.write(line + b"\r\n")
            f.flush()
        say(b"* OK ready")
        while line := f.readline():
            tag, _, rest = line.strip().partition(b" ")
            what = rest.decode(errors="replace")
            self.asked.append(what)
            name = what.split()[1] if what.startswith("UID") else what.split()[0]
            if name in self.answer:
                for one in self.answer[name]:
                    say(one.replace(b"TAG", tag))
                continue
            if name == "CAPABILITY":
                say(b"* CAPABILITY IMAP4rev1" + (b" AUTH=PLAIN" if self.plain else b""))
            elif name == "AUTHENTICATE":
                say(b"+ ")
                if base64.b64decode(f.readline()) != f"\0data@acme.example\0{PASSWORD}".encode():
                    say(tag + b" NO [AUTHENTICATIONFAILED] Invalid credentials")
                    continue
            elif name == "LOGIN":
                if what != 'LOGIN "data@acme.example" "plain \\"one\\""':
                    say(tag + b" NO Invalid credentials")
                    continue
            elif name == "EXAMINE":
                if what != 'EXAMINE "INBOX"':
                    say(tag + b" NO no such folder")
                    continue
                say(b"* %d EXISTS" % len(self.mails))
            elif name == "SEARCH":
                who = re.search('FROM "(.*)"', what)[1].encode()
                say(b"* SEARCH " + b" ".join(b"%d" % uid for uid, (_, m) in self.mails.items() if who in m.split(b"\r\n\r\n")[0]))
            elif name == "FETCH":
                for uid in map(int, what.split()[2].split(",")):
                    day, m = self.mails[uid]
                    body = m if "BODY.PEEK[]" in what else m.split(b"\r\n\r\n")[0] + b"\r\n\r\n"
                    f.write(b'* %d FETCH (INTERNALDATE "%s 10:00:00 +0530" BODY[] {%d}\r\n' % (uid, day, len(body)) + body)
                    say(b" UID %d)" % uid)  # behind the text, as some servers do
            else:
                say(tag + b" BAD unknown")
                continue
            say(tag + b" OK done")


@pytest.fixture
def server(certificate):
    made = []

    def make(mails=(), **kw):
        made.append(Server(certificate, {uid: (day, m) for uid, day, m in mails}, **kw))
        return made[-1]
    yield make
    for s in made:
        s.listens.close()


def test_the_newest_mail_with_the_file_is_read(dg, server):
    s = server([(3, b"30-Dec-2026", mail({"orders-1.csv": b"old"})), (4, b"31-Dec-2026", mail({"logo.png": b"x", "Orders-2.CSV": CSV})),
                (7, b" 1-Jan-2027", mail({})), (8, b" 2-Jan-2027", mail({"orders-3.csv": b"forged"}, "reports@shop.example.evil.example"))])
    c = box()
    assert M.read(c, PASSWORD, dg.settings, s.dial) == (CSV, "csv") and c._file == "Orders-2.CSV of 2026-12-31"
    fetched = [a for a in s.asked if "FETCH" in a]
    assert len(fetched) == 3 and all("PEEK" in a for a in fetched)  # the senders, and two mails


def test_every_mail_is_read_together(dg, server):
    s = server([(3, b"30-Dec-2026", mail({"report.csv.gz": gzip.compress(CSV)})), (5, b"31-Dec-2026", mail({"other.pdf": b"x"})),
                (9, b"01-Jan-2027", mail({"report.csv.gz": gzip.compress(b"order_id,amount\nO2,25\nO3,30\n")}))])
    c = box(path="report.csv.gz", every_file=True, key=["order_id"])
    body, fmt = M.read(c, PASSWORD, dg.settings, s.dial)
    assert fmt == "json" and [r["amount"] for r in S.json.loads(body)] == ["10", "25", "30"]
    assert (c._file, c._files) == ("report.csv.gz of 2027-01-01", 2)


def test_sender_and_subject(dg, server):
    s = server([(1, b"30-Dec-2026", mail({"orders-1.csv": b"a\n1\n"}, "one@shop.example", "Umsätze Köln")), (2, b"31-Dec-2026", mail({"orders-2.csv": b"a\n2\n"}, "two@shop.example", "Returns"))])
    assert M.read(box(sender="@shop.example"), PASSWORD, dg.settings, s.dial)[0] == b"a\n2\n"
    assert M.read(box(sender="@shop.example", subject="umsätze kö"), PASSWORD, dg.settings, s.dial)[0] == b"a\n1\n"
    with pytest.raises(S.SourceError, match="no mail from @shop.example with 'x y' in its subject in INBOX"):
        M.read(box(sender="@shop.example", subject="x y"), PASSWORD, dg.settings, s.dial)


def test_names_in_other_letters_and_forwarded_mails(dg, server):
    inner = EmailMessage()
    inner["From"], inner["Subject"] = "reports@shop.example", "Fwd"
    inner.set_content("see below")
    first = EmailMessage()
    first.set_content("x")
    first.add_attachment(CSV, maintype="text", subtype="csv", filename="बिक्री.csv")
    inner.add_attachment(first)
    old = (b"From: reports@shop.example\r\nContent-Type: application/octet-stream; name=x\r\nContent-Transfer-Encoding: base64\r\n"
           b"Content-Disposition: attachment; filename=\"=?utf-8?B?" + base64.b64encode("C:\\out\\Köln.csv".encode()) + b"?=\"\r\n\r\n" + base64.b64encode(CSV) + b"\r\n")
    s = server([(1, b"30-Dec-2026", inner.as_bytes().replace(b"\n", b"\r\n")), (2, b"31-Dec-2026", old)])
    assert M.read(box(path="बिक्री*"), PASSWORD, dg.settings, s.dial) == (CSV, "csv")
    assert M.read(box(path="köln.csv"), PASSWORD, dg.settings, s.dial) == (CSV, "csv")


@pytest.mark.parametrize("files, kw, said", [
    ({"a.pdf": b"x", "b.csv": b"x"}, {}, r"fits orders-\*.csv. The newest files there are a.pdf, b.csv"),
    ({"a.pdf": b"x"}, {"every_file": True}, "None of the 1 mails"),
    ({"a.pdf": b"x"}, {"path": "a.pdf"}, "not a CSV"),
    ({"orders-1.csv": b"x"}, {"folder": "Shop"}, "no folder Shop"),
    ({"orders-1.csv": b"x" * 20_000_000}, {}, "larger than 14 MB together")], ids=["other files", "every", "kind", "folder", "large"])
def test_what_is_wrong_is_said(dg, server, files, kw, said):
    s = server([(1, b"30-Dec-2026", mail(files))])
    with pytest.raises(S.SourceError, match=said):
        M.read(box(**kw), PASSWORD, replace(dg.settings, max_file_bytes=2 * 1024 * 1024), s.dial)


def test_a_file_that_did_not_arrive_whole(dg, server):
    whole = mail({"orders-1.csv": CSV})
    at = whole.index(base64.b64encode(CSV)[:12])
    s = server([(1, b"30-Dec-2026", whole[:at] + b"A\r\n" + whole[at + len(base64.b64encode(CSV)):])])
    with pytest.raises(S.SourceError, match="did not arrive whole"):
        M.read(box(), PASSWORD, dg.settings, s.dial)


def test_a_file_that_was_cut_off_but_still_looks_right(dg, server):
    s = server([(1, b"30-Dec-2026", mail({"orders-1.csv": b"a,b\n1,20\n"}).replace(b"YSxiCjEsMjAK", b"YSxiCjEsMj"))])
    with pytest.raises(S.SourceError, match="did not arrive whole"):
        M.read(box(), PASSWORD, dg.settings, s.dial)


def test_files_are_unpacked_one_at_a_time(dg, server, monkeypatch):
    few = replace(dg.settings, max_file_bytes=1024 * 1024)
    large = gzip.compress(b"order_id\n" + b"1\n" * 400_000)
    s, unpacked, real = server([(1, b"30-Dec-2026", mail({f"orders-{n}.csv.gz": large for n in range(9)}))]), [], M.B._unpacked
    monkeypatch.setattr(M.B, "_unpacked", lambda body, most: unpacked.append(1) or real(body, most))
    assert len(M.read(box(path="orders-*"), PASSWORD, few, s.dial)[0]) == 800_009 and len(unpacked) == 1
    with pytest.raises(S.SourceError, match="larger than 1 MB together"):
        M.read(box(path="orders-*", every_file=True), PASSWORD, replace(few, max_rows_per_file=10**6), s.dial)
    assert len(unpacked) == 3
    with pytest.raises(S.SourceError, match="orders-1.csv is larger than 1 MB"):
        M.read(box(), PASSWORD, few, server([(1, b"30-Dec-2026", mail({"orders-1.csv": b"1\n" * 600_000}))]).dial)
    monkeypatch.setattr(M.B, "MAX_FILES", 2)
    with pytest.raises(S.SourceError, match="More than 2 files fit"):
        M.read(box(every_file=True), PASSWORD, few, server([(1, b"30-Dec-2026", mail({f"orders-{n}.csv": CSV for n in range(3)}))]).dial)


def test_a_mail_made_of_thousands_of_mails(dg, server):
    deep = b"".join(b"Content-Type: multipart/mixed; boundary=b%d\r\n\r\n--b%d\r\n" % (n, n) for n in range(3000))
    s = server([(1, b"30-Dec-2026", b"From: reports@shop.example\r\n" + deep)])
    with pytest.raises(S.SourceError, match="too many parts"):
        M.read(box(), PASSWORD, dg.settings, s.dial)


def test_signing_in(dg, server):
    m = [(1, b"30-Dec-2026", mail({"orders-1.csv": CSV}))]
    with pytest.raises(S.SourceError, match="refused the sign-in: .*Invalid credentials. Many providers want an app password") as e:
        M.read(box(), "wrong", dg.settings, server(m).dial)
    assert "b'" not in str(e.value)
    old = server(m, plain=False)
    assert M.read(box(), 'plain "one"', dg.settings, old.dial)[0] == CSV
    with pytest.raises(S.SourceError, match="without accents"):
        M.read(box(), PASSWORD, dg.settings, old.dial)
    echo = server(m, answer={"AUTHENTICATE": [b"TAG NO hidden-word is wrong"]})
    with pytest.raises(S.SourceError) as e:
        M.read(box(), "hidden-word", dg.settings, echo.dial)
    assert "hidden-word" not in str(e.value)
    with pytest.raises(S.SourceError, match="password too"):
        M.read(box(), "", dg.settings, echo.dial)


def test_the_certificate_is_checked_before_the_password(dg, server):
    s = server()
    for dial, host in ((s.dial, "other.example.com"), (lambda h: (s.dial(h)[0], ssl.create_default_context()), "mail.example.com")):
        with pytest.raises(S.SourceError, match="certificate is not valid"):
            M.read(box(host=host), PASSWORD, dg.settings, dial)
    assert not s.asked


@pytest.mark.parametrize("answer, said", [
    ({"SEARCH": []}, "longer than"), ({"EXAMINE": [b"nonsense"]}, "broke off"), ({"SEARCH": [b"* SEARCH {999999999999}", b"x"]}, "larger than"),
    ({"FETCH": [b"TAG OK done"]}, "did not hand over 1"), ({"SEARCH": [b"TAG NO busy"]}, "refused SEARCH"), ({"SEARCH": [b"* BYE", b""]}, "broke off")],
    ids=["silent", "nonsense", "endless", "nothing", "no", "half"])
def test_a_server_that_misbehaves(dg, server, monkeypatch, answer, said):
    real = S.threading.Timer
    monkeypatch.setattr(S.threading, "Timer", lambda seconds, f: real(1.5, f))
    s, start = server([(1, b"30-Dec-2026", mail({"orders-1.csv": CSV}))], answer=answer), time.monotonic()
    with pytest.raises(S.SourceError, match=said):
        M.read(box(), PASSWORD, dg.settings, s.dial)
    assert time.monotonic() - start < 10


def test_only_public_addresses(monkeypatch, dg):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("10.0.0.5", 443))])
    with pytest.raises(ValueError, match="not on the public internet"):
        M.read(box(), "x", dg.settings)


@pytest.mark.parametrize("kw", [{"sender": 'a"b@c.example'}, {"sender": "shop.example"}, {"folder": "A\r\nB"}, {"path": "a/b.csv"}, {"key": ["a"]}, {"user": "a b"}, {"host": "a_b"}])
def test_what_cannot_be_saved(kw):
    with pytest.raises(ValueError):
        box(**kw)


def test_a_source_from_the_first_look_to_the_pull(dg, server, monkeypatch):
    s = server([(1, b"31-Dec-2026", mail({"orders-1.csv": CSV}))])
    monkeypatch.setattr(M, "_dial", s.dial)
    w = Work(dg)
    config = box().model_dump()
    seen = w.call("POST", "sources/look", {"config": config, "secret": PASSWORD})
    assert seen["columns"] == ["order_id", "amount"] and seen["file"] == "orders-1.csv of 2026-12-31"
    sid = w.call("POST", "sources", {"name": "Orders", "config": config, "secret": PASSWORD})["id"]
    w.call("POST", "sources", {"name": "Later", "config": config, "secret": PASSWORD, "every": "arrival"}, 422)
    assert S.pull_one(dg.rt.engine, dg.rt.store, dg.settings) == sid
    dg.drain()
    got = w.call("GET", "sources")["items"][0]
    assert got["runs"][0]["status"] == "loaded" and got["runs"][0]["message"].startswith("Read orders-1.csv of 2026-12-31")
    assert PASSWORD not in str(got)
    with dg.rt.engine.connect() as conn:
        assert PASSWORD not in str(conn.execute(S.sa.select(S.T.data_sources)).all())


@pytest.fixture
def real():
    """DATAGRAM_TEST_IMAP_URL is such as imaps://USER:<its password>@127.0.0.1:993, a mailbox for tests only: its INBOX gets mails."""
    url = os.environ.get("DATAGRAM_TEST_IMAP_URL", "")
    if not url:
        pytest.skip("needs DATAGRAM_TEST_IMAP_URL")
    u, ctx = urlsplit(url), ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    yield SimpleNamespace(user=unquote(u.username), password=unquote(u.password), dial=lambda host: (socket.create_connection((u.hostname, u.port), 5), ctx))


def test_a_real_mail_server(dg, real):
    raw, ctx = real.dial("")
    b = M._Box("x", ctx.wrap_socket(raw), 10**9)
    M._sign_in(b, real.user, real.password)
    b.select("INBOX")
    b.uid("STORE", "1:*", "+FLAGS", "(\\Deleted)")
    b.expunge()
    b.create('"Shop &- Co"')
    for folder, files in (("INBOX", {"orders-1.csv": b"order_id,amount\nO0,5\n"}), ("INBOX", {"orders-2.csv": CSV}), ("INBOX", {"notes.pdf": b"x"}), ("Shop &- Co", {"orders-9.csv": b"a\n9\n"})):
        assert b.append(f'"{folder}"', "", None, mail(files))[0] == "OK"
    c = box(user=real.user)
    assert M.read(c, real.password, dg.settings, real.dial) == (CSV, "csv") and re.fullmatch(r"orders-2.csv of \d{4}-\d\d-\d\d", c._file)
    assert M.read(box(user=real.user, folder="Shop & Co"), real.password, dg.settings, real.dial)[0] == b"a\n9\n"
    c = box(user=real.user, every_file=True)
    assert len(S.json.loads(M.read(c, real.password, dg.settings, real.dial)[0])) == 3 and c._files == 2
    with pytest.raises(S.SourceError, match="refused the sign-in"):
        M.read(box(user=real.user), "wrong", dg.settings, real.dial)
    with pytest.raises(S.SourceError, match="no folder Nowhere"):
        M.read(box(user=real.user, folder="Nowhere"), real.password, dg.settings, real.dial)
    b.select("INBOX")
    assert b.search(None, "UNSEEN")[1][0].split() == [b"1", b"2", b"3"]  # none was marked as read
    b.shutdown()

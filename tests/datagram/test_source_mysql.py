"""Scheduled pulls from MySQL and MariaDB, read from a real server."""
from __future__ import annotations

import os
import socket
import ssl
import struct
import threading
from urllib.parse import urlsplit

import pymysql
import pytest
from pymysql.constants import CLIENT

from dragdata.datagram import mysql as M
from dragdata.datagram import source_reading as R
from dragdata.datagram import sources as S

from .test_source_reading import Erp
from .test_sources import Work


@pytest.fixture
def server(monkeypatch):
    """A database of its own for each test process, on the server that DATAGRAM_TEST_MYSQL_URL names (mysql://root@127.0.0.1:3306)."""
    url = os.environ.get("DATAGRAM_TEST_MYSQL_URL", "")
    if not url:
        pytest.skip("needs DATAGRAM_TEST_MYSQL_URL")
    u, name = urlsplit(url), f"erp_{os.environ.get('PYTEST_XDIST_WORKER', 'one')}"
    monkeypatch.setattr(M, "resolve", lambda host: u.hostname)

    class Server:
        port, database, user, password = u.port, name, u.username, u.password or ""

        def config(self, **kw):
            return {"kind": "mysql", "host": "db.example.com", "port": self.port, "database": name, "user": self.user, **kw}

        def of(self, **kw):
            return S.MySQL.model_validate(self.config(**kw))

        def execute(self, text):
            with conn.cursor() as cur:
                for one in filter(str.strip, text.split(";")):
                    cur.execute(one)
                return cur.fetchall()
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    conn = pymysql.connect(host=u.hostname, port=u.port, user=u.username, password=u.password or "", autocommit=True, ssl=ctx)
    out = Server()
    out.execute(f"DROP DATABASE IF EXISTS {name}; CREATE DATABASE {name} CHARACTER SET utf8mb4; USE {name}; SET time_zone = '+00:00'; SET sql_mode = ''")
    out.unchecked = ctx
    yield out
    out.execute(f"DROP DATABASE {name}")
    conn.close()


@pytest.fixture
def erp(server, monkeypatch):
    """The certificate of a test server is its own, so only the tests about certificates look at it."""
    monkeypatch.setattr(M, "_context", lambda c: server.unchecked)
    server.execute("""CREATE TABLE `Open Invoices` (id int, `Customer ID` varchar(40), paid boolean, due timestamp NULL, note text);
        INSERT INTO `Open Invoices` VALUES (2, 'C,1', true, '2026-12-01 00:00:00', NULL), (1, 'C"2', false, NULL, 'a
b')""")
    return server


def _read(c, server, rows=10, size=10_000):
    return M.read(c, server.password, rows, size)


def test_rows_become_a_stable_csv(erp):
    assert M.tables(erp.of(), erp.password) == [{"schema": erp.database, "table": "Open Invoices"}]
    c = erp.of(table="Open Invoices")
    body = S.as_csv(*_read(c, erp))
    assert body.decode() == 'id,Customer ID,paid,due,note\n1,"C""2",0,,"a\nb"\n2,"C,1",1,2026-12-01 00:00:00,\n'
    assert _read(erp.of(table="Open Invoices", columns=["paid", "id"]), erp)[0] == ["id", "paid"]


def test_a_new_row_does_not_move_the_others(dg):
    """MySQL has no order of its own either, so a row stays where the last file had it."""
    w = Work(dg)
    sid = w.add(config={"kind": "mysql", "host": "db.example.com", "database": "erp", "user": "reader", "table": "inv"})
    w.pull(b"id,n\nb,1\nc,2\n")
    w.again(sid, b"id,n\na,0\nb,1\nc,2\n")
    with dg.rt.engine.connect() as conn:
        file = S.in_use(conn, {"id": sid, "workspace_id": w.ws}, "Invoices.csv")
    assert dg.rt.store.read(file.storage_key, 1000) == b"id,n\nb,1\nc,2\na,0\n"


def test_every_kind_of_value_is_text(erp):
    erp.execute("""CREATE TABLE kinds (big bigint unsigned, money decimal(30,4), f double, d date, dt datetime(6), t time, y year, j json, b varbinary(9), bits bit(9),
            word enum('yes','no'), text_ varchar(90), `a``b %s` int, p point);
        INSERT INTO kinds VALUES (18446744073709551615, 12345678901234567890.1000, 0.5, '0000-00-00', '2026-12-30 10:11:12.000500', '10:00', 2026,
            '{"a": 1}', X'00FF', 257, 'no', 'नमस्ते 🙂', 7, ST_GeomFromText('POINT(1 2)'))""")
    names, rows = _read(erp.of(table="kinds"), erp)
    got = dict(zip(names, rows[0]))
    assert got.pop("j").replace(" ", "") == '{"a":1}'
    assert got == {"big": "18446744073709551615", "money": "12345678901234567890.1000", "f": "0.5", "d": "", "dt": "2026-12-30 10:11:12.000500", "t": "10:00:00",
                   "y": "2026", "b": "00FF", "bits": "257", "word": "no", "text_": "नमस्ते 🙂", "a`b %s": "7", "p": "POINT(1 2)"}


@pytest.mark.parametrize("kw, rows, size, why", [
    ({"table": "Open Invoices"}, 1, 10_000, "more than 1 rows"), ({"table": "Open Invoices"}, 10, 20, "larger than"),
    ({"table": "nope"}, 10, 1000, "There is no table or view nope"), ({"table": "Open Invoices", "columns": ["x"]}, 10, 1000, "no column 'x'"),
    ({"table": "x` WHERE 1; DROP TABLE `Open Invoices"}, 10, 1000, "There is no table"), ({"table": "x' OR '1'='1"}, 10, 1000, "There is no table")])
def test_limits(erp, kw, rows, size, why):
    with pytest.raises(S.SourceError, match=why):
        _read(erp.of(**kw), erp, rows, size)
    assert erp.execute("SELECT count(*) FROM `Open Invoices`") == ((2,),)


def test_a_view_cannot_change_anything(erp):
    erp.execute("SET GLOBAL log_bin_trust_function_creators = 1")
    with pymysql.connect(host=M.resolve(""), port=erp.port, user=erp.user, password=erp.password, database=erp.database, ssl=erp.unchecked) as own, own.cursor() as cur:
        cur.execute("CREATE FUNCTION spoil() RETURNS int BEGIN DELETE FROM `Open Invoices`; RETURN 1; END")
        cur.execute("CREATE VIEW trap AS SELECT spoil() AS n")
    with pytest.raises(S.SourceError, match="READ ONLY|no table or view trap"):  # some versions do not even list it
        _read(erp.of(table="trap"), erp)
    for change in ("SELECT spoil()", "DELETE FROM `Open Invoices`"):
        with pytest.raises(S.SourceError, match="READ ONLY"), M._reading(erp.of(), erp.password) as conn:
            M.ask(conn, change)
    assert erp.execute("SELECT count(*) FROM `Open Invoices`") == ((2,),)


def test_a_huge_value_and_a_server_that_stops_answering(erp, monkeypatch):
    erp.execute(f"INSERT INTO `Open Invoices` VALUES (3, 'C3', true, NULL, REPEAT('x', {S.MAX_CELL + 1}))")
    with pytest.raises(S.SourceError, match="note holds a value longer than 20,000"):
        _read(erp.of(table="Open Invoices"), erp, size=10**7)
    monkeypatch.setattr(S, "MAX_SECONDS", 1)
    with pytest.raises(S.SourceError, match="longer than|refused: .*(interrupted|exceeded)"), M._reading(erp.of(), erp.password) as conn:
        M.ask(conn, "SELECT SLEEP(20)")
        M.ask(conn, "SELECT SLEEP(20)")


def test_only_a_server_with_a_valid_certificate_gets_the_password(server):
    with pytest.raises(S.SourceError, match="certificate is not valid"):
        M.tables(server.of(), server.password)
    with pytest.raises(S.SourceError, match="CA certificate cannot be read"):
        M.tables(server.of(ca_certificate="PEM"), server.password)


def test_a_server_without_tls_gets_no_name_and_no_password(monkeypatch):
    """Anyone on the way can take the offer of TLS out of the greeting, which nothing protects."""
    monkeypatch.setattr(M, "resolve", lambda host: "127.0.0.1")
    heard: list[bytes] = []
    with socket.create_server(("127.0.0.1", 0)) as door:
        def greet():
            line, _ = door.accept()
            with line:
                can = CLIENT.CAPABILITIES & ~CLIENT.SSL | CLIENT.PLUGIN_AUTH
                hello = b"\x0a8.4.0\0" + struct.pack("<I", 1) + b"12345678\0" + struct.pack("<HBHH", can & 0xFFFF, 45, 2, can >> 16) + b"\x15" + bytes(10) \
                    + b"123456789012\0mysql_native_password\0"
                line.sendall(struct.pack("<I", len(hello)) + hello)
                line.settimeout(10)
                heard.append(line.recv(1000))
        t = threading.Thread(target=greet, daemon=True)
        t.start()
        c = S.MySQL.model_validate({"kind": "mysql", "host": "db.example.com", "port": door.getsockname()[1], "database": "erp", "user": "reader"})
        with pytest.raises(S.SourceError, match="SSL is required but the server doesn't support it"):
            M.tables(c, "secret")
        t.join(10)
    assert heard == [b""]


def test_the_certificate_of_the_customer(server, monkeypatch):
    path = os.environ.get("DATAGRAM_TEST_MYSQL_CA", "")
    if not path:
        pytest.skip("needs DATAGRAM_TEST_MYSQL_CA, for a server with a certificate for db.example.com")
    with open(path) as f:
        ca = f.read()
    server.execute("CREATE TABLE t (id int)")
    c = server.of(ca_certificate=ca)
    with M._reading(c, server.password) as conn:
        assert M.ask(conn, "SHOW STATUS LIKE 'Ssl_cipher'")[0][1]
    assert M.tables(c, server.password) == [{"schema": server.database, "table": "t"}]
    with pytest.raises(S.SourceError, match="certificate is not valid: Hostname mismatch"):
        M.tables(server.of(host="other.example.com", ca_certificate=ca), server.password)


def test_a_wrong_password_and_a_private_address(erp, monkeypatch, dg):
    with pytest.raises(S.SourceError, match="Could not connect: Access denied"):
        M.tables(erp.of(user="nobody_here"), "wrong")
    monkeypatch.undo()
    w = Work(dg)
    monkeypatch.setattr("socket.getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("10.0.0.8", 443))])
    assert "public internet" in w.call("POST", "sources/look", {"config": erp.config()}, 422)["detail"]


# --------------------------------------------------------------------------- pulls
class Shop(Erp):
    """The table of ``Erp`` on this server."""

    def __init__(self, dg, db, monkeypatch):
        Work.__init__(self, dg)
        self.db, self.read = db, []
        rows = ", ".join(f"('I{n}', 'C{n % 3}', {n}, 'open', UTC_TIMESTAMP() - INTERVAL 30 DAY, {n})" for n in range(1, 41))
        db.execute(f"""CREATE TABLE inv (invoice_id varchar(9), customer_id varchar(9), amount decimal(12, 2), status text, changed datetime(6), seq bigint unsigned);
            INSERT INTO inv VALUES {rows}""")
        self.sid = self.add(config=db.config(table="inv", columns=["invoice_id", "customer_id", "amount", "status"]))
        real = R.read_changes

        def spy(c, password, settings, reading, since):
            got = real(c, db.password, settings, reading, since)
            self.read.append(None if since is None else len(got.rows))
            return got
        monkeypatch.setattr(R, "read_changes", spy)


@pytest.fixture
def e(dg, erp, monkeypatch):
    real = M._reading
    monkeypatch.setattr(M, "_reading", lambda c, password: real(c, erp.password))  # the tests' sources all have the same made-up one
    return Shop(dg, erp, monkeypatch)


def test_a_pull_and_what_the_owner_sees_before(e):
    seen = e.call("POST", "sources/look", {"config": e.db.config(), "secret": "x"})
    assert [t["table"] for t in seen["tables"]] == ["inv", "Open Invoices"] or [t["table"] for t in seen["tables"]] == ["Open Invoices", "inv"]
    seen = e.call("POST", "sources/look", {"config": e.db.config(table="inv"), "secret": "x"})
    assert seen["columns"] == ["invoice_id", "customer_id", "amount", "status", "changed", "seq"] and len(seen["rows"]) == 5
    run = e.now()
    assert (run["status"], run["rows"]) == ("loaded", 40) and {"i7", "c1"} <= e.keys()
    e.call("POST", "sources", {"name": "No table", "config": e.db.config(), "secret": "x"}, 422)
    shown = e.source(e.sid)["config"]
    assert shown["kind"] == "mysql" and shown["table"] == "inv"


@pytest.mark.parametrize("by", ["changed", "seq"])
def test_changed_new_and_deleted_rows(e, by):
    seen = e.call("POST", f"sources/{e.sid}/reading/preview", {})
    assert seen["changed_by"] == ["amount", "changed", "seq"] and seen["keys"] == ["invoice_id", "amount"]
    assert {c["name"]: c["kind"] for c in seen["columns"]}["amount"] == "number"
    e.db.execute("UPDATE inv SET seq = 18446744073709550000 + seq")  # more than a floating number keeps apart
    assert e.save(changed_by=by)["rows"] == 40 and e.read == [None]
    late = "changed = UTC_TIMESTAMP(6), seq = 18446744073709551600"
    e.db.execute(f"UPDATE inv SET amount = 999, {late} WHERE invoice_id = 'I7'; INSERT INTO inv VALUES ('I41', 'C9', 41, 'open', UTC_TIMESTAMP(), "
                 f"18446744073709551601); DELETE FROM inv WHERE invoice_id = 'I1'")
    e.now()
    e.db.execute(f"UPDATE inv SET status = 'paid', {late} WHERE invoice_id = 'I8'; DELETE FROM inv WHERE invoice_id = 'I2'")
    run = e.now()
    assert e.read == [3] and run["rows"] == 39
    assert run["message"] == "Read 3 rows that may have changed, of 39. 1 row is no longer in the source"
    file = e.file()
    assert file["I7"]["amount"] == "999.00" and file["I8"]["status"] == "paid" and "I41" in file and not {"I1", "I2"} & file.keys()
    assert e.now()["status"] == "unchanged"


def test_a_date_in_the_future_or_none_at_all(e):
    e.db.execute("UPDATE inv SET changed = UTC_TIMESTAMP() + INTERVAL 5 YEAR WHERE invoice_id = 'I1'")
    e.save()
    e.db.execute("UPDATE inv SET amount = 5, changed = UTC_TIMESTAMP() WHERE invoice_id = 'I2'")
    e.now()
    assert e.file()["I2"]["amount"] == "5.00" and e.read == [2]
    e.db.execute("UPDATE inv SET changed = NULL")
    e.now()
    assert e.now()["status"] == "unchanged" and e.read == [40]  # nothing says what changed, so all are read


@pytest.mark.parametrize("kind", ["date", "datetime(6)", "timestamp NULL"])
def test_days_that_are_none_are_no_mark(e, kind):
    """MySQL cannot count back from 0000-00-00, so nothing would ever be newer than it."""
    e.db.execute(f"ALTER TABLE inv DROP changed; ALTER TABLE inv ADD changed {kind}; UPDATE inv SET changed = 0")
    e.save()
    e.db.execute("UPDATE inv SET amount = 5, changed = UTC_TIMESTAMP() - INTERVAL 2 DAY WHERE invoice_id = 'I2'")
    e.now()
    assert e.read == [None] and e.file()["I2"]["amount"] == "5.00"
    e.db.execute("UPDATE inv SET amount = 6, changed = UTC_TIMESTAMP() - INTERVAL 1 DAY WHERE invoice_id = 'I3'")
    e.now()
    assert e.read == [2] and e.file()["I3"]["amount"] == "6.00"  # now there is one
    e.db.execute("UPDATE inv SET amount = 7, changed = 0")
    e.now()
    assert e.read == [0, None] and e.file()["I4"]["amount"] == "7.00"  # and now none again
    e.db.execute("UPDATE inv SET amount = 8, changed = UTC_TIMESTAMP() - INTERVAL 9 DAY WHERE invoice_id = 'I5'")
    e.now()
    assert e.read == [None] and e.file()["I5"]["amount"] == "8.00"


def test_the_longest_name_of_a_column_can_say_what_changed(e):
    name = "c" * 64
    e.db.execute(f"ALTER TABLE inv ADD {name} datetime(6) DEFAULT '2026-01-01'")
    assert e.save(changed_by=name)["rows"] == 40

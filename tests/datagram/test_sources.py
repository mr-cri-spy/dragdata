"""Scheduled pulls: read only, from public addresses, and never replacing good data with a bad pull."""
from __future__ import annotations

import http.client
import io
import os
import threading
from datetime import timedelta

import psycopg
import pytest
import sqlalchemy as sa

from dragdata.datagram import actions, modelling
from dragdata.datagram import db as T
from dragdata.datagram import sources as S

from .conftest import H

V1 = b"invoice_id,customer_id,amount\nI1,C1,10\nI2,C1,20\nI3,C2,30\n"
V2 = b"invoice_id,customer_id,amount\nI1,C2,10\nI3,C2,30\n"
WEB = {"kind": "web", "url": "https://files.example.com/invoices.csv"}
SHEET = "https://docs.google.com/spreadsheets/d/1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgvE2upms"


@pytest.fixture
def w(dg):
    return Work(dg)


class Work:
    def __init__(self, dg):
        self.dg, self.ws = dg, dg.workspace()

    def call(self, method, path, body=None, expect=200, client=None):
        r = (client or self.dg.client).request(method, f"/api/dg/workspaces/{self.ws}/{path}", json=body, headers=H)
        assert r.status_code == expect, r.text
        return r.json()

    def add(self, name="Invoices", config=WEB, **kw):
        return self.call("POST", "sources", {"name": name, "config": config, "secret": "example-token", **kw})["id"]

    def pull(self, answer):
        """One due pull whose source answers with these bytes, or fails with this error."""
        def reader(config, secret, settings):
            assert secret == "example-token"
            if isinstance(answer, Exception):
                raise answer
            return answer, "csv"
        done = S.pull_one(self.dg.rt.engine, self.dg.rt.store, self.dg.settings, reader)
        self.dg.drain()
        return done

    def again(self, sid, answer, **kw):
        self.call("POST", f"sources/{sid}/pull", kw)
        assert self.pull(answer) == sid
        return self.last(sid)

    def source(self, sid):
        return next(s for s in self.call("GET", "sources")["items"] if s["id"] == sid)

    def last(self, sid):
        return self.source(sid)["runs"][0]

    def keys(self):
        return {n["key"] for n in self.call("GET", "graph")["nodes"]}


def _gems(n, more=0, name="csv-gem-{}"):
    return ("info,name,downloads\n" + "".join(f"A tool,{name.format(i)},{i * 10 + more}\n" for i in range(n))).encode()


def _told(w):
    with w.dg.rt.engine.connect() as conn:
        found = conn.execute(sa.select(T.datasets.c.quality).where(T.datasets.c.workspace_id == w.ws)).scalars().all()
    return {q["code"] for one in found for q in one or []}


def test_rows_without_an_id_are_followed_by_a_technical_name(w):
    """As a registry of packages answers. The records stay the same ones when a number in them changes."""
    sid = w.add(name="Gems")
    w.pull(_gems(20))
    first = {n["id"]: n["key"] for n in w.call("GET", "graph")["nodes"]}
    assert "csv-gem-3" in first.values() and len(first) == 20
    assert w.again(sid, _gems(21, more=1))["status"] == "loaded"
    now = {n["id"]: n["key"] for n in w.call("GET", "graph")["nodes"]}
    assert first.items() <= now.items() and len(now) == 21
    assert "NO_KEY" not in _told(w)


@pytest.mark.parametrize("rows", [_gems(19), _gems(20, name="Asha Rao {}"), _gems(20) + b"Another,csv-gem-3,5\n"])
def test_other_names_are_no_key_and_a_pull_without_one_says_so(w, rows):
    w.add(name="Gems")
    w.pull(rows)
    assert not w.keys() & {"csv-gem-3", "asha rao 3", "Asha Rao 3"}
    assert "NO_KEY" in _told(w)


def test_a_technical_name_goes_on_identifying_a_shorter_table(w):
    """Below the number that is enough to see it at first, so that nobody becomes a new record."""
    sid = w.add(name="Gems")
    w.pull(_gems(20))
    first = {n["id"]: n["key"] for n in w.call("GET", "graph")["nodes"]}
    assert w.again(sid, _gems(14, more=1))["status"] == "loaded"
    now = {n["id"]: n["key"] for n in w.call("GET", "graph")["nodes"]}
    assert len(now) == 14 and now.items() <= first.items()
    assert w.again(sid, _gems(14, more=1) + b"Another,CSV-gem-1,5\n")["status"] == "loaded"
    assert not w.keys() & {"csv-gem-1"} and "NO_KEY" in _told(w)


def test_names_that_differ_only_in_capitals_are_no_key(w):
    w.add(name="Gems")
    w.pull(_gems(20) + b"Another,CSV-gem-3,5\n")
    assert "csv-gem-3" not in w.keys() and len(w.keys()) == 21


def test_a_column_that_is_hidden_from_some_becomes_no_key(w):
    """Everyone sees a key. Below 20 rows it was a property, and an owner limited it."""
    sid = w.add(name="Gems")
    def slugs(n):
        return _gems(n).replace(b"name", b"slug", 1)
    w.pull(slugs(19))
    t = _type_of(w, "Gem")
    w.call("PATCH", f"ontology/types/{t['id']}", {"title_property": "info"})
    w.call("PUT", f"ontology/types/{t['id']}/visibility", {"property": "slug", "visible_to": "owner"})
    assert w.again(sid, slugs(25))["status"] == "loaded"
    assert len(w.keys()) == 25 and all(k.startswith("row:") for k in w.keys())
    assert _type_of(w, "Gem")["key_property"] is None


def _type_of(w, name):
    return next(t for t in w.call("GET", "ontology")["object_types"] if t["name"] == name)


def _people(n, more=0, extra=b""):
    return b"team,desk,full,points\n" + b"".join(f"North,Desk {i},Asha Rao {i},{i * 10 + more}\n".encode() for i in range(n)) + extra


def test_a_person_says_what_identifies_the_rows(w):
    """The file is read again, and from then on a row that changes stays the same record."""
    sid = w.add(name="Guests")
    w.pull(_people(5))
    t = _type_of(w, "Guest")
    assert t["key_property"] is None and "NO_KEY" in _told(w)
    done = w.call("PATCH", f"ontology/types/{t['id']}", {"key_property": "desk"})
    assert [f["name"] for f in done["files"]] == ["Guests.csv"]
    old = w.call("GET", "graph")["nodes"][0]["id"]  # goes in a moment, and what a person did to it would go with it
    assert "Choose Reprocess" in w.call("POST", f"objects/{old}/properties", {"property": "points", "value": 7}, 409)["detail"]
    w.call("POST", f"files/{done['files'][0]['id']}/reprocess")
    w.dg.drain()
    first = {n["id"]: n["key"] for n in w.call("GET", "graph")["nodes"]}
    assert len(first) == 5 and not any(k.startswith("row:") for k in first.values()) and "NO_KEY" not in _told(w)
    assert w.again(sid, _people(6, more=1))["status"] == "loaded"
    now = {n["id"]: n["key"] for n in w.call("GET", "graph")["nodes"]}
    assert first.items() <= now.items() and len(now) == 6 == _type_of(w, "Guest")["object_count"]
    assert "identified by its desk already" in w.call("PATCH", f"ontology/types/{t['id']}", {"key_property": "full"}, 409)["detail"]


@pytest.mark.parametrize("last", [b"North,Desk 1,Ravi,5\n", b"North,desk 1,Ravi,5\n", b"North,,Ravi,5\n"])
def test_what_does_not_identify_the_rows_is_refused(w, last):
    """Also one row among many, as its record would be lost."""
    w.add(name="Guests")
    w.pull(_people(60, extra=last))
    t = _type_of(w, "Guest")
    at = f"ontology/types/{t['id']}"
    assert "the same in several" in w.call("PATCH", at, {"key_property": "desk"}, 409)["detail"]
    w.call("PATCH", at, {"key_property": "shoe"}, 404)
    w.call("PUT", at + "/visibility", {"property": "full", "visible_to": "owner"})
    assert "Some people cannot see full" in w.call("PATCH", at, {"key_property": "full"}, 422)["detail"]
    w.call("PUT", at + "/visibility", {"property": "full", "visible_to": "viewer"})
    one = w.call("GET", "graph")["nodes"][0]["id"]
    w.call("POST", f"objects/{one}/properties", {"property": "points", "value": 7, "note": "counted again"})
    assert "changed, linked, merged or deleted 1 record of Guest by hand" in w.call("PATCH", at, {"key_property": "full"}, 409)["detail"]
    assert _type_of(w, "Guest")["key_property"] is None


@pytest.mark.parametrize("edit_first", [True, False])
def test_an_edit_and_the_choice_of_the_key_wait_for_each_other(w, edit_first):
    """Whichever is second sees what the first one did, on both databases."""
    w.add(name="Guests")
    w.pull(_people(5))
    t, one = _type_of(w, "Guest"), w.call("GET", "graph")["nodes"][0]["id"]
    with w.dg.rt.engine.connect() as conn:
        me = dict(conn.execute(sa.select(T.users)).mappings().first())
    steps = [lambda c: actions.set_property(c, w.ws, one, "points", 7, me["email"]), lambda c: modelling.choose_key(c, w.ws, t["id"], "desk", me)]
    first, then = steps if edit_first else reversed(steps)
    done, went = [], []

    def later():
        try:
            with w.dg.rt.engine.begin() as conn:
                then(conn)
        except actions.ActionError as exc:
            went.append(str(exc))
        done.append(1)
    thread = threading.Thread(target=later)
    with w.dg.rt.engine.begin() as conn:
        first(conn)
        thread.start()
        thread.join(1)
        assert not done
    thread.join(20)
    assert done and ("by hand" if edit_first else "Choose Reprocess") in went[0]
    assert _type_of(w, "Guest")["key_property"] == (None if edit_first else "desk")


# --------------------------------------------------------------------------- the schedule and the guards
def test_a_pull_is_a_file_and_the_next_one_replaces_it(w):
    sid = w.add()
    assert w.pull(V1) == sid and w.keys() == {"i1", "i2", "i3", "c1", "c2"}
    run = w.last(sid)
    assert (run["status"], run["rows"], run["columns"]) == ("loaded", 3, ["invoice_id", "customer_id", "amount"])
    assert w.pull(V1) is None  # not due before tomorrow
    assert w.again(sid, V1)["status"] == "unchanged"
    assert w.again(sid, V2)["status"] == "loaded" and w.keys() == {"i1", "i3", "c2"}
    files = w.call("GET", "files")["items"]
    assert [(f["filename"], f["status"]) for f in files] == [("Invoices.csv", "COMPLETED"), ("Invoices.csv", "SUPERSEDED")]
    assert w.again(sid, V1)["status"] == "loaded" and "i2" in w.keys()


@pytest.mark.parametrize("bad, why", [
    (b"invoice_id,customer_id,amount\n", "no rows"),
    (b"invoice_id,customer_id\nI1,C1\nI2,C1\nI3,C2\n", "The column amount is missing"),
    (b"invoice_id,customer_id,amount\nI1,C1,10\n", "The number of rows fell from 3 to 1")])
def test_a_suspicious_pull_is_held(w, bad, why):
    sid = w.add()
    w.pull(V1)
    before = w.keys()
    run = w.again(sid, bad)
    assert run["status"] == "held" and why in run["message"] and w.keys() == before
    accepted = w.again(sid, bad, accept_changes=True)
    if b"\nI" not in bad:
        assert accepted["status"] == "held"  # an empty answer never wipes the data
    else:
        assert accepted["status"] == "loaded"
        assert w.again(sid, b"invoice_id\nI1\n")["status"] == "held"  # the permission was for one pull


def test_failures_are_shown_and_stop_the_schedule(w):
    sid = w.add(every="hour")
    for _ in range(S.STOP_AFTER_FAILURES):
        with w.dg.rt.engine.begin() as conn:
            conn.execute(T.data_sources.update().values(next_run_at=T.now() - timedelta(seconds=1)))
        w.pull(S.SourceError("The address answered 500"))
    s = w.source(sid)
    assert s["stopped"] and s["every"] is None and s["next_run_at"] is None and s["runs"][0]["message"] == "The address answered 500"
    w.call("PATCH", f"sources/{sid}", {"every": "day"})
    assert not w.source(sid)["stopped"]
    assert w.again(sid, RuntimeError("secret detail"))["message"] == "Something went wrong (RuntimeError)"


def test_two_workers_do_not_run_the_same_pull(w):
    sid = w.add()

    def reader(config, secret, settings):
        assert S.pull_one(w.dg.rt.engine, w.dg.rt.store, w.dg.settings, reader) is None
        return V1, "csv"
    assert S.pull_one(w.dg.rt.engine, w.dg.rt.store, w.dg.settings, reader) == sid
    assert w.last(sid)["status"] == "loaded"
    w.call("POST", f"sources/{sid}/pull", {})  # before the first file was loaded into the graph
    S.pull_one(w.dg.rt.engine, w.dg.rt.store, w.dg.settings, lambda *a: (V2, "csv"))
    assert w.last(sid)["message"] == "The last pull is still being loaded"


def test_only_owners_and_the_secret_never_comes_back(w):
    sid = w.add(config={"kind": "postgres", "host": "db.example.com", "database": "erp", "user": "reader", "table": "invoices",
                        "ca_certificate": "PEM"})
    w.dg.new_user("ed@example.com")
    w.call("POST", "members", {"email": "ed@example.com", "role": "editor"})
    editor = w.dg.login("ed@example.com", client=type(w.dg.client)(w.dg.app))
    for method, path, body in (("GET", "sources", None), ("POST", "sources/look", {"config": WEB}),
                               ("POST", "sources", {"name": "x", "config": WEB}), ("POST", f"sources/{sid}/pull", {}),
                               ("PATCH", f"sources/{sid}", {"every": None}), ("DELETE", f"sources/{sid}", None)):
        w.call(method, path, body, 403, editor)
    shown = str(w.call("GET", "sources"))
    assert "s3cret" not in shown and "PEM" not in shown and "db.example.com" in shown
    with w.dg.rt.engine.connect() as conn:
        everything = str(conn.execute(sa.select(T.data_sources)).all()) + str(conn.execute(sa.select(T.audit_events)).all())
    assert "s3cret" not in everything
    w.call("DELETE", f"sources/{sid}")
    assert w.call("GET", "sources")["items"] == []


def test_names_and_other_workspaces(w):
    sid = w.add()
    assert "already" in w.call("POST", "sources", {"name": "invoices", "config": WEB}, 422)["detail"]
    w.call("POST", "sources", {"name": "../x", "config": WEB}, 422)
    w.call("POST", "sources", {"name": "x", "config": WEB, "secret": "a\r\nHost: b"}, 422)
    other = Work(w.dg)
    other.call("POST", f"sources/{sid}/pull", {}, 404)
    other.call("DELETE", f"sources/{sid}", None, 404)
    r = w.dg.client.delete(f"/api/dg/workspaces/{w.ws}", headers=H)
    assert r.status_code == 200 and w.pull(V1) is None
    with w.dg.rt.engine.connect() as conn:
        assert conn.execute(sa.select(T.data_sources)).first() is None


# --------------------------------------------------------------------------- files on the web
class Site:
    """Answers by host name, and records what was asked."""

    def __init__(self, **pages):
        self.pages, self.asked = {k.replace("_", "."): v for k, v in pages.items()}, []

    def __call__(self, host):
        site = self

        class C:
            sock = None

            def request(self, method, path, headers):
                site.asked.append((host, path, headers.get("authorization")))

            def getresponse(self):
                status, head, body = site.pages[host]
                raw = f"HTTP/1.1 {status} x\r\n" + "".join(f"{k}: {v}\r\n" for k, v in head.items()) + "\r\n"

                class Sock:
                    def makefile(self, mode):
                        return io.BytesIO(raw.encode() + body)
                r = http.client.HTTPResponse(Sock())
                r.begin()
                return r

            def close(self):
                pass
        return C()


def test_google_sheet_links_become_downloads():
    assert S.csv_link(SHEET + "/edit?usp=sharing#gid=42") == SHEET + "/export?format=csv&gid=42"
    assert S.csv_link(SHEET + "/edit") == SHEET + "/export?format=csv"
    assert S.csv_link(WEB["url"]) == WEB["url"]
    with pytest.raises(ValueError, match="https"):
        S.csv_link("http://files.example.com/x.csv")


def test_redirects_are_followed_without_the_token():
    site = Site(a_example_com=(307, {"location": "https://b.example.com/f?x=1"}, b""),
                b_example_com=(200, {"content-type": "text/csv; charset=utf-8", "content-length": len(V1)}, V1))
    assert S.fetch("https://a.example.com/s", "tok", 1000, site) == (V1, "csv")
    assert site.asked == [("a.example.com", "/s", "Bearer tok"), ("b.example.com", "/f?x=1", None)]


@pytest.mark.parametrize("answer, why", [
    ((302, {"location": "http://b.example.com/"}, b""), "https"),
    ((302, {"location": "https://accounts.google.com/signin"}, b""), "anyone with the link"),
    ((302, {"location": "/again"}, b""), "too many"),
    ((404, {}, b""), "answered 404"),
    ((200, {"content-type": "text/html"}, b"<html>"), "web page"),
    ((200, {"content-length": 5000}, V1), "before the whole file"),
    ((200, {}, b"x" * 2000), "larger than"),
    ((200, {"content-encoding": "gzip"}, V1), "compressed")])
def test_bad_answers(answer, why):
    with pytest.raises(ValueError, match=why):
        S.fetch("https://a.example.com/s", "", 1000, Site(a_example_com=answer))


@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.8", "169.254.169.254", "::1"])
def test_private_addresses_are_refused(w, monkeypatch, address):
    monkeypatch.setattr("socket.getaddrinfo", lambda *a, **k: [(2, 1, 6, "", (address, 443))])
    pg = {"kind": "postgres", "host": "db.example.com", "database": "erp", "user": "reader"}
    for config in (WEB, pg):
        assert "public internet" in w.call("POST", "sources/look", {"config": config}, 422)["detail"]


# --------------------------------------------------------------------------- PostgreSQL
@pytest.fixture
def erp(monkeypatch):
    url = os.environ.get("DATAGRAM_TEST_DATABASE_URL", "")
    if not url.startswith("postgres"):
        pytest.skip("needs DATAGRAM_TEST_DATABASE_URL")
    monkeypatch.setattr(S, "_connect", lambda c, password: psycopg.connect(url))
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("""DROP SCHEMA IF EXISTS erp CASCADE; CREATE SCHEMA erp;
            CREATE TABLE erp."Open Invoices" (id int, "Customer ID" text, paid boolean, due timestamptz, note text);
            INSERT INTO erp."Open Invoices" VALUES (2, 'C,1', true, '2026-12-01 05:30+05:30', NULL), (1, 'C"2', false, NULL, 'a
b');
            CREATE FUNCTION erp.spoil() RETURNS int LANGUAGE sql AS 'DELETE FROM erp."Open Invoices" RETURNING 1';
            CREATE VIEW erp.trap AS SELECT erp.spoil()""")
        yield conn
        conn.execute("DROP SCHEMA erp CASCADE")


def _pg(**kw):
    return S.Postgres(kind="postgres", host="db.example.com", database="erp", user="reader", schema="erp", **kw)


def test_postgres_rows_become_a_stable_csv(erp):
    assert {"schema": "erp", "table": "Open Invoices"} in S.tables(_pg(), "")
    c = _pg(table="Open Invoices")
    body = S.as_csv(*S.read_postgres(c, "", 10, 10_000))
    assert body.decode() == ('id,Customer ID,paid,due,note\n1,"C""2",false,,"a\nb"\n2,"C,1",true,2026-12-01 00:00:00+00,\n')
    erp.execute('UPDATE erp."Open Invoices" SET note = note WHERE id = 1')  # moves the row inside the table
    assert S.as_csv(*S.read_postgres(c, "", 10, 10_000)) == body
    assert S.read_postgres(_pg(table="Open Invoices", columns=["paid", "id"]), "", 10, 10_000)[0] == ["id", "paid"]


@pytest.mark.parametrize("kw, rows, size, why", [
    ({"table": "Open Invoices"}, 1, 10_000, "more than 1 rows"), ({"table": "Open Invoices"}, 10, 20, "larger than"),
    ({"table": "nope"}, 10, 1000, "does not exist"), ({"table": "Open Invoices", "columns": ["x"]}, 10, 1000, "no column 'x'"),
    ({"table": 'x"; DROP SCHEMA erp CASCADE; --'}, 10, 1000, "does not exist"),
    ({"table": "trap"}, 10, 1000, "read-only")])
def test_postgres_limits_and_read_only(erp, kw, rows, size, why):
    with pytest.raises(S.SourceError, match=why):
        S.read_postgres(_pg(**kw), "", rows, size)
    assert erp.execute('SELECT count(*) FROM erp."Open Invoices"').fetchone() == (2,)


def test_a_database_that_stops_answering_is_cut_off(erp, monkeypatch):
    monkeypatch.setattr(S, "MAX_SECONDS", 1)
    with pytest.raises(S.SourceError, match="longer than"), S._reading(_pg(), "") as conn:
        conn.execute("SELECT set_config('statement_timeout', '0', true)")
        conn.execute("SELECT pg_sleep(20)")

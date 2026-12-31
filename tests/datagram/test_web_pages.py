"""Pulls from a web API, read from a small server on this computer over real connections."""
from __future__ import annotations

import contextlib
import http.client
import json
import socket
import threading
import time
import urllib.parse
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from dragdata.datagram import sources as S
from dragdata.datagram import web_pages as W

from .test_sources import Work

ORDERS = [{"id": f"O{i}", "amount": i * 10, "customer": {"id": f"C{i % 2}", "city": "Pune"}} for i in range(1, 6)]
URL = "https://api.example.com/v1/orders"


class Site:
    """Answers with what ``page(query, headers)`` returns: rows, or (status, headers, body)."""

    def __init__(self, page):
        self.asked, self.bodies, self.connections = [], [], 0
        site = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def setup(self):
                super().setup()
                site.connections += 1

            def do_GET(self):
                u = urllib.parse.urlsplit(self.path)
                site.asked.append(self.path)
                got = page(dict(urllib.parse.parse_qsl(u.query)), self.headers)
                status, head, body = got if isinstance(got, tuple) else (200, {}, got)
                raw = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                for k, v in {"content-length": len(raw), **head}.items():
                    self.send_header(k, str(v))
                self.end_headers()
                self.wfile.write(raw)
                self.close_connection = "close" in head.get("x-then", "")

            def do_POST(self):
                site.bodies.append(self.rfile.read(int(self.headers["content-length"])).decode())
                self.do_GET()

            def log_message(self, *a):
                pass
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def open(self, host, address=None):
        assert host == "api.example.com"
        return http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)


@pytest.fixture
def site():
    made = []

    def make(page):
        made.append(Site(page))
        return made[-1]
    yield make
    for s in made:
        s.server.shutdown()
        s.server.server_close()


def api(**kw):
    return S.WebApi.model_validate({"kind": "api", "url": URL, **kw})


def ids(settings, c, site, secret=""):
    body, fmt = W.read(c, secret, settings, site.open)
    assert fmt == "json"
    return [r["id"] for r in json.loads(body)]


EVERY = ["O1", "O2", "O3", "O4", "O5"]


def by_two(q, name="page", start=1):
    n = (int(q.get(name, start)) - start) * (1 if name == "offset" else 2)
    return {"data": {"items": ORDERS[n:n + 2]}, "total": 5}


def after(rows, mark):
    n = next((i + 1 for i, r in enumerate(rows) if r["id"] == mark), 0)
    return rows[n:n + 2]


@pytest.mark.parametrize("how, page", [
    ({"pages": "page", "param": "page"}, lambda q, h: by_two(q)),
    ({"pages": "offset", "param": "offset"}, lambda q, h: by_two(q, "offset", 0)),
    ({"pages": "last", "param": "after", "next": "id"}, lambda q, h: {"data": after(ORDERS, q.get("after"))}),
    ({"pages": "cursor", "param": "cur", "next": "paging.next.after"},
     lambda q, h: {"results": (r := after(ORDERS, q.get("cur"))), "paging": {"next": {"after": r[-1]["id"]}} if r[-1]["id"] != "O5" else None}),
    ({"pages": "next", "next": "@odata.nextLink"},
     lambda q, h: {"value": (r := after(ORDERS, q.get("s"))), **({"@odata.nextLink": f"{URL}?s={r[-1]['id']}"} if r[-1]["id"] != "O5" else {})}),
    ({"pages": "link"}, lambda q, h: (200, {"link": f'<{URL}?p=0>; rel="prev", </v1/orders?p={int(q.get("p", 1)) + 1}>; rel="next"'} if int(q.get("p", 1)) < 3 else {},
                                      ORDERS[(int(q.get("p", 1)) - 1) * 2:][:2]))])
def test_every_way_to_ask_for_the_next_page(dg, site, how, page):
    s = site(page)
    assert ids(dg.settings, api(**how), s) == EVERY
    assert s.connections == 1  # one connection for all pages


def test_one_page_and_where_the_rows_are(dg, site):
    s = site(lambda q, h: {"orders": ORDERS, "included": [{"x": 1}], "names": ["a"]})
    with pytest.raises(S.SourceError, match="several lists: orders, included"):
        ids(dg.settings, api(), s)
    assert ids(dg.settings, api(rows="orders"), s) == EVERY
    with pytest.raises(S.SourceError, match="no list at data"):
        ids(dg.settings, api(rows="data"), s)
    with pytest.raises(S.SourceError, match="list of values"):
        ids(dg.settings, api(rows="names"), s)


@pytest.mark.parametrize("where, name, header, value", [
    ("bearer", "", "authorization", "Bearer k 1"), ("basic", "", "authorization", "Basic ayAx"), ("header", "X-Api-Key", "x-api-key", "k 1")])
def test_the_key_goes_where_the_owner_says(dg, site, where, name, header, value):
    seen = []
    s = site(lambda q, h: seen.append(h.get(header)) or by_two(q))
    assert ids(dg.settings, api(secret_in=where, secret_name=name, pages="page", param="page"), s, "k 1") == EVERY
    assert seen == [value] * 4


def test_a_key_in_the_address_is_on_every_page(dg, site):
    s = site(lambda q, h: by_two(q))
    assert ids(dg.settings, api(secret_in="address", secret_name="key", pages="page", param="page", url=URL + "?size=2"), s, "k&1") == EVERY
    assert s.asked[0] == "/v1/orders?size=2&key=k%261" and all("key=k%261" in p for p in s.asked) and len(s.asked) == 4


def test_a_row_that_moved_to_the_next_page_counts_once(dg, site):
    plain = [{"what": "fee", "amount": 5}]
    s = site(lambda q, h: [[*ORDERS[:2], *plain, *plain], [ORDERS[1], ORDERS[2], *plain], []][int(q.get("page", 1)) - 1])
    rows = json.loads(W.read(api(pages="page", param="page"), "", dg.settings, s.open)[0])
    assert sorted(r["id"] for r in rows if "id" in r) == ["O1", "O2", "O3"]
    assert sum("what" in r for r in rows) == 3  # nothing says that these are the same one


def test_the_same_rows_in_another_order_are_the_same_file(dg, site):
    turn = iter([ORDERS, ORDERS[::-1]])
    s = site(lambda q, h: next(turn))
    assert W.read(api(), "", dg.settings, s.open) == W.read(api(), "", dg.settings, s.open)


@pytest.mark.parametrize("how, page, why", [
    ({"pages": "page", "param": "pg"}, lambda q, h: ORDERS, "the same rows as the one before. Check the name pg"),
    ({"pages": "offset", "param": "from"}, lambda q, h: ORDERS[min(int(q.get("from", 0)), 2):][:2], "give only its first 4 rows"),
    ({"pages": "page", "param": "page"}, lambda q, h: by_two(q) if q.get("page") != "3" else (403, {}, b""), "Page 3 answered 403. The pages before it came"),
    ({"pages": "next", "next": "n"}, lambda q, h: {"d": ORDERS, "n": URL}, "already read"),
    ({"pages": "next", "next": "n"}, lambda q, h: {"d": ORDERS, "n": "https://other.example.com/x"}, "another host"),
    ({"pages": "next", "next": "n"}, lambda q, h: {"d": ORDERS, "n": "http://api.example.com/x"}, "https"),
    ({"pages": "next", "next": "n"}, lambda q, h: {"d": ORDERS, "n": {"a": 1}}, "not an address"),
    ({"pages": "last", "next": "key", "param": "after"}, lambda q, h: ORDERS, "has no key"),
    ({"pages": "page", "param": "page"}, lambda q, h: by_two(q) if q.get("page") != "3" else (500, {}, b""), "Page 3 answered 500"),
    ({}, lambda q, h: (302, {"location": "https://api.example.com/v2"}, b""), "leads to another one"),
    ({}, lambda q, h: (401, {}, b""), "Check the key"),
    ({}, lambda q, h: (429, {"retry-after": "3600"}, b""), "fewer requests"),
    ({}, lambda q, h: (200, {"content-encoding": "gzip"}, b"x"), "compressed"),
    ({}, lambda q, h: b"<html>", "answer with JSON"),
    ({}, lambda q, h: {"ok": True}, "no list of rows"),
    ({}, lambda q, h: {"d": []}, "without rows")])
def test_a_bad_page_stops_the_whole_pull(dg, site, how, page, why):
    with pytest.raises(ValueError, match=why):
        ids(dg.settings, api(**how), site(page), "k")


def test_limits_hold_for_all_pages_together(dg, site):
    s = site(lambda q, h: [{"id": f"{q.get('page', 1)}-{i}", "text": "x" * 100} for i in range(10)])
    c = api(pages="page", param="page")
    with pytest.raises(S.SourceError, match="more than 25 rows"):
        W.read(c, "", replace(dg.settings, max_rows_per_file=25), s.open)
    assert len(s.asked) == 3


def test_it_waits_when_asked_to_and_opens_a_closed_connection_again(dg, site):
    answers = iter([(200, {"x-then": "close"}, {"d": ORDERS[:2]}), (429, {"retry-after": "7"}, b""), (503, {}, b""),
                    (200, {}, {"d": ORDERS[2:]}), (200, {}, {"d": []})])
    s, waited = site(lambda q, h: next(answers)), []
    found = list(W.pages(api(pages="page", param="page"), "", dg.settings, s.open, waited.append))
    assert [r["id"] for p in found for r in p.rows] == EVERY and waited == [7.0, 4.0]
    assert [p.split("?")[-1] for p in s.asked] == ["/v1/orders", "page=2", "page=2", "page=2", "page=3"]


@pytest.mark.parametrize("bad", [
    {"secret_in": "header"}, {"secret_in": "header", "secret_name": "Host"}, {"secret_in": "header", "secret_name": "a:b"}, {"pages": "next"},
    {"pages": "cursor", "next": "a"}, {"pages": "page"}, {"url": "http://api.example.com/x"}, {"url": URL + "#x"}, {"param": "a b"}])
def test_what_is_not_complete_is_refused(dg, bad):
    w = Work(dg)
    w.call("POST", "sources/look", {"config": {"kind": "api", "url": URL, **bad}}, 422)


@pytest.fixture
def online(monkeypatch, site):
    def make(page):
        s = site(page)
        monkeypatch.setattr(W, "resolve", lambda host: "203.0.113.9")
        monkeypatch.setattr(W, "_PinnedConnection", s.open)
        return s
    return make


def test_from_the_check_to_the_graph(dg, online):
    w = Work(dg)
    lines = [{**o, "lines": [{"line_id": f"{o['id']}-{i}", "sku": "S1"} for i in range(3)]} for o in ORDERS]
    now = {"rows": lines}
    s = online(lambda q, h: {"data": now["rows"][(int(q.get("page", 1)) - 1) * 2:][:2]} if h.get("authorization") == "Bearer example-key" else (401, {}, b""))
    config = {"kind": "api", "url": URL, "pages": "page", "param": "page"}
    assert "Check the key" in w.call("POST", "sources/look", {"config": config, "secret": "wrong"}, 422)["detail"]
    seen = w.call("POST", "sources/look", {"config": config, "secret": "example-key"})
    assert seen["columns"] == ["id", "amount", "customer.id", "customer.city"] and seen["pages"] == {"rows_at": "data", "first": 2, "second": 2}
    assert len(s.asked) == 3  # it does not read everything to show five rows
    sid = w.call("POST", "sources", {"name": "Orders", "config": config, "secret": "example-key"})["id"]

    def pull():
        w.call("POST", f"sources/{sid}/pull", {})
        assert S.pull_one(dg.rt.engine, dg.rt.store, dg.settings) == sid
        dg.drain()
        return w.last(sid)
    done = pull()
    assert (done["status"], done["rows"]) == ("loaded", 5), done
    assert {d["row_count"] for d in w.call("GET", "datasets")["items"]} == {5, 15}  # the orders, and their lines
    now["rows"] = lines[::-1]
    assert pull()["status"] == "unchanged"
    now["rows"] = lines[:1]
    assert pull()["status"] == "held"
    assert "example-key" not in json.dumps(w.call("GET", "sources")) and w.source(sid)["config"]["url"] == URL
    now["rows"] = lines
    assert w.call("POST", f"sources/{sid}/reading/preview", {"steps": []})["before"] == 5  # the orders, although there are more lines


def test_a_last_row_with_the_id_0_leads_to_the_next_page(dg, site):
    rows = [{"id": 2}, {"id": 1}, {"id": 0}, {"id": -1}]
    s = site(lambda q, h: rows[1:3] if "after" not in q else rows[3:] if q["after"] == "0" else [])
    assert ids(dg.settings, api(pages="last", next="id", param="after"), s) == [-1, 0, 1]
    s = site(lambda q, h: {"d": rows[:2] if "c" not in q else rows[2:], "n": 0 if "c" in q else 7})
    assert ids(dg.settings, api(pages="cursor", next="n", param="c"), s) == [-1, 0, 1, 2]  # here 0 says that nothing follows


def test_an_answer_that_trickles_is_cut_also_when_the_other_side_closes_after_it(dg, monkeypatch):
    def trickle():
        yield b"HTTP/1.1 200 OK\r\nconnection: close\r\ncontent-type: application/json\r\n\r\n["
        while True:
            time.sleep(0.05)
            yield b" "

    def serve():
        for _ in range(2):
            c = listening.accept()[0]
            c.recv(4096)
            try:
                for part in trickle():
                    c.sendall(part)
            except OSError:
                c.close()
    listening = socket.create_server(("127.0.0.1", 0))
    threading.Thread(target=serve, daemon=True).start()
    monkeypatch.setattr(S, "MAX_SECONDS", 0.5)
    own = S._deadline
    monkeypatch.setattr(S, "_deadline", lambda stop, seconds=0.5: own(stop, seconds))

    def opened(host, address=None):
        return http.client.HTTPConnection("127.0.0.1", listening.getsockname()[1], timeout=5)
    for pull in (lambda: W.read(api(), "", dg.settings, opened), lambda: S.fetch(URL, "", 10**6, opened)):
        began = time.monotonic()
        with pytest.raises(S.SourceError, match="took longer"):
            pull()
        assert time.monotonic() - began < 4
    listening.close()


@pytest.mark.parametrize("header, to", [
    ('</p2>; title="Page 2, orders"; rel="next"', "/p2"),
    ('</p2>; title="a; rel=next", </p3>; rel="prefetch Next"', "/p3"),
    ('</p2>; title="say \\"hi\\", <x>"; rel=next', "/p2"),
    ("</p1>; rel=prev , </p3>;rel=next", "/p3"),
    ('</p2>; rel="nextish"', None), ("", None)])
def test_a_link_header_with_commas_and_semicolons_in_quotes(header, to):
    assert W._link(header) == to


def test_lines_inside_a_row_are_the_table_only_in_a_file(dg):
    lines = [{"id": f"O{i}", "lines": [{"sku": "a", "n": 1}, {"sku": "b", "n": 2}]} for i in (1, 2)]
    body = json.dumps(lines).encode()
    assert len(S._table(body, "json", dg.settings, pages=True).rows) == 2
    assert len(S._table(body, "json", dg.settings).rows) == 4  # as files were always read


def test_a_connection_made_after_the_time_ran_out_is_shut(dg, monkeypatch):
    """The clock can run out between asking for a connection and having one."""
    ours, theirs = socket.socketpair()
    cuts = []

    @contextlib.contextmanager
    def clock(stop, seconds=0):
        cuts.append(stop)
        yield
    monkeypatch.setattr(S, "_deadline", clock)

    def ask(conn, target, head, room, holds):
        cuts[0]()
        holds(ours)
        return 200, {}, ours.recv(10) and b"[]"
    monkeypatch.setattr(W, "_ask", ask)
    theirs.settimeout(5)
    with pytest.raises(S.SourceError):
        W.read(api(), "", dg.settings, lambda host, address=None: http.client.HTTPConnection("127.0.0.1", 9))
    assert theirs.recv(1) == b""
    ours.close()
    theirs.close()

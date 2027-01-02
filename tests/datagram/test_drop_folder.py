"""Files that are left in a folder of the computer."""
from __future__ import annotations

import gzip
import os
import time
from dataclasses import replace

import pytest
from pydantic import ValidationError

from dragdata.datagram import buckets as B
from dragdata.datagram import drop_folder as P
from dragdata.datagram import sources as S
from dragdata.datagram import db as T
from dragdata.datagram.combine import NotYet

from .conftest import H
from .test_sources import Work

CSV = b"order_id,amount\nO1,10\nO2,20\n"


@pytest.fixture
def at(tmp_path):
    (tmp_path / "left here").mkdir()
    return tmp_path / "left here"


@pytest.fixture
def on(dg_with, at, monkeypatch):
    monkeypatch.setattr(P, "PAUSE", 0.01)
    return dg_with(folder=str(at))


def put(at, name, body=CSV, ago=3600.0):
    f = at / name
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(body)
    os.utime(f, (time.time() - ago,) * 2)
    return f


def asks(path="orders-*.csv", **kw):
    return S.Folder(kind="folder", path=path, **kw)


def test_the_newest_that_fits_is_read(on, at):
    put(at, "orders-2.csv", CSV, 100)
    put(at, "ORDERS-9.CSV", b"order_id,amount\nO9,90\n", 50)  # as Windows sees it
    put(at, "orders-3.csv", b"old", 9000)
    put(at, "~$orders-4.csv", b"from Excel", 10)
    put(at, "orders-5.txt", b"no table", 10)
    put(at, "deep/orders-6.csv", b"elsewhere", 10)
    c = asks()
    assert P.read(c, on.settings) == (b"order_id,amount\nO9,90\n", "csv") and (c._file, c._files) == ("ORDERS-9.CSV", 1)
    assert P.read(asks("deep\\orders-*.csv"), on.settings)[0] == b"elsewhere"
    assert P.read(asks("d*/orders-6.csv"), on.settings)[0] == b"elsewhere"
    put(at, "packed-1.csv.gz", gzip.compress(CSV))
    assert P.read(asks("packed-1.csv.gz"), on.settings) == (CSV, "csv")
    assert P.names(on.settings) == ["deep/orders-6.csv", "ORDERS-9.CSV", "orders-2.csv", "packed-1.csv.gz", "orders-3.csv"]


def test_every_file_together(on, at):
    put(at, "orders-1.csv", CSV, 200)
    put(at, "orders-2.csv", b"order_id,amount\nO2,25\nO3,30\n", 100)
    c = asks(every_file=True, key=["order_id"])
    body, fmt = P.read(c, on.settings)
    assert [(r["order_id"], r["amount"]) for r in S._table(body, fmt, on.settings).rows] == [("O1", "10"), ("O2", "25"), ("O3", "30")]
    assert (c._file, c._files) == ("orders-2.csv", 2)


@pytest.mark.parametrize("path", ["../secret.csv", "a/../../secret.csv", "/etc/passwd.csv", "C:\\Users\\me\\secret.csv", "\\\\server\\share\\a.csv",
                                  "a//b.csv", "./a.csv", "a.csv:stream"])
def test_nothing_outside_the_folder_can_be_named(path):
    with pytest.raises(ValidationError, match="inside the folder"):
        asks(path)


@pytest.mark.skipif(os.name == "nt", reason="making links needs a right there that not everyone has")
def test_a_link_that_leads_out_is_not_followed(on, at, tmp_path):
    put(tmp_path, "private/orders-1.csv", b"order_id,amount\nSECRET,1\n")
    (at / "orders-8.csv").symlink_to(tmp_path / "private/orders-1.csv")
    (at / "way").symlink_to(tmp_path / "private")
    (at / "round").symlink_to(at / "round")
    for path in ("orders-*.csv", "orders-8.csv", "way/orders-1.csv", "round/a.csv"):
        with pytest.raises(S.SourceError, match="No file fits"):
            P.read(asks(path), on.settings)
    assert P.names(on.settings) == []
    (at / "orders-9.csv").symlink_to(put(at, "kept/a.csv"))  # one that stays inside is fine
    assert P.read(asks(), on.settings)[0] == CSV


def test_what_is_said_when_it_cannot_be_read(on, at):
    for path, said in (("orders-*.csv", "No file fits"), ("none/x.csv", "No file fits")):
        with pytest.raises(S.SourceError, match=said):
            P.read(asks(path), on.settings)
    put(at, "notes.txt")
    with pytest.raises(S.SourceError, match="not a CSV"):
        P.read(asks("notes.txt"), on.settings)
    with pytest.raises(S.SourceError, match="No folder is set up"):
        P.read(asks(), replace(on.settings, folder=""))
    at.rename(at.parent / "elsewhere")
    with pytest.raises(S.SourceError, match="is not there"):
        P.read(asks(), on.settings)


def test_a_file_is_read_once_it_is_whole(on, at, monkeypatch):
    f = put(at, "orders-1.csv", b"order_id,amount\n", 0)
    left = [b"O1,10\n", b"O2,20\n"]

    def wait(_):
        if left:
            with open(f, "ab") as more:
                more.write(left.pop(0))
    monkeypatch.setattr(P.time, "sleep", wait)
    assert P.read(asks(), on.settings)[0] == CSV

    def still(_):
        with open(f, "ab") as more:
            more.write(b"O3,30\n")
    monkeypatch.setattr(P.time, "sleep", still)
    with pytest.raises(S.NotNow, match="still being written"):
        P.read(asks(), on.settings)


def test_one_that_was_written_long_ago_also_has_to_stay_the_same(on, at, monkeypatch):
    f = put(at, "orders-1.csv", b"order_id,amount\n")
    waits = []

    def wait(_):
        waits.append(1)
        if len(waits) == 1:
            put(at, f.name, CSV, 1800)
    monkeypatch.setattr(P.time, "sleep", wait)
    assert P.read(asks(), on.settings)[0] == CSV and len(waits) == 2
    for n in range(2, 9):
        put(at, f"orders-{n}.csv")
    waits[:] = [1]
    P.read(asks(every_file=True, key=["order_id"]), on.settings)
    assert len(waits) == 2  # one pause, not one for each file


@pytest.mark.skipif(os.name == "nt", reason="making links needs a right there that not everyone has")
@pytest.mark.parametrize("way", [False, True])
def test_a_link_put_there_after_the_look_is_not_read(on, at, tmp_path, monkeypatch, way):
    """The time and size are the same, so only the file itself tells. Once the link stays, and once it is gone again when that is asked."""
    f, other = put(at, "orders-1.csv"), put(tmp_path, "private/orders-1.csv", CSV.replace(b"O1", b"XX"))
    os.utime(other, ns=(f.stat().st_mtime_ns,) * 2)
    kept, real, done = at / ".kept", open, []

    def swapped(name, *a):
        if name != f or done:
            return real(name, *a)
        done.append(1)
        f.rename(kept)
        f.symlink_to(other)
        opened = real(name, *a)
        if way:
            f.unlink()
            kept.rename(f)
        return opened
    monkeypatch.setattr(P, "open", swapped, raising=False)
    if way:
        assert P.read(asks(), on.settings)[0] == CSV
    else:
        with pytest.raises(S.NotNow):
            P.read(asks(), on.settings)
    assert done


def test_an_open_file_says_where_it_is(at, tmp_path):
    """Whatever its name leads to by then."""
    f, other = put(at, "orders-1.csv"), put(tmp_path, "private/orders-1.csv")
    with open(f, "rb") as inside, open(other, "rb") as outside:
        assert P._lies_at(inside) == f.resolve() and P._lies_at(outside) == other.resolve()
        assert P._inside_still(at.resolve(), f, inside) and not P._inside_still(at.resolve(), f, outside)


@pytest.mark.parametrize("name", ["orders-1.csv", "private/orders-1.csv"])
def test_where_the_computer_does_not_say_the_names_are_compared(at, tmp_path, monkeypatch, name):
    f, other = put(at, "orders-1.csv"), put(tmp_path, name)
    monkeypatch.setattr(P, "_lies_at", lambda _: None)
    with open(f, "rb") as inside, open(other, "rb") as outside:
        assert P._inside_still(at.resolve(), f, inside) and not P._inside_still(at.resolve(), f, outside)


def test_many_stars_take_no_time():
    began = time.perf_counter()
    assert not B.fits(("*a" * 200 + "*.csv").split("*"), "a" * 250 + ".txt")
    assert time.perf_counter() - began < 1
    for path, name, same in (("a*b", "ab", 1), ("a*b", "a-b-b", 1), ("ab*ba", "aba", 0), ("*", "", 1), ("**x", "yx", 1), ("a*b*c", "acb", 0),
                             ("a", "ab", 0), ("*a*", "bab", 1), ("a*b*b", "ab", 0), ("a*", "a\nb", 1)):
        assert B.fits(path.split("*"), name) == bool(same), (path, name)


CONFIG = {"kind": "folder", "path": "orders-*.csv"}


class Here(Work):
    def made(self, every="arrival", **kw):
        return self.call("POST", "sources", {"name": "Orders", "config": {**CONFIG, **kw}, "every": every, "secret": ""})["id"]

    def pulled(self):
        """What the next due pull did, if one is due."""
        sid = S.pull_one(self.dg.rt.engine, self.dg.rt.store, self.dg.settings)
        self.dg.drain()
        return sid and (self.last(sid)["status"], self.last(sid)["message"])


def test_a_file_that_comes_is_loaded_by_itself(on, at):
    w, watch = Here(on), P.Watch(on.rt.engine, on.settings)
    put(at, "orders-1.csv", CSV, 500)
    assert w.call("GET", "sources")["folder"] == str(at)
    assert w.call("POST", "sources/look", {"config": {"kind": "folder"}}) == {"names": ["orders-1.csv"]}
    seen = w.call("POST", "sources/look", {"config": CONFIG})
    assert (seen["file"], seen["files"], seen["rows"]) == ("orders-1.csv", 1, [["O1", "10"], ["O2", "20"]])
    w.made()
    assert w.pulled() == ("loaded", "Read orders-1.csv") and w.pulled() is None
    watch.look()
    watch.look()  # it may have come while DataGram was closed, so the first time it is asked for
    assert w.pulled() == ("unchanged", "Nothing has changed since the last pull. Read orders-1.csv")
    watch.look()
    assert w.pulled() is None
    put(at, "orders-2.csv", CSV + b"O3,30\n", 100)
    watch.look()
    assert w.pulled() is None  # it may still be growing
    watch.look()
    assert w.pulled() == ("loaded", "Read orders-2.csv") and "o3" in w.keys()
    (at / "orders-2.csv").unlink()  # tidied away: the older one is no news
    for _ in range(3):
        watch.look()
    assert w.pulled() is None and "o3" in w.keys()
    put(at, "orders-1.csv", CSV + b"O4,40\n", 50)
    watch.look()
    watch.look()
    assert w.pulled() == ("loaded", "Read orders-1.csv") and "o4" in w.keys()


def test_what_comes_back_or_replaces_the_newest_is_loaded(on, at):
    w, watch = Here(on), P.Watch(on.rt.engine, on.settings)
    put(at, "orders-1.csv", CSV, 500)
    w.made()
    assert w.pulled() == ("loaded", "Read orders-1.csv")

    def looks():
        watch.look()
        watch.look()
        return w.pulled()
    assert looks()[0] == "unchanged" and looks() is None
    put(at, "orders-1.csv", CSV + b"O3,30\n", 900)  # the good copy from before, with its old time
    assert looks() == ("loaded", "Read orders-1.csv") and "o3" in w.keys()
    at.rename(at.parent / "away")  # the disk is not plugged in
    assert looks() is None
    (at.parent / "away").rename(at)
    assert looks()[0] == "unchanged"  # the pull may have failed meanwhile


def test_when_another_worker_was_quicker_it_is_tried_again(on, at, monkeypatch):
    w = Here(on)
    put(at, "orders-1.csv")
    sid = w.made()
    assert w.pulled()[0] == "loaded"
    put(at, "orders-2.csv", CSV + b"O3,30\n", 50)
    w.call("POST", f"sources/{sid}/pull", {})
    real, asked, gone = S.in_use, [], []

    def busy(conn, src, name, wait=False):
        asked.append(wait)
        if len(asked) == 2:  # free when the pull began, and not when its file is ready
            assert wait
            raise NotYet
        return real(conn, src, name, wait)
    monkeypatch.setattr(S, "in_use", busy)
    monkeypatch.setattr(on.rt.store, "delete", gone.append)
    assert w.pulled() is None and len(asked) == 2 and len(gone) == 1
    monkeypatch.undo()
    assert w.call("GET", "sources")["items"][0]["next_run_at"]
    with on.rt.engine.begin() as conn:
        conn.execute(T.data_sources.update().values(next_run_at=T.now()))
    assert w.pulled() == ("loaded", "Read orders-2.csv") and "o3" in w.keys()


def test_one_that_passes_is_tried_again_soon_and_it_never_stops(on, at, monkeypatch):
    w = Here(on)
    f = put(at, "orders-1.csv")
    sid = w.made()
    monkeypatch.setattr(P, "_whole", lambda *a: (_ for _ in ()).throw(S.NotNow("orders-1.csv is still being written")))
    for _ in range(S.STOP_AFTER_FAILURES + 1):
        assert w.pulled() == ("failed", "orders-1.csv is still being written")
        mine, = w.call("GET", "sources")["items"]
        assert mine["every"] == "arrival" and not mine["stopped"] and mine["next_run_at"]
        w.call("POST", f"sources/{sid}/pull", {})
    monkeypatch.undo()
    f.unlink()
    assert w.pulled() == ("failed", "No file fits orders-*.csv")
    assert w.call("GET", "sources")["items"][0]["next_run_at"] is None  # until one comes


def test_only_a_folder_waits_for_files(on, at):
    w = Here(on)
    put(at, "orders-1.csv")
    web = {"name": "Web", "config": {"kind": "web", "url": "https://example.com/a.csv"}, "every": "arrival"}
    assert on.client.post(f"/api/dg/workspaces/{w.ws}/sources", json=web, headers=H).status_code == 422
    web_id = w.call("POST", "sources", {**web, "every": "day"})["id"]
    assert on.client.patch(f"/api/dg/workspaces/{w.ws}/sources/{web_id}", json={"every": "arrival"}, headers=H).status_code == 404
    sid = w.made("day")
    w.call("PATCH", f"sources/{sid}", {"every": "arrival"})


def test_it_is_refused_where_no_folder_was_chosen(dg):
    other = Here(dg)
    assert other.call("GET", "sources")["folder"] == ""
    for path, body in (("sources", {"name": "Orders", "config": CONFIG}), ("sources/look", {"config": CONFIG}), ("sources/look", {"config": {"kind": "folder"}})):
        r = dg.client.post(f"/api/dg/workspaces/{other.ws}/{path}", json=body, headers=H)
        assert r.status_code in (409, 422) and "No folder is set up" in r.text

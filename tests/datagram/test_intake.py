"""Rows that another system sends: kept whole or not at all, and loaded like any other pull."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T
from dragdata.datagram import intake as I
from dragdata.datagram import sources as S
from dragdata.datagram.extract.tabular import extract_csv

from .conftest import H
from .test_sources import Work

ROWS = [{"invoice_id": "I1", "customer_id": "C1", "amount": 10}, {"invoice_id": "I2", "customer_id": "C1", "amount": 20.50},
        {"invoice_id": "I3", "customer_id": "C2", "amount": None}]


@pytest.fixture
def w(dg):
    return Pushing(dg)


class Pushing(Work):
    def new(self, name="Invoices", key=("invoice_id",), expect=200, **kw):
        made = self.call("POST", "sources/push", {"name": name, "key": list(key), **kw}, expect)
        if expect == 200:
            self.sid, self.token = made["id"], made["token"]
        return made

    def send(self, expect=200, token=None, raw=None, headers=None, **body):
        h = {"authorization": f"Bearer {token or self.token}", "content-type": "application/json", **(headers or {})}
        kw = {"content": raw} if raw is not None else {"json": body}
        r = self.dg.client.post(I.PATH, headers=h, **kw)
        assert r.status_code == expect, r.text
        return r.json()

    def load(self):
        """Whatever waits is due now."""
        with self.dg.rt.engine.begin() as conn:
            conn.execute(T.data_sources.update().where(T.data_sources.c.next_run_at.is_not(None)).values(next_run_at=T.now()))
        done = S.pull_one(self.dg.rt.engine, self.dg.rt.store, self.dg.settings)
        self.dg.drain()
        return done

    def table(self):
        with self.dg.rt.engine.connect() as conn:
            return sorted((r for r in conn.execute(sa.select(T.pushed_rows.c.row)).scalars()), key=str)

    def values(self, key, prop):
        node = next(n for n in self.call("GET", "graph")["nodes"] if n["key"] == key)
        return self.call("GET", f"objects/{node['id']}")["object"]["properties"].get(prop)


# --------------------------------------------------------------------------- sending and loading
def test_what_is_sent_is_loaded_and_changes_follow(w):
    w.new()
    got = w.send(rows=ROWS)
    assert (got["received"], got["replaced"], got["removed"], got["rows"]) == (3, 0, 0, 3)
    assert w.load() == w.sid and w.keys() == {"i1", "i2", "i3", "c1", "c2"}
    run = w.last(w.sid)
    assert (run["status"], run["rows"], run["columns"]) == ("loaded", 3, ["invoice_id", "customer_id", "amount"])
    got = w.send(rows=[{"invoice_id": "I2", "customer_id": "C1", "amount": 25}, {"invoice_id": "I4", "customer_id": "C2", "amount": 4}],
                 remove=["I1"])
    assert (got["received"], got["replaced"], got["removed"], got["rows"]) == (2, 1, 1, 3)
    w.load()
    assert w.last(w.sid)["status"] == "loaded" and w.keys() == {"i2", "i3", "i4", "c1", "c2"}
    assert float(w.values("i2", "amount")) == 25


def test_sending_the_same_again_changes_nothing(w):
    w.new()
    w.send(rows=ROWS)
    w.load()
    got = w.send(rows=ROWS)
    assert (got["replaced"], got["rows"]) == (3, 3)
    w.load()
    assert w.last(w.sid)["status"] == "unchanged"


def test_numbers_stay_as_they_were_written(w):
    w.new(key=["id"])
    w.send(raw=b'{"rows": [{"id": 12345678901234567890123, "a": 1.10, "b": true, " c ": "x", "d": null}]}')
    assert w.table() == [{"id": "12345678901234567890123", "a": "1.10", "b": "true", "c": "x", "d": ""}]


def test_a_new_column_and_a_row_that_replaces_the_one_before_it(w):
    w.new(key=["id"])
    w.send(rows=[{"id": 1, "a": "x", "b": "y"}, {"id": 2, "a": "z"}])
    w.send(rows=[{"id": 1, "a": "x2"}, {"id": 1, "a": "x3", "c": "new"}])  # the last of two in one request counts
    assert w.table() == [{"id": "1", "a": "x3", "c": "new"}, {"id": "2", "a": "z"}]
    w.load()
    assert w.last(w.sid)["columns"] == ["id", "a", "b", "c"]


def test_the_whole_table_at_once(w):
    w.new()
    w.send(rows=ROWS)
    got = w.send(rows=ROWS[:2], whole=True)
    assert (got["received"], got["replaced"], got["rows"]) == (2, 3, 2) and len(w.table()) == 2


def test_several_columns_tell_rows_apart(w):
    w.new(key=["order", "line"])
    w.send(rows=[{"order": "A", "line": 1, "n": 1}, {"order": "A", "line": 2, "n": 2}, {"order": "A1", "line": "", "n": 3}], expect=422)
    w.send(rows=[{"order": "A", "line": 11, "n": 1}, {"order": "A1", "line": 1, "n": 2}])
    assert len(w.table()) == 2
    assert w.send(remove=[{"order": "A", "line": 11}])["removed"] == 1
    assert "must be an object" in w.send(remove=["A"], expect=422)["detail"]


def test_what_is_not_there_can_be_removed_without_harm(w):
    w.new()
    w.send(rows=ROWS)
    assert w.send(remove=["nothing", {"invoice_id": "I1"}])["removed"] == 1


def test_senders_at_the_same_moment_take_turns(w):
    w.new(key=["id"])
    w.send(rows=[{"id": 0, "n": 0}])
    with ThreadPoolExecutor(6) as pool:  # all of them change row 0, and each adds one of its own
        list(pool.map(lambda n: w.send(rows=[{"id": 0, "n": n}, {"id": n, "n": n}]), range(1, 13)))
    with w.dg.rt.engine.connect() as conn:
        p = conn.execute(sa.select(T.pushed_tables)).one()
        assert (p.rows, p.bytes) == (13, conn.execute(sa.select(sa.func.sum(T.pushed_rows.c.size))).scalar())


# --------------------------------------------------------------------------- when it is loaded
def when(w):
    with w.dg.rt.engine.connect() as conn:
        at = conn.execute(sa.select(T.data_sources.c.next_run_at)).scalar()
    return at and T.aware(at)


def test_nothing_is_loaded_before_rows_come_and_then_within_a_minute(w):
    w.new()
    assert when(w) is None
    w.send(rows=ROWS)
    assert when(w) <= T.now()
    w.load()
    assert when(w) is None
    w.send(rows=[ROWS[0] | {"amount": 11}])
    due = when(w)
    assert timedelta(0) < due - T.now() <= I.GAP
    w.send(rows=[ROWS[0] | {"amount": 12}])
    assert when(w) == due  # a steady stream does not put it off


def ago(w, **runs):
    """The pulls so far, as if they had been longer ago."""
    with w.dg.rt.engine.begin() as conn:
        for x in conn.execute(sa.select(T.source_runs)).all():
            conn.execute(T.source_runs.update().where(T.source_runs.c.id == x.id).values(started_at=T.aware(x.started_at) - timedelta(**runs)))
        for x in conn.execute(sa.select(T.jobs)).all():
            conn.execute(T.jobs.update().where(T.jobs.c.id == x.id).values(finished_at=T.aware(x.finished_at) - timedelta(**runs)))


def wait(w, n):
    """Send a change and say in how many seconds it is loaded."""
    now = T.now()
    w.send(rows=[ROWS[0] | {"amount": n}])
    return (when(w) - now).total_seconds()


def ready(w):
    w.new()
    w.send(rows=ROWS)
    w.load()
    ago(w, minutes=5)


def test_a_table_that_changes_now_and_then_is_loaded_within_seconds(w):
    ready(w)
    assert I.SETTLE.total_seconds() <= wait(w, 11) < 4
    due = when(w)
    wait(w, 12)
    assert when(w) == due
    w.load()
    assert float(w.values("i1", "amount")) == 12
    assert 3 < wait(w, 13) <= 61  # at least five seconds after the last one began


def test_a_table_that_changes_all_the_time_is_loaded_once_a_minute(w):
    ready(w)
    with w.dg.rt.engine.begin() as conn:
        x = dict(conn.execute(sa.select(T.source_runs)).one()._mapping)
        conn.execute(T.source_runs.insert(), [x | {"id": f"run_{n}", "started_at": T.now() - timedelta(seconds=1 + 60 * n)}
                                              for n in range(I.OFTEN - 1)])
    assert 55 < wait(w, 11) <= 61
    with w.dg.rt.engine.begin() as conn:  # an hour later it is quick again
        conn.execute(T.data_sources.update().values(next_run_at=None))
    ago(w, hours=1)
    assert wait(w, 12) < 4


def test_a_table_that_takes_long_to_load_waits_longer(w):
    ready(w)
    with w.dg.rt.engine.begin() as conn:
        began = T.now() - timedelta(seconds=4)
        conn.execute(T.source_runs.update().values(started_at=began))
        conn.execute(T.jobs.update().values(finished_at=began + timedelta(seconds=3)))
    assert 24 < wait(w, 11) < 28  # ten times three seconds, of which four are over


def test_a_load_that_still_goes_on_counts_as_long_as_it_took_so_far(w):
    ready(w)
    wait(w, 11)
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.data_sources.update().values(next_run_at=T.now()))
    S.pull_one(w.dg.rt.engine, w.dg.rt.store, w.dg.settings)  # nobody processes it yet
    with w.dg.rt.engine.begin() as conn:
        newest = conn.execute(sa.select(T.source_runs.c.id).order_by(T.source_runs.c.started_at.desc())).scalar()
        conn.execute(T.source_runs.update().where(T.source_runs.c.id == newest).values(started_at=T.now() - timedelta(seconds=3)))
    assert 24 < wait(w, 12) < 32  # ten times three seconds, of which three are over
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.data_sources.update().values(next_run_at=T.now()))
        conn.execute(T.source_runs.update().where(T.source_runs.c.id == newest).values(started_at=T.now() - timedelta(seconds=6)))
    S.pull_one(w.dg.rt.engine, w.dg.rt.store, w.dg.settings)
    assert (when(w) - T.now()).total_seconds() > 45  # not ten seconds, now that it is known to take long
    w.dg.drain()
    w.load()
    assert float(w.values("i1", "amount")) == 12


@pytest.mark.parametrize("status", ["failed", "held"])
def test_after_a_pull_that_went_wrong_it_waits_a_minute(w, status):
    ready(w)
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.source_runs.update().values(status=status))
    assert 59 < wait(w, 11) <= 61


def test_rows_that_come_while_a_quick_pull_runs_do_not_wait_a_minute(w):
    ready(w)
    wait(w, 11)
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.data_sources.update().values(next_run_at=T.now()))

    def reader(config, secret, settings):
        body = S.read(config, secret, settings)
        assert wait(w, 99) > 59
        assert wait(w, 99) > 55  # still not sooner: the pull is not over
        return body
    S.pull_one(w.dg.rt.engine, w.dg.rt.store, w.dg.settings, reader)
    assert (when(w) - T.now()).total_seconds() < 55
    w.dg.drain()
    w.load()
    assert float(w.values("i1", "amount")) == 99
    assert when(w) is None


def test_rows_that_come_while_a_pull_runs_are_loaded_after_it(w):
    w.new()
    w.send(rows=ROWS)

    def reader(config, secret, settings):
        body = S.read(config, secret, settings)
        w.send(rows=[ROWS[0] | {"amount": 99}])
        return body
    S.pull_one(w.dg.rt.engine, w.dg.rt.store, w.dg.settings, reader)
    w.dg.drain()
    assert when(w) is not None
    w.load()
    assert float(w.values("i1", "amount")) == 99


def test_another_schedule_loads_the_first_rows_at_once_and_then_waits(w):
    w.new(every="day")
    w.send(rows=ROWS)
    w.load()
    due = when(w)
    assert due - T.now() > timedelta(hours=23)
    w.send(rows=[ROWS[0] | {"amount": 12}])
    assert when(w) == due
    w.call("PATCH", f"sources/{w.sid}", {"every": "arrival"})
    assert when(w) <= T.now()


def test_only_a_table_that_rows_are_sent_to_can_follow_their_arrival(w):
    sid = w.add()
    w.call("PATCH", f"sources/{sid}", {"every": "arrival"}, 404)
    w.call("POST", f"sources/{sid}/token", expect=404)


def test_a_pull_by_hand_before_anything_was_sent(w):
    w.new()
    w.call("POST", f"sources/{w.sid}/pull", {})
    w.load()
    assert w.last(w.sid)["message"] == "Nothing has been sent yet"


# --------------------------------------------------------------------------- the guards of every pull hold here too
def test_a_table_that_loses_most_of_its_rows_is_held(w):
    w.new()
    w.send(rows=ROWS)
    w.load()
    w.send(remove=["I1", "I2"])
    w.load()
    assert w.last(w.sid)["status"] == "held" and "i1" in w.keys()
    w.call("POST", f"sources/{w.sid}/pull", {"accept_changes": True})
    w.load()
    assert w.last(w.sid)["status"] == "loaded" and "i1" not in w.keys()


def test_cleaning_and_checks_work_on_what_was_sent(w):
    w.new()
    w.send(rows=ROWS)
    steps = {"steps": [{"op": "keep", "formula": "amount > 5"}]}
    seen = w.call("POST", f"sources/{w.sid}/reading/preview", steps)
    assert (seen["before"], seen["after"]) == (3, 2)
    w.call("PUT", f"sources/{w.sid}/reading", steps)
    w.load()
    assert w.last(w.sid)["rows"] == 2 and "i3" not in w.keys()
    w.call("PUT", f"sources/{w.sid}/checks", {"checks": [{"kind": "rule", "formula": "amount < 100", "then": "stop"}]})
    w.send(rows=[ROWS[0] | {"amount": 500}])
    w.load()
    assert w.last(w.sid)["status"] == "held" and float(w.values("i1", "amount")) == 10


# --------------------------------------------------------------------------- what is refused, and that nothing of it is kept
@pytest.mark.parametrize("raw, why", [
    (b"no", "not valid JSON"), (b'{"rows": [{"id": "\xff"}]}', "not valid JSON"), (b'{"rows": [{"id": "\\ud800"}]}', "not valid JSON"),
    (b"[" * 100_000, "not valid JSON"), (b"[]", "Send an object"), (b"{}", "no rows"), (b'{"row": []}', "'row' is not known"),
    (b'{"rows": {}}', "are lists"), (b'{"rows": [1]}', "Row 1 must be an object"), (b'{"rows": [{"id": 1}, {"a": 1}]}', "Row 2 has no 'id'"),
    (b'{"rows": [{"id": " "}]}', "Row 1 has no 'id'"), (b'{"rows": [{"id": 1, "a": [1]}]}', "'a' of row 1 holds a list"),
    (b'{"rows": [{"id": 1, "a": NaN}]}', "NaN is not a number"), (b'{"rows": [{"id": 1, "id": 2}]}', "twice"),
    (b'{"rows": [{"id": 1, "a": 1, " a": 2}]}', "twice"), (b'{"rows": [{"id": 1, "": 2}]}', "name is empty"),
    (b'{"rows": [{"id": "a\\u0000"}]}', "control character"), (b'{"rows": [{"id": 1}], "remove": [1]}', "both in rows and in remove"),
    (b'{"rows": [], "whole": true}', "entire table"), (b'{"rows": [{"id": 1}], "remove": [2], "whole": true}', "entire table"),
    (b'{"remove": [{"id": 1, "a": 2}]}', "names 'a'"), (b'{"rows": [{"id": 1, "a": "' + b"x" * 20_001 + b'"}]}', "longer than")])
def test_a_bad_request_is_refused_whole(w, raw, why):
    w.new(key=["id"])
    said = w.send(raw=raw, expect=422)["detail"]
    assert why in said and said.endswith("Nothing was kept")
    assert w.table() == [] and when(w) is None


def test_the_limits_of_a_table(w, monkeypatch):
    w.new(key=["id"])
    monkeypatch.setattr(I, "MAX_ROWS", 3)
    assert "at most 3 rows" in w.send(rows=[{"id": i} for i in range(4)], expect=422)["detail"]
    monkeypatch.setattr(I, "MAX_COLUMNS", 2)
    w.send(rows=[{"id": 1, "a": 1}])
    assert "more than 2 columns" in w.send(rows=[{"id": 1, "b": 1}], expect=422)["detail"]
    assert w.table() == [{"id": "1", "a": "1"}]
    monkeypatch.setattr(I, "MAX_BODY", 50)
    w.send(rows=[{"id": 1, "a": "x" * 100}], expect=413)


def test_the_limit_is_that_of_the_file_it_becomes(dg_with):
    w = Pushing(dg_with(max_file_bytes=1500))
    w.new(key=["id"])
    assert "larger than" in w.send(rows=[{"id": "1", "note": '"' * 1000}], expect=422)["detail"], "each quote is written twice"
    w.send(rows=[{"id": "1", "note": "x" * 1475}])
    w.send(rows=[{"id": "1", "note": "x" * 1000}])
    w.send(rows=[{"id": "1"} | {f"column {i}": "" for i in range(40)}])
    assert "larger than" in w.send(rows=[{"id": str(i)} for i in range(2, 40)], expect=422)["detail"], "a comma for each empty cell"


def test_one_column_of_values_with_a_separator_stays_one_column():
    for names, rows in ((["code"], [["a;b"], ["c;d"], ["e;f"]]), (["a", "b"], [["1;2", "x"], ["3;4", ""]])):
        got = extract_csv(S.as_csv(names, rows), "t.csv", 100).tables[0]
        assert got.columns == names and [[r.get(n) or "" for n in names] for r in got.rows] == rows


def test_a_title_in_quotes_does_not_decide_what_is_between_the_values():
    for name, ch in (("t.tsv", "\t"), ("t.csv", ";"), ("t.csv", "\t")):
        rows = '"Sales, all regions"\n' + "".join(ch.join(r) + "\n" for r in (("id", "city", "note"), ("1", "Pune", "a"), ("2", "Goa", "b")))
        assert extract_csv(rows.encode(), name, 100).tables[0].columns == ["id", "city", "note"]
    quoted = b'"id"\t"note, long"\n"1"\t"x"\n'
    assert extract_csv(quoted, "t.tsv", 100).tables[0].columns == ["id", "note, long"]


def test_a_heading_without_quotes_counts_as_a_row():
    got = extract_csv(b"code\na;b\nc;d\ne;f\n", "t.csv", 100).tables[0]
    assert got.columns == ["code"] and [r.get("code") for r in got.rows] == ["a;b", "c;d", "e;f"]


def test_a_name_with_a_bar_in_it_is_one_column(w):
    w.new(key=["order|line"])
    w.send(rows=[{"order|line": "a|b"}, {"order|line": "c;d"}])
    w.load()
    data = next(d for d in w.call("GET", "datasets")["items"])
    assert [c["name"] for c in data["columns"]] == ["order|line"]


def test_a_table_holds_as_many_rows_as_a_file(dg_with):
    w = Pushing(dg_with(max_rows_per_file=3))
    w.new()
    w.send(rows=ROWS)
    assert "4 rows. It can hold 3" in w.send(rows=[ROWS[0] | {"invoice_id": "I4"}], expect=422)["detail"]
    w.send(rows=[ROWS[0] | {"invoice_id": "I4"}], remove=["I1"])


def test_the_count_and_the_size_stay_right(w):
    w.new()
    w.send(rows=ROWS)
    w.send(rows=[ROWS[0] | {"amount": 123456}], remove=["I2"])
    with w.dg.rt.engine.connect() as conn:
        p = conn.execute(sa.select(T.pushed_tables)).one()
        n, size = conn.execute(sa.select(sa.func.count(), sa.func.sum(T.pushed_rows.c.size))).one()
    assert (p.rows, p.bytes) == (n, size) == (2, size)
    assert w.call("GET", "overview")["storage_bytes"] == size


# --------------------------------------------------------------------------- who may send
def test_the_token_opens_one_door_only(w):
    made = w.new()
    assert made["token"] not in str(w.call("GET", "sources"))
    with w.dg.rt.engine.connect() as conn:
        assert made["token"] not in str(conn.execute(sa.select(T.pushed_tables)).all())
    first = w.token
    w.new("Orders", key=["id"])
    w.send(token=first, rows=ROWS)
    assert w.source(made["id"])["sent"]["rows"] == 3 and w.source(w.sid)["sent"]["rows"] == 0
    other = type(w.dg.client)(w.dg.app)
    for path in ("workspaces", f"workspaces/{w.ws}/sources", f"workspaces/{w.ws}/graph"):
        assert other.get(f"/api/dg/{path}", headers={**H, "authorization": f"Bearer {first}"}).status_code == 401
    assert other.post("/api/dg/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                      headers={"authorization": f"Bearer {first}"}).status_code == 401


def test_no_token_a_wrong_one_and_one_that_was_replaced(w):
    w.new()
    assert w.dg.client.post(I.PATH, json={"rows": ROWS}, headers=H).status_code == 401  # being signed in is not enough
    w.send(token="dgin_wrong", rows=ROWS, expect=401)
    old = w.token
    w.token = w.call("POST", f"sources/{w.sid}/token")["token"]
    w.send(token=old, rows=ROWS, expect=401)
    w.send(rows=ROWS)
    w.send(raw=b"id=1", headers={"content-type": "text/plain"}, expect=415)


def test_the_token_stops_with_the_owner_who_made_it(w):
    w.new()
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.memberships.update().where(T.memberships.c.workspace_id == w.ws).values(role="editor"))
    w.send(rows=ROWS, expect=401)


def test_only_owners_make_tables_and_tokens(w):
    w.new()
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.memberships.update().where(T.memberships.c.workspace_id == w.ws).values(role="editor"))
    w.call("POST", "sources/push", {"name": "X", "key": ["id"]}, 403)
    w.call("POST", f"sources/{w.sid}/token", expect=403)


@pytest.mark.parametrize("key", [[], ["a", "b", "c", "d"], [" "], ["a", "a "]])
def test_a_key_must_make_sense(w, key):
    w.new(key=key, expect=422)


# --------------------------------------------------------------------------- old versions, and the end
def test_only_the_newest_versions_keep_their_file(w, monkeypatch):
    monkeypatch.setattr(I, "KEEP_FILES", 2)
    w.new()
    w.send(rows=ROWS)
    for n in range(4):
        w.send(rows=[ROWS[0] | {"amount": 100 + n}])
        w.load()
    files = w.call("GET", "files")["items"]  # the newest first
    assert [f["status"] for f in files] == ["COMPLETED"] + ["SUPERSEDED"] * 3
    assert [f["size_bytes"] > 0 for f in files] == [True, True, False, False]
    r = w.dg.client.get(f"/api/dg/workspaces/{w.ws}/files/{files[-1]['id']}/download", headers=H)
    assert r.status_code == 409 and "not kept" in r.json()["detail"]
    assert w.dg.client.get(f"/api/dg/workspaces/{w.ws}/files/{files[0]['id']}/download", headers=H).status_code == 200
    assert float(w.values("i1", "amount")) == 103
    w.call("DELETE", f"files/{files[-1]['id']}")  # its file is gone already
    w.call("DELETE", "")
    with w.dg.rt.engine.connect() as conn:
        assert not conn.execute(sa.select(T.workspaces).where(T.workspaces.c.id == w.ws)).all()


def test_an_old_file_that_could_not_be_deleted_is_tried_again(w, monkeypatch):
    monkeypatch.setattr(I, "KEEP_FILES", 1)
    w.new()
    w.send(rows=ROWS)
    store, delete, tried = w.dg.rt.store, w.dg.rt.store.delete, []

    def fails(key):
        tried.append(key)
        raise OSError("no answer")
    monkeypatch.setattr(store, "delete", fails)
    for n in range(3):
        w.send(rows=[ROWS[0] | {"amount": 100 + n}])
        w.load()
    assert tried and all(f["size_bytes"] for f in w.call("GET", "files")["items"]), "still there, so it still counts"
    monkeypatch.setattr(store, "delete", delete)
    w.send(rows=[ROWS[0] | {"amount": 7}])
    w.load()
    assert sum(f["size_bytes"] > 0 for f in w.call("GET", "files")["items"]) == 2, "the new one, and the one in use while it was pulled"


def test_deleting_the_source_deletes_what_was_sent_but_not_what_was_loaded(w):
    w.new()
    w.send(rows=ROWS)
    w.load()
    w.call("DELETE", f"sources/{w.sid}")
    assert w.table() == [] and "i1" in w.keys()
    w.send(rows=ROWS, expect=401)


def test_the_size_of_one_column_counts_the_quotes_around_every_value():
    for names in (["code"], ["order|line"], ["a", "b"]):
        rows = [{n: v for n in names} for v in ("x", "a;b", 'say "x"', "long, one")] * 20
        size = sum(I._weight(r) for r in rows)
        assert len(S.as_csv(names, [list(r.values()) for r in rows])) <= I._as_file(size, len(rows), names)


def test_one_name_in_quotes_that_needs_none_is_the_name_of_a_column():
    got = extract_csv(b'"code"\na;b\nc;d\n', "t.csv", 100).tables[0]  # as earlier versions wrote it
    assert got.columns == ["code"] and [r["code"] for r in got.rows] == ["a;b", "c;d"]

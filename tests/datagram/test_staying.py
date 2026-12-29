"""A pulled version in which little changed takes over the id of the one before it. Everything else must be as if it had not."""
from __future__ import annotations

import random

import pytest
import sqlalchemy as sa

from dragdata.datagram import bulk, carry
from dragdata.datagram import db as T
from dragdata.datagram import sources as S

from .test_intake import Pushing


def row(i, **kw):
    return {"invoice_id": f"INV-{i}", "customer_id": f"C{i % 4}", "customer_name": f"Buyer {i % 4}", "amount": i * 100, "status": "open"} | kw


CHANGES = {
    "one amount": {"rows": [row(3, amount=999, status="paid")]},
    "another customer": {"rows": [row(3, customer_id="C1", customer_name="Buyer 1")]},
    "a new customer": {"rows": [row(3, customer_id="C9", customer_name="Buyer 9")]},
    "a new row in the middle": {"rows": [row(17000)]},
    "rows gone and added": {"rows": [row(77, customer_id="C7", customer_name="Buyer 7")], "remove": ["INV-1", "INV-9"]},
    "only rows gone": {"remove": ["INV-2", "INV-40"]},
    "a name that differs": {"rows": [row(3, customer_name="Buyer three")]},
    "an empty value": {"rows": [row(3, amount=None)]},
}


def world(w) -> dict:
    """All that is stored about the files, with the order of the versions in place of their ids."""
    ws = w.ws
    with w.dg.rt.engine.connect() as conn:
        def all_(t):
            return conn.execute(sa.select(t).where(t.c.workspace_id == ws)).all()
        files = {f.id: n for n, f in enumerate(sorted(all_(T.files), key=lambda f: f.created_at))}
        title = {o.id: o.key_value for o in all_(T.objects)}
        records = {r.id: r for r in all_(T.records)}
        runs = {n: files[r.file_id] for n, r in enumerate(sorted((r for r in all_(T.source_runs) if r.file_id), key=lambda r: r.started_at))}

        def stands(evidence):
            return str(sorted((files[e["file_id"]], records[e["record_id"]].data["invoice_id"], str(e["location"])) for e in evidence))
        return {
            "files": sorted((files[f.id], f.status, f.sha256, f.size_bytes, files.get(f.supersedes), f.summary.get("rows"), f.extraction_version) for f in all_(T.files)),
            "tables": sorted((files[d.file_id], d.row_count, str(d.columns), str(d.profile)) for d in all_(T.datasets)),
            "columns": sorted((files[d.file_id], m.source_column, m.kind, m.property_name) for d in all_(T.datasets) for m in all_(T.mappings) if m.dataset_id == d.id),
            "schemas": sorted((files[v.file_id], files[d.file_id]) for d in all_(T.datasets) for v in all_(T.schema_versions) if v.dataset_id == d.id),
            "loads": sorted((files[j.file_id], j.state) for j in all_(T.jobs)),
            "events": sorted((files[e.file_id], e.state, e.message) for e in all_(T.job_events) if e.file_id),
            "gaps": sorted(files[g.file_id] for g in all_(T.knowledge_gaps)),
            "runs": runs,
            "objects": sorted((o.key_value, o.title, o.status, str(sorted(o.properties.items())), len(o.conflicts), o.source_count, o.version) for o in all_(T.objects)),
            "values": sorted((title[a.object_id], a.property, str(a.value), files[a.file_id], a.active, records[a.record_id].row_number, str(a.location)) for a in all_(T.assertions)),
            "records": sorted((files[r.file_id], r.row_number, str(r.data), str(r.location)) for r in records.values()),
            "links": sorted((title[k.source_id], title[k.target_id], k.status, stands(k.evidence)) for k in all_(T.links)),
        }


def pushing(dg, name):
    w = Pushing(dg)
    w.ws = dg.workspace(name)
    w.new()
    w.send(rows=[row(i) for i in range(1, 61)])
    w.load()
    return w


def current(w):
    f = T.files.c
    with w.dg.rt.engine.connect() as conn:
        return conn.execute(sa.select(T.files).where(f.workspace_id == w.ws, f.status == "COMPLETED", f.deleted_at.is_(None))).one()


@pytest.mark.parametrize("change", CHANGES)
def test_all_that_is_stored_says_the_same(dg, monkeypatch, change):
    seen, ids = [], []
    for name in ("a", "b"):
        w = pushing(dg, name)
        first = current(w).id
        w.send(**CHANGES[change])
        w.load()
        w.send(rows=[row(5, amount=1)])
        w.load()
        ids.append(first == current(w).id)
        seen.append(world(w))
        monkeypatch.setattr(carry, "_pulled", lambda *a: False)
    # A name that differs concerns every row of that customer, so too much is read again to be worth it.
    assert ids == [change != "a name that differs", False]
    for part in seen[0]:
        assert seen[0][part] == seen[1][part], part


def test_many_changes_one_after_the_other(dg, monkeypatch):
    seen = []
    for name in ("a", "b"):
        r = random.Random(7)
        w, n = pushing(dg, name), 60
        for _ in range(12):
            n += 1
            w.send(rows=[row(r.randrange(1, n), amount=r.randrange(9), customer_id=f"C{r.randrange(6)}", customer_name="") for _ in range(2)] + [row(n)],
                   remove=[f"INV-{r.randrange(100, 200)}"])
            w.load()
        seen.append(world(w))
        monkeypatch.setattr(carry, "_pulled", lambda *a: False)
    for part in seen[0]:
        assert seen[0][part] == seen[1][part], part


def test_only_what_changed_is_written(dg, monkeypatch):
    w = pushing(dg, "a")
    written = []
    before = bulk.update
    monkeypatch.setattr(bulk, "update", lambda conn, table, rows: (written.extend(table.name for _ in rows), before(conn, table, rows)))
    w.send(rows=[row(3, amount=999)])
    w.load()
    assert float(w.values("inv-3", "amount")) == 999
    assert len(written) <= 5, written


def test_the_newest_version_can_be_read_again_and_deleted(dg, monkeypatch):
    seen = []
    for name in ("a", "b"):
        w = pushing(dg, name)
        w.send(rows=[row(3, amount=999, customer_id="C9")])
        w.load()
        fid = current(w).id
        w.call("POST", f"files/{fid}/reprocess")
        dg.drain()
        again = world(w)
        w.call("DELETE", f"files/{fid}")
        dg.drain()
        seen.append((again["objects"], again["records"], again["links"], world(w)["objects"]))
        monkeypatch.setattr(carry, "_pulled", lambda *a: False)
    assert seen[0] == seen[1]


def test_a_load_that_fails_right_after_starts_over(dg, monkeypatch):
    from dragdata.datagram import pipeline
    w = pushing(dg, "a")
    fid, was = current(w).id, pipeline.suggest_duplicates
    monkeypatch.setattr(pipeline, "suggest_duplicates", lambda *a: 1 / 0)
    w.send(rows=[row(3, amount=999)])
    with dg.rt.engine.begin() as conn:
        conn.execute(T.data_sources.update().values(next_run_at=T.now()))
    S.pull_one(dg.rt.engine, dg.rt.store, dg.settings)
    dg.rt.worker.run_one()
    monkeypatch.setattr(pipeline, "suggest_duplicates", was)
    dg.drain()
    assert current(w).id == fid and float(w.values("inv-3", "amount")) == 999
    w.send(rows=[row(4, amount=998)])
    w.load()
    assert float(w.values("inv-4", "amount")) == 998 and w.last(w.sid)["file_id"] == current(w).id


def test_the_load_can_finish_before_the_pull_has_noted_its_file(dg):
    w = pushing(dg, "a")
    w.send(rows=[row(3, amount=999)])
    with dg.rt.engine.begin() as conn:
        conn.execute(T.data_sources.update().values(next_run_at=T.now()))

    class Quick:
        """The worker loads whatever waits before the pull can write again."""
        def __getattr__(self, name):
            return getattr(dg.rt.engine, name)

        def begin(self):
            loaded.extend(dg.drain() or [])
            return dg.rt.engine.begin()
    loaded: list = []
    S.pull_one(Quick(), dg.rt.store, dg.settings)
    assert float(w.values("inv-3", "amount")) == 999  # it was loaded already
    assert w.last(w.sid)["file_id"] == current(w).id


def test_an_uploaded_file_keeps_its_own_id(dg):
    ws = dg.workspace("a")
    text = "invoice_id,amount\n" + "".join(f"I{i},{i}\n" for i in range(50))
    first = dg.upload(ws, [("invoices.csv", text.encode())])[0]
    second = dg.upload(ws, [("invoices.csv", text.replace("I3,3\n", "I3,4\n").encode())])[0]
    states = {f["id"]: f["status"] for f in dg.client.get(f"/api/dg/workspaces/{ws}/files").json()["items"]}
    assert states[second["file_id"]] == "COMPLETED" and first != second


def test_an_uploaded_file_keeps_its_id_when_a_pull_follows_it(dg):
    w = Pushing(dg)
    w.ws = dg.workspace("a")
    rows = [row(i) for i in range(1, 61)]
    text = S.as_written(list(rows[0]), [[str(v) for v in r.values()] for r in rows]).encode()
    mine = dg.upload(w.ws, [("Invoices.csv", text)])[0]["file_id"]
    w.new()
    w.send(rows=[row(3, amount=999) if r is rows[2] else r for r in rows])
    w.load()
    with dg.rt.engine.connect() as conn:
        f = conn.execute(sa.select(T.files).where(T.files.c.id == mine)).one()
    assert (f.status, f.supersedes, dg.rt.store.read(f.storage_key, 10**6)) == ("SUPERSEDED", None, text)
    pulled = current(w).id
    assert w.last(w.sid)["file_id"] == pulled != mine
    w.send(rows=[row(4, amount=998)])
    w.load()
    assert current(w).id == pulled  # both are pulled now


# --------------------------------------------------------------------------- the order of the rows
def test_rows_stay_in_their_place():
    def f(*r):
        return S.as_written(["id", "n"], [list(x) for x in r]).encode()
    last = f("c3", "a1", "b2", "d4")
    assert S.in_place(f("a1", "b2", "c3", "d4"), last) == last
    assert S.in_place(f("a9", "b2", "c3", "d4"), last) == f("c3", "a9", "b2", "d4")
    assert S.in_place(f("a0", "a1", "b2", "c3", "d4"), last) == f("c3", "a1", "b2", "d4", "a0")
    assert S.in_place(f("b2", "c3", "d4"), last) == f("c3", "d4", "b2")  # the last one goes to the free place
    assert S.in_place(f("a1", "b2"), last) == f("b2", "a1")
    assert S.in_place(f("a1", "a1", "b2", "c3", "d4"), last) == f("c3", "a1", "b2", "d4", "a1")
    assert S.in_place(f("x1"), last) == f("x1") and S.in_place(f("a1"), f()) == f("a1")
    other = S.as_written(["id", "m"], [["a", "1"]]).encode()
    assert S.in_place(f("b2", "a1"), other) == f("b2", "a1")


@pytest.mark.parametrize("seed", range(30))
def test_no_row_is_lost_or_made_up(seed):
    r = random.Random(seed)
    cells = ["", "a", "b", 'q"q', "x,y", "two\nlines", " s "]

    def some():
        return [[r.choice(cells), r.choice(cells)] for _ in range(r.randrange(12))]
    rows, last = some(), some()
    import csv
    import io
    got = S.in_place(S.as_written(["id", "n"], rows).encode(), S.as_written(["id", "n"], last).encode())
    assert sorted(list(csv.reader(io.StringIO(got.decode(), newline="")))[1:]) == sorted(rows)

"""A newer version of a file: rows that say the same are moved to it. The graph must be as if everything was read again."""
from __future__ import annotations

import pytest
import sqlalchemy as sa

from dragdata.datagram import bulk, carry
from dragdata.datagram import db as T


def READ_ALL(conn, old_id, *args):
    """What ``unchanged`` answers when it finds nothing to keep."""
    return carry.Carried(set(), args[6], args[8], old_id)


HEAD = "invoice_id,customer_id,customer_name,amount,status,due_date\n"


def rows(change: dict[int, str] | None = None, skip=(), extra=(), n=30) -> bytes:
    lines = [f"INV-{i},C{i % 4},Buyer {i % 4},{i * 100},open,2026-0{i % 9 + 1}-14" for i in range(1, n + 1) if i not in skip]
    for i, text in (change or {}).items():
        lines = [text if x.startswith(f"INV-{i},") else x for x in lines]
    return (HEAD + "\n".join([*lines, *extra]) + "\n").encode()


def load(dg, ws, *versions, name="invoices.csv"):
    for v in versions:
        f = dg.upload(ws, [(name, v)])[0]
    return dg.client.get(f"/api/dg/workspaces/{ws}/files").json()["items"][0]["summary"] if f else {}


def graph(dg, ws) -> dict:
    """What can be seen, without ids that differ each time."""
    with dg.rt.engine.connect() as conn:
        title = {o.id: f"{o.key_value}" for o in conn.execute(sa.select(T.objects).where(T.objects.c.workspace_id == ws))}
        files = {f.id: (f.filename, f.status) for f in conn.execute(sa.select(T.files).where(T.files.c.workspace_id == ws))}
        rec = {r.id: r.row_number for r in conn.execute(sa.select(T.records).where(T.records.c.workspace_id == ws))}
        current = {d.id: d.name for d in conn.execute(sa.select(T.datasets).where(T.datasets.c.workspace_id == ws))}
        return {
            "objects": sorted((o.key_value, o.title, o.status, o.is_stub, str(sorted(o.properties.items(), key=str)), len(o.conflicts), o.source_count)
                              for o in conn.execute(sa.select(T.objects).where(T.objects.c.workspace_id == ws))),
            "values": sorted((title[a.object_id], a.property, str(a.value), rec.get(a.record_id), str(sorted(a.location.items())), files[a.file_id])
                             for a in conn.execute(sa.select(T.assertions).where(T.assertions.c.workspace_id == ws, T.assertions.c.active.is_(True)))),
            "links": sorted((title[x.source_id], title[x.target_id], x.status, str(sorted((files[e["file_id"]], rec[e["record_id"]], str(e["location"])) for e in x.evidence)))
                            for x in conn.execute(sa.select(T.links).where(T.links.c.workspace_id == ws))),
            "records": sorted((current[r.dataset_id], r.row_number, str(r.data), str(r.location)) for r in conn.execute(
                sa.select(T.records).where(T.records.c.workspace_id == ws)) if files[r.file_id][1] != "SUPERSEDED"),
        }


CHANGES = {
    "one amount": rows({3: "INV-3,C3,Buyer 3,999,paid,2026-04-14"}),
    "another customer": rows({3: "INV-3,C1,Buyer 1,300,open,2026-04-14"}),
    "rows gone and added": rows(skip=(1, 2, 9), extra=["INV-77,C9,Buyer 9,5,open,2026-01-01"]),
    "other order": HEAD.encode() + b"\n".join(reversed(rows().split(b"\n")[1:-1])) + b"\n",
    "the last row of a customer": rows(skip=(4, 8, 12, 16, 20, 24, 28)),
    "a name that differs": rows({3: "INV-3,C3,Buyer three,300,open,2026-04-14"}),
    "an empty value": rows({3: "INV-3,C3,Buyer 3,,open,"}),
}


@pytest.mark.parametrize("change", CHANGES)
def test_the_graph_is_the_same_as_after_reading_everything(dg, monkeypatch, change):
    a, b = dg.workspace("a"), dg.workspace("b")
    stats = load(dg, a, rows(), CHANGES[change])
    assert stats["rows_unchanged"] >= 15
    monkeypatch.setattr(carry, "unchanged", READ_ALL)
    load(dg, b, rows(), CHANGES[change])
    left, right = graph(dg, a), graph(dg, b)
    for part in left:
        assert left[part] == right[part], part


def test_someone_named_in_other_rows_of_the_same_table(dg, monkeypatch):
    def staff(first="Asha"):
        lines = [f"E{i},{first if i == 1 else f'Name {i}'},E{1 if i < 9 else 2},{'Asha' if i < 9 else 'Name 2'}" for i in range(1, 31)]
        return ("employee_id,employee_name,manager_employee_id,manager_name\n" + "\n".join(lines) + "\n").encode()
    seen = []
    for name in ("a", "b"):
        ws = dg.workspace(name)
        stats = load(dg, ws, staff(), staff("Asha R"), name="staff.csv")
        seen.append(graph(dg, ws))
        if name == "a":
            assert stats["rows_unchanged"] >= 15
        monkeypatch.setattr(carry, "unchanged", READ_ALL)
    assert seen[0] == seen[1]


def test_a_disagreement_does_not_go_back_and_forth(dg):
    """The same content again must show the same, also when two rows name one customer differently."""
    ws = dg.workspace()
    v = CHANGES["a name that differs"]
    load(dg, ws, rows(), v)
    before = graph(dg, ws)["objects"]
    load(dg, ws, v.replace(b"INV-20,C0,Buyer 0,2000", b"INV-20,C0,Buyer 0,2001"))
    after = graph(dg, ws)["objects"]
    assert [o for o in before if o[0] != "inv-20"] == [o for o in after if o[0] != "inv-20"]


def test_values_keep_the_day_they_were_first_read_and_nothing_is_stored_twice(dg):
    ws = dg.workspace()
    load(dg, ws, rows())
    with dg.rt.engine.connect() as conn:
        first = {(a.object_id, a.property, a.record_id): a.created_at for a in conn.execute(sa.select(T.assertions))}
    load(dg, ws, rows({3: "INV-3,C3,Buyer 3,999,open,2026-04-14"}), rows({3: "INV-3,C3,Buyer 3,999,paid,2026-04-14"}))
    with dg.rt.engine.connect() as conn:
        now = {(a.object_id, a.property, a.record_id): a.created_at for a in conn.execute(sa.select(T.assertions))}
        assert conn.execute(sa.select(sa.func.count()).select_from(T.records)).scalar() == 32  # 30, and two versions of a row
    assert first.items() <= now.items() and len(now) == len(first) + 2 * (len(first) // 30)


@pytest.mark.parametrize("first, second", [
    (rows(), rows().replace(b"status", b"state")),  # another column
    (rows(), rows({3: "INV-3,C3,Buyer 3,300,open,04/13/2026"})),  # the column is read in another way
    (b"city,amount\n" + b"Pune,1\n" * 20, b"city,amount\n" + b"Pune,1\n" * 21),  # no key
    (rows(), rows(extra=["INV-5,C1,Buyer 1,501,open,2026-06-14"])),  # a key that repeats
    (rows(), rows({i: f"INV-{i},C1,Buyer 1,7,open,2026-01-14" for i in range(1, 20)}))])  # most rows changed
def test_everything_is_read_again_when_a_row_could_mean_something_else(dg, first, second):
    assert not load(dg, dg.workspace(), first, second).get("rows_unchanged")


def test_another_file_that_disagrees(dg, monkeypatch):
    """The newest file wins a disagreement, also about a row that did not change."""
    other = b"invoice_id,status\nINV-3,paid\nINV-4,open\n"
    seen = []
    for name in ("a", "b"):
        ws = dg.workspace(name)
        load(dg, ws, rows())
        load(dg, ws, other, name="ledger.csv")
        load(dg, ws, rows({9: "INV-9,C1,Buyer 1,1,open,2026-01-14"}))
        seen.append(graph(dg, ws))
        monkeypatch.setattr(carry, "unchanged", READ_ALL)
    assert seen[0]["objects"] == seen[1]["objects"] and seen[0]["values"] == seen[1]["values"]


def test_reading_the_newer_version_again_and_deleting_it(dg):
    ws = dg.workspace()
    load(dg, ws, rows(), rows({3: "INV-3,C3,Buyer 3,999,open,2026-04-14"}))
    before = graph(dg, ws)
    f = dg.client.get(f"/api/dg/workspaces/{ws}/files").json()["items"][0]["id"]
    from .conftest import H
    assert dg.client.post(f"/api/dg/workspaces/{ws}/files/{f}/reprocess", headers=H).status_code == 200
    dg.drain()
    assert graph(dg, ws) == before
    assert dg.client.delete(f"/api/dg/workspaces/{ws}/files/{f}", headers=H).status_code == 200
    assert {o[2] for o in graph(dg, ws)["objects"]} == {"retired"} and graph(dg, ws)["values"] == []


def test_bulk_writes_store_what_insert_and_update_do(dg):
    ws = dg.workspace()
    odd = {"a": None, "b": [1, 2.5, True], "c": "tab\t \\ line\nक ₹ \u2028", "d": {"x": "\\N"}}
    base = {"workspace_id": ws, "actor_id": None, "action": "x", "created_at": T.now()}
    made = [{**base, "target": f"t{i}\\N\t", "detail": odd} for i in range(60)]
    with dg.rt.engine.begin() as conn:
        t = T.job_events
        got = [{"workspace_id": ws, "state": f"s{i}", "message": f"m{i}\t\\N", "detail": odd, "created_at": T.now()} for i in range(60)]
        bulk.insert(conn, t, got)
        rows_ = conn.execute(sa.select(t).where(t.c.workspace_id == ws, t.c.state.in_([g["state"] for g in got]))).all()
        assert len(rows_) == 60 and all(r.detail == odd and r.message.endswith("\t\\N") and r.file_id is None for r in rows_) and made
        bulk.update(conn, t, [{"id": r.id, "message": f"new {r.state}", "detail": None, "file_id": None} for r in rows_])
        again = conn.execute(sa.select(t).where(t.c.id.in_([r.id for r in rows_]))).all()
        assert all(r.message == f"new {r.state}" and r.detail is None for r in again)
        bulk.insert(conn, t, [])
        bulk.update(conn, t, [])

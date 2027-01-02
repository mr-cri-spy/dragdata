"""Records that a file says nothing new about are not worked out again, and new ones are written once. What is stored must be
as if every record had been worked out from all that is known about it."""
from __future__ import annotations

import io

import openpyxl
import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T
from dragdata.datagram import pipeline as P

from .conftest import H
from .test_carry import graph

HEAD = "invoice_id,customer_id,customer_name,amount,status,due_date\n"


def rows(first=1, last=60, change=None, extra=()) -> bytes:
    lines = [(change or {}).get(i, f"INV-{i},C{i % 7},Buyer {i % 7},{i * 100},open,2026-0{i % 9 + 1}-14") for i in range(first, last + 1)]
    return (HEAD + "\n".join([*lines, *extra]) + "\n").encode()


CUSTOMERS = b"customer_id,customer_name,city\n" + b"".join(b"C%d,Buyer %d,Pune\n" % (i, i) for i in range(9))
STAFF = b"employee_id,name,manager_employee_id\n" + b"".join(b"E%d,Name %d,E%d\n" % (i, i, i // 4) for i in range(1, 40))

FILES = {
    "invoices about known customers": [("customers.csv", CUSTOMERS), ("a.csv", rows()), ("b.csv", rows(61, 120))],
    "customers after their invoices": [("a.csv", rows()), ("customers.csv", CUSTOMERS), ("b.csv", rows(61, 120))],
    "a customer with another name": [("customers.csv", CUSTOMERS), ("a.csv", rows()), ("b.csv", rows(61, 120, {
        64: "INV-64,C1,Buyer one,6400,open,2026-02-14"}))],
    "a disagreement that is there already": [("a.csv", rows(change={8: "INV-8,C1,Buyer one,800,open,2026-02-14"})), ("b.csv", rows(61, 90)),
                                             ("c.csv", rows(91, 120))],
    "a key in two rows": [("a.csv", rows(extra=["INV-3,C3,Buyer 3,1,paid,2026-04-14", "INV-4,C4,Buyer 4,400,open,2026-05-14"]))],
    "empty values": [("a.csv", rows(change={5: "INV-5,C5,,,,", 6: "INV-6,,,,,"})), ("b.csv", rows(61, 90, {61: "INV-61,C5,,,open,"}))],
    "the same rows in another file": [("a.csv", rows()), ("b.csv", rows(change={9: "INV-9,C2,Buyer 2,900.5,open,2026-01-14"}))],
    "a newer version": [("a.csv", rows()), ("a.csv", rows(5, 70, {7: "INV-7,C6,Buyer 6,701,paid,2026-08-14"}))],
    "rows that point to rows of the same table": [("staff.csv", STAFF), ("staff.csv", STAFF.replace(b"Name 9,", b"Name nine,"))],
    "no key": [("notes.csv", b"day,city,amount\n" + b"".join(b"2026-01-%02d,Pune,%d\n" % (i % 28 + 1, i % 5) for i in range(40)))],
}


def stored(dg, ws) -> dict:
    """All that is kept about the records, without what differs each time."""
    with dg.rt.engine.connect() as conn:
        o, v, r = T.objects.c, T.object_versions.c, T.review_tasks.c
        key = {x.id: x.key_value for x in conn.execute(sa.select(o.id, o.key_value).where(o.workspace_id == ws))}
        return {**graph(dg, ws),
                "disagreements": sorted((x.key_value, x.version, str([(c["property"], [w["value"] for w in c["values"]]) for c in x.conflicts]))
                                        for x in conn.execute(sa.select(T.objects).where(o.workspace_id == ws))),
                "history": sorted((key[x.object_id], x.version, str(sorted(x.properties.items())), str(sorted(x.changed.items())), x.reason)
                                  for x in conn.execute(sa.select(T.object_versions).where(v.workspace_id == ws))),
                "questions": sorted((x.kind, x.status, x.title) for x in conn.execute(sa.select(T.review_tasks).where(r.workspace_id == ws)))}


def summaries(dg, ws) -> list:
    return [f["summary"] for f in dg.client.get(f"/api/dg/workspaces/{ws}/files").json()["items"]]


def slowly(monkeypatch):
    monkeypatch.setattr(P.V, "in_use", lambda conn, ws: True)  # as in a workspace where rows have dates of their own


@pytest.mark.parametrize("what", FILES)
def test_what_is_stored_is_the_same(dg, monkeypatch, what):
    a, b = dg.workspace("a"), dg.workspace("b")
    for f in FILES[what]:
        dg.upload(a, [f])
    slowly(monkeypatch)
    for f in FILES[what]:
        dg.upload(b, [f])
    left, right = stored(dg, a), stored(dg, b)
    for part in left:
        assert left[part] == right[part], part
    assert summaries(dg, a) == summaries(dg, b)


def worked_out(monkeypatch) -> list[int]:
    seen, real = [], P.recompute_objects

    def counted(conn, ws, ids, *args, **kwargs):
        seen.append(len(ids))
        return real(conn, ws, ids, *args, **kwargs)
    monkeypatch.setattr(P, "recompute_objects", counted)
    return seen


def test_only_what_changed_is_worked_out(dg, monkeypatch):
    ws, seen = dg.workspace(), worked_out(monkeypatch)
    dg.upload(ws, [("customers.csv", CUSTOMERS)])
    dg.upload(ws, [("a.csv", rows())])
    dg.upload(ws, [("b.csv", rows(61, 120, {64: "INV-64,C1,Buyer one,6400,open,2026-02-14"}))])
    assert seen == [0, 0, 1]  # the invoices say the names that are known, and then one customer has two


def test_many_known_records_are_compared_in_parts(dg, monkeypatch):
    """A record can agree in one part and disagree in the next, or the other way round."""
    a, b = dg.workspace("a"), dg.workspace("b")
    monkeypatch.setattr(P, "KNOWN_AT_ONCE", 1)
    monkeypatch.setattr(P, "ROWS_AT_ONCE", 7)
    files = [("customers.csv", CUSTOMERS), ("a.csv", rows()), ("b.csv", rows(61, 120, {
        64: "INV-64,C1,Buyer one,6400,open,2026-02-14", 118: "INV-118,C6,Buyer six,11800,open,2026-02-14"}))]
    for f in files:
        dg.upload(a, [f])
    slowly(monkeypatch)
    for f in files:
        dg.upload(b, [f])
    left, right = stored(dg, a), stored(dg, b)
    for part in left:
        assert left[part] == right[part], part


def test_a_merged_record_is_worked_out(dg, monkeypatch):
    """A person's decision about a record stands when a later file mentions it."""
    kept = []
    for name in ("a", "b"):
        ws = dg.workspace(name)
        dg.upload(ws, [("customers.csv", CUSTOMERS), ("a.csv", rows())])
        with dg.rt.engine.connect() as conn:
            ids = {k: i for i, k in conn.execute(sa.select(T.objects.c.id, T.objects.c.key_value).where(T.objects.c.workspace_id == ws))}
        r = dg.client.post(f"/api/dg/workspaces/{ws}/objects/{ids['c1']}/merge", json={"other_id": ids["c2"]}, headers=H)
        assert r.status_code == 200, r.text
        dg.upload(ws, [("b.csv", rows(61, 120))])
        kept.append(stored(dg, ws))
        slowly(monkeypatch)
    assert kept[0] == kept[1]


def test_ids_of_loaded_rows_come_in_order():
    ids = [T.row_id("as") for _ in range(2_000)]
    assert len(set(ids)) == len(ids) and all(len(x) == 25 for x in ids)
    assert [x[:16] for x in ids] == sorted(x[:16] for x in ids)
    with T.ids_from("seed"):
        first = T.row_id("as")
    with T.ids_from("seed"):
        assert T.new_id("as") == first  # a draft that is made again gives the same ids


def test_indexes_that_others_cover_are_dropped(dg):
    def there() -> set[str | None]:
        found = sa.inspect(dg.rt.engine)
        return {x["name"] for t in ("source_assertions", "extracted_records") for x in found.get_indexes(t)}
    with dg.rt.engine.begin() as conn:
        conn.exec_driver_sql("CREATE INDEX ix_source_assertions_object_id ON source_assertions (object_id)")
    assert "ix_source_assertions_object_id" in there()
    T.migrate(dg.rt.engine)
    assert {"ix_assert_obj_prop", "ix_records_ds_row"} <= there() and not there() & {*T.COVERED}


def test_a_title_that_a_later_table_brings_is_given_to_all(dg, monkeypatch):
    """The first table of the second file is compared when its type has no title yet, and the second table brings one."""
    monkeypatch.setattr(P, "KNOWN_AT_ONCE", 1)
    first = "client_id,city\n" + "".join(f"C{i},Place {i}\n" for i in range(30))
    workbook = openpyxl.Workbook()
    for sheet, column, ids in ((workbook.active, "city", range(30)), (workbook.create_sheet("More"), "label", range(30, 40))):
        sheet.append(["client_id", column])
        for i in ids:
            sheet.append([f"C{i}", f"Place {i}"])
    both = io.BytesIO()
    workbook.save(both)
    found = []
    for name in ("a", "b"):
        if name == "b":
            slowly(monkeypatch)
        ws = dg.workspace(name)
        dg.upload(ws, [("clients.csv", first.encode())])
        t = dg.client.get(f"/api/dg/workspaces/{ws}/ontology").json()["object_types"][0]
        assert t["title_property"] is None
        r = dg.client.post(f"/api/dg/workspaces/{ws}/ontology/types/{t['id']}/rename-property", json={"property": "city", "to": "label"}, headers=H)
        assert r.status_code == 200, r.text
        dg.upload(ws, [("clients.xlsx", both.getvalue())])
        found.append(stored(dg, ws))
        with dg.rt.engine.connect() as conn:
            assert conn.execute(sa.select(T.object_types.c.title_property).where(T.object_types.c.id == t["id"])).scalar() == "label"
            assert "Place 0" in conn.execute(sa.select(T.objects.c.title).where(T.objects.c.workspace_id == ws)).scalars().all()
    for part in found[0]:
        assert found[0][part] == found[1][part], part

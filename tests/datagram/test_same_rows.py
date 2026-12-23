"""Rows without a key of their own, such as order lines, can be the same and still both count."""
from __future__ import annotations

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T
from dragdata.datagram.profiling import table_concept

from .conftest import H
from .test_knowledge import Two

LINES = "order_id,product_id,quantity\nO1,P1,2\nO1,P1,2\nO1,P2,5\nO2,P1,3\n"


@pytest.fixture
def w(dg, monkeypatch):
    x = Two(dg, monkeypatch)
    x.load("orders.csv", "order_id,city\nO1,Pune\nO2,Delhi\n")
    x.load("products.csv", "product_id,name\nP1,Bolt\nP2,Nut\n")
    x.load("order_lines.csv", LINES)
    return x


def quantities(w):
    o, t = T.objects.c, T.object_types.c
    with w.dg.rt.engine.connect() as conn:
        rows = conn.execute(sa.select(o.properties).join(T.object_types, t.id == o.object_type_id).where(
            t.name == "Line", o.status == "active", o.workspace_id == w.ws)).scalars().all()
    return sorted(p["quantity"] for p in rows)


def findings(w, name):
    d = T.datasets.c
    with w.dg.rt.engine.connect() as conn:
        found = conn.execute(sa.select(d.quality).where(d.workspace_id == w.ws, d.name == name).order_by(d.created_at.desc())).scalars().first()
    return {q["code"]: q["message"] for q in found}


def test_two_rows_that_are_the_same_both_count_and_the_owner_is_told(w):
    assert quantities(w) == [2, 2, 3, 5]
    told = findings(w, "order_lines")
    assert list(told) == ["REPEATED_ROWS"] and told["REPEATED_ROWS"].startswith("1 row(s)")
    with w.dg.rt.engine.connect() as conn:  # they are not offered as one thing entered twice
        assert not conn.execute(sa.select(sa.func.count()).select_from(T.review_tasks).where(
            T.review_tasks.c.kind == "duplicate")).scalar_one()


def test_a_newer_file_with_one_copy_less_takes_one_away(w):
    w.load("order_lines.csv", LINES.replace("O1,P1,2\n", "", 1))
    assert quantities(w) == [2, 3, 5] and findings(w, "order_lines") == {}
    w.load("order_lines.csv", LINES + "O1,P1,2\n")
    assert quantities(w) == [2, 2, 2, 3, 5]
    assert findings(w, "order_lines")["REPEATED_ROWS"].startswith("2 row(s)")


def test_the_same_rows_in_another_file_count_once_and_the_owner_is_told(w):
    w.load("order_lines_copy.csv", LINES + "O2,P2,9\n")
    assert quantities(w) == [2, 2, 3, 5, 9]
    assert findings(w, "order_lines_copy")["ROWS_ALREADY_LOADED"].startswith("4 row(s)")


def test_a_table_with_a_key_says_nothing_of_this(w):
    assert findings(w, "orders") == findings(w, "products") == {}


FEW = "order_id,product_id,quantity\nO1,P2,7\nO2,P1,8\n"  # each order happens to have one line


def test_a_later_month_is_read_like_the_one_before(w):
    w.load("order_lines_feb.csv", FEW)
    assert quantities(w) == [2, 2, 3, 5, 7, 8]
    d = next(d for d in w.get("datasets")["items"] if d["name"] == "order_lines_feb")
    assert d["object_type_id"] == next(x["object_type_id"] for x in w.get("datasets")["items"] if x["name"] == "order_lines")


def test_an_earlier_month_that_was_read_by_chance_is_named_and_can_be_read_again(dg, monkeypatch):
    x = Two(dg, monkeypatch)
    x.load("orders.csv", "order_id,city\nO1,Pune\nO2,Delhi\n")
    x.load("order_lines_jan.csv", FEW)
    assert quantities(x) == []  # taken for orders
    x.load("order_lines_feb.csv", LINES)
    told = findings(x, "order_lines_feb")
    assert set(told) == {"READ_DIFFERENTLY", "REPEATED_ROWS"} and "order_lines_jan.csv" in told["READ_DIFFERENTLY"]
    fid = next(f["id"] for f in x.get("files")["items"] if f["filename"] == "order_lines_jan.csv")
    assert dg.client.post(f"/api/dg/workspaces/{x.ws}/files/{fid}/reprocess", headers=H).status_code in (200, 202)
    dg.drain()
    assert quantities(x) == [2, 2, 3, 5, 7, 8]
    assert set(findings(x, "order_lines_feb")) == {"REPEATED_ROWS"}  # what was put right is no longer said


def test_the_finding_goes_when_the_file_it_names_is_deleted(dg, monkeypatch):
    x = Two(dg, monkeypatch)
    x.load("order_lines_jan.csv", FEW)
    x.load("order_lines_feb.csv", LINES)
    assert "READ_DIFFERENTLY" in findings(x, "order_lines_feb")
    fid = next(f["id"] for f in x.get("files")["items"] if f["filename"] == "order_lines_jan.csv")
    assert dg.client.delete(f"/api/dg/workspaces/{x.ws}/files/{fid}", headers=H).status_code == 200
    assert set(findings(x, "order_lines_feb")) == {"REPEATED_ROWS"}


@pytest.mark.parametrize("later", [
    "customer_id,name\nC1,Asha\nC1,Bose\nC2,Lotus\n",  # its own key repeats: the earlier file keeps it
    "customer_id,name\nC1,Asha\n,Asha\n,Bose\nC2,Lotus\n"])  # no key because of blanks, and nothing repeats
def test_nothing_is_promised_that_reading_again_cannot_do(dg, monkeypatch, later):
    x = Two(dg, monkeypatch)
    x.load("customers_jan.csv", "customer_id,name\nC1,Asha\nC2,Lotus\n")
    x.load("customers_feb.csv", later)
    assert "READ_DIFFERENTLY" not in findings(x, "customers_feb")


def test_a_dataset_with_a_name_of_its_own_still_counts_as_an_earlier_one(w):
    with w.dg.rt.engine.begin() as conn:  # as an upload with a dataset name stores it
        fid = conn.execute(sa.select(T.files.c.id).where(T.files.c.filename == "order_lines.csv")).scalar_one()
        conn.execute(T.files.update().where(T.files.c.id == fid).values(dataset_name="January purchases"))
        conn.execute(T.datasets.update().where(T.datasets.c.file_id == fid).values(name="January purchases"))
    w.load("order_lines_feb.csv", FEW)
    assert quantities(w) == [2, 2, 3, 5, 7, 8]


def test_many_small_files_do_not_push_out_what_an_early_one_showed(w):
    w.dg.upload(w.ws, [(f"order_lines_{i}.csv", f"order_id,product_id,quantity\nO1,P2,{i}\nO2,P1,{i}\n".encode())
                       for i in range(100, 155)])
    assert len(quantities(w)) == 4 + 2 * 55


def test_the_reason_names_no_column_or_table(w):
    """Everyone in the workspace reads it, and a column can be hidden from some of them."""
    w.load("order_lines_feb.csv", FEW)
    with w.dg.rt.engine.connect() as conn:
        said = [str(d) for d in conn.execute(sa.select(T.job_events.c.detail)).scalars() if "is unique here" in str(d)]
    assert said and not any("order_id" in x.split("is unique here")[1].split("identified by")[0] for x in said)
    assert all("a column that is unique here repeats in an earlier table" in x for x in said)


def test_a_corrected_file_with_its_own_key_gets_it_back(dg, monkeypatch):
    x = Two(dg, monkeypatch)
    x.load("customers.csv", "customer_id,name\nC1,Asha\nC1,Bose\nC2,Lotus\n")
    x.load("customers.csv", "customer_id,name\nC1,Asha\nC3,Bose\nC2,Lotus\n")
    items = x.get("objects")["items"]
    assert sorted(o["key"] for o in items if o["type"] == "Customer") == ["c1", "c2", "c3"]


def test_a_month_in_a_file_name_is_not_a_kind_of_thing():
    assert {table_concept(n) for n in ("order_lines", "order_lines_feb", "order lines jan 2026", "Sept_order_lines")} == {"line"}
    assert table_concept("May.csv".removesuffix(".csv")) == "may"

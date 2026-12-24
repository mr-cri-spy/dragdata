"""Which links DataGram knew of at the end of an earlier day."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T
from dragdata.datagram import link_history

from .conftest import H
from .test_knowledge import Two

ORDERS = "order_id,customer_id,amount\nO1,C1,10\nO2,C1,20\nO3,C2,30\n"


def _start(dg, monkeypatch):
    x = Two(dg, monkeypatch)
    x.day(str(date.today()))
    return x


@pytest.fixture
def w(dg, monkeypatch):
    x = _start(dg, monkeypatch)
    x.load("customers.csv", "customer_id,name\nC1,Asha Traders\nC2,Bose Metals\n")
    x.load("orders.csv", ORDERS)
    x.wait()
    return x


def links(w, key, ago, on=None):
    d = w.get(f"objects/{w.id(key)}/timeline", on=on or str(date.today()), known=str(date.today() - timedelta(days=ago)))["on"]
    return sorted(x["title"] for x in d["links"]), d["incomplete"]


def test_a_corrected_file_moves_a_link_and_the_past_keeps_it(w):
    w.load("orders.csv", ORDERS.replace("O2,C1", "O2,C2"))
    w.wait()
    assert links(w, "C1", 0) == links(w, "C1", 5) == (["O1"], False)
    assert links(w, "C1", 15) == (["O1", "O2"], False) and links(w, "C2", 15) == (["O3"], False)
    assert links(w, "C2", 5) == (["O2", "O3"], False)
    assert links(w, "C1", 25) == ([], False)  # nothing was loaded yet


def test_only_one_state_is_kept_for_each_day(w):
    before = w.dg.count(T.link_states)
    for who in ("C2", "C1", "C2"):
        w.load("orders.csv", ORDERS.replace("O2,C1", f"O2,{who}"))
    with w.dg.rt.engine.connect() as conn:
        rows = conn.execute(sa.select(T.link_states.c.link_id, sa.func.count()).group_by(T.link_states.c.link_id)).all()
    assert before == 0 and rows and all(n == 1 for _, n in rows)
    w.wait()
    assert links(w, "C1", 15) == (["O1", "O2"], False) and links(w, "C1", 5) == (["O1"], False)


def test_more_support_keeps_a_number_and_still_reads_back(w):
    w.load("orders-again.csv", ORDERS + "O4,C2,40\n")
    with w.dg.rt.engine.connect() as conn:
        kept = conn.execute(sa.select(T.link_states)).all()
    assert len(kept) == 3 and all(r.first == 1 and r.evidence == [] for r in kept)
    fid = next(f["id"] for f in w.get("files")["items"] if f["filename"] == "orders-again.csv")
    assert w.dg.client.delete(f"/api/dg/workspaces/{w.ws}/files/{fid}", headers=H).status_code in (200, 204)
    w.dg.drain()
    w.wait()
    assert links(w, "C1", 15) == links(w, "C1", 0) == (["O1", "O2"], False)


def test_merged_objects_had_their_own_links_before(w):
    a, b = w.id("C1"), w.id("C2")
    m = w.post(f"objects/{a}/merge", {"other_id": b})["merge_id"]
    w.wait()
    assert links(w, "C1", 5) == (["O1", "O2", "O3"], False) and links(w, "C1", 15) == (["O1", "O2"], False)
    w.post(f"merges/{m}/undo", {})
    w.wait()
    assert [links(w, "C1", n)[0] for n in (5, 15, 25)] == [["O1", "O2"], ["O1", "O2", "O3"], ["O1", "O2"]]
    assert [links(w, "C2", n)[0] for n in (5, 15, 25)] == [["O3"], [], ["O3"]]


def test_a_deleted_file_takes_its_links_out_of_the_past_too(w):
    fid = next(f["id"] for f in w.get("files")["items"] if f["filename"] == "orders.csv")
    assert w.dg.client.delete(f"/api/dg/workspaces/{w.ws}/files/{fid}", headers=H).status_code in (200, 204)
    w.dg.drain()
    w.wait()
    assert links(w, "C1", 15) == ([], False)
    with w.dg.rt.engine.connect() as conn:
        assert all(e == {"file_id": fid, "gone": True} for r in conn.execute(sa.select(T.link_states.c.evidence)).scalars() for e in r)


def test_what_cannot_be_placed_is_said(w):
    fid = next(f["id"] for f in w.get("files")["items"] if f["filename"] == "orders.csv")
    w.post(f"files/{fid}/reprocess", {})
    w.dg.drain()
    w.wait()
    assert links(w, "C1", 15) == ([], True) and links(w, "C1", 5) == (["O1", "O2"], False)


def test_changes_from_before_this_existed_are_said_to_be_missing(w):
    w.load("orders.csv", ORDERS.replace("O2,C1", "O2,C2"))
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.link_states.delete())
    w.wait()
    assert links(w, "C1", 15)[1] is True


def test_dates_in_the_rows_still_count(dg, monkeypatch):
    x = _start(dg, monkeypatch)
    text = "customer_id,name,manager_id,valid_from\nC1,Asha,M1,2025-01-01\nC1,Asha,M2,2025-06-01\n"
    x.load("managers.csv", "manager_id,manager_name\nM1,Ravi\nM2,Sita\nM3,Tara\n")
    x.load("customers.csv", text)
    x.wait()
    x.load("customers.csv", text.replace("M1", "M3"))
    x.wait()
    assert links(x, "C1", 15, "2025-03-01")[0] == ["Ravi"] and links(x, "C1", 5, "2025-03-01")[0] == ["Tara"]
    assert links(x, "C1", 15, "2025-08-01")[0] == links(x, "C1", 5, "2025-08-01")[0] == ["Sita"]


def test_a_link_made_by_an_action_and_undone(w):
    tid = w.get(f"objects/{w.id('O3')}")["type"]["id"]
    r = w.dg.client.put(f"/api/dg/workspaces/{w.ws}/action-types", headers=H, json={
        "name": "relate", "title": "Relate", "object_type_id": tid, "requires_approval": False,
        "parameters": [{"name": "to", "label": "To", "type": "object", "required": True}],
        "edits": [{"op": "add_link", "name": "related", "parameter": "to"}]})
    assert r.status_code == 200, r.text
    run = w.post("action-types/relate/runs", {"object_id": w.id("O3"), "parameters": {"to": w.id("O1")}})
    w.wait()
    w.post(f"action-runs/{run['id']}/undo", {})
    w.wait()
    assert [links(w, "O3", n)[0] for n in (0, 5, 15, 25)] == [["Bose Metals"], ["Bose Metals"], ["Bose Metals", "O1"], ["Bose Metals"]]


def _taken_out_long_ago(w):
    """O2 left C1 eight days after it was loaded, before DataGram kept the states of links."""
    with w.dg.rt.engine.begin() as conn:
        lk = T.links.c
        row = conn.execute(sa.select(lk.id, lk.created_at).where(sa.or_(lk.source_id == w.id("O2"), lk.target_id == w.id("O2")))).one()
        conn.execute(T.links.update().where(lk.id == row.id).values(status="removed", updated_at=row.created_at + timedelta(days=8)))
    w.wait()  # loaded 20 days ago, taken out 12 days ago


@pytest.mark.parametrize("then", ["nothing", "read again", "merged"])
def test_what_a_link_was_before_an_old_removal_is_said_to_be_unknown(w, then):
    _taken_out_long_ago(w)
    if then == "read again":
        w.load("orders-again.csv", ORDERS)
    elif then == "merged":
        w.post(f"objects/{w.id('C1')}/merge", {"other_id": w.id("C2")})
    assert links(w, "C1", 15) == (["O1"], True) and links(w, "C1", 5) == (["O1"], False)


def test_merging_and_undoing_in_one_day_keeps_one_state(w):
    a, b = w.id("C1"), w.id("C2")
    for _ in range(3):
        m = w.post(f"objects/{a}/merge", {"other_id": b})["merge_id"]
        w.post(f"merges/{m}/undo", {})
    assert w.dg.count(T.link_states) == 1  # O3 is the only link that moved
    w.wait()
    assert links(w, "C2", 15) == (["O3"], False) and links(w, "C1", 15) == (["O1", "O2"], False)


def test_adding_and_then_correcting_in_one_day_keeps_one_full_state(w):
    w.load("orders-again.csv", ORDERS + "O4,C2,40\n")
    for who in ("C2", "C1", "C2"):
        w.load("orders-again.csv", ORDERS.replace("O2,C1", f"O2,{who}"))
    with w.dg.rt.engine.connect() as conn:
        full = conn.execute(sa.select(sa.func.count()).where(T.link_states.c.first.is_(None)).group_by(T.link_states.c.link_id)).scalars().all()
    assert full and set(full) == {1}
    w.wait()
    assert links(w, "C1", 15) == (["O1", "O2"], False)


def _forget_states(w):
    """As if an older version of DataGram, which keeps no states of links, had made the changes so far."""
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.link_states.delete())


@pytest.mark.parametrize("how", ["corrected", "merged"])
def test_a_change_that_was_not_kept_stays_unknown_after_later_changes(w, how):
    if how == "corrected":  # the row of O3 too, or its link would not be touched
        w.load("orders.csv", ORDERS.replace("O2,C1", "O2,C2").replace("C2,30", "C2,31"))
    else:
        w.post(f"objects/{w.id('C2')}/merge", {"other_id": w.id("C1")})
    _forget_states(w)
    w.wait()
    assert links(w, "C2", 15)[1]
    w.load("orders-again.csv", ORDERS.replace("O2,C1", "O2,C2") + "O4,C2,40\n")
    w.wait()
    assert w.dg.count(T.link_states) and links(w, "C2", 25)[1]
    held = ["O2", "O3"] if how == "corrected" else ["O1", "O2", "O3"]
    assert links(w, "C2", 15) == (held, False) and links(w, "C2", 5) == ([*held, "O4"], False)


def test_a_file_that_an_older_version_deleted_counts_for_nothing(w):
    w.load("orders.csv", ORDERS.replace("O2,C1", "O2,C2"))
    w.wait()
    with w.dg.rt.engine.begin() as conn:  # it marks the file, and does not know of the states
        conn.execute(T.files.update().where(T.files.c.filename == "orders.csv").values(deleted_at=T.now()))
    assert links(w, "C1", 15) == ([], False)


def test_two_files_deleted_at_once_are_both_forgotten(w):
    """Each request reads the row before the other has written it, unless it is locked."""
    if w.dg.rt.engine.dialect.name != "postgresql":
        pytest.skip("SQLite has one writer at a time")
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.link_states.insert().values(
            id="ls_two", workspace_id=w.ws, link_id="lk_x", link_type_id="lt_x", source_id="a", target_id="b", status="active",
            evidence=[{"file_id": "f_one"}, {"file_id": "f_two"}], made=T.now(), since=T.now(), until=T.now()))

    def forget(fid):
        with w.dg.rt.engine.begin() as conn:
            link_history.file_forgotten(conn, w.ws, fid)

    with ThreadPoolExecutor(1) as pool, w.dg.rt.engine.begin() as conn:
        link_history.file_forgotten(conn, w.ws, "f_one")
        other = pool.submit(forget, "f_two")
        with pytest.raises(TimeoutError):
            other.result(timeout=1)  # it waits for the first to commit
        conn.commit()
        other.result(timeout=20)
    with w.dg.rt.engine.connect() as conn:
        left = conn.execute(sa.select(T.link_states.c.evidence).where(T.link_states.c.id == "ls_two")).scalar_one()
    assert left == [{"file_id": "f_one", "gone": True}, {"file_id": "f_two", "gone": True}]


def test_a_link_taken_out_by_an_older_version_on_the_day_of_a_merge_is_unknown(w):
    with w.dg.rt.engine.begin() as conn:
        lk = T.links.c
        conn.execute(T.links.update().where(sa.or_(lk.source_id == w.id("O2"), lk.target_id == w.id("O2")))
                     .values(status="removed", updated_at=T.now()))
    assert links(w, "C1", 5) == (["O1"], True)
    w.post(f"objects/{w.id('C1')}/merge", {"other_id": w.id("C2")})
    assert links(w, "C1", 5) == (["O1"], True)

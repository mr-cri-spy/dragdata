"""What a file would change, before it is uploaded. The preview must match the load, and leave nothing behind."""
from __future__ import annotations

import pytest

from dragdata.datagram import db as T
from dragdata.datagram import impact

from .conftest import H
from .test_impact import CUSTOMERS, ORDERS, _numbers, _state
from .test_impact import w as w  # noqa: PLC0414  the fixture

NEXT = b"order_id,customer_id,amount,channel\nO1,C1,100,web\nO2,C1,75,web\nO5,C3,20,shop\n"


def _try(w, name, data, status=200, client=None, ws=None):
    r = (client or w.c).post(f"/api/dg/workspaces/{ws or w.ws}/uploads/preview?filename={name}", content=data, headers=H)
    assert r.status_code == status, r.text
    return r.json()


def _by_type(w):
    out: dict = {}
    for o in w.get("objects?size=200")["items"]:
        out.setdefault(o["type"], set()).add(o["id"])
    return out


@pytest.mark.parametrize(("name", "data"), [
    ("orders.csv", NEXT), ("orders_new.csv", NEXT), ("customers.csv", b"customer_id,name,city\nC1,Asha Traders,Nashik\n"),
    ("refunds.csv", b"refund_id,order_id,amount\nR1,O1,5\n")])
def test_the_preview_matches_the_upload_and_leaves_nothing_behind(w, name, data):
    before, numbers, had = _state(w), _numbers(w), _by_type(w)
    types, links = w.get("ontology")["object_types"], w.get("graph/stats")
    seen = _try(w, name, data)
    assert _state(w) == before and w.get("ontology")["object_types"] == types and w.get("graph/stats") == links
    assert seen["measured"] and seen["measures_not_checked"] == 0
    w.dg.upload(w.ws, [(name, data)])
    now, have = _numbers(w), _by_type(w)
    listed = {m["name"]: m for m in seen["measures"]}
    for n, m in listed.items():
        assert (m["before"], m["after"]) == (numbers[n], now[n])
    assert all(numbers[n] == now[n] for n in numbers.keys() - listed.keys())  # nothing moved that was not listed
    counts = {o["type"]: o for o in seen["objects"]}
    for kind in had.keys() | have.keys():
        c = counts.get(kind, {"new": 0, "removed": 0})
        assert (c["new"], c["removed"]) == (len(have.get(kind, set()) - had.get(kind, set())),
                                            len(had.get(kind, set()) - have.get(kind, set()))), kind


def test_a_new_version_shows_what_it_replaces_and_its_columns(w):
    seen = _try(w, "orders.csv", NEXT)
    assert seen["replaces"]["filename"] == "orders.csv"
    table, = seen["tables"]
    assert (table["type"], table["rows"], table["columns_added"], table["columns_missing"]) == ("Order", 3, ["channel"], ["status"])
    order = next(o for o in seen["objects"] if o["type"] == "Order")
    assert order == {"type": "Order", "new": 1, "changed": 2, "removed": 0, "unchanged": 1}  # O3 is still in more.csv
    total = next(m for m in seen["measures"] if m["name"] == "total")
    assert (total["before"], total["after"], total["moved"]) == (250, 295, True)


def test_a_file_of_another_name_adds_to_the_graph(w):
    seen = _try(w, "orders_new.csv", NEXT)
    assert seen["replaces"] is None and seen["tables"][0]["columns_missing"] == []
    assert not any(o["removed"] for o in seen["objects"])


def test_the_same_content_changes_nothing(w):
    seen = _try(w, "again.csv", ORDERS)
    assert seen["measured"] is False and "orders.csv already holds exactly this content" in seen["note"]


def test_what_is_refused(w, monkeypatch):
    assert "Unsupported" in _try(w, "run.exe", b"x", 422)["detail"]
    assert "empty" in _try(w, "orders.csv", b"", 422)["detail"]
    _try(w, "orders.xlsx", b"not a workbook", 422)
    monkeypatch.setattr(impact, "MAX_BYTES", 10)
    assert "You can still upload" in _try(w, "orders.csv", NEXT, 413)["detail"]


def test_a_large_file_still_shows_its_columns(w, monkeypatch):
    monkeypatch.setattr(impact, "MAX_VALUES", 3)
    seen = _try(w, "orders.csv", NEXT)
    assert seen["measured"] is False and "too many" in seen["note"] and seen["tables"][0]["columns_missing"] == ["status"]


def test_a_large_earlier_version_counts_too(w, monkeypatch):
    one = NEXT.split(b"\nO2")[0] + b"\n"  # one row, over a version with many more values
    monkeypatch.setattr(impact, "MAX_VALUES", 6)
    seen = _try(w, "orders.csv", one)
    assert seen["measured"] is False and "the version it replaces holds" in seen["note"]
    assert seen["tables"][0]["columns_missing"] == ["status"]
    assert _try(w, "orders_new.csv", one)["measured"]


def test_a_very_wide_file_is_not_profiled(w, monkeypatch):
    monkeypatch.setattr(impact, "MAX_COLUMNS", 3)
    monkeypatch.setattr(impact, "_profiles", lambda t: pytest.fail("profiled"))
    seen = _try(w, "wide.csv", b"a,b,c,d\n")
    assert seen["measured"] is False and "4 columns" in seen["note"] and seen["tables"] == []


def test_what_others_change_meanwhile_is_not_counted(w, monkeypatch):
    engine, real, calls = w.dg.rt.engine, impact._links, []
    if engine.dialect.name != "postgresql":
        pytest.skip("SQLite lets nobody else write during a preview")

    def links(conn, ws):
        calls.append(1)
        if len(calls) == 2:  # the file has been tried, and the graph as it is comes next
            with engine.begin() as other:
                other.execute(T.links.update().where(T.links.c.workspace_id == ws).values(status="removed"))
        return real(conn, ws)
    expected = _try(w, "refunds.csv", b"refund_id,order_id,amount\nR1,O1,5\n")
    monkeypatch.setattr(impact, "_links", links)
    seen = _try(w, "refunds.csv", b"refund_id,order_id,amount\nR1,O1,5\n")
    assert len(calls) == 2 and seen["links_added"] == expected["links_added"] == 1 and seen["links_removed"] == 0


def test_a_property_hidden_during_the_preview_stops_the_answer(w, monkeypatch):
    editor, real = w.dg.new_user("ed@example.com"), impact.with_file
    w.call("POST", "members", {"email": "ed@example.com", "role": "editor"})

    def with_file(*args):
        seen = real(*args)
        w.call("PUT", f"ontology/types/{w.types['Customer']['id']}/visibility", {"property": "city", "visible_to": "owner"})
        return seen
    monkeypatch.setattr(impact, "with_file", with_file)
    _try(w, "customers.csv", CUSTOMERS.replace(b"Goa", b"Pune"), 403, client=editor)


def test_who_may_preview(w):
    editor, viewer = w.dg.new_user("ed@example.com"), w.dg.new_user("vi@example.com")
    for email, role in (("ed@example.com", "editor"), ("vi@example.com", "viewer")):
        w.call("POST", "members", {"email": email, "role": role})
    _try(w, "orders.csv", NEXT, client=editor)
    _try(w, "orders.csv", NEXT, 403, client=viewer)
    # Someone who may not see a property could otherwise guess its values and read "unchanged".
    w.call("PUT", f"ontology/types/{w.types['Customer']['id']}/visibility", {"property": "city", "visible_to": "owner"})
    _try(w, "customers.csv", CUSTOMERS.replace(b"Goa", b"Pune"), 403, client=editor)


def test_a_preview_steps_aside_for_a_real_change(w):
    engine = w.dg.rt.engine
    if engine.dialect.name != "postgresql":
        pytest.skip("SQLite locks the whole database, and its own timeout is much longer")
    with engine.begin() as conn:
        conn.execute(T.objects.update().where(T.objects.c.workspace_id == w.ws).values(updated_at=T.now()))
        _try(w, "orders.csv", NEXT, 409)
    assert _try(w, "orders.csv", NEXT)["measured"]

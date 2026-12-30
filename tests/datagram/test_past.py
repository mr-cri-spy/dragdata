"""Metrics on earlier days: what was known then, and never a guess about what was not."""
from __future__ import annotations

from datetime import timedelta

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T
from dragdata.datagram import measures as M
from dragdata.datagram.past import Past, end_of
from dragdata.datagram.visibility import EVERYTHING

from .test_actions import Client, _mcp

TODAY = T.now().date()  # set again for every test, since a long run can pass midnight


def _day(n):
    return (TODAY - timedelta(days=n)).isoformat()


class Book(Client):
    """A workspace whose changes can be moved into the past, one step at a time."""

    def settle(self, days_ago):
        """Everything recorded since the last call happened ``days_ago`` days ago."""
        when = T.now() - timedelta(days=days_ago)
        with self.dg.rt.engine.begin() as conn:
            for t, cols in ((T.objects, ("created_at", "updated_at")), (T.links, ("created_at", "updated_at")),
                            (T.object_versions, ("created_at",)), (T.merges, ("created_at", "undone_at")), (T.object_described, ("since",))):
                for col in cols:
                    conn.execute(t.update().where(t.c[col] > self.since).values({col: when}))
        self.since = T.now() - timedelta(days=days_ago) + timedelta(hours=1)

    def rows(self, name, text):
        self.dg.upload(self.ws, [(name, text.encode())])

    def key(self, key):
        return next(o["id"] for o in self.get(f"objects?type_id={self.inv['id']}&size=200")["items"] if o["key"] == key)

    def edit(self, key, prop, value):
        self.call("POST", f"objects/{self.key(key)}/properties", {"property": prop, "value": value})

    def metric(self, **over):
        body = {"kind": "metric", "name": "total_open", "title": "Total open amount", "object_type_id": self.inv["id"],
                "aggregate": "sum", "property": "amount",
                "conditions": [{"property": "status", "op": "eq", "value": "open"}], **over}
        self.call("PUT", "measures", body)
        return body["name"]

    def values(self, name="total_open", days=30):
        return {p["on"]: p["value"] for p in self.get(f"measures/{name}/history?days={days}")["points"]}


@pytest.fixture
def w(dg):
    global TODAY
    TODAY = T.now().date()
    c = Book(dg)
    c.dg, c.since = dg, T.now() - timedelta(days=400)
    c.rows("invoices.csv", "invoice_id,customer_id,amount,status,due_date\n"
           f"I1,C1,100,open,{_day(15)}\nI2,C1,200,open,{_day(5)}\nI3,C8,50,paid,{_day(5)}\n")
    c.inv = next(t for t in c.get("ontology")["object_types"] if t["name"] == "Invoice")
    c.settle(20)
    return c


def test_a_metric_follows_every_edit(w):
    w.edit("i1", "status", "paid")
    w.settle(10)
    w.edit("i2", "amount", "250.5")
    w.settle(3)
    w.metric()
    v = w.values()
    assert list(v)[0] == _day(20) and list(v)[-1] == _day(0) and len(v) == 21
    assert (v[_day(20)], v[_day(11)], v[_day(10)], v[_day(4)], v[_day(3)], v[_day(0)]) == (300, 300, 200, 200, 250.5, 250.5)
    h = w.get("measures/total_open/history")
    assert h["first_day"] == _day(20) and "first learnt" in h["note"]
    assert w.get("measures/total_open/history?days=5")["note"] is None


def test_today_in_a_rule_is_the_day_asked_about(w):
    w.metric(kind="rule", name="overdue", title="Overdue open invoices", aggregate="count", property=None,
             conditions=[{"property": "status", "op": "eq", "value": "open"},
                         {"property": "dueDate", "op": "lt", "days_from_today": 0}])
    v = w.values("overdue")
    assert (v[_day(16)], v[_day(15)], v[_day(14)], v[_day(5)], v[_day(4)], v[_day(0)]) == (0, 0, 1, 1, 2, 2)


def test_one_day_leads_to_the_objects_of_that_day(w):
    w.edit("i1", "status", "paid")
    w.settle(10)
    w.metric()
    r = w.get(f"measures/total_open?on={_day(12)}")["result"]
    assert r["value"] == 300 and {o["key"] for o in r["objects"]} == {"i1", "i2"} and r["as_of"].startswith(_day(12))
    assert {o["key"] for o in w.get("measures/total_open")["result"]["objects"]} == {"i2"}


def test_a_day_before_the_data_is_unknown_not_zero(w):
    w.metric()
    early = w.get(f"measures/total_open?on={_day(21)}")
    assert early["result"] is None and f"before {_day(20)}" in early["problem"]
    assert "not happened yet" in w.get(f"measures/total_open?on={_day(-1)}")["problem"]
    w.call("GET", "measures/nothing/history", status=404)
    w.call("GET", "measures/total_open?on=yesterday", status=422)


def test_merged_deleted_and_restored_objects(w):
    w.metric(name="how_many", title="How many invoices", aggregate="count", property=None, conditions=[])
    merge = w.call("POST", f"objects/{w.key('i1')}/merge", {"other_id": w.key("i2")})
    w.settle(12)
    w.call("POST", f"merges/{merge['merge_id']}/undo")
    w.settle(8)
    fid = next(f["id"] for f in w.get("files")["items"])
    w.call("DELETE", f"files/{fid}")
    w.settle(5)
    w.rows("again.csv", f"invoice_id,customer_id,amount,status,due_date\nI1,C1,100,open,{_day(15)}\n")
    w.settle(2)
    v = w.values("how_many")
    assert (v[_day(13)], v[_day(12)], v[_day(9)], v[_day(8)], v[_day(6)], v[_day(5)], v[_day(3)], v[_day(2)], v[_day(0)]) \
        == (3, 2, 2, 3, 3, 0, 0, 1, 1)


def test_links_are_counted_as_they_were(w):
    onto = w.get("ontology")
    cust = next(t for t in onto["object_types"] if t["name"] == "Customer")
    link = next(x for x in onto["link_types"] if {x["source_type_id"], x["target_type_id"]} == {w.inv["id"], cust["id"]})
    w.rows("later.csv", "customer_id,name\nC8,Mina Stores\n")
    w.settle(15)
    w.rows("more.csv", f"invoice_id,customer_id,amount,status,due_date\nI4,C3,10,open,{_day(1)}\n")
    w.settle(6)
    w.metric(kind="rule", name="idle", title="Customers with no invoice", object_type_id=cust["id"], aggregate="count",
             property=None, conditions=[{"link_type_id": link["id"], "op": "is_empty"}])
    v = w.values("idle")
    # C2 and C3 had none until C3 got one. Until day 15, C8 was only a name on an invoice.
    assert (v[_day(20)], v[_day(15)], v[_day(7)], v[_day(6)], v[_day(0)]) == (2, 2, 2, 1, 1)
    points = {p["on"]: p["left_out"] for p in w.get("measures/idle/history")["points"]}
    assert (points[_day(20)], points[_day(16)], points[_day(15)]) == ({"referenced_only": 1}, {"referenced_only": 1}, {})


def test_a_renamed_property_keeps_its_past(w):
    w.metric()
    before = w.values()
    mid = next(m["id"] for m in w.get("ontology")["mappings"] if m["source_column"] == "amount")
    w.call("PATCH", f"ontology/mappings/{mid}", {"property_name": "netAmount"})  # the only file that has it
    assert w.values() == before and before[_day(20)] == 300


def test_values_under_an_older_name_are_not_shown_as_a_drop(w):
    with w.dg.rt.engine.connect() as conn:
        mid = conn.execute(sa.select(T.mappings.c.id).where(T.mappings.c.workspace_id == w.ws,
                                                            T.mappings.c.source_column == "amount")).scalar()
    w.rows("b.csv", "invoice_id,amount\nI9,1\n")  # it goes on calling it amount, so only the first file moves
    w.call("PATCH", f"ontology/mappings/{mid}", {"property_name": "netAmount"})
    w.settle(7)
    w.metric(property="netAmount")
    h = w.get("measures/total_open/history")
    assert h["points"][0] == {"on": _day(7), "value": 300, "objects_used": 2, "left_out": {}, "warning": None}
    assert "netAmount had another name" in h["note"]


def test_the_past_worked_out_for_now_is_the_present(w):
    w.edit("i1", "status", "paid")
    w.call("POST", f"objects/{w.key('i2')}/merge", {"other_id": w.key("i3")})
    w.rows("b.csv", f"invoice_id,customer_id,amount,status,due_date\nI5,C9,7,open,{_day(1)}\nI6,,,open,\n")
    links = w.get("ontology")["link_types"]
    w.dg.upload(w.ws, [("customers.csv", b"customer_id,name\nC1,Asha\nC9,Ravi\n")])
    with w.dg.rt.engine.connect() as conn:
        for t in w.get("ontology")["object_types"]:
            touching = [x["id"] for x in links if t["id"] in (x["source_type_id"], x["target_type_id"])]
            for conditions in ([], [{"link_type_id": x, "op": "gte", "value": 1} for x in touching]):
                d = M.MeasureDefinition(kind="metric", name="x_y", title="Count", object_type_id=t["id"], conditions=conditions)
                past = Past(conn, w.ws, [t["id"]], set(touching))
                now, then = M.evaluate(conn, w.ws, d, 50), M.evaluate(conn, w.ws, d, 50, (past, TODAY))
                assert now.pop("as_of") and then.pop("as_of") == end_of(TODAY).isoformat()
                for r in (now, then):
                    for o in r["objects"]:
                        o.pop("conflicts")
                assert now == then, t["name"]


def test_long_ranges_and_large_types_are_thinned_out(w, monkeypatch):
    w.metric()
    assert len(w.values(days=730)) == 21
    monkeypatch.setattr(M, "MAX_READS", 1)
    assert list(w.values()) == [_day(n) for n in (20, 16, 12, 8, 4, 0)]
    w.call("GET", "measures/total_open/history?days=731", status=422)


def test_people_and_agents_get_the_same_history(w):
    w.edit("i1", "status", "paid")
    w.settle(10)
    w.metric()
    asked = w.call("POST", "ask", {"question": "how has total open amount changed?"})
    assert f"300 on {_day(20)}, 200 on {_day(0)} (down 100)" in asked["answer"] and asked["history"]["points"]
    assert "300, from 2" in w.call("POST", "ask", {"question": f"total open amount on {_day(12)}"})["answer"]
    assert "200, from 1" in w.call("POST", "ask", {"question": "total open amount"})["answer"]
    agent = _mcp(w)
    out, _ = agent("datagram_measures", name="total_open", days=30, on=_day(12))
    assert out["measures"][0]["result"]["value"] == 300 and out["history"]["summary"] == asked["answer"]
    assert agent("datagram_measures", days=30)[1] and agent("datagram_measures", name="total_open", on="x")[1]


def test_too_much_history_says_so(w, monkeypatch):
    w.metric()
    w.edit("i1", "amount", 100.5)
    w.edit("i1", "amount", 100)
    monkeypatch.setattr("dragdata.datagram.past.MAX_STATES", 2)
    assert "past values to read" in w.call("GET", "measures/total_open/history", status=413)["detail"]
    assert w.get("measures/total_open")["result"]["value"] == 300
    asked = w.call("POST", "ask", {"question": "trend of total open amount"})["answer"]
    assert "300" in asked and "cannot be shown" in asked


def _metrics(w):
    def on(p, op, value=None, **over):
        return {"property": p, "op": op, **({"value": value} if value is not None else {}), **over}
    kinds = [{"aggregate": "count"}, *({"aggregate": a, "property": "amount"} for a in ("sum", "avg", "min", "max", "count_distinct")), {"aggregate": "percentile", "property": "amount", "percentile": 50},
             {"aggregate": "sum", "property": "amount", "group_by": "status"}, {"aggregate": "count", "group_by": "dueDate", "group_every": "month"},
             {"aggregate": "max", "property": "dueDate"}]
    asked = [[], [on("status", "eq", "open")], [on("amount", "gt", 150)], [on("dueDate", "lt", days_from_today=0)], [on("status", "is_empty")],
             [on("amount", "gte", 7), on("dueDate", "gte", days_from_today=-10)]]
    return [M.MeasureDefinition(kind="metric", name="x_y", title="Any", object_type_id=w.inv["id"], conditions=c, **k) for k in kinds for c in asked]


def test_a_quick_past_is_the_same_as_the_whole_one(w, monkeypatch):
    """The database puts together the objects that never changed, and only the others are read. Reading all of them gives the same."""
    merge = w.call("POST", f"objects/{w.key('i1')}/merge", {"other_id": w.key("i2")})
    w.settle(17)
    w.rows("b.csv", "invoice_id,customer_id,amount,status,due_date\n" + "".join(
        f"J{i},C{i % 3},{'x' if i == 7 else i * 30},{('open', 'paid', '')[i % 3]},{_day(i)}\n" for i in range(12)))
    w.settle(14)
    w.call("POST", f"merges/{merge['merge_id']}/undo")
    w.edit("j3", "amount", 5)
    w.settle(12)
    w.edit("i3", "status", "paid")
    w.settle(9)
    fid = next(f["id"] for f in w.get("files")["items"] if f["filename"] == "b.csv")
    w.call("DELETE", f"files/{fid}")
    w.settle(6)
    w.rows("c.csv", f"invoice_id,customer_id,amount,status,due_date\nJ1,C1,30,open,{_day(1)}\nK1,C1,8,open,{_day(3)}\n")
    w.settle(3)
    with w.dg.rt.engine.begin() as conn:
        postgres = conn.dialect.name == "postgresql"
        for d in _metrics(w):
            quick = M._History(conn, w.ws, d, EVERYTHING)
            assert (quick.past.changed is not None) == postgres
            with monkeypatch.context() as m:
                m.setattr(M, "can_be_quick", lambda *a: False)
                whole = M._History(conn, w.ws, d, EVERYTHING)
            assert quick.first_day == whole.first_day and (not postgres or 0 < len(quick.past.lives) < len(whole.past.lives))
            days = [TODAY - timedelta(days=n) for n in (20, 18, 17, 15, 14, 13, 12, 9, 7, 6, 4, 3, 1)]
            alone = [quick.on(day, 50) for day in days[::4]]
            quick.for_days(days)
            assert [quick.on(day) for day in days] == [whole.on(day) for day in days], d
            assert alone == [whole.on(day, 50) for day in days[::4]], d


def test_history_needs_the_same_access(w):
    w.metric()
    with w.dg.rt.engine.connect() as conn:
        assert M.history(conn, w.ws, "total_open", EVERYTHING)["points"]
        assert M.history(conn, w.ws, "gone", EVERYTHING) is None

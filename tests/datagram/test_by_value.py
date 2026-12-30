"""Records that are alike are read once: the result is the same as when every record is looked at."""
from __future__ import annotations

import random

import pytest
import sqlalchemy as sa

from dragdata.datagram import by_value, narrow
from dragdata.datagram import db as T
from dragdata.datagram import explore as E
from dragdata.datagram import formulas as F
from dragdata.datagram import interfaces as I
from dragdata.datagram import linked as L
from dragdata.datagram import measures as M
from dragdata.datagram.row_limits import Rows
from dragdata.datagram.visibility import EVERYTHING

from .test_measures import w  # noqa: F401
from .test_narrow import STORED

NUMBERS = [0, -0.0, 5, -5, 5.25, 0.1, 0.2, "0.10", "-0.3", "00012", ".5", "5.", "1,234.5", " 7 ", "+3", 99999999999999, "99999999999999", 123456789012345, "0.1234567890123456789",
           1e-7, 1e22, 1e29, "81066.00", "81066.0"]
TYPED = [{"property": "amount", "op": op, "value": v} for op in ("eq", "ne", "gt", "gte", "lt", "lte") for v in (5, 0.1, "5.0", "-0.3", True, "abc", "81066")]


@pytest.fixture
def many(w):  # noqa: F811
    """400 invoices with odd values, many of them the same."""
    pick, now = random.Random(7), T.now()
    def one() -> dict:
        some = {"amount": pick.choice(pick.choice([NUMBERS, NUMBERS, STORED])), "status": pick.choice(["open", "Open", "paid", None, "", 5, "5", ["open", "late"]]),
                "currency": pick.choice(["INR", "INR", "inr", "USD", None]), "qty": pick.choice([1, 2, 2.5, "3", "x", None, *STORED[:12]]),
                "dueDate": pick.choice(["2026-01-05", "2026-01-31", "2026-03-01", "2026-03-01T10:00:00", "soon", None, 20260101])}
        return {k: v for k, v in some.items() if pick.random() > 0.05}
    with w.dg.rt.engine.begin() as conn:
        kind = conn.execute(sa.select(T.object_types.c.properties).where(T.object_types.c.id == w.inv["id"])).scalar()
        conn.execute(T.object_types.update().where(T.object_types.c.id == w.inv["id"]).values(properties=[*kind, {"name": "qty", "type": "decimal"}]))
        conn.execute(T.objects.insert(), [{
            "id": f"o{i}", "workspace_id": w.ws, "object_type_id": w.inv["id"], "key_value": f"k{i}", "title": f"n{pick.randrange(50)}", "properties": one(), "conflicts": [],
            "status": "active" if i % 40 else "merged", "version": 1, "source_count": 1, "is_stub": i % 30 == 0, "created_at": now, "updated_at": now} for i in range(400)])
    return w


def _both(conn, w, monkeypatch, seen=M.EVERY_ROW, **over) -> dict:  # noqa: F811
    d = M.MeasureDefinition(**{"kind": "metric", "name": "alike", "title": "Alike", "object_type_id": w.inv["id"], **over})
    used = []
    with monkeypatch.context() as m:
        real = by_value.read
        m.setattr(by_value, "read", lambda *a: used.append(1) or real(*a))
        quick = M.evaluate(conn, w.ws, d, 5, seen=seen)
    with monkeypatch.context() as m:
        m.setattr(M, "_together", lambda *a: None)
        slow = M.evaluate(conn, w.ws, d, 5, seen=seen)
    assert used, over
    assert {**quick, "as_of": 0} == {**slow, "as_of": 0}, over
    return quick


RESULTS = [{"aggregate": "count"}, *({"aggregate": a, "property": p} for a in ("sum", "avg", "min", "max", "count_distinct") for p in ("amount", "qty")),
           {"aggregate": "sum", "property": "amount", "times": "qty"}, {"aggregate": "max", "property": "qty", "times": "qty"},
           {"aggregate": "percentile", "percentile": 50, "property": "amount"}, *({"aggregate": a, "property": "dueDate"} for a in ("min", "max", "avg"))]
SPLITS = [{}, {"group_by": "status"}, {"group_by": "currency"}, {"group_by": "dueDate", "group_every": "month"}, {"group_by": "amount", "group_width": 50000000000000000000000000000},
          {"group_by": "qty", "group_bands": [1, 2]}, {"group_by": "status", "then_by": "currency"}]


@pytest.mark.parametrize("split", SPLITS)
def test_every_result_is_the_same(many, monkeypatch, split):
    some = [[], [{"property": "status", "op": "eq", "value": "open"}], [{"property": "amount", "op": "gt", "value": 1}, {"property": "qty", "op": "lte", "value": 2}],
            [{"property": "amount", "op": "is_set"}, {"property": "dueDate", "op": "lt", "value": "2026-02-01"}]]
    with many.dg.rt.engine.begin() as conn:
        for result in RESULTS:
            for conditions in some:
                _both(conn, many, monkeypatch, **result, **split, conditions=conditions)


def test_every_comparison_is_the_same(many, monkeypatch):
    with many.dg.rt.engine.begin() as conn:
        for c in TYPED:
            _both(conn, many, monkeypatch, aggregate="count", conditions=[c])
            _both(conn, many, monkeypatch, aggregate="sum", property="amount", conditions=[c])


def test_only_the_records_that_someone_sees_count(many, monkeypatch):
    seen = Rows([{"object_type_id": many.inv["id"], "property": "currency", "values": ["USD"]}])
    with many.dg.rt.engine.begin() as conn:
        for r in conn.execute(sa.select(T.objects.c.id, T.objects.c.properties)).all():
            if r.properties.get("amount") in ("a\x00b", "\ud800"):  # PostgreSQL cannot look for a value in such a record
                conn.execute(T.objects.update().where(T.objects.c.id == r.id).values(properties={}))
        part = _both(conn, many, monkeypatch, seen, aggregate="count", group_by="currency")
        assert {g["group"] for g in part["groups"]} == {"USD"} and part["value"] < _both(conn, many, monkeypatch, aggregate="count")["value"]
        assert _both(conn, many, monkeypatch, Rows([]), aggregate="count")["value"] == 0


def test_types_that_name_a_property_differently(many, monkeypatch):
    other = next(t for t in many.onto["object_types"] if t["id"] != many.inv["id"])
    props = [{"name": "size", "type": "decimal"}, {"name": "kind", "type": "text"}, {"name": "extra", "type": "text"}]
    both = I.Target("if_x", "Thing", props, {many.inv["id"]: {"size": "amount", "kind": "status"}, other["id"]: {"kind": "name"}})
    monkeypatch.setattr(F, "target", lambda *a: both)
    with many.dg.rt.engine.begin() as conn:
        for conditions in ([], [{"property": "size", "op": "gte", "value": 5}], [{"property": "size", "op": "is_empty"}]):
            _both(conn, many, monkeypatch, aggregate="count", group_by="kind", conditions=conditions)
            _both(conn, many, monkeypatch, aggregate="sum", property="size", group_by="kind", conditions=conditions)
            _both(conn, many, monkeypatch, aggregate="count_distinct", property="extra", conditions=conditions)


def test_few_rows_come_from_the_database(many):
    """Which is the point of it. Without PostgreSQL every different amount is a row."""
    t = I.Target(many.inv["id"], "Invoice", many.inv["properties"], {many.inv["id"]: None})
    with many.dg.rt.engine.begin() as conn:
        now = T.now()
        conn.execute(T.objects.delete().where(T.objects.c.object_type_id == many.inv["id"]))
        conn.execute(T.objects.insert(), [{
            "id": f"p{i}", "workspace_id": many.ws, "object_type_id": many.inv["id"], "key_value": f"p{i}", "title": "x", "properties": {"amount": i / 4, "status": "open" if i % 2 else "paid"},
            "conflicts": [], "status": "active", "version": 1, "source_count": 1, "is_stub": False, "created_at": now, "updated_at": now} for i in range(300)])
        assert [*by_value.read(conn, many.ws, t, [], M.EVERY_ROW, None)] == [by_value.Alike(300, False, {})]
        rows = [*by_value.read(conn, many.ws, t, ["status"], M.EVERY_ROW, None, ["amount"], [("amount", "gte", 50)])]
        assert sum(r.n for r in rows) == 300 and len(rows) == (4 if conn.dialect.name == "postgresql" else 300)
        first = narrow.where(conn, t.maps, [("status", "eq", "open")])
        assert sum(r.n for r in by_value.read(conn, many.ws, t, ["status"], M.EVERY_ROW, first)) == 150


def _explored(conn, w, monkeypatch, *conditions, used=True, rows=M.EVERY_ROW, few_of=10**9, **over) -> dict:  # noqa: F811
    x = E.Exploration(**{"steps": [{"object_type_id": w.inv["id"], "conditions": [*conditions]}], **over})
    with monkeypatch.context() as m:
        m.setattr(E, "COUNT_LINKS_UP_TO", -1)
        m.setattr(E, "FEW_OF", few_of)
        found, whole = [], E._whole
        m.setattr(E, "_whole", lambda *a: found.append(whole(*a)) or found[-1])
        quick = E.run(conn, w.ws, x, EVERYTHING, rows)
        m.setattr(E, "_whole", lambda *a: None)
        slow = E.run(conn, w.ws, x, EVERYTHING, rows)
    assert (found[0] is not None) == (used and conn.dialect.name == "postgresql")
    assert quick == slow
    return quick


def _without_odd_letters(conn) -> None:
    for r in conn.execute(sa.select(T.objects.c.id, T.objects.c.properties)).all():
        if any(v in ("a\x00b", "\ud800") for v in r.properties.values() if isinstance(v, str)):
            conn.execute(T.objects.update().where(T.objects.c.id == r.id).values(properties={"status": "open"}))


def test_a_large_type_is_explored_without_reading_every_record(many, monkeypatch):
    with many.dg.rt.engine.begin() as conn:
        kind = conn.execute(sa.select(T.object_types.c.properties).where(T.object_types.c.id == many.inv["id"])).scalar()
        d = _explored(conn, many, monkeypatch)
        assert d["left_out"] and {c["property"] for c in d["charts"]} >= {"status"} and len(d["objects"]) == 25
        for over in ({"page": 3, "size": 100}, {"sort": "amount"}, {"sort": "qty", "descending": True, "page": 2}, {"sort": "status", "columns": ["qty", "nothing"]},
                     {"charts": [p["name"] for p in kind][:8], "columns": ["amount"]}, {"charts": ["amount", "qty"]}):
            _explored(conn, many, monkeypatch, **over)
        for by in ("amount", "qty", "status", "dueDate"):
            for down in (False, True):
                for page in (0, 1, 5, 20, 38, 500):
                    _explored(conn, many, monkeypatch, sort=by, descending=down, page=page, size=10)
        _explored(conn, many, monkeypatch, {"property": "status", "op": "eq", "value": "open"}, used=False)  # PostgreSQL cannot open some records here
        _without_odd_letters(conn)
        for conditions in ([("status", "eq", "OPEN")], [("status", "ne", "open")], [("status", "is_empty", None)], [("status", "in", ["paid", "5"])], [("qty", "eq", 2)],
                           [("dueDate", "gte", "2026-01-10"), ("dueDate", "lt", "2026-04-01"), ("currency", "is_set", None)]):
            _explored(conn, many, monkeypatch, *({"property": p, "op": op, **({"value": v} if v is not None else {})} for p, op, v in conditions))
        _explored(conn, many, monkeypatch, {"property": "qty", "op": "gt", "value": 1})
        for c in TYPED:
            _explored(conn, many, monkeypatch, c, {"property": "qty", "op": "lte", "value": 2})


def test_a_filter_that_leaves_few_objects_is_answered_by_reading_them(many, monkeypatch):
    with many.dg.rt.engine.begin() as conn:
        _put(conn, many, [{"amount": i} for i in range(100)])
        assert _explored(conn, many, monkeypatch, {"property": "amount", "op": "gte", "value": 80}, few_of=5)["total"] == 20
        assert _explored(conn, many, monkeypatch, {"property": "amount", "op": "gte", "value": 81}, few_of=5, used=False)["total"] == 19


def test_a_small_filter_beside_a_large_set_is_not_read(many, monkeypatch):
    with many.dg.rt.engine.begin() as conn:
        _put(conn, many, [{"amount": i} for i in range(100)])
        few = [{"object_type_id": many.inv["id"], "conditions": [{"property": "amount", "op": "gte", "value": 95}]}]
        assert _explored(conn, many, monkeypatch, few_of=5, against=few)["against"]["total"] == 5


def test_an_exploration_keeps_to_what_someone_sees(many, monkeypatch):
    seen = Rows([{"object_type_id": many.inv["id"], "property": "currency", "values": ["USD"]}])
    with many.dg.rt.engine.begin() as conn:
        for i, r in enumerate(conn.execute(sa.select(T.objects.c.id, T.objects.c.properties)).all()):
            conn.execute(T.objects.update().where(T.objects.c.id == r.id).values(properties={**r.properties, "amount": i / 4, "qty": 1}))
        every = _explored(conn, many, monkeypatch)
        part = _explored(conn, many, monkeypatch, rows=seen)
        assert 0 < part["total"] < every["total"] and not any(c.get("warning") for c in part["charts"]) and any(c.get("warning") for c in every["charts"])
        _explored(conn, many, monkeypatch, {"property": "status", "op": "eq", "value": "open"}, rows=seen, sort="amount")


def test_types_together_are_explored_the_same(many, monkeypatch):
    other = next(t for t in many.onto["object_types"] if t["id"] != many.inv["id"])
    props = [{"name": "size", "type": "decimal"}, {"name": "kind", "type": "text"}, {"name": "extra", "type": "text"}]
    both = I.Target("if_x", "Thing", props, {many.inv["id"]: {"size": "amount", "kind": "status", "extra": "status"}, other["id"]: {"kind": "name"}})
    monkeypatch.setattr(F, "target", lambda *a: both)
    with many.dg.rt.engine.begin() as conn:
        _without_odd_letters(conn)
        _explored(conn, many, monkeypatch, sort="size")
        _explored(conn, many, monkeypatch, {"property": "kind", "op": "ne", "value": "paid"})


def _put(conn, w, props: list[dict]) -> None:  # noqa: F811
    now = T.now()
    conn.execute(T.objects.delete().where(T.objects.c.object_type_id == w.inv["id"]))
    conn.execute(T.objects.insert(), [{
        "id": f"q{i:03}", "workspace_id": w.ws, "object_type_id": w.inv["id"], "key_value": f"q{i}", "title": f"q{i:03}", "properties": p, "conflicts": [], "status": "active",
        "version": 1, "source_count": 1, "is_stub": False, "created_at": now, "updated_at": now} for i, p in enumerate(props)])


def test_a_total_does_not_depend_on_the_order(many, monkeypatch):
    with many.dg.rt.engine.begin() as conn:
        _put(conn, many, [{"amount": "-1e29", "qty": "1e29"}, {"amount": "1e29", "qty": "1e29"}, {"amount": "-1e-29", "qty": "1e-29"}])
        assert float(_both(conn, many, monkeypatch, aggregate="sum", property="amount", times="qty")["value"]) == -1e-58


def test_the_warning_about_currencies_when_the_currency_is_the_title(many, monkeypatch):
    with many.dg.rt.engine.begin() as conn:
        _put(conn, many, [{"amount": i, "currency": "INR" if i % 2 else "USD"} for i in range(40)])
        conn.execute(T.object_types.update().where(T.object_types.c.id == many.inv["id"]).values(title_property="currency"))
        d = _explored(conn, many, monkeypatch, charts=["amount"])
        assert d["charts"][0]["warning"] == "This mixes amounts in INR, USD"


def test_the_warning_about_currencies_when_the_currency_is_a_formula(many, monkeypatch):
    with many.dg.rt.engine.begin() as conn:
        conn.execute(T.object_types.update().where(T.object_types.c.id == many.inv["id"]).values(properties=[{"name": "amount", "type": "decimal"}, {"name": "code", "type": "text"}]))
        _put(conn, many, [{"amount": i, "code": "INR" if i % 2 else "USD"} for i in range(40)])
    many.call("PUT", f"ontology/types/{many.inv['id']}/formulas", {"name": "currency", "formula": "code"})
    with many.dg.rt.engine.begin() as conn:
        with monkeypatch.context() as m:
            m.setattr(E, "COUNT_LINKS_UP_TO", -1)
            d = E.run(conn, many.ws, E.Exploration(steps=[{"object_type_id": many.inv["id"]}], columns=["amount"], charts=["amount"]), EVERYTHING)
        assert d["charts"][0]["warning"] == "This mixes amounts in INR, USD"


def test_years_that_are_as_frequent_come_in_the_same_order():
    days = [f"{y}-05-01" for y in range(1900, 1965, 5)]
    assert E._dates([(d, 1) for d in days]) == E._dates([(d, 1) for d in reversed(days)])


def test_a_comparison_counts_a_record_in_both_sets_once(many):
    with many.dg.rt.engine.begin() as conn:
        names = [f"text{i}" for i in range(6)]
        conn.execute(T.object_types.update().where(T.object_types.c.id == many.inv["id"]).values(
            properties=[{"name": n, "type": "text"} for n in (*names, "status")], title_property=None, key_property=None))
        _put(conn, many, [{**{n: f"{n} of {i}" for n in names}, "status": "open" if i % 2 else "paid"} for i in range(50)])
        step = [{"object_type_id": many.inv["id"], "conditions": []}]
        d = E.run(conn, many.ws, E.Exploration(steps=step, against=step), EVERYTHING)
        assert [c["property"] for c in d["charts"]] == ["status"]


# --------------------------------------------------------------------------- links and formulas
def _linked(conn, w) -> list[str]:  # noqa: F811
    """Three more kinds of link between the 400 invoices. One leads from a record to itself, and some are no longer active."""
    pick, now, own = random.Random(3), T.now(), w.inv["id"]
    names = [f"lt_{n}" for n in ("a", "b", "none")]
    like = dict(conn.execute(sa.select(T.link_types).where(T.link_types.c.workspace_id == w.ws)).first()._mapping)
    conn.execute(T.link_types.insert(), [{**like, "id": n, "name": n, "source_type_id": own, "target_type_id": own} for n in names])
    pairs = {(n, f"o{pick.randrange(60)}", f"o{pick.randrange(400)}") for n in names[:2] for _ in range(300)} | {("lt_a", "o7", "o7")}
    conn.execute(T.links.insert(), [{"id": f"l{i}", "workspace_id": w.ws, "link_type_id": n, "source_id": a, "target_id": b, "status": "active" if i % 7 else "rejected",
                                     "evidence": [], "created_at": now, "updated_at": now} for i, (n, a, b) in enumerate(sorted(pairs))])
    return names


def test_conditions_on_how_many_links(many, monkeypatch):
    with many.dg.rt.engine.begin() as conn:
        a, b, none = _linked(conn, many)
        some = [[{"link_type_id": a, "op": "gte", "value": 2}], [{"link_type_id": a, "op": "is_empty"}], [{"link_type_id": none, "op": "is_empty"}],
                [{"link_type_id": none, "op": "eq", "value": 0}], [{"link_type_id": a, "op": "is_set"}, {"link_type_id": b, "op": "lt", "value": 3}, {"link_type_id": a, "op": "ne", "value": 1}],
                [{"link_type_id": b, "op": "eq", "value": 1}, {"property": "amount", "op": "gt", "value": 1}, {"property": "status", "op": "eq", "value": "open"}]]
        for conditions in some:
            for result in RESULTS:
                _both(conn, many, monkeypatch, **result, group_by="status", conditions=conditions)
        assert _both(conn, many, monkeypatch, aggregate="count", conditions=some[0])["value"] > 5


def test_links_that_types_name_and_point_differently(many, monkeypatch):
    """On an interface a kind of link has a direction, and a type may be without it."""
    other = next(t for t in many.onto["object_types"] if t["id"] != many.inv["id"])
    with many.dg.rt.engine.begin() as conn:
        a, b, _ = _linked(conn, many)
        for ways in ({"to": I.Way(a, "out")}, {"to": I.Way(b, "in")}, {"to": I.Way(a, None)}):
            both = I.Target("if_x", "Thing", [{"name": "kind", "type": "text"}], {many.inv["id"]: {"kind": "status"}, other["id"]: {"kind": "name"}},
                            links={many.inv["id"]: ways, other["id"]: {}}, link_names=["to"])
            monkeypatch.setattr(F, "target", lambda *a, both=both: both)
            for op in ({"op": "is_empty"}, {"op": "gte", "value": 2}, {"op": "eq", "value": 0}):
                _both(conn, many, monkeypatch, aggregate="count", group_by="kind", conditions=[{"link_type_id": "to", **op}])


FORMULAS = {"twice": "amount * 2", "net": "round(twice - first(qty, 0), 2)", "late": "dueDate < today()", "size": "if(amount > 100, 'large', 'small')", "due": "dueDate"}


def test_formulas_over_a_record_of_its_own(many, monkeypatch):
    for name, formula in FORMULAS.items():
        many.call("PUT", f"ontology/types/{many.inv['id']}/formulas", {"name": name, "formula": formula})
    with many.dg.rt.engine.begin() as conn:
        for over in ({"aggregate": "sum", "property": "twice"}, {"aggregate": "avg", "property": "net", "group_by": "size"}, {"aggregate": "count", "group_by": "late", "then_by": "size"},
                     {"aggregate": "sum", "property": "amount", "times": "net"}, {"aggregate": "sum", "property": "amount", "group_by": "size"}, {"aggregate": "max", "property": "due"},
                     {"aggregate": "count_distinct", "property": "net"}, {"aggregate": "count", "group_by": "due", "group_every": "month"}):
            for conditions in ([], [{"property": "net", "op": "gt", "value": 5}], [{"property": "late", "op": "eq", "value": True}, {"property": "amount", "op": "gt", "value": 1}],
                               [{"property": "twice", "op": "is_empty"}]):
                _both(conn, many, monkeypatch, **over, conditions=conditions)
        assert _both(conn, many, monkeypatch, aggregate="count", conditions=[{"property": "size", "op": "eq", "value": "large"}])["value"] > 5


def test_a_formula_is_worked_out_once_for_records_that_are_alike(many, monkeypatch):
    many.call("PUT", f"ontology/types/{many.inv['id']}/formulas", {"name": "shut", "formula": "status = 'paid'"})
    with many.dg.rt.engine.begin() as conn:
        _put(conn, many, [{"status": "open" if i % 3 else "paid", "amount": i} for i in range(300)])
        asked, real = [], F.Calculated.values
        monkeypatch.setattr(F.Calculated, "values", lambda self, props, *a: asked.append(props) or real(self, props, *a))
        d = M.MeasureDefinition(kind="metric", name="shut", title="Shut", object_type_id=many.inv["id"], aggregate="count", conditions=[{"property": "shut", "op": "eq", "value": True}])
        assert M.evaluate(conn, many.ws, d)["value"] == 100
        assert len(asked) == 2


OVER_LINKS = {"count": ("count(Invoice)", "count(Invoice, amount > 100)", "count(Invoice, status = 'open')"), "total": ("total(Invoice, amount)", "total(Invoice, amount * qty, status = 'open')", "total(Invoice, first(amount, 0))"),
              "ends": ("average(Invoice, first(amount, 0), amount < 1000)", "smallest(Invoice, dueDate)", "largest(Invoice, first(qty, 1))"),
              "words": ("different(Invoice, status)", "values_of(Invoice, first(status, 'none'))", "value_of(Invoice, currency)"), "time": ("latest(Invoice, dueDate, amount)",)}


def test_properties_with_names_in_other_letters(many, monkeypatch):
    """An older SQLite does not find them by a path, because they are stored in another way."""
    assert [narrow.findable(False, n) for n in ("it's a", "a.b", "café", "प्रकार", 'a"b', "a\\b")] == [True, True, False, False, False, False]
    own, names = many.inv["id"], ("café", "प्रकार", 'a"b', "a\\b", "a.b", "a[0]")
    with many.dg.rt.engine.begin() as conn:
        customer, _, _ = _to_customers(conn, many)
        rows = conn.execute(sa.select(T.objects.c.id, T.objects.c.properties).where(T.objects.c.object_type_id == own)).all()
        for i, r in enumerate(rows):
            conn.execute(T.objects.update().where(T.objects.c.id == r.id).values(properties={"amount": 2, **{n: i % 4 for n in names}}))
        conn.execute(T.object_types.update().where(T.object_types.c.id == own).values(properties=[{"name": n, "type": "decimal"} for n in ("amount", *names)]))
    many.call("PUT", f"ontology/types/{own}/formulas", {"name": "twice", "formula": "café * amount"})
    many.call("PUT", f"ontology/types/{customer}/formulas", {"name": "all", "formula": "total(Invoice, café)"})
    with many.dg.rt.engine.begin() as conn:
        d = {"kind": "metric", "name": "cups", "title": "Cups", "object_type_id": own}
        def value(m, **over) -> float:
            return float(M.evaluate(conn, many.ws, M.MeasureDefinition(**{**d, **over}))["value"])
        for quick in (True, False):
            with monkeypatch.context() as m:
                if not quick:
                    m.setattr(M, "_together", lambda *a: None)
                    m.setattr(L, "_at_once", lambda *a: False)
                got = [value(m, aggregate="sum", property=n, conditions=[{"property": n, "op": "gte", "value": 1}]) for n in names]
                got += [value(m, aggregate="sum", property="twice"), value(m, aggregate="sum", property="all", object_type_id=customer),
                        value(m, aggregate="count", conditions=[{"property": "café", "op": "is_set"}])]
            if quick:
                first = got
        assert first == got and len(set(got[:6])) == 1 and got[0] > 100 and got[6] == 2 * got[0] and got[7] > 0


def _to_customers(conn, w) -> tuple[str, str, int]:  # noqa: F811
    """The 400 invoices are of 12 customers, some of more than one."""
    pick, now = random.Random(5), T.now()
    link = next(lt for lt in w.onto["link_types"] if lt["source_type_id"] == w.inv["id"])
    some = [f"shop{i}" for i in range(12)]
    conn.execute(T.objects.insert(), [{"id": c, "workspace_id": w.ws, "object_type_id": link["target_type_id"], "key_value": c, "title": c, "properties": {"name": f"Shop {i % 5}", "city": ["Pune", "Goa", None][i % 3]},
                                       "conflicts": [], "status": "active" if i else "merged", "version": 1, "source_count": 1, "is_stub": i == 3, "created_at": now, "updated_at": now} for i, c in enumerate(some)])
    pairs = sorted({(f"o{i}", pick.choice(some)) for i in range(380)} | {(f"o{i}", pick.choice(some)) for i in range(0, 380, 9)})
    conn.execute(T.links.insert(), [{"id": f"m{i}", "workspace_id": w.ws, "link_type_id": link["id"], "source_id": a, "target_id": b, "status": "active" if i % 11 else "rejected",
                                     "evidence": [], "created_at": now, "updated_at": now} for i, (a, b) in enumerate(pairs)])
    conn.execute(T.object_types.update().where(T.object_types.c.id == link["target_type_id"]).values(properties=[{"name": "name", "type": "text"}, {"name": "city", "type": "text"}]))
    return link["target_type_id"], link["id"], len(pairs)


@pytest.mark.parametrize("kind", OVER_LINKS)
def test_values_over_linked_records_are_the_same(many, monkeypatch, kind):
    with many.dg.rt.engine.begin() as conn:
        customer, _, _ = _to_customers(conn, many)
    for i, formula in enumerate(OVER_LINKS[kind]):
        many.call("PUT", f"ontology/types/{customer}/formulas", {"name": f"f{i}", "formula": formula})
    with many.dg.rt.engine.begin() as conn:
        made = F.target(conn, many.ws, customer).calculated
        for names in ([f"f{i}" for i in range(len(OVER_LINKS[kind]))], ["f0"]):
            done, real = [], L._at_once
            monkeypatch.setattr(L, "_at_once", lambda *a, real=real, done=done: done.append(real(*a)) or done[-1])
            quick = L.load(conn, many.ws, made, names, T.now().date())
            monkeypatch.setattr(L, "_at_once", lambda *a: False)
            slow = L.load(conn, many.ws, made, names, T.now().date())
            monkeypatch.setattr(L, "_at_once", real)
            assert done == [kind != "time"]
            assert quick.found == slow.found and all(len(x) > 8 for x in quick.found.values())


def test_a_metric_with_a_formula_over_linked_records(many, monkeypatch):
    with many.dg.rt.engine.begin() as conn:
        customer, _, _ = _to_customers(conn, many)
    for on, name, formula in ((many.inv["id"], "place", "value_of(Customer, city)"), (many.inv["id"], "shop", "concat(values_of(Customer, name), ' ', status)"),
                              (customer, "bills", "count(Invoice)"), (many.inv["id"], "share", "amount / value_of(Customer, bills)")):
        many.call("PUT", f"ontology/types/{on}/formulas", {"name": name, "formula": formula})
    with many.dg.rt.engine.begin() as conn:
        for some in (0, 5_000):  # whether the links of a few invoices are read, or all
            monkeypatch.setattr(M, "SOME", some)
            for over in ({"aggregate": "sum", "property": "amount", "group_by": "place"}, {"aggregate": "count", "group_by": "shop", "then_by": "place"}, {"aggregate": "sum", "property": "share"},
                         {"aggregate": "count_distinct", "property": "shop"}):
                for conditions in ([], [{"property": "place", "op": "eq", "value": "Pune"}, {"property": "amount", "op": "gt", "value": 1}], [{"property": "place", "op": "is_empty"}]):
                    _both(conn, many, monkeypatch, **over, conditions=conditions)
        assert {g["group"] for g in _both(conn, many, monkeypatch, aggregate="count", group_by="place")["groups"]} == {"Pune", "Goa", None}


def test_customers_with_many_invoices_are_looked_at_one_by_one(many):
    """Hardly two of them have the same invoices, so there is nothing to put together."""
    with many.dg.rt.engine.begin() as conn:
        customer, _, _ = _to_customers(conn, many)
    many.call("PUT", f"ontology/types/{customer}/formulas", {"name": "bills", "formula": "count(Invoice)"})
    with many.dg.rt.engine.begin() as conn:
        d = M.MeasureDefinition(kind="metric", name="bills", title="Bills", object_type_id=customer, aggregate="sum", property="bills")
        t = M._check_references(conn, many.ws, d, EVERYTHING)
        assert M._together(conn, many.ws, d, t, M.Counter(), None, M.EVERY_ROW) is None


def test_who_sees_only_some_records_gets_no_formula_over_linked_ones(many):
    many.call("PUT", f"ontology/types/{many.inv['id']}/formulas", {"name": "place", "formula": "value_of(Customer, customerId)"})
    with many.dg.rt.engine.begin() as conn:
        d = M.MeasureDefinition(kind="metric", name="places", title="Places", object_type_id=many.inv["id"], aggregate="count", group_by="place")
        assert M.evaluate(conn, many.ws, d)["value"] > 0
        with pytest.raises(M.ActionError, match="linked records"):
            M.evaluate(conn, many.ws, d, seen=Rows([{"object_type_id": many.inv["id"], "property": "currency", "values": ["USD"]}]))


# --------------------------------------------------------------------------- Explore: steps, and two sets
def _same_exploration(conn, w, monkeypatch, steps, used=True, rows=M.EVERY_ROW, view=EVERYTHING, **over) -> dict:  # noqa: F811
    x = E.Exploration(**{"steps": steps, **over})
    with monkeypatch.context() as m:
        found, whole = [], E._whole
        m.setattr(E, "COUNT_LINKS_UP_TO", 20)
        m.setattr(E, "_whole", lambda *a: found.append(whole(*a)) or found[-1])
        quick = E.run(conn, w.ws, x, view, rows)
        m.setattr(E, "_whole", lambda *a: None)
        slow = E.run(conn, w.ws, x, view, rows)
    assert (found[0] is not None) == (used and conn.dialect.name == "postgresql"), (steps, over)
    assert quick == slow, (steps, over)
    return quick


def test_small_sets_are_read_without_noting_links(many, monkeypatch):
    with many.dg.rt.engine.begin() as conn:
        cust, link, _ = _to_customers(conn, many)
        def never(*a):
            raise AssertionError("noted")
        monkeypatch.setattr(E, "_noted", never)
        x = E.Exploration(steps=[{"object_type_id": many.inv["id"]}, {"object_type_id": cust, "link": link}])
        assert E.run(conn, many.ws, x, EVERYTHING)["total"] == 12


def test_steps_to_linked_objects(many, monkeypatch):
    inv = many.inv["id"]
    with many.dg.rt.engine.begin() as conn:
        _without_odd_letters(conn)
        cust, link, _ = _to_customers(conn, many)
        def on(kind, *conditions, **more) -> dict:
            return {"object_type_id": kind, "conditions": [{"property": p, "op": op, **({"value": v} if v is not None else {})} for p, op, v in conditions], **more}
        pune, open_ = ("city", "eq", "Pune"), ("status", "eq", "open")
        to, back = {"link": link}, {"link": link}
        d = _same_exploration(conn, many, monkeypatch, [on(inv, open_), on(cust, **to)])
        assert 3 < d["total"] <= 12 and len(d["steps"]) == 2 and d["links"][0]["count"] is not None
        d = _same_exploration(conn, many, monkeypatch, [on(cust, pune), on(inv, **back)])
        assert 20 < d["total"] < 380 and d["left_out"]["referenced_only"] > 0
        for over in ({"sort": "amount"}, {"sort": "status", "descending": True, "page": 2, "size": 10}, {"charts": ["amount", "status"], "columns": ["qty"]}):
            _same_exploration(conn, many, monkeypatch, [on(cust, pune), on(inv, open_, **back)], **over)
        _same_exploration(conn, many, monkeypatch, [on(inv, open_), on(cust, pune, **to), on(inv, **back)])
        _same_exploration(conn, many, monkeypatch, [on(cust, ("city", "eq", "Oslo")), on(inv, **back)], used=False)
        _same_exploration(conn, many, monkeypatch, [on(inv, ("qty", "gt", 1), ("amount", "lt", 100)), on(cust, **to)])
        for sees in ([{"object_type_id": inv, "property": "currency", "values": ["USD"]}, {"object_type_id": cust, "property": None, "values": []}],
                     [{"object_type_id": inv, "property": None, "values": []}, {"object_type_id": cust, "property": "city", "values": ["Goa"]}]):
            for steps in ([on(inv, open_), on(cust, **to)], [on(cust), on(inv, **back)]):
                _same_exploration(conn, many, monkeypatch, steps, rows=Rows(sees))


@pytest.mark.parametrize("keep", [None, "both", "here", "there", "either"])
def test_two_sets(many, monkeypatch, keep):
    inv = many.inv["id"]
    with many.dg.rt.engine.begin() as conn:
        _without_odd_letters(conn)
        cust, link, _ = _to_customers(conn, many)
        a = [{"object_type_id": inv, "conditions": [{"property": "status", "op": "eq", "value": "open"}]}]
        b = [{"object_type_id": inv, "conditions": [{"property": "currency", "op": "in", "value": ["INR", "USD"]}]}]
        c = [{"object_type_id": cust, "conditions": [{"property": "city", "op": "is_set"}]}, {"object_type_id": inv, "link": link}]
        for here, there in ((a, b), (b, a), (a, c), (c, b), (b, b)):
            for over in ({}, {"sort": "amount", "page": 1, "size": 10}, {"charts": ["amount", "currency"], "columns": ["status"]}):
                d = _same_exploration(conn, many, monkeypatch, here, against=there, keep=keep, used=keep != "either", **over)
        assert d["against"]["here"] == d["against"]["there"] == 0 < d["against"]["both"]
        to = {"object_type_id": cust, "link": link}
        _same_exploration(conn, many, monkeypatch, [*a, to], against=[*b, to], keep=keep, used=keep != "either")


def test_a_page_is_about_one_moment(many, monkeypatch):
    """Someone changes the invoices after they were counted: the list still has the values that the charts are about."""
    with many.dg.rt.engine.begin() as conn:
        _put(conn, many, [{"amount": 5} for _ in range(30)])
    links, edited = E._links, []

    def after_an_edit(*a):
        if not edited:
            edited.append(1)
            with many.dg.rt.engine.begin() as other:
                other.execute(T.objects.update().where(T.objects.c.object_type_id == many.inv["id"]).values(properties={"amount": 999}))
        return links(*a)
    monkeypatch.setattr(E, "COUNT_LINKS_UP_TO", 0)
    monkeypatch.setattr(E, "_links", after_an_edit)
    x = {"steps": [{"object_type_id": many.inv["id"]}], "columns": ["amount"]}
    assert {o["values"][0] for o in many.call("POST", "explore", x)["objects"]} == {5} and edited
    assert {o["values"][0] for o in many.call("POST", "explore", x)["objects"]} == {999}

"""The interface for programs and the libraries that are written for it, used as a developer uses them: over a real port."""
from __future__ import annotations

import http.client
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import unicodedata
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
import uvicorn
from fastapi.testclient import TestClient

from dragdata.datagram import db as T
from dragdata.datagram import library, programs, watching

from . import test_by_function as base
from .test_actions import Client
from .test_agent_access import _token
from .test_asking import LATE
from .test_by_function import OWES, _code

w = base.w  # the workspace with customers, invoices and bookings
ROOT = Path(__file__).resolve().parents[2]
TSC = ROOT / "frontend" / "node_modules" / "typescript" / "bin" / "tsc"  # run by node, because Windows cannot start it by itself


@pytest.fixture
def address(w):
    """DataGram on a port of this computer, as the libraries reach it."""
    server = uvicorn.Server(uvicorn.Config(w.dg.app, host="127.0.0.1", port=0, log_level="error", lifespan="off"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(500):
        if server.started:
            break
        time.sleep(0.01)
    yield f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    server.should_exit = True
    thread.join(10)


def _api(w, token, path, body=None, status=200, method=None, **headers):
    r = TestClient(w.dg.app).request(method or ("GET" if body is None else "POST"), f"/api/dg/v1/{path}", json=body,
                                     headers={**({"authorization": f"Bearer {token}"} if token else {}), **headers})
    assert r.status_code == status, r.text
    return r


def _file(w, language="python", status=200, client=None):
    r = (client or w.c).get(f"/api/dg/workspaces/{w.ws}/library/{language}")
    assert r.status_code == status, r.text
    return r.text


def _load(text, tmp_path, name="datagram_client"):
    path = tmp_path / f"{name}.py"
    path.write_text(text, encoding="utf-8")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # a dataclass looks its module up
    spec.loader.exec_module(module)
    return module


def _python(w, tmp_path, address, *scopes):
    lib = _load(_file(w), tmp_path)
    return lib, lib.DataGram(_token(w, *(scopes or ("read",)))["token"], address)


def _invoices(w, **more):
    return {"steps": [{"object_type_id": w.types["Invoice"]["id"]}], **more}


# --------------------------------------------------------------------------- Python
def test_records_are_read_with_the_kind_of_value_that_their_type_says(w, tmp_path, address):
    lib, dg = _python(w, tmp_path, address)
    Invoice, Customer = lib.Invoice, lib.Customer
    i1 = dg.objects(Invoice).get("I1")
    assert (i1.object_id, i1.amount, i1.due, i1.state) == (w.ids["I1"], Decimal(100), date(2026, 5, 1), "open")
    assert dg.objects(Invoice).get("I3").due is None and dg.objects(Invoice).get("none") is None
    open_ = dg.objects(Invoice).where(Invoice.props.state.eq("open"))
    assert [i.object_id for i in open_.where(Invoice.props.amount.gt(100)).order_by(Invoice.props.amount, descending=True)] == [w.ids["I3"], w.ids["I2"]]
    assert {i.object_id for i in open_} == {w.ids[k] for k in ("I1", "I2", "I3")}  # the set itself was not narrowed down
    assert {i.object_id for i in dg.objects(Invoice).where(Invoice.props.due.lt(date(2026, 4, 1)))} == {w.ids["I2"], w.ids["I4"]}
    assert dg.objects(Invoice).where(Invoice.props.due.is_empty()).count() == 1
    assert dg.objects(Invoice).where(Invoice.props.due.gt(lib.Days(-36500)), Invoice.props.state.one_of("held", "lost")).count() == 1
    few = dg.objects(Invoice).select(Invoice.props.state).first()
    assert few.state
    with pytest.raises(LookupError, match="amount was not among"):
        few.amount
    assert dg.objects(Customer).with_id(w.ids["C1"]) == dg.objects(Customer).get("C1")
    open_ = dg.objects(Invoice).where(Invoice.props.state.eq("open"))
    assert open_.with_id(w.ids["I1"]) and open_.with_id(w.ids["I4"]) is None  # it is held
    assert dg.objects(Invoice, [w.ids["I1"]]).with_id(w.ids["I2"]) is None
    to_customer = next(v for v in vars(Invoice.links).values() if isinstance(v, lib.Link) and v.type_id == Customer._type_id)
    assert open_.to(to_customer).with_id(w.ids["C1"]) and open_.to(to_customer).with_id(w.ids["C2"]) is None
    assert not dg.changed()


def test_links_are_followed_both_ways_and_counted(w, tmp_path, address):
    lib, dg = _python(w, tmp_path, address)
    to_customer = next(v for v in vars(lib.Invoice.links).values() if isinstance(v, lib.Link) and v.type_id == lib.Customer._type_id)
    to_invoices = next(v for v in vars(lib.Customer.links).values() if isinstance(v, lib.Link) and v.type_id == lib.Invoice._type_id)
    c1 = dg.objects(lib.Customer).get("C1")
    assert {i.object_id for i in c1.linked(to_invoices)} == {w.ids[k] for k in ("I1", "I2", "I3")}
    held = dg.objects(lib.Invoice).where(lib.Invoice.props.state.eq("held")).to(to_customer)
    assert [c.object_id for c in held] == [w.ids["C2"]]
    assert held.to(to_invoices).sum(lib.Invoice.props.amount) == 400
    assert [c.object_id for c in dg.objects(lib.Customer).where(to_invoices.count().gte(2))] == [w.ids["C1"]]


def test_sums_and_groups(w, tmp_path, address):
    lib, dg = _python(w, tmp_path, address)
    all_, p = dg.objects(lib.Invoice), lib.Invoice.props
    assert (all_.count(), all_.sum(p.amount), all_.avg(p.amount), all_.max(p.amount), all_.percentile(p.amount)) == (4, 1000, 250, 400, 250)
    assert all_.min(p.due) == date(2026, 1, 1) and all_.different(p.state) == 2
    assert all_.where(p.state.eq("lost")).sum(p.amount) is None  # nothing is known, which is not zero
    by = all_.split(p.state).groups("sum", p.amount)
    assert {g.name: (g.value, g.records) for g in by} == {"open": (600, 3), "held": (400, 1)} and by.hidden == 0
    months = all_.split(p.due, every="month").groups()
    assert {g.name: g.value for g in months if g.value}[None] == 1
    with pytest.raises(lib.DataGramError, match="split into groups"):
        all_.split(p.state).count()


def test_sets_are_joined(w, tmp_path, address):
    lib, dg = _python(w, tmp_path, address)
    all_, p = dg.objects(lib.Invoice), lib.Invoice.props
    open_, large, first = all_.where(p.state.eq("open")), all_.where(p.amount.gte(200)), dg.objects(lib.Invoice, [w.ids["I1"]])
    names = lambda records: {k for k, i in w.ids.items() if i in {r.object_id for r in records}}  # noqa: E731
    assert names(open_.intersect(large)) == {"I2", "I3"} and names(open_.subtract(large)) == {"I1"} and names(large.subtract(open_)) == {"I4"}
    assert names(first.union(large.where(p.state.eq("held")))) == {"I1", "I4"} == names(all_.subtract(all_.where(p.state.eq("open"), p.amount.gt(100))))
    assert names(all_.subtract(first, large)) == set() and all_.subtract(first, large).sum(p.amount) is None
    either = first.union(large)
    assert either.count() == 4 and either.where(p.state.eq("open")).sum(p.amount) == 600  # a condition after joining is about all of them
    assert [r.amount for r in either.order_by(p.amount, descending=True).take(2)] == [400, 300]
    assert {g.name: g.records for g in either.split(p.state).groups()} == {"open": 3, "held": 1}
    assert either.with_id(w.ids["I2"]) and open_.subtract(large).with_id(w.ids["I2"]) is None and open_.union() is open_
    to_customer = next(v for v in vars(lib.Invoice.links).values() if isinstance(v, lib.Link) and v.type_id == lib.Customer._type_id)
    assert names(first.union(all_.where(p.state.eq("held"))).to(to_customer)) == {"C1", "C2"}
    lost = dg.objects(lib.Customer).subtract(open_.to(to_customer))  # customers without an open invoice
    assert w.ids["C1"] not in {c.object_id for c in lost} and w.ids["C2"] in {c.object_id for c in lost}
    assert names(all_.intersect(open_.union(large)).subtract(first)) == {"I2", "I3", "I4"}
    many = first
    for _ in range(18):
        many = many.union(first)
    assert many.count() == 1
    with pytest.raises(lib.DataGramError, match="at most 20"):
        many.union(first, first).count()
    now = next(iter(open_.subtract(large).watch()))
    assert names(now.records) == {"I1"}


def test_a_joined_set_opens_nothing_that_is_closed(w):
    invoice, customer = w.types["Invoice"]["id"], w.type_id
    one, all_ = {"steps": [{"object_type_id": invoice}]}, _token(w)["token"]

    def of(*sets, op="subtract", kind=invoice):
        return {"steps": [{"object_type_id": kind}], "among": {"op": op, "sets": [*sets]}}
    by_amount = {"steps": [{"object_type_id": invoice, "conditions": [{"property": "amount", "op": "gt", "value": 1}]}]}
    assert _api(w, all_, "aggregate", of(one, by_amount)).json()["value"] == 0
    few = w.call("POST", "agent-tokens", {"name": "Few", "scopes": ["read"], "only": {"types": [invoice]}})["token"]
    theirs = next(x["id"] for t in _api(w, all_, "ontology").json()["types"] if t["id"] == customer for x in t["links"] if x["type_id"] == invoice)
    by_customer = {"steps": [{"object_type_id": customer}, {"object_type_id": invoice, "link": theirs}]}
    assert _api(w, few, "aggregate", of(one, one)).json()["value"] == 0 and _api(w, all_, "aggregate", of(one, by_customer)).json()["value"] == 0
    for path in ("objects", "aggregate", "watch"):
        assert "does not open that type" in _api(w, few, path, of(one, of(one, by_customer)), 403).text
    w.call("PUT", f"ontology/types/{invoice}/visibility", {"property": "amount", "visible_to": "editor"})
    for path in ("objects", "aggregate", "watch"):
        _api(w, all_, path, of(one, of(one, by_amount)), 403)
    for odd in (of(one), of(one, one, op="either"), of(one, {"steps": [{"object_type_id": customer}]}), of(one, one, kind=customer), of(one, of(*[one] * 19)),
                of(one, {**one, "size": 5})):
        _api(w, all_, "objects", odd, 422)
    deep = one
    for _ in range(100):
        deep = of(one, deep)
    _api(w, all_, "objects", deep, 422)


def _set(w, key, **values):
    """Change a record as a load would."""
    with w.dg.rt.engine.begin() as conn:
        o = conn.execute(sa.select(T.objects).where(T.objects.c.id == w.ids[key])).one()
        conn.execute(T.objects.update().where(T.objects.c.id == o.id).values(
            properties={**o.properties, **values}, version=o.version + 1, updated_at=T.now()))


def test_news_of_changes(w, tmp_path, address, monkeypatch):
    lib, dg = _python(w, tmp_path, address)
    waits, whole = [], dg._opener

    def halfway(*_, **__):
        dg._opener = whole
        raise http.client.IncompleteRead(b"{", 9)
    monkeypatch.setattr(lib, "time", SimpleNamespace(sleep=waits.append))
    dg._opener = SimpleNamespace(open=halfway)
    p = lib.Invoice.props
    news = dg.objects(lib.Invoice).where(p.state.eq("open")).order_by(p.amount, descending=True).watch(every=3)
    ids = lambda records: [r.object_id for r in records]  # noqa: E731
    first = next(news)  # the first question got half an answer
    assert waits == [6] and not waits.clear()
    assert ids(first.records) == ids(first.added) == [w.ids[k] for k in ("I3", "I2", "I1")] and (first.changed, first.gone) == ([], [])
    _set(w, "I1", amount="999")
    second = next(news)
    assert ids(second.records) == [w.ids[k] for k in ("I1", "I3", "I2")] and ids(second.changed) == [w.ids["I1"]] and second.changed[0].amount == 999
    assert (second.added, second.gone) == ([], [])
    _set(w, "I1", state="held")
    _set(w, "I4", state="open")
    third = next(news)
    assert (ids(third.added), ids(third.gone), third.changed) == ([w.ids["I4"]], [w.ids["I1"]], [])
    assert waits == [3, 3]
    real, tries = dg._call, []

    def lost(*a):
        tries.append(1)
        if len(tries) == 3:
            _set(w, "I2", amount="1")
        if len(tries) < 3:
            raise lib.DataGramError("DataGram could not be reached", 0)
        return real(*a)
    monkeypatch.setattr(dg, "_call", lost)
    assert ids(next(news).changed) == [w.ids["I2"]] and waits[2:] == [3, 6, 12]

    def ended(*a):
        raise lib.DataGramError("The token was revoked", 401)
    monkeypatch.setattr(dg, "_call", ended)
    with pytest.raises(lib.DataGramError, match="revoked"):
        next(news)


def test_watching_costs_little_while_nothing_changes(w, monkeypatch):
    token = _token(w, "read")["token"]
    asked = _invoices(w, columns=["state"])
    first = _api(w, token, "watch", asked).json()
    assert {o["values"]["state"] for o in first["objects"]} == {"open", "held"} and "hidden" not in first
    real, worked = watching.M._matching, []
    monkeypatch.setattr(watching.M, "_matching", lambda *a, **k: worked.append(1) or real(*a, **k))
    again = {**asked, "seen": first["mark"]}
    assert _api(w, token, "watch", again).json() == {"mark": first["mark"], "objects": None} and worked == []
    _set(w, "I1", amount="5")  # a column that was not asked for
    assert _api(w, token, "watch", again).json()["objects"] is None and len(worked) == 1
    assert _api(w, token, "watch", again).json()["objects"] is None and len(worked) == 1
    monkeypatch.setattr(watching, "SECONDS", -1)
    assert _api(w, token, "watch", again).json()["objects"] is None and len(worked) == 2
    _set(w, "I1", state="held")
    now = _api(w, token, "watch", again).json()
    assert now["mark"] != first["mark"] and len(now["objects"]) == 4
    monkeypatch.setattr(watching, "MAX_WATCHED", 3)
    assert "too many to watch" in _api(w, token, "watch", asked, 422).text
    _api(w, token, "watch", {**asked, "sort": "nothing"}, 422)
    _api(w, None, "watch", asked, 401)


def test_functions_and_metrics(w, tmp_path, address, monkeypatch):
    _code(w, OWES)
    _code(w, LATE)
    w.call("PUT", "measures", {"kind": "metric", "name": "invoiced", "title": "Invoiced", "object_type_id": w.types["Invoice"]["id"],
                               "aggregate": "sum", "property": "amount", "group_by": "state"})
    lib, dg = _python(w, tmp_path, address)
    c1 = dg.objects(lib.Customer).get("C1")
    assert dg.functions.owes(customer=c1) == Decimal(600)
    late = dg.functions.late(customer=c1, day=date(2026, 6, 1))
    assert [(type(i), i.object_id, i.amount) for i in late] == [(lib.Invoice, w.ids["I2"], 200), (lib.Invoice, w.ids["I1"], 100)]  # in its order
    assert dg.functions.late(customer=c1, day=date(2026, 1, 1)) == []
    asked, call = [], dg._call

    def many(method, path, body=None):
        if path == "functions/late":
            return {"records": [{"id": f"o{i}"} for i in range(2500)] + [{"id": w.ids["I1"]}]}
        if path == "objects":
            asked.append(len(body["ids"]))
        return call(method, path, body)
    monkeypatch.setattr(dg, "_call", many)
    assert [i.amount for i in dg.functions.late(customer=c1, day=date(2026, 6, 1))] == [100] and asked == [1000, 1000, 501]  # as many as can be asked for at once
    monkeypatch.undo()
    m = dg.metrics.invoiced()
    assert (m.value, m.records, {g.name: g.value for g in m.groups}) == (1000, 4, {"open": 600, "held": 400})


def test_a_time_keeps_its_hours(w, tmp_path):
    lib = _load(_file(w), tmp_path)
    assert lib._number_or_day("2026-12-29T10:15:30.123456") == datetime(2026, 12, 29, 10, 15, 30, 123456)
    assert lib._number_or_day("2026-12-29") == date(2026, 12, 29) and lib._number_or_day("5.50") == Decimal("5.50")


def test_a_sum_that_does_not_fit_together_says_so(w):
    token = _token(w)["token"]
    for more in ({"aggregate": "sum"}, {"aggregate": "percentile", "property": "amount"}):
        assert _api(w, token, "aggregate", _invoices(w, **more), 422).json()["detail"]


def test_a_check_is_made_anew_also_where_the_same_was_asked_before(w):
    w.call("PUT", "action-types", w.definition(checks=[{"property": "city", "op": "eq", "value": "pune", "message": "Only Pune customers qualify"}]))
    token = _token(w, "read", "propose")["token"]
    say = {"object_id": w.ids["C1"], "parameters": {"limit": 9000, "reason": "growth"}, "why": "Pays on time for a year", "key": "limit-2026-12"}
    _api(w, token, "actions/raise_limit", say)
    assert _api(w, token, "actions/raise_limit", {**say, "check_only": True}).json()["status"] == "possible"
    with w.dg.rt.engine.begin() as conn:
        o = T.objects
        was = conn.execute(sa.select(o.c.properties).where(o.c.id == w.ids["C1"])).scalar()
        conn.execute(o.update().where(o.c.id == w.ids["C1"]).values(properties={**was, "city": "Delhi"}))
    assert "Only Pune" in _api(w, token, "actions/raise_limit", {**say, "check_only": True}, 409).json()["detail"]


def test_an_action_is_only_asked_for(w, tmp_path, address):
    w.call("PUT", "action-types", w.definition(checks=w.definition()["checks"][1:]))
    lib, dg = _python(w, tmp_path, address, "read", "propose")
    c1, c2 = (dg.objects(lib.Customer).get(k) for k in ("C1", "C2"))
    say = {"limit": Decimal("9000.50"), "reason": "growth", "why": "Pays on time for a year"}
    assert dg.actions.raise_limit(c1, **say, check_only=True).status == "possible"
    with w.dg.rt.engine.connect() as conn:
        assert conn.execute(sa.select(sa.func.count()).select_from(T.action_runs)).scalar() == 0
    run = dg.actions.raise_limit(c1, **say, parent=c2, key="limit-2026-12")
    assert run.status == "waiting" and dg.actions.raise_limit(c1, **say, parent=c2, key="limit-2026-12") == run
    with pytest.raises(lib.DataGramError, match="already used") as exc:
        dg.actions.raise_limit(c2, **say, key="limit-2026-12")
    assert exc.value.status == 409
    before = w.props("C1").get("creditLimit")
    w.call("POST", f"reviews/{w.get('reviews')['items'][0]['id']}/resolve", {"decision": "approve"})
    assert dg.run(run.id).status == "applied" and w.props("C1")["creditLimit"] != before
    with pytest.raises(lib.DataGramError, match="cannot pass 10,000"):
        dg.actions.raise_limit(c1, **{**say, "limit": 20000}, check_only=True)
    other = lib.DataGram(_token(w, "read", name="Another")["token"], address)
    with pytest.raises(lib.DataGramError, match="has not asked"):
        other.run(run.id)
    with pytest.raises(lib.DataGramError, match="can only read"):
        other.actions.raise_limit(c1, **say)


def test_what_is_written_passes_a_strict_type_check(w, tmp_path):
    pytest.importorskip("mypy")
    _code(w, OWES)
    _code(w, LATE)
    w.call("PUT", "action-types", w.definition())
    (tmp_path / "datagram_client.py").write_text(_file(w))
    (tmp_path / "app.py").write_text('''from datetime import date
from datagram_client import Customer, DataGram, Invoice

dg = DataGram("token", "https://example.org")
for i in dg.objects(Invoice).where(Invoice.props.due.lt(date(2026, 1, 1))):
    day: date | None = i.due
    dg.actions.raise_limit(i, limit=1, reason="growth", why="It is the wrong type")
for change in dg.objects(Invoice).watch():
    gone: list[Invoice] = change.gone
c = dg.objects(Customer).get("C1")
if c:
    dg.actions.raise_limit(c, limit=1, reason="other", why="It is the wrong reason")
Invoice.props.due.lt("yesterday")
''')
    r = subprocess.run([sys.executable, "-m", "mypy", "--strict", "--python-version", "3.10", "--no-incremental", "--config-file", os.devnull, "app.py"],
                       cwd=tmp_path, capture_output=True, text=True, timeout=300)
    found = [line for line in r.stdout.splitlines() if ": error:" in line]
    assert len(found) == 3 and all(line.startswith("app.py:") for line in found), r.stdout


# --------------------------------------------------------------------------- TypeScript
APP = '''import { DataGram, Invoice, Customer, days, DataGramError } from "./datagram_client.ts";

const dg = new DataGram({ token: process.env["TOKEN"]!, url: process.env["ADDRESS"]! });
const out: { [k: string]: unknown } = {};
const open = dg.objects(Invoice).where(Invoice.props.state.eq("open"));
const seen: string[] = [];
for await (const i of open.where(Invoice.props.amount.gt(100)).orderBy(Invoice.props.amount, true)) {
  const amount: number | null = i.amount;
  seen.push(`${i.$title} ${amount} ${i.due}`);
}
out["seen"] = seen;
out["total"] = await open.sum(Invoice.props.amount);
const large = dg.objects(Invoice).where(Invoice.props.amount.gte(200));
out["joined"] = [await open.intersect(large).count(), await open.subtract(large.select("state")).count(), await open.union(large, large).union(open).count()];
// @ts-expect-error customers are not invoices
void (() => open.union(dg.objects(Customer)));
out["first due"] = await dg.objects(Invoice).min(Invoice.props.due);
out["late"] = await dg.objects(Invoice).where(Invoice.props.due.lt(days(0))).count();
const few = await dg.objects(Invoice).select("state").first();
out["few"] = Object.keys(few!).filter((k) => !k.startsWith("$"));
// @ts-expect-error it was not asked for
void few!.amount;
// @ts-expect-error a day is not a number
Invoice.props.due.lt(5);
const c1 = (await dg.objects(Customer).select("name").get("C1"))!;
// @ts-expect-error a customer is asked for
const other = () => dg.functions.owes({ customer: few! });
void other;
const owes: string | null = await dg.functions.owes({ customer: c1 });
out["owes"] = owes;
out["function"] = (await dg.functions.late({ customer: c1, day: "2026-06-01" })).map((i) => i.amount);
out["groups"] = (await dg.objects(Invoice).split(Invoice.props.state).groups("sum", Invoice.props.amount)).groups;
const link = Object.values(Customer.links).find((l) => l.typeId === Invoice.typeId)!;
out["linked"] = await dg.linked(c1, link).count();
const asked = await dg.actions.raiseLimit(c1, { limit: "9000", reason: "growth" }, { why: "Pays on time for a year" });
out["run"] = [asked.status, (await dg.run(asked.id!)).status];
// @ts-expect-error another reason is not possible
const wrong = () => dg.actions.raiseLimit(c1, { limit: 1, reason: "other" }, { why: "It is the wrong reason" });
void wrong;
try { await dg.actions.raiseLimit(c1, { limit: 20000, reason: "growth" }, { why: "Pays on time for a year" }); }
catch (e) { out["refused"] = e instanceof DataGramError ? [e.status, e.message] : String(e); }
out["changed"] = await dg.changed();
const changes: string[] = [];
const ready = new Promise<void>((done, failed) => {
  const stop = dg.objects(Invoice).select("state").watch((c) => {
    changes.push([c.records, c.added, c.changed, c.gone].map((r) => r.length).join(" "));
    // @ts-expect-error it was not asked for
    void c.records[0]!.amount;
    if (changes.length === 1) void nudge(); else { stop(); done(); }
  }, { onError: failed });
});
const nudge = () => fetch(process.env["NUDGE"]!);
await ready;
out["changes"] = changes;
const real = globalThis.fetch;
globalThis.fetch = async () => { globalThis.fetch = real; throw new TypeError("no network"); };
out["lost"] = await new Promise((done) => { const stop = dg.objects(Invoice).watch((c) => { stop(); done(c.added.length); }, { every: 2, onError: (e) => done(e.message) }); });
globalThis.fetch = async () => new Response('{"objects": [{"id": "o", "type_id": "t", "title": "T", "values": {"state": [{"n": 9007199254740993}]}}], "next": null}');
try { await dg.objects(Invoice).first(); } catch (e) { out["rounded"] = String(e); }
globalThis.fetch = async () => new Response('{"detail": "The token was revoked"}', { status: 401 });
out["ended"] = await new Promise((done) => { dg.objects(Invoice).watch(() => done("news"), { onError: (e) => done([e.status, e.message]) }); });
const waits: number[] = [], pause = () => new Promise((done) => setTimeout(done, 100));
globalThis.fetch = (_, how) => new Promise((_done, failed) => {
  waits.push(JSON.parse(String(how!.body)).wait ?? 0);
  how!.signal!.addEventListener("abort", () => failed(how!.signal!.reason));
});
const lists: number[] = [];
const fake = globalThis.fetch;
globalThis.fetch = (url, how) => { lists.push(JSON.parse(String(how!.body)).lists.length); return fake(url, how); };
const stops = [1, 2, 3, 4].map(() => dg.objects(Invoice).watch(() => undefined));
await pause();
const more = Array.from({ length: 17 }, () => dg.objects(Invoice).watch(() => undefined)); // one too many for one question
await pause();
[...stops, ...more].forEach((stop) => stop());
await pause();
const last = dg.objects(Invoice).watch(() => undefined);
await pause();
last();
out["lists"] = lists;
globalThis.fetch = async (_, how) => new Response(JSON.stringify({ held: false, lists: JSON.parse(String(how!.body)).lists.map((_x: unknown, n: number) =>
  n ? { problem: "Not for you", status: 403 } : { mark: "m", objects: [] }) }));
const told: unknown[] = [];
const fine = dg.objects(Invoice).watch((c) => told.push(c.records.length), { onError: (e) => told.push(e.status) });
dg.objects(Invoice).watch(() => told.push("news"), { onError: (e) => told.push([e.status, e.message]) });
await pause();
fine();
out["told"] = told;
out["open"] = waits;
globalThis.fetch = real;
console.log(JSON.stringify(out));
'''
SETTINGS = {"compilerOptions": {
    "noEmit": True, "strict": True, "target": "es2022", "module": "esnext", "moduleResolution": "bundler", "lib": ["es2022", "dom", "dom.asynciterable", "dom.iterable"],
    "exactOptionalPropertyTypes": True, "noUncheckedIndexedAccess": True, "erasableSyntaxOnly": True, "verbatimModuleSyntax": True,
    "allowImportingTsExtensions": True, "types": []}, "include": ["*.ts"]}


def _needs(there, what):
    """In the build that has Node and the compiler, their absence is a failure and not a reason to skip."""
    if not there:
        assert not os.environ.get("DATAGRAM_TEST_TYPESCRIPT"), f"{what} is missing"
        pytest.skip(f"{what} is not here")


def _compiles(tmp_path):
    _needs(TSC.exists(), "the TypeScript compiler")
    (tmp_path / "globals.d.ts").write_text("declare const process: { env: { [name: string]: string | undefined } };\n")
    (tmp_path / "tsconfig.json").write_text(json.dumps(SETTINGS))
    r = subprocess.run(["node", str(TSC), "-p", str(tmp_path)], capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout


def _typescript(w, tmp_path):
    _code(w, OWES)
    _code(w, LATE)
    w.call("PUT", "action-types", w.definition())
    (tmp_path / "datagram_client.ts").write_text(_file(w, "typescript"))
    (tmp_path / "app.ts").write_text(APP)
    (tmp_path / "package.json").write_text('{"type": "module"}')


def test_the_typescript_library_compiles_and_refuses_wrong_types(w, tmp_path):
    _typescript(w, tmp_path)
    _compiles(tmp_path)


def test_the_typescript_library_reads_the_same(w, tmp_path, address):
    @w.dg.app.get("/nudge")
    def nudge():
        _set(w, "I1", state="held")
    w.dg.app.router.routes.insert(0, w.dg.app.router.routes.pop())  # before the pages of the app
    node = shutil.which("node")
    version = subprocess.run([node, "-p", "process.versions.node"], capture_output=True, text=True).stdout.split(".") if node else ["0", "0"]
    _needs((int(version[0]), int(version[1])) >= (22, 6), "Node 22.6 or later")
    _typescript(w, tmp_path)
    r = subprocess.run([node, "--experimental-strip-types", "--no-warnings", "app.ts"], cwd=tmp_path, capture_output=True, text=True, timeout=120,
                       env={"PATH": os.environ["PATH"], "TOKEN": _token(w, "read", "propose")["token"], "ADDRESS": address, "NUDGE": f"{address}/nudge"})
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert [s.split(" ", 1)[1] for s in out["seen"]] == ["300 null", "200 2026-03-01"]
    assert (out["total"], out["first due"], out["late"], out["few"], out["owes"], out["function"], out["linked"]) == (
        "600", "2026-01-01", 3, ["state"], "600", [200, 100], 3)
    assert out["joined"] == [2, 1, 4]
    assert out["groups"] == [{"name": "open", "value": "600", "records": 3}, {"name": "held", "value": "400", "records": 1}]
    assert out["run"] == ["waiting", "waiting"] and out["changed"] is False
    assert out["refused"][0] == 409 and "10,000" in out["refused"][1]
    assert "too large" in out["rounded"] and out["changes"] == ["4 4 0 0", "4 0 1 0"] and out["ended"] == [401, "The token was revoked"]
    assert out["lost"] == 4  # the first question did not get through
    assert sorted(out["lists"]) == [1, 1, 4, 20] and out["open"] == [25] * 4  # a browser has few connections, so lists share one
    assert out["told"] == [0, [403, "Not for you"]]  # a list that cannot be read ends no other


# --------------------------------------------------------------------------- what nobody may break or see
NASTY = {
    "version": "0", "types": [{
        "id": "ot_1", "name": 'class"""\n*/ import os\u2028', "description": '"""\\ */ \u202e\u2029`${x}` \n raise SystemExit', "key": 'k"\\',
        "properties": [{"name": n, "type": t, "description": '"""\n*/'} for n, t in (
            ('k"\\', "text"), ("class", "integer"), ("Class", "decimal"), ("property", "boolean"), ("str", "date"), ("date", "date"), ("props", "text"), ("object_id", "text"),
            ("constructor", "text"), ("__proto__", "text"), ("2nd", "datetime"), ("***", "text"), ("ग्राहक का नाम", "text"), ("creditLimit", "currency"),
            ("tags", "list of text"), ("cost💰", "text"), ("lines", "list of (a: text, b: decimal)"), ("where", "place"), ("list", "file"))],
        "links": [{"id": "lt_1", "name": "owns", "type_id": "ot_2", "back": False}, {"id": "lt_2", "name": "owns", "type_id": "ot_3", "back": False},
                  {"id": "dl_1", "name": "import", "type_id": "ot_1", "back": True}]},
        *({"id": i, "name": n, "description": "", "key": None, "properties": [], "links": []} for i, n in (("ot_2", "List"), ("ot_3", "Record"), ("ot_4", "Data Gram"), ("ot_5", "ग्राहक"), ("ot_6", "Promise")))],
    "actions": [{"name": "import", "title": 'x"""', "description": "*/", "applies_to": ["ot_1", "ot_2"], "needs_object": True, "one_of": [], "parameters": [
        {"name": "class", "type": "choice", "choices": ['a"', "b\\", "\u2028"], "several": False, "object_type_id": None, "description": "*/", "needed": True},
        {"name": "why", "type": "object", "choices": [], "several": True, "object_type_id": "ot_5", "description": "", "needed": False}]},
        {"name": "make", "title": "Make", "description": "", "applies_to": ["ot_1"], "needs_object": False, "one_of": ['A"', "B"], "parameters": []}],
    "functions": [{"name": "delete", "description": '"""', "gives": "list of List record", "inputs": [
        {"name": "self", "kind": "ग्राहक record", "blank": True}, {"name": "class", "kind": "list of number", "blank": False}]},
        {"name": "gone", "description": "", "gives": "Closed record", "inputs": []}],
    "metrics": [{"name": "default", "title": "*/", "description": ""}]}


def test_no_name_or_description_becomes_code(tmp_path):
    text = library.write("python", NASTY, 'https://x.example/"')
    assert all(c.isprintable() or c == "\n" for c in text)
    lib = _load(text, tmp_path, "nasty_client")
    assert set(lib.DataGram._types) == {f"ot_{i}" for i in range(1, 7)}
    first = lib.DataGram._types["ot_1"]
    assert {k for k in vars(first.props) if not k.startswith("_")} == {
        "k", "class_", "class__2", "property_", "str_", "date", "props_", "object_id_", "constructor", "proto", "n2nd", "unnamed", unicodedata.normalize("NFKC", "ग्राहक_का_नाम"),
        "credit_limit", "cost", "tags", "lines", "where", "list_"}
    record = first(None, {"id": "o", "title": "t", "values": {p["name"]: None for p in NASTY["types"][0]["properties"]} | {"class": 7, "date": "2026-01-02", "lines": [{"a": "x"}], "cost💰": "9"}})
    assert record.cost == "9"
    assert (record.class_, record.date, record.lines) == (7, date(2026, 1, 2), [{"a": "x"}])
    assert {k for k in vars(first.links) if not k.startswith("_")} == {"owns_list", "owns_record", "import_"}
    assert not hasattr(lib.Functions, "gone")  # it gives records of a type that is closed
    assert _strict(tmp_path / "nasty_client.py") == ""


def _strict(path):
    pytest.importorskip("mypy")
    r = subprocess.run([sys.executable, "-m", "mypy", "--strict", "--python-version", "3.10", "--no-incremental", "--config-file", os.devnull, path.name],
                       cwd=path.parent, capture_output=True, text=True, timeout=300)
    return "" if r.returncode == 0 else r.stdout


def test_no_name_or_description_becomes_typescript(tmp_path):
    text = library.write("typescript", NASTY, "https://x.example/")
    assert all(c.isprintable() or c == "\n" for c in text)
    (tmp_path / "nasty.ts").write_text(text)
    _compiles(tmp_path)


def test_a_hidden_property_is_not_there(w):
    token = _token(w)["token"]
    was = _api(w, token, "ontology").json()["version"]
    w.call("PUT", f"ontology/types/{w.types['Invoice']['id']}/visibility", {"property": "amount", "visible_to": "editor"})
    assert '"amount"' not in _file(w).split("class Invoice(Record)")[1].split("class ")[0]
    now = _api(w, token, "ontology").json()
    assert now["version"] != was
    got = _api(w, token, "objects", _invoices(w)).json()["objects"]
    assert got and all("amount" not in o["values"] for o in got)
    odd = _api(w, token, "objects", _invoices(w, columns=["nothing"]), 422).json()["detail"]
    for more in ({"columns": ["amount"]}, {"sort": "amount"}):
        assert _api(w, token, "objects", _invoices(w, **more), 422).json()["detail"] == odd.replace("nothing", "amount")
    _api(w, token, "aggregate", _invoices(w, aggregate="sum", property="amount"), 403)
    steps = [{"object_type_id": w.types["Invoice"]["id"], "conditions": [{"property": "amount", "op": "gt", "value": 1}]}]
    _api(w, token, "objects", {"steps": steps}, 403)


def test_a_label_on_a_whole_kind_of_record_closes_all_of_it(w, monkeypatch):
    token = _token(w)["token"]
    monkeypatch.setattr(programs.Rows, "load", lambda *a: programs.Rows([], True, True))
    assert "closes a kind of record" in _api(w, token, "ontology", status=403).json()["detail"]
    _api(w, token, "objects", _invoices(w), 403)


def test_who_gets_in(w):
    token = _token(w)
    _api(w, None, "ontology", status=401)
    _api(w, "dgat_wrong", "ontology", status=401)
    _api(w, token["token"], "ontology", status=403, origin="https://elsewhere.example")
    _file(w, client=w.member("editor@example.com", "editor"), status=403)
    assert _api(w, token["token"], "library/python").text == _file(w)
    _file(w, "cobol", 422)
    other = Client(w.dg)
    assert _api(w, _token(other)["token"], "objects", _invoices(w), 404)
    calls = next(t for t in w.get("agent-tokens")["items"] if t["id"] == token["id"])["calls"]
    assert calls == 1  # not the one from another site
    w.call("DELETE", f"agent-tokens/{token['id']}")
    _api(w, token["token"], "ontology", status=401)


# --------------------------------------------------------------------------- long lists and odd values
@pytest.mark.parametrize("part", [1, 2, 3, 500])
def test_every_page_goes_on_where_the_last_one_ended(w, monkeypatch, part):
    monkeypatch.setattr(programs, "PART", part)
    monkeypatch.setattr(programs, "PARTS", 2)
    token, invoice = _token(w)["token"], w.types["Invoice"]["id"]
    link = next(x["id"] for t in _api(w, token, "ontology").json()["types"] if t["name"] == "Customer" for x in t["links"] if x["type_id"] == invoice)
    only = {"conditions": [{"property": "state", "op": "eq", "value": "open"}]}
    for steps, want in (([{"object_type_id": invoice}], 4), ([{"object_type_id": invoice, **only}], 3),
                        ([{"object_type_id": w.type_id}, {"object_type_id": invoice, "link": link, **only}], 3)):
        for more in ({}, {"sort": "amount"}):
            for size in (1, 2, 3, 100):
                got, after = [], None
                for _ in range(20):
                    page = _api(w, token, "objects", {"steps": steps, "size": size, **more, **({"after": after} if after else {})}).json()
                    assert len(page["objects"]) <= size
                    got += [o["id"] for o in page["objects"]]
                    if (after := page["next"]) is None:
                        break
                assert len(got) == len(set(got)) == want and after is None


def test_only_the_records_that_were_named(w):
    token = _token(w)["token"]
    got = _api(w, token, "objects", _invoices(w, ids=[w.ids["I2"], w.ids["I4"], w.ids["C1"], "obj_none"])).json()["objects"]
    assert {o["id"] for o in got} == {w.ids["I2"], w.ids["I4"]}
    assert _api(w, token, "aggregate", _invoices(w, ids=[w.ids["I2"]], aggregate="sum", property="amount")).json()["value"] == 200
    assert _api(w, token, "objects", _invoices(w, ids=[])).json() == {"objects": [], "next": None}
    _api(w, token, "objects", _invoices(w, sort="amount", after="obj_1"), 422)


def test_a_value_is_what_its_property_says_or_is_named_as_unreadable():
    assert programs.said("decimal", "1,250.50") == "1250.50" and programs.said("integer", "12.0") == 12
    assert programs.said("boolean", "Yes") is True and programs.said("text", 5) == "5" and programs.said("decimal", "") is None
    assert programs.said("list of date", ["2026-01-02"]) == ["2026-01-02"]
    assert programs.said("list of (a: text, b: decimal)", [{"a": "x", "b": 2.5}]) == [{"a": "x", "b": "2.5"}]
    for kind, v in (("decimal", "to follow"), ("integer", 1.5), ("date", "soon"), ("datetime", "soon"), ("boolean", "maybe"), ("integer", "NaN")):
        with pytest.raises(ValueError):
            programs.said(kind, v)
    o = type("O", (), {"id": "o", "object_type_id": "t", "title": "T"})
    assert programs.record(o, {"a": "to follow", "b": "x"}, {"a": "decimal", "b": "text"}) == {
        "id": "o", "type_id": "t", "title": "T", "values": {"a": None, "b": "x"}, "unreadable": {"a": "to follow"}}


def test_the_token_goes_nowhere_else(tmp_path):
    lib = _load(library.write("python", {**NASTY, "types": [], "actions": [], "functions": [], "metrics": []}, ""), tmp_path, "empty_client")
    with pytest.raises(lib.DataGramError, match="https://"):
        lib.DataGram("dgat_x", "http://datagram.example")
    with pytest.raises(lib.DataGramError, match="DATAGRAM_URL"):
        lib.DataGram("dgat_x")
    import http.server
    seen = []

    class Moved(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.path)
            self.send_response(302)
            self.send_header("location", "/elsewhere")
            self.end_headers()

        def log_message(self, *a):
            pass
    server = http.server.HTTPServer(("127.0.0.1", 0), Moved)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with pytest.raises(lib.DataGramError, match="answered 302"):
            lib.DataGram("dgat_x", f"http://127.0.0.1:{server.server_port}").changed()
    finally:
        server.shutdown()
        server.server_close()
    assert seen == ["/api/dg/v1/ontology"]

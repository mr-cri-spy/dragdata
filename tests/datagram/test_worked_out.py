"""Values that a program works out for one question, with a formula that is not saved anywhere."""
from __future__ import annotations

import os
import shutil
import subprocess
from datetime import date
from decimal import Decimal

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T

from . import test_library as lib_tests
from .test_agent_access import _token
from .test_by_function import OWES, _code
from .test_library import _api, _compiles, _file, _python, _set, _strict
from .test_library_java import _compile, _run

w, address = lib_tests.w, lib_tests.address
OPEN = 'total(Invoice, amount, state = "open")'


def _ask(w, token, formulas, path="objects", status=200, about="Customer", conditions=(), **more):
    tid = w.types[about]["id"]
    worked = [{"object_type_id": tid, "name": n, **(f if isinstance(f, dict) else {"formula": f})} for n, f in formulas.items()]
    return _api(w, token, path, {"steps": [{"object_type_id": tid, **({"conditions": list(conditions)} if conditions else {})}], "worked_out": worked, **more}, status).json()


def _values(w, got, name):
    keys = {i: k for k, i in w.ids.items()}
    return {keys[o["id"]]: o["values"].get(name) for o in got["objects"]}


def _is(name, op, value):
    return {"property": name, "op": op, "value": value}


def test_a_value_is_worked_out_and_used_like_a_property(w):
    token = _token(w)["token"]
    every = {"open_amount": OPEN, "invoices": "count(Invoice)", "first_due": "smallest(Invoice, due)", "busy": "count(Invoice) > 1", "twice": 'concat(customerId, "!")'}
    got = _ask(w, token, every)
    assert {k: Decimal(v) for k, v in _values(w, got, "open_amount").items() if k in ("C1", "C2")} == {"C1": 600, "C2": 0}
    assert _values(w, got, "busy")["C1"] is True and _values(w, got, "twice")["C1"] == "C1!"
    assert _values(w, got, "first_due")["C1"] is None and _values(w, got, "first_due")["C2"] == "2026-01-01"  # one due date of C1 is unknown
    over = {"conditions": [_is("open_amount", "gt", 100)]}
    assert [*_values(w, _ask(w, token, every, **over), "invoices")] == ["C1"]
    assert [*_values(w, _ask(w, token, every, sort="open_amount", descending=True), "invoices")][0] == "C1"
    assert [*_values(w, _ask(w, token, every, sort="open_amount", descending=True, fixed=True), "invoices")][0] == "C1"
    assert Decimal(str(_ask(w, token, every, "aggregate", aggregate="sum", property="open_amount")["value"])) == 600
    assert _ask(w, token, every, "aggregate", aggregate="count", **over)["value"] == 1
    groups = _ask(w, token, every, "aggregate", aggregate="count", group_by="busy")["groups"]
    assert sorted(g["objects"] for g in groups) == [1, 2]
    assert _values(w, _ask(w, token, every, "watch"), "open_amount")["C1"]
    assert _ask(w, token, every, columns=["busy"])["objects"][0]["values"].keys() == {"busy"}


def test_it_is_known_to_this_question_only(w):
    token = _token(w)["token"]
    before = _api(w, token, "ontology").json()
    _ask(w, token, {"open_amount": OPEN})
    assert _api(w, token, "ontology").json() == before
    with w.dg.rt.engine.connect() as conn:
        assert not conn.execute(sa.select(T.calculated_properties)).all()
    assert all("open_amount" not in o["values"] for o in _ask(w, token, {})["objects"])
    assert "is not a property" in _ask(w, token, {}, status=422, sort="open_amount")["detail"]


def test_after_a_link_and_in_joined_sets(w):
    token, customer, invoice = _token(w)["token"], w.types["Customer"]["id"], w.types["Invoice"]["id"]
    link = next(x["id"] for t in _api(w, token, "ontology").json()["types"] if t["id"] == customer for x in t["links"] if x["type_id"] == invoice)
    worked = [{"object_type_id": customer, "name": "open_amount", "formula": OPEN}]
    who = {"object_type_id": customer, "conditions": [_is("open_amount", "gt", 100)]}
    got = _api(w, token, "objects", {"steps": [who, {"object_type_id": invoice, "link": link}], "worked_out": worked}).json()
    assert {o["id"] for o in got["objects"]} == {w.ids[k] for k in ("I1", "I2", "I3")} and "open_amount" not in got["objects"][0]["values"]
    rest = {"steps": [{"object_type_id": customer}], "among": {"op": "subtract", "sets": [{"steps": [{"object_type_id": customer}]}, {"steps": [who], "worked_out": worked}]}}
    assert w.ids["C1"] not in {o["id"] for o in _api(w, token, "objects", rest).json()["objects"]}
    other = [{**worked[0], "formula": "count(Invoice)"}]
    assert "in two ways" in _api(w, token, "objects", {**rest, "worked_out": other}, 422).json()["detail"]


def test_one_can_use_another_over_a_link(w):
    customer, invoice = w.types["Customer"]["id"], w.types["Invoice"]["id"]
    token = _token(w)["token"]
    link = next(x["id"] for t in _api(w, token, "ontology").json()["types"] if t["id"] == customer for x in t["links"] if x["type_id"] == invoice)
    net, both = {"object_type_id": invoice, "name": "net", "formula": "amount * 2"}, {"object_type_id": customer, "name": "both", "formula": "total(Invoice, net)"}
    amounts = {"object_type_id": customer, "name": "once", "formula": "total(Invoice, amount)"}

    def ask(*worked, status=200):
        q = {"steps": [{"object_type_id": invoice}, {"object_type_id": customer, "link": link}], "worked_out": list(worked)}
        return _api(w, token, "objects", q, status).json()
    values = [o["values"] for o in ask(net, both, amounts)["objects"]]
    assert values and all(Decimal(v["both"]) == 2 * Decimal(v["once"]) for v in values) and any(Decimal(v["both"]) for v in values)
    assert "net" in ask(both, status=422)["detail"]  # only for the question that brings it
    w.call("PUT", f"ontology/types/{invoice}/visibility", {"property": "amount", "visible_to": "editor"})
    assert "hidden" in ask(net, both, status=403)["detail"] and "hidden" in ask(both, net, status=403)["detail"]


@pytest.mark.parametrize("name, formula, why", [
    ("x", "total(Nothing, amount)", "no linked records"), ("x", "1 +", "cannot be worked out"), ("customerId", "1", "already has a property"),
    ("CUSTOMERID", "1", "already has a property"), ("x", {"formula": "today()", "type": "decimal"}, "gives a date, not a number"),
    ("x", "series(Invoice, due, amount)", "not one number"), ("x", "x + 1", "cannot be worked out")])
def test_what_cannot_be_worked_out_is_refused(w, name, formula, why):
    assert why in _ask(w, _token(w)["token"], {name: formula}, status=422)["detail"]


def test_the_shape_of_a_question(w):
    token, invoice = _token(w)["token"], w.types["Invoice"]["id"]
    _ask(w, token, {f"x{n}": "1" for n in range(11)}, status=422)
    _ask(w, token, {"not a name": "1"}, status=422)
    _ask(w, token, {"x": "1" * 1001}, status=422)
    _ask(w, token, {"x": {"formula": "1", "type": "place"}}, status=422)
    odd = {"steps": [{"object_type_id": w.types["Customer"]["id"]}], "worked_out": [{"object_type_id": invoice, "name": "x", "formula": "1"}]}
    assert "not about" in _api(w, token, "objects", odd, 422).json()["detail"]


def test_nobody_sees_more_this_way(w):
    token, invoice = _token(w)["token"], w.types["Invoice"]["id"]
    w.call("PUT", f"ontology/types/{invoice}/visibility", {"property": "amount", "visible_to": "editor"})
    for more in ({}, {"columns": ["customerId"]}, {"sort": "open_amount"}, {"conditions": [_is("open_amount", "gt", 1)]}):
        assert "hidden" in _ask(w, token, {"open_amount": OPEN}, status=403, **more)["detail"]
    assert "hidden" in _ask(w, token, {"n": "amount + 1"}, status=403, about="Invoice")["detail"]
    assert "hidden" in _ask(w, token, {"n": "amount + 1", "m": "n + 1"}, "aggregate", 403, about="Invoice", aggregate="sum", property="m")["detail"]
    assert "amount" not in _ask(w, token, {"n": "amounts + 1"}, status=422, about="Invoice")["detail"].replace("amounts", "")


def test_a_token_for_chosen_parts_stays_inside_them(w):
    _code(w, OWES)
    _code(w, 'def fee(n: number) -> number:\n    """A fee."""\n    return n * 2\n', examples=[{"given": [1], "gives": 2}])

    def token(*types, functions=()):
        only = {"types": [w.types[t]["id"] for t in types], "actions": [], "functions": list(functions), "metrics": []}
        return w.call("POST", "agent-tokens", {"name": "-".join((*types, *functions)), "scopes": ["read"], "expires_in_days": 5, "only": only})["token"]
    one, two = token("Customer"), token("Customer", "Invoice")
    assert _values(w, _ask(w, one, {"x": "concat(customerId, 1)"}), "x")["C1"] == "C11"
    for formula in (OPEN, "count(Invoice)"):
        assert "does not open" in _ask(w, one, {"x": formula}, status=403)["detail"]
    assert Decimal(_values(w, _ask(w, two, {"x": OPEN}), "x")["C1"]) == 600
    assert "does not open" in _ask(w, two, {"x": "count(Booking)"}, status=403, about="Invoice")["detail"]
    for formula in ("count(Nothing)", "count(Bookings)"):
        said = _ask(w, two, {"x": formula}, status=422, about="Invoice")["detail"]
        assert "Booking" not in said.replace("Bookings", "")  # nor is the other type named
    for formula in ("fee(1)", "owes(this)"):
        assert "opens no function" in _ask(w, two, {"x": formula}, status=403)["detail"]
    assert "fee" not in _ask(w, two, {"x": "nothing(1)"}, status=422)["detail"]
    assert Decimal(_values(w, _ask(w, token("Customer", "Invoice", functions=["owes"]), {"x": 'owes(this, "open")'}), "x")["C1"]) == 600
    assert Decimal(_values(w, _ask(w, _token(w)["token"], {"x": "fee(2)"}), "x")["C1"]) == 4


def test_the_python_library(w, tmp_path, address):
    lib, dg = _python(w, tmp_path, address)
    Customer, Worked = lib.Customer, lib.Worked
    open_, first, busy, said = (Worked.number("open_amount", OPEN), Worked.day("first_due", "smallest(Invoice, due)"),
                                Worked.yes_no("busy", "count(Invoice) > 1"), Worked.text("said", 'concat(customerId, "!")'))
    all_ = dg.objects(Customer).work_out(open_, first, busy, said)
    c1, c2 = all_.get("C1"), all_.get("C2")
    assert (open_.of(c1), first.of(c1), busy.of(c1), said.of(c1)) == (600, None, True, "C1!")
    assert (open_.of(c2), first.of(c2), busy.of(c2)) == (0, date(2026, 1, 1), False)
    late = all_.where(open_.gt(100))
    assert [c.object_id for c in late] == [w.ids["C1"]] and late.count() == 1 and all_.sum(open_) == 600 and all_.max(first) == date(2026, 1, 1)
    assert open_.of(all_.select(Customer.props.customer_id).order_by(open_, descending=True).fixed().first()) == 600
    to_invoices = next(v for v in vars(Customer.links).values() if isinstance(v, lib.Link) and v.type_id == lib.Invoice._type_id)
    assert late.to(to_invoices).sum(lib.Invoice.props.amount) == 600
    assert all_.subtract(late).order_by(open_).count() == 2 and {g.name: g.records for g in all_.split(busy).groups()}
    with pytest.raises(LookupError, match="was not worked out"):
        open_.of(dg.objects(Customer).first())
    with pytest.raises(lib.DataGramError, match="gives a number, not a date"):
        dg.objects(Customer).work_out(Worked.day("x", "1")).first()
    news = all_.watch(every=2)
    assert len(next(news).added) == 3
    _set(w, "I1", amount="150")
    assert [open_.of(c) for c in next(news).changed] == [650]
    assert _strict(tmp_path / "datagram_client.py") == ""


def test_the_other_libraries(w, tmp_path, address):
    (tmp_path / "datagram_client.ts").write_text(_file(w, "typescript"))
    (tmp_path / "app.ts").write_text("""import { DataGram, Customer, Worked } from "./datagram_client.ts";
const open = Worked.number("open_amount", 'total(Invoice, amount, state = "open")'), busy = Worked.yesNo("busy", "count(Invoice) > 1");
const dg = new DataGram({ token: process.env.DATAGRAM_TOKEN!, url: process.env.DATAGRAM_URL! });
const all = dg.objects(Customer).workOut(open, busy);
const c = await all.select("customerId").where(open.gt(100)).orderBy(open, true).fixed().first();
const amount: string | null = open.of(c!), yes: boolean | null = busy.of({ ...c! });
let why = "";
try { open.of((await dg.objects(Customer).first())!); } catch (e) { why = (e as Error).message; }
const real = globalThis.fetch;  // answers as it would for a visitor of a web page who may not see the amounts
globalThis.fetch = async () => Response.json({ objects: [{ id: "x", title: "x", type_id: c!.$typeId, values: { busy: true } }], next: null, hidden: ["open_amount"] });
const [seen] = (await all.select("customerId").page(1)).records;
globalThis.fetch = real;
console.log(JSON.stringify([c!.customerId, Number(amount), yes, Number(await all.sum(open)), await all.count(), why.includes("was not worked out"),
  open.of(seen!), busy.of(seen!), seen!.$hidden, c!.$hidden]));
""")
    _compiles(tmp_path)
    token = _token(w)["token"]
    if shutil.which("node"):
        r = subprocess.run(["node", "--experimental-strip-types", "--no-warnings", "app.ts"], cwd=tmp_path, capture_output=True, text=True, timeout=120,
                           env={**os.environ, "DATAGRAM_TOKEN": token, "DATAGRAM_URL": address})
        assert r.stdout.strip() == '["C1",600,true,600,3,true,null,true,["open_amount"],[]]', r.stderr
    assert _compile(tmp_path, _file(w, "java"), App="""import datagram.DataGramClient.*;
import java.math.BigDecimal;
import java.time.LocalDate;

public class App {
  public static void main(String[] args) {
    DataGram dg = new DataGram();
    Worked<BigDecimal, Number> open = Worked.number("open_amount", "total(Invoice, amount, state = \\"open\\")");
    Worked<LocalDate, LocalDate> first = Worked.day("first_due", "smallest(Invoice, due)");
    Records<Customer> all = dg.objects(Customer.kind).workOut(open, first);
    Customer c = all.select(Customer.props.customerId).where(open.gt(100)).orderByDescending(open).first().get();
    System.out.println("out = " + c.customerId() + " " + open.of(c).intValueExact() + " " + first.of(c) + " " + all.sum(open).intValueExact() + " " + all.max(first) + " " + all.count());
  }
}
""") == ""
    assert _run(tmp_path, DATAGRAM_TOKEN=token, DATAGRAM_URL=address) == {"out": "C1 600 null 600 2026-01-01 3"}


def test_a_person_on_a_page_is_told_that_a_value_is_hidden(w):
    """The same check as for a program, but the answer names what is left out."""
    from dragdata.datagram import programs as P
    from dragdata.datagram import worked_out as WO
    from dragdata.datagram.visibility import View
    invoice, customer = w.types["Invoice"]["id"], w.types["Customer"]["id"]
    w.call("PUT", f"ontology/types/{invoice}/visibility", {"property": "amount", "visible_to": "editor"})
    q = P.Page.model_validate({"steps": [{"object_type_id": customer}], "columns": ["customerId", "open_amount"],
                               "worked_out": [{"object_type_id": customer, "name": "open_amount", "formula": OPEN}]})
    with T.one_moment(w.dg.rt.engine) as conn:
        view = View.load(conn, w.ws)
        with WO.using(conn, w.ws, q, view, None, tell_hidden=True):
            got = P.page(conn, w.ws, q, view, tell_hidden=True)
    assert got["hidden"] == ["open_amount"] and all("open_amount" not in o["values"] for o in got["objects"])

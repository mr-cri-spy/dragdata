"""An action whose changes are all worked out by a function in code, which reads and searches records."""
from __future__ import annotations

import pytest
import sqlalchemy as sa

from dragdata.datagram import actions as AX
from dragdata.datagram import by_function as BF
from dragdata.datagram import small_python as P

from .test_actions import Client, _mcp

SETTLE = '''def settle(customer: Customer, received: number) -> changes:
    """Pays the oldest open invoices first and books what each one gets."""
    for invoice in sorted(customer.linked(Invoice), key=lambda i: i.due):
        part = min(received, invoice.amount - invoice.paid)
        if part <= 0:
            continue
        change(invoice, paid=invoice.paid + part)
        booked = create(Booking, amount=part)
        link(booked, invoice)
        received -= part
    if received > 0:
        change(customer, city="has credit")
'''


@pytest.fixture
def w(dg):
    c = Client(dg)
    dg.upload(c.ws, [("invoices.csv", b"invoice_id,customer_id,amount,due,paid,state\nI1,C1,100,2026-05-01,0,open\nI2,C1,200,2026-03-01,0,open\n"
                                      b"I3,C1,300,,0,open\nI4,C2,400,2026-01-01,0,held\n")])
    dg.upload(c.ws, [("bookings.csv", b"booking_id,invoice_id,amount\nB1,I4,5\nB2,I4,6\n")])
    _ids(c)
    onto = c.get("ontology")
    c.types = {t["name"]: t for t in onto["object_types"]}
    c.links = {lt["name"]: lt for lt in onto["link_types"]}
    return c


def _ids(c):
    c.ids |= {o["key"].upper(): o["id"] for o in c.get("objects?size=100")["items"]}


def _code(w, code=SETTLE, status=200, replaces=0, examples=()):
    return w.call("PUT", "functions", {"code": code, "examples": list(examples), "replaces": replaces}, status)


INPUTS = [{"name": "customer", "special": "object_id"}, {"name": "received", "parameter": "received"}]


def _save(w, status=200, inputs=None, function="settle", **over):
    return w.call("PUT", "action-types", {
        "name": "receive", "title": "Settle", "object_type_id": w.type_id, "requires_approval": False,
        "parameters": [{"name": "received", "type": "number"}],
        "edits": [{"op": "by_function", "function": function, "inputs": INPUTS if inputs is None else inputs}], **over}, status)


def _look(w, received=250, key="C1", **more):
    return w.call("POST", "action-types/receive/worked-out", {"object_id": w.ids[key], "parameters": {"received": received, **more}})


def _run(w, received=250, status=200, key="C1", **over):
    return w.call("POST", "action-types/receive/runs", {"object_id": w.ids[key], "parameters": {"received": received}, **over}, status)


def _of(w, code, received=1, status=200, **over):
    """Run the one line ``code`` as an action on C1."""
    have = {f["name"]: f["version"] for f in w.get("functions")["items"]}
    _code(w, "def settle(customer: Customer, received: number) -> changes:\n    " + code.replace("\n", "\n    ") + "\n", replaces=have.get("settle", 0))
    if not have:
        _save(w)
    return _run(w, received, status, **over)


def _edit(w, key, name, value):
    w.call("POST", f"objects/{w.ids[key]}/properties", {"property": name, "value": value})


def _paid(w):
    return [w.props(k)["paid"] for k in ("I1", "I2", "I3", "I4")]


def _bookings(w):
    return [o for o in w.get(f"objects?size=100&type_id={w.types['Booking']['id']}")["items"]]


# --------------------------------------------------------------------------- the whole way
def test_a_function_changes_creates_and_links(w):
    _code(w)
    _save(w)
    [f] = w.get("functions")["items"]
    assert (f["gives"], f["on_records"], f["used_by"], f["inputs"][0]["kind"]) == ("changes", True, ["Settle"], "Customer record")
    look = _look(w)
    assert look["refused"] is None
    assert [(c["op"], c.get("title")) for c in look["changes"]] == [
        ("create", "new Booking 1"), ("create", "new Booking 2"), ("change", "I2"), ("change", "I1"), ("link", None), ("link", None)]
    assert look["changes"][2]["values"] == [{"property": "paid", "value": 200, "was": 0}]
    assert _paid(w) == [0, 0, 0, 0] and len(_bookings(w)) == 2  # looking changes nothing
    run = _run(w, worked_out={"code:": look["code"]})
    assert run["status"] == "applied" and _paid(w) == [50, 200, 0, 0]
    assert len(_bookings(w)) == 4
    w.call("POST", f"action-runs/{run['id']}/undo")
    assert _paid(w) == [0, 0, 0, 0] and len(_bookings(w)) == 2


def test_the_rest_stays_with_the_customer(w):
    _code(w)
    _save(w)
    look = _look(w, 700)
    assert {"property": "city", "value": "has credit"}.items() <= next(c for c in look["changes"] if c["title"] == "Acme" or c["type"] == "Customer")["values"][0].items()
    _run(w, 700)
    assert _paid(w) == [100, 200, 300, 0] and w.props("C1")["city"] == "has credit"


def test_someone_else_approves_exactly_what_was_shown(w):
    _code(w)
    _save(w, requires_approval=True)
    run = _run(w)
    assert run["status"] == "waiting" and _paid(w) == [0, 0, 0, 0]
    [task] = [t for t in w.get("reviews")["items"] if t["kind"] == "action_run"]
    assert [c["op"] for c in task["payload"]["changes"]] == ["create", "create", "change", "change", "link", "link"]
    _edit(w, "I2", "paid", 150)
    assert "not the same any more" in w.call("POST", f"reviews/{task['id']}/resolve", {"decision": "approve"}, 409)["detail"]
    _edit(w, "I2", "paid", 0)
    w.call("POST", f"reviews/{task['id']}/resolve", {"decision": "approve"})
    assert _paid(w) == [50, 200, 0, 0]


def test_what_was_shown_has_to_be_what_happens(w):
    _code(w)
    _save(w)
    look = _look(w)
    _edit(w, "I1", "paid", 60)
    assert "not the same any more" in _run(w, status=409, worked_out={"code:": look["code"]})["detail"]
    assert _paid(w) == [60, 0, 0, 0]
    _run(w)
    assert _paid(w) == [100, 200, 10, 0]


def test_an_agent_asks_and_a_person_approves(w):
    _code(w)
    _save(w)
    _, err = _mcp(w)("datagram_submit_action", action="receive", object_id=w.ids["C1"], parameters={"received": 100}, rationale="They paid this today")
    assert not err
    [task] = [t for t in w.get("reviews")["items"] if t["kind"] == "action_run"]
    assert _paid(w) == [0, 0, 0, 0]
    w.call("POST", f"reviews/{task['id']}/resolve", {"decision": "approve"})
    assert _paid(w) == [0, 100, 0, 0]


# --------------------------------------------------------------------------- what the code can say
def test_searching(w):
    _of(w, 'for i in find(Invoice, state="open", paid=0):\n    if i.amount > received:\n        change(i, state="big")', 150)
    assert [w.props(k)["state"] for k in ("I1", "I2", "I3", "I4")] == ["open", "big", "big", "held"]
    _of(w, 'for i in find(Invoice, {"invoiceId": "i4"}):\n    change(i, state=f"was {i.state} of {i}")')
    assert w.props("I4")["state"] == "was held of I4"


def test_it_reads_what_it_has_set(w):
    _of(w, 'for i in customer.linked(Invoice):\n    change(i, paid=i.paid + 1)\n    change(i, paid=i.paid + 1)\n    if i["paid"] == 2:\n        change(i, state="two")')
    assert _paid(w) == [2, 2, 2, 0] and w.props("I1")["state"] == "two"


def test_removing_a_link_and_moving_it(w):
    code = 'for i in find(Invoice, invoiceId="I1"):\n    unlink(i, customer)\n    for other in find(Customer, customerId="C2"):\n        link(i, other)'
    run = _of(w, code)
    assert [e["op"] for e in run["effects"]] == ["remove_link", "add_link"]
    look = _look(w)
    assert "do not have this link" in look["refused"]
    w.call("POST", f"action-runs/{run['id']}/undo")
    assert [c["op"] for c in _look(w)["changes"]] == ["unlink", "link"]


def test_deleting(w):
    run = _of(w, 'for i in customer.linked(Invoice):\n    if i.amount >= 200:\n        change(i, state="x")\n        delete(i)')
    assert [e["op"] for e in run["effects"]] == ["delete_object"] * 2
    assert {o["key"].upper() for o in w.get("objects?size=100")["items"]} & {"I1", "I2", "I3", "I4"} == {"I1", "I4"}
    w.call("POST", f"action-runs/{run['id']}/undo")
    assert w.props("I2")["amount"] == 200 and w.props("I2")["state"] == "open"


def test_a_new_record_with_its_own_key(w):
    _of(w, 'b = create(Booking, bookingId=f"R-{received}", amount=received)\nchange(b, amount=b.amount + 1)\nfor i in customer.linked(Invoice)[:1]:\n    link(i, b)', 7)
    _ids(w)
    assert w.props("R-7")["amount"] == 8
    assert "already exists" in _look(w, 7)["refused"]
    assert "twice" in _of(w, 'create(Booking, bookingId="Z")\ncreate(Booking, bookingId="z")', status=409)["detail"]


@pytest.mark.parametrize("code, why", [
    ('change(customer, amount=1)', "Customer has no property amount"),
    ('change(customer, city=5)', "city of Customer is a text, and got a number"),
    ('change(customer, city=None)', "needs a value"),
    ('change(customer, customerId="C9")', "identifies each Customer"),
    ('change(received, city="x")', "change needs a record, and got a number"),
    ('delete(customer)\nchange(customer, city="x")', "is deleted by this function"),
    ('link(customer, customer)', "cannot be linked to itself"),
    ('for b in find(Booking):\n    link(customer, b)', "no link between Customer and Booking"),
    ('for i in customer.linked(Booking):\n    delete(i)', "no linked records called"),
    ('for i in find(Invoice):\n    link(i, customer, "nonsense")', "There is no link called nonsense"),
    ('for n in range(1000):\n    for m in range(1000):\n        x = n\ndelete(customer)', "more than 200,000 steps"),
    ('for n in range(500):\n    create(Booking, amount=n)', "more than 200 records and links"),
    ('for n in range(500):\n    find(Invoice, invoiceId="I1")[0]\ndelete(customer)', "does nothing with what it works out"),
    ('for n in range(500):\n    x = find(Invoice, invoiceId="I1")\ndelete(customer)', "more than 400 times"),
    ('if received > 5:\n    delete(customer)', "found nothing to change"),
    ('change(customer, city=customer.city)', "found nothing to change"),
])
def test_what_cannot_be_done(w, code, why):
    if "does nothing with" in why:
        assert why in _code(w, "def settle(customer: Customer) -> changes:\n    " + code.replace("\n", "\n    "), 422)["detail"]
        return
    assert why in _of(w, code, status=409)["detail"]
    assert why in _look(w, 1)["refused"]


@pytest.mark.parametrize("code, why", [
    ("def f(c: Customer) -> number:\n    change(c, city='x')\n    return 1", "Only a function that gives changes can change"),
    ("def f(c: Customer) -> changes:\n    delete(c)\n    return 5", "return stands alone"),
    ("def f(c: Customer) -> changes:\n    return", "never changes anything"),
    ("def f(c: Customer) -> changes:\n    c.city = 'x'\n    delete(c)", "is changed with change("),
    ("def f(c: Customer) -> changes:\n    for i in find(c):\n        delete(i)", "Write the name of the type"),
    ("def f(c: Nobody) -> changes:\n    delete(c)", "Line 1: There is no type of record called Nobody"),
    ("def f(c: Customer) -> changes:\n    change(c, town='x')", "Line 2: No type of record has a property town"),
    ("def f(c: Customer) -> changes:\n    x = c.town\n    delete(c)", "Line 2: No type of record has a property town"),
    ("def f(c: Customer) -> number:\n    return c.x", "No type of record has a property x"),
    ("def f(c: Customer) -> changes:\n    create(Booking, booking_id='x')", "Booking has no property booking_id. It has bookingId"),
    ("def f(c: Customer) -> changes:\n    create(Booking, price=1)", "Line 2: Booking has no property price"),
    ("def f(c: Customer) -> changes:\n    create(Booking, *c)", "A star cannot be used"),
    ("def f(c: Customer) -> changes:\n    change(c, 5)", "Name the properties"),
    ("def find(c: Customer) -> changes:\n    delete(c)", "cannot be the name"),
    ("def f(c: Customer) -> changes:\n    x = c._sa_instance_state.delete()\n    delete(c)", ".delete() cannot be used"),
])
def test_what_is_refused_on_saving(w, code, why):
    assert why in _code(w, code, 422)["detail"]


def test_no_private_name_is_reachable(w):
    for code in ("x = customer.__class__\ndelete(customer)", 'x = "a".conn\ndelete(customer)'):
        assert "No type of record has a property" in _code(w, "def settle(customer: Customer, received: number) -> changes:\n    "
                                                           + code.replace("\n", "\n    "), 422)["detail"]
    assert "Customer has no property __class__" in _of(w, 'x = customer["__class__"]\ndelete(customer)', status=409)["detail"]
    assert "A text has no .amount" in _of(w, 'x = "a".amount\ndelete(customer)', status=409)["detail"]


def test_only_an_action_can_call_it(w):
    _code(w)
    assert "settle" in w.call("PUT", f"ontology/types/{w.type_id}/formulas", {"name": "x", "formula": "settle(1, 2)"}, 422)["detail"]
    assert "no other function can call it" in _code(w, "def other(x: number) -> number:\n    return settle(x, x)\n", 422)["detail"]
    assert "an example holds none" in w.call("POST", "functions/try", {"code": SETTLE, "examples": [{"given": [1, 2]}]}, 422)["detail"]


def test_the_definition_is_checked(w):
    _code(w)
    _code(w, "def plain(received: number) -> number:\n    return received\n", examples=[{"given": [1], "gives": 1}])
    assert "it has to give changes" in _save(w, 422, INPUTS[1:], "plain")["detail"]
    assert "no function" in _save(w, 422, function="gone")["detail"]
    assert "Say what fills in received" in _save(w, 422, INPUTS[:1])["detail"]
    assert "would get a text" in _save(w, 422, [INPUTS[0], {"name": "received", "property": "city"}], parameters=[])["detail"]
    assert "customer of settle is a Customer record, and would get a number" in _save(w, 422, [{"name": "customer", "parameter": "received"}, INPUTS[1]])["detail"]
    edit = {"op": "by_function", "function": "settle", "inputs": INPUTS}
    assert "the only edit" in str(_save(w, 422, edits=[edit, {"op": "set_property", "property": "city", "value": "x"}])["detail"])
    _save(w)
    assert "uses settle" in _code(w, SETTLE.replace("received: number", "received: text"), 409, 1)["detail"]
    assert "uses settle" in w.call("DELETE", "functions/settle?version=1", None, 409)["detail"]


def test_a_chosen_record_is_an_input(w):
    _code(w, 'def settle(customer: Customer, other: Invoice | None) -> changes:\n    if other:\n        change(other, state=customer.city)\n    else:\n        change(customer, city="none")\n')
    inputs = [INPUTS[0], {"name": "other", "parameter": "other"}]
    ask = {"name": "other", "type": "object", "required": False}
    assert "Say which type of record other is" in _save(w, 422, inputs, parameters=[ask])["detail"]
    _save(w, 200, inputs, parameters=[{**ask, "object_type_id": w.types["Invoice"]["id"]}])
    w.call("POST", "action-types/receive/runs", {"object_id": w.ids["C1"], "parameters": {"other": w.ids["I4"]}})
    assert w.props("I4")["state"] == w.props("C1")["city"]
    w.call("POST", "action-types/receive/runs", {"object_id": w.ids["C1"], "parameters": {}})
    assert w.props("C1")["city"] == "none"


def test_who_can_ask_for_it(w):
    _code(w)
    _save(w)
    [a] = w.get("action-types")["items"]
    assert a["by_function"] == {"name": "settle", "about": "Pays the oldest open invoices first and books what each one gets."}
    [a] = _mcp(w)("datagram_actions")[0]["actions"]
    assert a["a_function_decides"].startswith("Pays the oldest")
    w.call("PUT", "measures", {"kind": "rule", "name": "pune", "title": "Pune", "object_type_id": w.type_id, "severity": "low",
                               "conditions": [{"property": "city", "op": "is_set"}]})
    assert "A function decides what this action changes" in w.call(
        "POST", "automations", {"rule": "pune", "action": "receive", "parameters": {"received": 1}}, 422)["detail"]


# --------------------------------------------------------------------------- one value for a lookup
OWES = '''def owes(customer: Customer, state: text | None) -> number:
    """What is still open, in one state or in all of them."""
    total = 0
    for i in customer.linked(Invoice):
        if state is None or i.state == state:
            total += i.amount - i.paid
    return total
'''


def _save_owes(w, status=200, inputs=None, **over):
    return w.call("PUT", "action-types", {
        "name": "receive", "title": "Limit", "object_type_id": w.type_id, "requires_approval": False,
        "parameters": [{"name": "received", "type": "number"}],
        "lookups": [{"name": "open", "label": "Still open", "function": "owes", "inputs": inputs or INPUTS[:1], **over}],
        "checks": [{"lookup": "open", "op": "gte", "value": 100, "message": "Nearly nothing is open"}],
        "edits": [{"op": "set_property", "property": "open_total", "lookup": "open"}]}, status)


def test_a_lookup_takes_its_value_from_a_function(w):
    _code(w, OWES)
    _save_owes(w)
    assert _look(w)["items"] == [{"name": "open", "label": "Still open", "value": 600, "written": True}]
    _edit(w, "I2", "paid", 200)
    _run(w, status=409, worked_out={"open": 600})
    _run(w, worked_out={"open": 400})
    assert w.props("C1")["open_total"] == 400
    [f] = w.get("functions")["items"]
    assert (f["gives"], f["on_records"], f["used_by"]) == ("number", True, ["Limit"])
    assert "Limit" in w.call("DELETE", "functions/owes?version=1", None, 409)["detail"]
    _edit(w, "I1", "paid", 90)
    _edit(w, "I3", "paid", 299)
    assert _look(w)["refused"] == "Nearly nothing is open"


def test_what_a_lookup_refuses_from_a_function(w):
    _code(w, OWES)
    assert "gives a number, and Still open is said to be a text" in _save_owes(w, 422, type="text")["detail"]
    assert "Say what fills in customer" in _save_owes(w, 422, [{"name": "state", "value": "open"}])["detail"]
    assert "is a Customer record, and would get a number" in _save_owes(w, 422, [{"name": "customer", "parameter": "received"}])["detail"]
    _code(w)
    assert "gives changes" in _save_owes(w, 422, INPUTS, function="settle")["detail"]
    _save_owes(w, inputs=[*INPUTS[:1], {"name": "state", "value": "held"}])
    assert _look(w)["refused"] == "Nearly nothing is open" and _look(w, key="C2")["items"][0]["value"] == 400
    w.call("PUT", f"ontology/types/{w.types['Invoice']['id']}/visibility", {"property": "paid", "visible_to": "owner"})
    assert "paid of Invoice is hidden from some members" in _run(w, status=409, key="C2")["detail"]


def test_a_hidden_property_stays_hidden(w):
    _code(w)
    _save(w)
    w.call("PUT", f"ontology/types/{w.types['Invoice']['id']}/visibility", {"property": "paid", "visible_to": "owner"})
    assert "paid of Invoice is hidden from some members" in _run(w, status=409)["detail"]


def test_a_renamed_property_is_still_found(w):
    _code(w)
    _save(w)
    w.call("POST", f"ontology/types/{w.types['Invoice']['id']}/rename-property", {"property": "paid", "to": "settled"})
    _run(w)
    assert w.props("I2")["settled"] == 200


def test_it_looks_again_after_taking_the_locks(w, monkeypatch):
    """What another person changes between the plan and the locks makes the action stop."""
    _code(w)
    _save(w)
    real, runs = BF._run, []

    def once(conn, ws, d, e, obj, given, *said):
        world, plan = real(conn, ws, d, e, obj, given, *said)
        runs.append(plan)
        return world, plan if len(runs) == 1 else plan[1:]
    monkeypatch.setattr(BF, "_run", once)
    assert "at that moment" in _run(w, status=409)["detail"]
    assert len(runs) == 2 and _paid(w) == [0, 0, 0, 0]


def test_a_value_names_the_types_that_only_its_second_run_looked_at(w, monkeypatch):
    """What a label closes must not go to a model by way of a value that was worked out again."""
    _code(w, OWES)
    _save_owes(w)
    real, seen, worlds = BF._work, [], []

    def work(*a):
        world, v = real(*a)
        worlds.append(world)
        if len(worlds) == 2:
            world.sources.add("only_then")
        return world, v

    def value(*a, real=BF.value):
        seen.append(real(*a))
        return seen[-1]
    monkeypatch.setattr(BF, "_work", work)
    monkeypatch.setattr(BF, "value", value)
    _run(w)
    assert len(worlds) == 2 and "only_then" in seen[0][2]


def test_it_holds_the_links_it_went_over(w, monkeypatch):
    """Nobody can remove one of them between the plan and the edits, also not when a lookup has read it."""
    from dragdata.datagram import db as T
    held = []
    real = BF._hold

    def seen(conn, world):
        held.append(({tuple(x[1:]) for x in world.followed}, len(world.rows)))
        real(conn, world)
    monkeypatch.setattr(BF, "_hold", seen)
    _code(w)
    _save(w)
    _look(w)
    assert held == []  # only looking locks nothing
    _run(w)
    assert held == [({("target", w.ids["C1"])}, 4)]
    _code(w, OWES)
    _save_owes(w)
    _look(w)
    _run(w)
    assert len(held) == 2 and held[1][1] == 4
    if w.dg.rt.engine.dialect.name != "postgresql":
        return
    with w.dg.rt.engine.connect() as one, w.dg.rt.engine.connect() as other:
        world = BF.World(one, w.ws)
        world.linked(world.record(w.ids["C1"]), "Invoice")
        real(one, world)
        link = other.execute(sa.select(T.links.c.id).where(T.links.c.target_id == w.ids["C1"])).scalars().first()
        other.execute(sa.text("SET lock_timeout = '200ms'"))
        with pytest.raises(sa.exc.OperationalError):
            AX.remove_link(other, w.ws, link)


def test_what_a_lookup_read_is_looked_at_again(w, monkeypatch):
    _code(w, OWES)
    _save_owes(w)
    real, runs = BF._work, []

    def once(*args):
        world, v = real(*args)
        runs.append(v)
        return world, v if len(runs) == 1 else v + 1
    monkeypatch.setattr(BF, "_work", once)
    assert "at that moment" in _run(w, status=409)["detail"] and len(runs) == 2


def test_a_waiting_plan_survives_a_rename(w):
    _code(w)
    _save(w, requires_approval=True)
    _run(w)
    w.call("POST", f"ontology/types/{w.types['Invoice']['id']}/rename-property", {"property": "paid", "to": "settled"})
    [task] = [t for t in w.get("reviews")["items"] if t["kind"] == "action_run"]
    assert {v["property"] for c in task["payload"]["changes"] if c["op"] == "change" for v in c["values"]} == {"settled"}
    w.call("POST", f"reviews/{task['id']}/resolve", {"decision": "approve"})
    assert w.props("I2")["settled"] == 200


def test_fixed_days_and_inputs_left_out(w):
    _code(w, "def settle(day: date, note: text | None) -> changes:\n    for i in find(Invoice, state=\"open\"):\n"
             "        if i.due and i.due < day:\n            change(i, state=note or \"late\")\n")
    assert "is a date, and would get a text" in _save(w, 422, [{"name": "day", "value": "soon"}])["detail"]
    _save(w, inputs=[{"name": "day", "value": "2026-04-01"}])
    _run(w)
    assert [w.props(k)["state"] for k in ("I1", "I2", "I3", "I4")] == ["open", "late", "open", "held"]
    _code(w, "def close(note: text | None) -> changes:\n    for i in find(Invoice, state=\"open\"):\n        change(i, state=note or \"done\")\n")
    _save(w, inputs=[], function="close", name="shut")
    w.call("POST", "action-types/shut/runs", {"object_id": w.ids["C1"], "parameters": {"received": 1}})
    assert w.props("I1")["state"] == "done"


def test_a_function_in_use_cannot_begin_to_read_records(w):
    plain = "def twice(x: number) -> number:\n    return x * 2\n"
    _code(w, plain, examples=[{"given": [2], "gives": 4}])
    reads = plain.replace("    return", "    rows = find(Customer)\n    return")
    w.call("PUT", f"ontology/types/{w.types['Invoice']['id']}/formulas", {"name": "double", "formula": "twice(amount)"})
    assert "cannot begin to read or change records" in _code(w, reads, 409, 1)["detail"]
    w.call("DELETE", f"ontology/types/{w.types['Invoice']['id']}/formulas/double")
    _code(w, reads, replaces=1)


def test_a_name_from_before_goes_on(w):
    """``change`` could name a function before it became a word of its own."""
    from dragdata.datagram import code_functions as CF
    code = "def change(x: number) -> number:\n    return x + 1\n"
    assert "already means something" in _code(w, code, 409, examples=[{"given": [2], "gives": 3}])["detail"]
    with w.dg.rt.engine.begin() as conn:
        CF._add(conn, w.ws, "change", code, [{"given": [2], "gives": 3}], {"email": "a@example.com"})
    w.call("PUT", f"ontology/types/{w.types['Invoice']['id']}/formulas", {"name": "more", "formula": "change(amount)"})
    _code(w, code.replace("+ 1", "+ 2"), replaces=1, examples=[{"given": [2], "gives": 4}])


def test_what_the_code_touches_is_listed(w):
    _code(w)
    _save(w)
    used = w.get(f"ontology/types/{w.types['Invoice']['id']}/usage")
    found = {r["property"] for u in used["used_by"] if u["kind"] == "action" for r in u["reads"] if "function in code" in r["how"]}
    assert {"paid", "due", "amount"} <= found


def test_searches_have_a_limit_together(w, monkeypatch):
    monkeypatch.setattr(BF, "MAX_THROUGH", 10)
    assert "goes through more than 10 records" in _of(w, 'for i in range(4):\n    x = find(Invoice)\ndelete(customer)', status=409)["detail"]
    monkeypatch.setattr(BF, "MAX_SEARCHED", 3)
    assert "more than 3 Invoice to go through" in _look(w)["refused"]


# --------------------------------------------------------------------------- the interpreter alone
def test_sorted_with_a_key():
    f = P.read("def f(xs: list[number], names: list[text | None]) -> text:\n"
               "    rows = sorted(zip(names, xs), key=lambda r: r[0], reverse=True)\n    return \"\".join([str(r[1]) for r in rows])\n")
    from datetime import date
    from decimal import Decimal as D
    assert f.call([[D(1), D(2), D(3)], ["a", None, "b"]], date(2026, 1, 1)) == "312"
    with pytest.raises(P.CodeError, match="Write it as sorted"):
        P.read("def f(xs: list[number]) -> number:\n    return sorted(xs, key=len)[0]\n")
    with pytest.raises(P.CodeError, match="lambda cannot be used"):
        P.read("def f(x: number) -> number:\n    g = lambda y: y\n    return x\n")


def test_sorted_rows_without_a_key():
    from datetime import date
    from decimal import Decimal as D
    for way, first in (("", 1), (", reverse=False", 1), (", reverse=True", 3)):
        f = P.read(f"def f(xs: list[number], ys: list[number]) -> number:\n    return sorted(zip(xs, ys){way})[0][0]\n")
        assert f.call([[D(2), D(3), D(1)], [D(1), D(1), D(1)]], date(2026, 1, 1)) == first

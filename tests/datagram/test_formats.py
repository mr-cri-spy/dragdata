"""How the values of a property are shown. The values themselves never change."""
from __future__ import annotations

import pytest

from .test_actions import Client, _mcp

CUSTOMERS = b"customer_id,name,phone,opened\nC1,Asha Traders,98200 11111,2024-04-01\nC2,Bharat Mills,98200 22222,2025-01-15\n"
INVOICES = b"invoice_id,customer_id,total,rate,due_date\nI1,C1,1250.50,18,2026-01-05\nI2,C2,90,12,2026-02-01\nI3,C1,300,5,2026-03-01\n"
SUPPLIERS = b"supplier_id,name,mobile_no,opened\nS1,Dev Paper,98200 33333,2023-02-02\nS2,Esha Ink,98200 44444,2023-03-03\n"
INR = {"style": "currency", "currency": "INR"}


@pytest.fixture
def w(dg):
    c = Client.__new__(Client)
    c.dg, c.c, c.ws = dg, dg.client, dg.workspace()
    dg.upload(c.ws, [("customers.csv", CUSTOMERS), ("invoices.csv", INVOICES), ("suppliers.csv", SUPPLIERS)])
    c.types = {t["name"]: t["id"] for t in c.get("ontology")["object_types"]}
    return c


def _format(w, kind, prop, status=200, client=None, **f):
    return w.call("PUT", f"ontology/types/{w.types[kind]}/format", {"property": prop, **f}, status, client)


def _kept(w, kind, prop):
    t = next(t for t in w.get("ontology")["object_types"] if t["name"] == kind)
    return next(p for p in t["properties"] if p["name"] == prop).get("format")


def _member(w, role):
    client = w.dg.new_user(f"{role}@example.com")
    w.call("POST", "members", {"email": f"{role}@example.com", "role": role})
    return client


def test_a_format_changes_no_value_and_survives_a_rename_and_a_later_file(w):
    before = w.get(f"objects?type_id={w.types['Invoice']}")["items"]
    _format(w, "Invoice", "total", **INR, decimals=0, place="first")
    fmt = {**INR, "decimals": 0, "place": "first"}
    assert w.get("ontology/formats") == {"formats": {w.types["Invoice"]: {"total": fmt}}}
    after = w.get(f"objects?type_id={w.types['Invoice']}")["items"]
    assert [o["properties"] for o in after] == [o["properties"] for o in before]
    w.call("POST", f"ontology/types/{w.types['Invoice']}/rename-property", {"property": "total", "to": "amount"})
    w.dg.upload(w.ws, [("invoices2.csv", INVOICES.replace(b"I3", b"I4"))])
    assert _kept(w, "Invoice", "amount") == fmt
    page = w.get(f"objects/{after[0]['id']}")
    assert next(p for p in page["type"]["properties"] if p["name"] == "amount")["format"] == fmt
    _format(w, "Invoice", "amount")  # back to how it was
    assert _kept(w, "Invoice", "amount") is None and w.get("ontology/formats") == {"formats": {}}


@pytest.mark.parametrize("prop, f, why", [
    ("dueDate", INR, "is a date, so it cannot be shown as a number"),
    ("total", {"style": "month"}, "so it cannot be shown as a date"),
    ("nothing", INR, "has no property nothing"),
    ("total", {"style": "currency"}, "needs a currency code"),
    ("total", {"style": "number", "currency": "INR"}, "needs a currency code"),
    ("total", {"style": "percent", "unit": "kg"}, "no other unit"),
    ("dueDate", {"style": "day", "decimals": 2}, "are for numbers"),
    ("total", {"style": "currency", "currency": "rupees"}, "String should"),
])
def test_what_does_not_fit_is_refused(w, prop, f, why):
    status = 404 if prop == "nothing" else 422
    assert why in str(_format(w, "Invoice", prop, status, **f)["detail"])


def test_the_same_format_again_is_no_change(w):
    _format(w, "Invoice", "total", **INR)
    _format(w, "Invoice", "total", **INR)
    assert [v["change"]["op"] for v in w.get("ontology")["versions"]].count("format_property") == 1


def test_a_metric_of_the_values_has_their_format_and_a_count_has_not(w):
    _format(w, "Invoice", "total", **INR)
    for name, more in (("billed", {"aggregate": "sum", "property": "total"}), ("how_many", {}),
                       ("kinds", {"aggregate": "count_distinct", "property": "total"}),
                       ("tax", {"aggregate": "sum", "property": "total", "times": "rate"}),
                       ("each", {"aggregate": "sum", "property": "total", "over": "how_many"})):
        w.call("PUT", "measures", {"kind": "metric", "name": name, "title": name, "object_type_id": w.types["Invoice"], **more})
    assert {m["name"]: m.get("format") for m in w.get("measures")["items"]} == {
        "billed": INR, "how_many": None, "kinds": None, "tax": None, "each": None}
    made = w.call("POST", "dashboards", {"name": "Money", "tiles": [{"kind": "number", "measure": "billed"}, {"kind": "number", "measure": "how_many"}]})
    tiles = w.get(f"dashboards/{made['id']}")["tiles"]
    assert tiles[0]["about"]["format"] == INR and "format" not in tiles[1]["about"]


def test_a_shared_property_is_shown_in_one_way(w):
    _format(w, "Supplier", "opened", style="month")
    used = [{"object_type_id": w.types[k], "property": "opened"} for k in ("Customer", "Supplier")]
    w.call("PUT", "ontology/shared-properties", {"name": "opened", "type": "date", "used_by": used})
    assert _kept(w, "Customer", "opened") == {"style": "month"}
    assert _format(w, "Customer", "opened", style="ago", place="last")["also"] == ["Supplier"]
    assert _kept(w, "Supplier", "opened") == {"style": "ago", "place": "last"}
    # A type that joins later takes the format of those that share it, also when that is none.
    _format(w, "Customer", "opened")
    _format(w, "Invoice", "dueDate", style="day")
    w.call("PUT", "ontology/shared-properties", {"name": "opened", "type": "date", "used_by": [
        *used, {"object_type_id": w.types["Invoice"], "property": "dueDate"}]})
    assert _kept(w, "Invoice", "opened") is None


def test_an_interface_has_the_format_that_its_types_agree_on(w):
    w.call("PUT", "ontology/interfaces", {"name": "Party", "properties": [{"name": "since", "type": "date"}], "implementations": [
        {"object_type_id": w.types[k], "properties": {"since": "opened"}} for k in ("Customer", "Supplier")]})
    party = w.get("ontology")["interfaces"][0]["id"]
    _format(w, "Customer", "opened", style="month")
    assert party not in w.get("ontology/formats")["formats"]
    _format(w, "Supplier", "opened", style="month")
    assert w.get("ontology/formats")["formats"][party] == {"since": {"style": "month"}}


def test_who_may_choose_and_what_a_reader_is_told(w):
    viewer = _member(w, "viewer")
    _format(w, "Invoice", "total", 403, viewer, **INR)
    _format(w, "Invoice", "total", **INR)
    assert w.call("GET", "ontology/formats", client=viewer)["formats"][w.types["Invoice"]] == {"total": INR}
    w.call("PUT", f"ontology/types/{w.types['Invoice']}/visibility", {"property": "total", "visible_to": "owner"})
    assert w.call("GET", "ontology/formats", client=viewer) == {"formats": {}}


def test_how_a_hidden_property_is_shown_is_hidden_with_it(w):
    """A colour can name a value, so the rule says something about the values."""
    editor = _member(w, "editor")
    w.call("PATCH", "", {"settings": {"review_definitions": True}})
    asked = _format(w, "Invoice", "total", client=editor, colors=[{"op": "is", "value": "1250.50", "color": "red"}])
    w.call("POST", f"reviews/{asked['review_id']}/resolve", {"decision": "approve"})
    _format(w, "Invoice", "total", colors=[{"op": "is", "value": "1250.50", "color": "red"}], **INR)
    invoice = w.get(f"objects?type_id={w.types['Invoice']}")["items"][0]["id"]
    paths = ("ontology", f"objects/{invoice}", "ontology/formats", "reviews?status=all")
    assert all("1250.50" in str(w.call("GET", p, client=editor)) for p in paths if "objects" not in p)
    w.call("PUT", f"ontology/types/{w.types['Invoice']}/visibility", {"property": "total", "visible_to": "owner"})
    for p in paths:
        assert "1250.50" not in str(w.call("GET", p, client=editor)), p
    assert w.call("GET", f"objects/{invoice}")["type"]["properties"] != w.call("GET", f"objects/{invoice}", client=editor)["type"]["properties"]
    agent = _mcp(w)
    assert "INR" not in str(agent("datagram_ontology")) and "1250.50" not in str(agent("datagram_get_object", object_id=invoice))
    assert "may not see total" in _format(w, "Invoice", "total", 403, editor, style="plain")["detail"]


def test_an_owner_can_be_asked_first(w):
    editor = _member(w, "editor")
    w.call("PATCH", "", {"settings": {"review_definitions": True}})
    asked = _format(w, "Invoice", "total", client=editor, **INR, place="first")
    assert asked["proposed"] and _kept(w, "Invoice", "total") is None
    task = next(t for t in w.get("reviews")["items"] if t["id"] == asked["review_id"])
    assert task["title"] == "Change how to show total of Invoice"
    assert task["payload"]["rows"] == [["Shown as", "", "An amount of money"], ["Currency", "", "INR"], ["On the page", "", "First on the page"]]
    w.call("POST", f"reviews/{asked['review_id']}/resolve", {"decision": "approve"})
    assert _kept(w, "Invoice", "total") == {**INR, "place": "first"}


def test_nobody_approves_it_for_a_type_that_joined_since(w):
    editor = _member(w, "editor")
    used = [{"object_type_id": w.types[k], "property": "opened"} for k in ("Customer", "Supplier")]
    w.call("PUT", "ontology/shared-properties", {"name": "opened", "type": "date", "used_by": used[:1]})
    w.call("PATCH", "", {"settings": {"review_definitions": True}})
    asked = _format(w, "Customer", "opened", client=editor, style="month")
    w.call("PUT", "ontology/shared-properties", {"name": "opened", "type": "date", "used_by": used})
    assert "has changed since" in w.call("POST", f"reviews/{asked['review_id']}/resolve", {"decision": "approve"}, 409)["detail"]
    w.call("POST", f"reviews/{asked['review_id']}/resolve", {"decision": "reject"})
    asked = _format(w, "Customer", "opened", client=editor, style="month")
    task = next(t for t in w.get("reviews")["items"] if t["id"] == asked["review_id"])
    assert task["payload"]["rows"] == [["Shown as", "", "April 2026"], ["Also on", "", "Supplier"]]


def test_a_unit_that_is_called_like_a_choice_stays_as_it_was_written(w):
    editor = _member(w, "editor")
    w.call("PATCH", "", {"settings": {"review_definitions": True}})
    asked = _format(w, "Invoice", "total", client=editor, style="number", unit="day")
    task = next(t for t in w.get("reviews")["items"] if t["id"] == asked["review_id"])
    assert ["Unit", "", "day"] in task["payload"]["rows"]


def test_agents_learn_what_a_number_is_an_amount_of(w):
    _format(w, "Invoice", "total", **INR)
    _format(w, "Invoice", "rate", style="percent")
    kinds = _mcp(w)("datagram_ontology")[0]["object_types"]
    units = {p["name"]: p.get("unit") for t in kinds if t["name"] == "Invoice" for p in t["properties"]}
    assert (units["total"], units["rate"], units["dueDate"]) == ("INR", "18 is shown as 18%", None)


def test_explore_begins_with_what_was_put_first(w):
    _format(w, "Invoice", "rate", place="first")
    _format(w, "Invoice", "total", place="last")
    columns = w.call("POST", "explore", {"steps": [{"object_type_id": w.types["Invoice"]}]})["columns"]
    assert columns[0] == "rate" and columns[-1] == "total"
    w.call("PUT", "ontology/interfaces", {"name": "Bill", "properties": [{"name": n, "type": "decimal"} for n in ("amount", "tax")], "implementations": [
        {"object_type_id": w.types["Invoice"], "properties": {"amount": "total", "tax": "rate"}}]})
    bill = w.get("ontology")["interfaces"][0]["id"]
    assert w.call("POST", "explore", {"steps": [{"object_type_id": bill}]})["columns"] == ["tax", "amount"]


LATE = {"op": "past", "value": "", "color": "red"}


def test_colours_are_kept_in_order_and_are_not_for_totals(w):
    colors = [{"op": "above", "value": "1000", "color": "red"}, {"op": "always", "value": "", "color": "green"}]
    _format(w, "Invoice", "total", colors=colors)
    assert _kept(w, "Invoice", "total") == {"colors": colors}
    w.call("PUT", "measures", {"kind": "metric", "object_type_id": w.types["Invoice"], "name": "sum", "title": "Sum", "aggregate": "sum", "property": "total"})
    assert not any(m.get("format") for m in w.get("measures")["items"])
    _format(w, "Invoice", "total", **INR, colors=colors)
    assert [m["format"] for m in w.get("measures")["items"]] == [INR]
    _format(w, "Invoice", "dueDate", colors=[LATE, {"op": "within", "value": "7", "color": "amber"}])
    _format(w, "Customer", "name", colors=[{"op": "starts", "value": " Asha ", "color": "blue"}])
    assert _kept(w, "Customer", "name")["colors"][0]["value"] == "Asha"


@pytest.mark.parametrize("prop, color, why", [
    ("dueDate", {"op": "above", "value": "5"}, "is a date, so no colour can depend on whether it is above 5"),
    ("total", {"op": "past"}, "whether it is before today"),
    ("total", {"op": "above", "value": "much"}, "is not a number"),
    ("total", {"op": "is", "value": " "}, "Say which value"),
    ("total", {"op": "empty", "value": "x"}, "takes no value"),
    ("dueDate", {"op": "within", "value": "9999"}, "at most 3650"),
])
def test_a_colour_that_cannot_work_is_refused(w, prop, color, why):
    assert why in str(_format(w, "Invoice", prop, 422, colors=[{"color": "red", **color}])["detail"])


def test_who_approves_reads_the_colours(w):
    editor = _member(w, "editor")
    w.call("PATCH", "", {"settings": {"review_definitions": True}})
    asked = _format(w, "Invoice", "dueDate", client=editor, colors=[LATE, {"op": "within", "value": "7", "color": "amber"}])
    task = next(t for t in w.get("reviews")["items"] if t["id"] == asked["review_id"])
    assert task["payload"]["rows"] == [["Colours", "", "red if it is before today; amber if it is from today on, within days: 7"]]

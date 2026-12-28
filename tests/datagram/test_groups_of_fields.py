"""Properties that hold a list of groups, such as the contacts of a customer, each with a name, a phone number and a role."""
from __future__ import annotations

import json

import pytest

from dragdata.datagram import content, lists

from .conftest import H
from .test_actions import Client

KIND = "list of (person: text, phone: text, role: text, since: date, share: decimal)"
FILE = ("code,label,contacts\n"
        'C1,Asha Stores,"Asha, 98200, buyer, 05/01/2026, 40; Ravi, 98111, accounts, 2024-02-20, 60"\n'
        'C2,Bharat Mills,"[{""Person"": ""Meena"", ""role"": ""buyer"", ""since"": ""2023-03-01""}, {""person"": ""Ravi""}]"\n'
        'C3,Chand & Co,\nC4,Dev Traders,"Old, 1, buyer, soon, 2, too many"\n')


@pytest.fixture
def w(dg):
    c = Client(dg)
    c.a = c.call("PUT", "ontology/types", {"name": "Client", "key": "code", "title": "label", "properties": [
        {"name": "label"}, {"name": "contacts", "type": KIND}]})["id"]
    dg.upload(c.ws, [("clients.csv", FILE.encode())])
    return c


def _of(w, key):
    return {o["key"]: w.get(f"objects/{o['id']}")["object"] for o in w.get("objects?size=100")["items"] if o["type"] == "Client"}[key]


def _titles(w, *conditions):
    return [o["title"] for o in w.call("POST", "explore", {"steps": [{"object_type_id": w.a, "conditions": list(conditions)}]})["objects"]]


def _part(part, op, value=None):
    return {"property": "contacts", "part": part, "op": op, **({} if value is None else {"value": value})}


@pytest.mark.parametrize(("given", "want"), [
    ("Asha, 1; Ravi", [{"n": "Asha", "q": 1.0}, {"n": "Ravi"}]), ("Asha | 1,200", [{"n": "Asha", "q": 1200.0}]), ({"Q": "3", "n": " a  b "}, [{"n": "a b", "q": 3.0}]),
    ('{"n": "a; b"}', [{"n": "a; b"}]), ([{"n": "a", "x": 1}], ['{"n": "a", "x": 1}']), ("a, 1, 2", ["a, 1, 2"]), ([{"n": "a"}, {"N": "A"}], [{"n": "a"}]),
    ([{"n": "a", "N": "b"}], ['{"n": "a", "N": "b"}']), ([{"n": ""}, None, ""], None), ("", None), ("n/a", None), ("{broken", [{"n": "{broken"}]), ([["a", 2]], [{"n": "a", "q": 2.0}])])
def test_reading_groups(given, want):
    kind = "list of (n: text, q: decimal)"
    assert lists.read(given, kind, isinstance(given, list)) == want
    assert want is None or lists.read(lists.text(want), kind) == want, "its text is read back as the same groups"


@pytest.mark.parametrize("kind", ["list of ()", "list of (a)", "list of (a: money)", "list of (a: text, A: text)", "list of (a: list of text)", "list of (a: text,b: text)",
                                  "list of (" + ", ".join(f"f{i}: text" for i in range(21)) + ")"])
def test_a_kind_that_names_no_fields_is_refused(w, kind):
    w.call("PUT", f"ontology/types/{w.a}/properties", {"name": "more", "type": kind}, 422)
    w.call("PUT", "ontology/types", {"name": "Bin", "key": "code", "properties": [{"name": "more", "type": kind}]}, 422)


def test_a_file_fills_them_in(w):
    assert _of(w, "c1")["properties"]["contacts"] == [
        {"person": "Asha", "phone": "98200", "role": "buyer", "since": "2026-01-05", "share": 40.0},
        {"person": "Ravi", "phone": "98111", "role": "accounts", "since": "2024-02-20", "share": 60.0}]
    assert _of(w, "c2")["properties"]["contacts"] == [{"person": "Meena", "role": "buyer", "since": "2023-03-01"}, {"person": "Ravi"}]
    assert _of(w, "c4")["properties"]["contacts"] == ["Old, 1, buyer, soon, 2, too many"]
    d = w.get("datasets")["items"][0]["id"]
    told = [q["message"] for q in w.get(f"datasets/{d}")["dataset"]["quality"] if q["code"] == "NOT_AS_SAID"]
    assert told == ["1 value does not fit the fields person, phone, role, since, share of contacts. The first is in row 4 of the table"]


def test_conditions_on_the_fields_are_about_one_group(w):
    assert _titles(w, _part("role", "eq", "buyer")) == ["Asha Stores", "Bharat Mills"]
    assert _titles(w, _part("role", "eq", "buyer"), _part("person", "eq", "ravi")) == [], "Ravi is a contact of both, and buys for none"
    assert _titles(w, _part("role", "eq", "accounts"), _part("since", "lt", "2025-01-01"), _part("share", "gt", 50)) == ["Asha Stores"]
    assert _titles(w, _part("phone", "is_empty")) == ["Bharat Mills"] and _titles(w, _part("role", "ne", "buyer")) == ["Asha Stores", "Bharat Mills"]
    assert _titles(w, {"property": "contacts", "op": "eq", "value": "Meena"}) == ["Bharat Mills"], "without a field, any of them"
    assert _titles(w, {"property": "contacts", "op": "is_empty"}) == ["Chand & Co"]
    for wrong in (_part("salary", "is_set"), {"property": "label", "part": "role", "op": "is_set"}):
        assert "has no field" in str(w.call("POST", "explore", {"steps": [{"object_type_id": w.a, "conditions": [wrong]}]}, 422))


def test_metrics_and_rules(w):
    m = {"kind": "metric", "name": "buyers", "title": "Clients with a buyer", "object_type_id": w.a, "conditions": [_part("role", "eq", "buyer")]}
    w.call("PUT", "measures", m)
    kept = w.get("measures/buyers")
    assert kept["result"]["value"] == 2 and kept["conditions"][0]["part"] == "role"
    assert "part" not in w.call("PUT", "measures", {**m, "conditions": [{"property": "label", "op": "is_set"}]}).get("conditions", [{}])[0]
    assert "nothing can be split by it" in str(w.call("PUT", "measures", {**m, "conditions": [], "group_by": "contacts"}, 422))


def test_the_page_an_export_a_formula_and_queries(w):
    d = w.call("POST", "explore", {"steps": [{"object_type_id": w.a}], "charts": ["contacts"], "columns": ["contacts"], "sort": "contacts"})
    assert d["charts"] == [] and d["total"] == 4
    text = w.c.post(f"/api/dg/workspaces/{w.ws}/explore/export.csv", json={"steps": [{"object_type_id": w.a}], "columns": ["contacts"]}, headers=H).text
    assert '""person"": ""Meena""' in text
    w.call("PUT", f"ontology/types/{w.a}/formulas", {"name": "knowsRavi", "formula": 'contains(contacts, "Ravi")'})
    assert _titles(w, {"property": "knowsRavi", "op": "eq", "value": True}) == ["Asha Stores", "Bharat Mills"]
    rows = w.call("POST", "sql", {"query": "SELECT contacts FROM Client WHERE code = 'C2'"})["rows"]
    assert json.loads(rows[0][0])[1] == {"person": "Ravi"}
    assert {o["title"] for o in w.get("search?q=meena")["objects"]} == {"Bharat Mills"}
    assert "Meena" in w.c.get(f"/api/dg/workspaces/{w.ws}/ontology/export?format=ttl&instances=true").text


def test_a_person_writes_them(w):
    oid = _of(w, "c3")["id"]
    w.call("POST", f"objects/{oid}/properties", {"property": "contacts", "value": [{"person": "Zoya", "since": "2026-02-01", "share": "12.5"}, {"person": ""}], "note": ""})
    assert _of(w, "c3")["properties"]["contacts"] == [{"person": "Zoya", "since": "2026-02-01", "share": 12.5}]
    for wrong in ([{"person": "Zoya", "salary": 5}], "a, b, c, 2026-01-01, 5, f"):
        assert "holds groups with person" in str(w.call("POST", f"objects/{oid}/properties", {"property": "contacts", "value": wrong, "note": ""}, 422))
    w.call("POST", f"objects/{oid}/properties", {"property": "label", "value": [{"person": "Zoya"}], "note": ""}, 409)
    w.call("POST", f"objects/{oid}/properties", {"property": "contacts", "value": [], "note": ""})
    assert _of(w, "c3")["properties"].get("contacts") is None


def test_an_action_writes_them(w):
    w.call("PUT", "action-types", {"name": "join", "title": "Join", "starts_from": "nothing", "object_type_id": w.a, "requires_approval": False,
                                   "parameters": [{"name": "code"}, {"name": "who"}],
                                   "edits": [{"op": "create_object", "object_type_id": w.a, "key": "code", "values": [{"property": "contacts", "parameter": "who"}]}]})
    w.call("POST", "action-types/join/runs", {"parameters": {"code": "C9", "who": "Ivan, 5; Uma"}})
    assert _of(w, "c9")["properties"]["contacts"] == [{"person": "Ivan", "phone": "5"}, {"person": "Uma"}]
    w.call("POST", "action-types/join/runs", {"parameters": {"code": "C8", "who": "a, b, c, d, e, f, g"}}, 422)


def test_a_field_can_be_added_later_but_none_taken_away(w):
    def save(kind, status=200):
        return w.call("PUT", f"ontology/types/{w.a}/properties", {"name": "contacts", "type": kind}, status)
    save(KIND[:-1] + ", email: email)")
    assert _of(w, "c1")["properties"]["contacts"][0]["person"] == "Asha"
    assert "stays as it is" in str(save(KIND, 409)) and "stays as it is" in str(save("list of text", 409))
    w.call("PUT", f"ontology/types/{w.a}/properties", {"name": "label", "type": KIND}, 422)
    w.call("PUT", f"ontology/types/{w.a}/properties", {"name": "code", "type": KIND}, 422)


def test_such_a_property_is_in_no_group_itself(w):
    for n in ("street", "city"):
        w.call("PUT", f"ontology/types/{w.a}/properties", {"name": n})
    assert "holds groups" in str(w.call("PUT", f"ontology/types/{w.a}/property-groups", {"name": "all", "properties": ["street", "contacts"]}, 422))
    w.call("PUT", f"ontology/types/{w.a}/property-groups", {"name": "address", "properties": ["street", "city"]})
    assert "is in the group" in str(w.call("PUT", f"ontology/types/{w.a}/properties", {"name": "city", "type": KIND}, 422))


def test_the_order_of_the_groups_is_no_conflict_and_a_label_covers_what_is_in_them(w):
    w.dg.upload(w.ws, [("clients.tsv", b"code\tlabel\tcontacts\nC2\tBharat Mills\tRavi; Meena,,buyer,2023-03-01\nC1\tAsha Stores\tAsha, 5\n")])
    assert _of(w, "c2")["conflicts"] == [] and [c["property"] for c in _of(w, "c1")["conflicts"]] == ["contacts"]
    w.call("PUT", f"ontology/types/{w.a}/properties", {"name": "askers", "type": "list of (who: text, at: text)"})
    w.dg.upload(w.ws, [("clients.csv", b'code,label,askers\nC1,Asha Stores,"Asha, a@x.test; Bo, b@x.test"\nC2,Bharat Mills,"Cy, c@x.test"\n')])
    p = next(p for t in w.get("ontology")["object_types"] if t["name"] == "Client" for p in t["properties"] if p["name"] == "askers")
    assert "holds:email" in p["semantic"]
    assert "phone" in content.of({"name": "contacts", "type": KIND}) and "phone" not in content.of({"name": "contacts", "type": "list of text"})


def test_a_person_cannot_write_a_field_of_another_kind(w):
    oid = _of(w, "c3")["id"]
    for wrong in ({"share": "nonsense"}, {"since": "tomorrowish"}, {"person": "Zoya", "share": True}):
        assert "has a group in which" in str(w.call("POST", f"objects/{oid}/properties", {"property": "contacts", "value": [wrong], "note": ""}, 422))
    assert "contacts" not in _of(w, "c3")["properties"] or _of(w, "c3")["properties"]["contacts"] is None


@pytest.mark.parametrize("kind, good, bad", [("integer", ["7", -3], ["1.5", "x"]), ("boolean", ["yes", False], ["maybe"]), ("email", ["a@example.com"], ["a at b"]),
                                             ("decimal", ["12345678901234567890.12", 1.5], ["1 kg"]), ("datetime", ["2026-01-05T10:00:00"], ["noon"])])
def test_which_values_fit_a_field(kind, good, bad):
    of = f"list of (v: {kind})"
    assert all(lists.misfit(lists.read([{"v": v}], of, True), of) is None for v in good)
    assert all(lists.misfit(lists.read([{"v": v}], of, True), of) for v in bad)


def test_words_in_json_are_what_they_say():
    kind = "list of (n: text)"
    assert lists.read('[{"n": "None"}, {"n": null}]', kind) == lists.read('{"n": "None"}', kind) == [{"n": "None"}]
    assert lists.read('["None", "N/A"]', "list of text") == ["None", "N/A"] and lists.read("None; a", "list of text") == ["a"]


def test_a_new_field_comes_after_those_that_are_there(w):
    def save(kind, status=200):
        return w.call("PUT", f"ontology/types/{w.a}/properties", {"name": "contacts", "type": kind}, status)
    save(KIND.replace("(", "(email: email, "), 409)
    save(KIND.replace("person: text, phone: text", "phone: text, person: text"), 409)
    assert "no kind that can be chosen" in str(w.call("PUT", f"ontology/types/{w.a}/properties", {"name": "more", "type": "(n: text)"}, 422))

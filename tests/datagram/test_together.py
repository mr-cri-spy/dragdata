"""Properties that belong together: which values a record shows when its sources disagree, and who may say so."""
from __future__ import annotations

import pytest

from dragdata.datagram import together

from .conftest import H
from .test_actions import Client, _mcp
from .test_combine import hide

ADDRESS = {"name": "Address", "properties": ["street", "city", "pin"]}


@pytest.fixture
def w(dg):
    c = Client(dg)
    c.up = lambda name, text: dg.upload(c.ws, [(name, text.encode())])
    c.up("shops.csv", "shop_id,label,street,city,pin,phone\nS1,Asha,MG Road 1,Pune,411001,98\nS2,Ravi,Park Lane 2,Goa,403001,97\nS3,Mina,Ring Road 3,Surat,395002,96\n")
    c.t = _type(c)["id"]
    c.group = lambda body=ADDRESS, ok=200, client=None: c.call("PUT", f"ontology/types/{c.t}/property-groups", body, status=ok, **({"client": client} if client else {}))
    return c


def _type(c):
    return next(t for t in c.get("ontology")["object_types"] if t["name"] == "Shop")


def _one(c, key):
    oid = next(o["id"] for o in c.get("objects?size=100")["items"] if o["type"] == "Shop" and o["key"] == key)
    return oid, c.get(f"objects/{oid}")["object"]


def _at(c, key):
    p = _one(c, key)[1]["properties"]
    return [p.get(x) for x in ("street", "city", "pin")]


def _row(i, prop, value, record=None, file=None):
    return {"id": i, "property": prop, "value": value, "record_id": record, "file_id": file}


@pytest.mark.parametrize(("rows", "out"), [
    ([("street", "A", "r1"), ("city", "Pune", "r1"), ("city", "Goa", "r2")], {0, 1}),  # another address
    ([("street", "A", "r1"), ("city", "Pune", "r1"), ("city", " pune", "r2")], set()),  # the same one again
    ([("city", "Pune", "r1"), ("street", "A", "r2")], set()),  # it adds to what is known
    ([("street", "A", "r1"), ("city", "Goa", "r2"), ("city", "Pune", "r1")], {0, 2}),  # the order in which values are stored says nothing
    ([("street", "A", "r1"), ("city", "Goa", None)], set()),  # a person saw the street
    ([("street", "A", "r1"), ("city", "Goa", None), ("city", "Delhi", "r2")], {0, 1}),
    ([("street", "A", "r1"), ("city", None, "r2")], set()),  # nothing said is no other address
    ([("phone", "1", "r1"), ("phone", "2", "r2")], set()),
    ([("pin", 411001, "r1"), ("street", "A", "r1"), ("pin", "411001", "r2"), ("pin", 411001.0, "r3")], set()),
    ([("pin", ["b", "a"], "r1"), ("street", "A", "r1"), ("pin", ["a", "b"], "r2")], set())])
def test_which_values_go_together(rows, out):
    assert together.left_out([_row(i, p, v, r) for i, (p, v, r) in enumerate(rows)], ADDRESS["properties"]) == out


def test_a_later_file_never_makes_an_address_that_nobody_gave(w):
    w.group()
    w.up("moves.csv", "shop_id,city\nS1,Mumbai\nS2,Goa\n")
    assert _at(w, "s1") == [None, "Mumbai", None], "there is no MG Road 1 in Mumbai as far as anybody said"
    assert _at(w, "s2") == ["Park Lane 2", "Goa", "403001"], "the same city says nothing against the street"
    assert _one(w, "s1")[1]["properties"]["phone"] == 98, "what is not in the group is not touched"
    assert [c["property"] for c in _one(w, "s1")[1]["conflicts"]] == ["city"], "that the files disagree is still said"
    w.call("DELETE", f"ontology/types/{w.t}/property-groups/address")
    assert _at(w, "s1") == ["MG Road 1", "Mumbai", "411001"] and not any("group" in p for p in _type(w)["properties"])
    w.group()
    assert _at(w, "s1") == [None, "Mumbai", None], "values that are there already are looked at again"


def test_people_change_one_or_several_at_once(w):
    w.group()
    oid, _ = _one(w, "s1")
    w.call("POST", f"objects/{oid}/properties", {"property": "street", "value": "MG Road 5"})
    assert _at(w, "s1") == ["MG Road 5", "Pune", "411001"]
    run = w.call("POST", f"objects/{oid}/properties/together", {"values": {"city": "Delhi", "pin": "110001"}, "note": "moved"})["run_id"]
    assert _at(w, "s1") == ["MG Road 5", "Delhi", "110001"]
    assert w.get(f"action-runs?object_id={oid}")["items"][0]["parameters"] == {"city": "Delhi", "pin": "110001"}
    w.call("POST", f"action-runs/{run}/undo")
    assert _at(w, "s1") == ["MG Road 5", "Pune", "411001"], "one edit is undone as one"
    w.call("POST", f"objects/{oid}/properties/together", {"values": {"city": "Agra", "nope": "S9"}}, status=422)
    assert _at(w, "s1")[1] == "Pune", "all or nothing"


def test_what_a_group_can_have(w):
    w.group()
    for body, why in [({"name": "X", "properties": ["street", "phone"]}, "already in the group Address"), ({"name": "X", "properties": ["phone", "nope"]}, "no property nope"),
                      ({"name": "X", "properties": ["phone", w.get("ontology")["object_types"][0]["key_property"] or "customer_id"]}, "")]:
        r = w.dg.client.put(f"/api/dg/workspaces/{w.ws}/ontology/types/{w.t}/property-groups", json=body, headers=H)
        assert r.status_code in (400, 404, 409) and why in r.text, r.text
    for body in ({"name": "X", "properties": ["phone"]}, {"name": " ", "properties": ["phone", "city"]}, {"name": "X", "properties": ["phone", "phone"]}):
        w.group(body, ok=422)
    w.group({"name": "ADDRESS", "properties": ["city", "phone"]})
    assert together.of(_type(w)["properties"]) == {"ADDRESS": ["city", "phone"]}, "the same name in other letters is the same group"
    before = _type(w)["version"]
    w.group({"name": "ADDRESS", "properties": ["city", "phone"]})
    assert _type(w)["version"] == before
    w.call("DELETE", f"ontology/types/{w.t}/property-groups/none", status=404)
    w.group(ok=403, client=w.member("v@example.com", "viewer"))


def test_a_group_survives_a_rename_and_a_new_version_of_the_file(w):
    w.group()
    w.call("POST", f"ontology/types/{w.t}/rename-property", {"property": "city", "to": "town"})
    w.up("shops.csv", "shop_id,label,street,city,pin,phone\nS1,Asha,Hill 9,Leh,194101,98\n")
    assert together.of(_type(w)["properties"]) == {"Address": ["street", "town", "pin"]}
    assert _one(w, "s1")[1]["properties"]["street"] == "Hill 9"


def test_who_may_not_see_a_part_cannot_change_the_group(w):
    w.group()
    hide(w, "Shop", "street", "owner")
    editor = w.member("e@example.com", "editor")
    w.group({"name": "Address", "properties": ["city", "pin"]}, ok=403, client=editor)
    w.call("DELETE", f"ontology/types/{w.t}/property-groups/Address", status=403, client=editor)
    oid, _ = _one(w, "s1")
    w.call("POST", f"objects/{oid}/properties/together", {"values": {"city": "Agra", "street": "X"}}, status=403, client=editor)
    assert _at(w, "s1") == ["MG Road 1", "Pune", "411001"]


def test_agents_and_the_export_know_the_group(w):
    w.group({"name": "पता", "properties": ["street", "city"]})
    found = next(t for t in _mcp(w)("datagram_ontology")[0]["object_types"] if t["name"] == "Shop")
    assert {p["name"]: p.get("group") for p in found["properties"] if p.get("group")} == {"street": "पता", "city": "पता"}
    ttl = w.dg.client.get(f"/api/dg/workspaces/{w.ws}/ontology/export", headers=H).text
    assert "sh:PropertyGroup" in ttl and "sh:group" in ttl and "sh:order 1" in ttl


def test_what_was_true_on_a_day_is_one_address_too(w):
    w.group()
    w.up("homes.csv", "shop_id,street,city,valid_from,valid_to\nS2,Hill 1,Leh,2020-01-01,2021-12-31\nS2,,Agra,2022-01-01,2040-12-31\n")
    oid, _ = _one(w, "s2")

    def on(day):
        return {k: v["value"] for k, v in w.get(f"objects/{oid}/timeline?on={day}")["on"]["values"].items() if k in ADDRESS["properties"]}
    assert on("2021-01-01") == {"street": "Hill 1", "city": "Leh"} and on("2023-01-01") == {"city": "Agra"}
    assert _at(w, "s2") == [None, "Agra", None]


def test_what_was_left_out_does_not_come_back_with_an_edit(w):
    w.group()
    w.up("moves.csv", "shop_id,city\nS1,Mumbai\n")
    oid, _ = _one(w, "s1")
    assert _at(w, "s1") == [None, "Mumbai", None]
    first = w.call("POST", f"objects/{oid}/properties", {"property": "city", "value": "Delhi"})["run_id"]
    assert _at(w, "s1") == [None, "Delhi", None], "the person saw no street"
    second = w.call("POST", f"objects/{oid}/properties", {"property": "city", "value": None})["run_id"]
    assert _at(w, "s1") == [None, None, None]
    w.call("POST", f"action-runs/{second}/undo")
    w.call("POST", f"objects/{oid}/properties", {"property": "street", "value": "Ring 1"})
    assert _at(w, "s1") == ["Ring 1", "Delhi", None]
    assert {k: v["value"] for k, v in w.get(f"objects/{oid}/timeline?on=2040-01-01")["on"]["values"].items() if k in ADDRESS["properties"]} == {"street": "Ring 1", "city": "Delhi"}
    w.up("again.csv", "shop_id,city,pin\nS1,Delhi,110001\n")
    assert _at(w, "s1") == ["Ring 1", "Delhi", "110001"], "a later file adds to it"
    assert first


@pytest.mark.parametrize(("city", "then"), [("Mumbai", [None, "Mumbai", "400001"]), ("Pune", ["MG Road 1", "Pune", "411001"])])
def test_whoever_says_which_city_is_right_gets_the_rest_of_that_address(w, city, then):
    w.group()
    w.up("moves.csv", "shop_id,city,pin\nS1,Mumbai,400001\n")
    task = next(r for r in w.get("reviews")["items"] if r["kind"] == "conflict" and r["payload"]["property"] == "city")
    i = next(i for i, v in enumerate(task["payload"]["values"]) if v["value"] == city)
    w.call("POST", f"reviews/{task['id']}/resolve", {"decision": "approve", "value_index": i})
    assert _at(w, "s1") == then


def test_two_columns_that_fill_in_one_property_are_left_out_together():
    rows = [_row(0, "street", "A", "r1"), _row(1, "street", "B", "r1"), _row(2, "city", "Pune", "r1")]
    assert together.left_out(rows, ADDRESS["properties"]) == set()
    assert together.left_out([*rows, _row(3, "city", "Goa", "r2")], ADDRESS["properties"]) == {0, 1, 2}


def test_a_group_that_someone_changed_meanwhile(w):
    w.group({**ADDRESS, "was": []})
    assert "meanwhile" in w.group({"name": "Address", "properties": ["street", "city"], "was": []}, ok=409)["detail"], "a new one of the same name"
    w.group({**ADDRESS, "properties": ["street", "city", "pin", "phone"], "was": ADDRESS["properties"]})
    w.group({"name": "Address", "properties": ["street", "city"], "was": ADDRESS["properties"]}, ok=409)
    assert together.of(_type(w)["properties"]) == {"Address": ["street", "city", "pin", "phone"]}


def test_a_group_that_someone_added_to_is_not_taken_apart(w):
    w.group()
    w.group({**ADDRESS, "properties": ["street", "city", "pin", "phone"]})
    at = f"ontology/types/{w.t}/property-groups/Address"
    assert "meanwhile" in w.call("DELETE", f"{at}?was=street&was=city&was=pin", status=409)["detail"]
    w.call("DELETE", f"{at}?was=street&was=city&was=pin&was=phone")
    assert together.of(_type(w)["properties"]) == {}


def test_what_leaves_a_group_shows_its_own_value_again(w):
    w.group()
    w.up("moves.csv", "shop_id,city\nS1,Mumbai\n")
    w.call("POST", f"objects/{_one(w, 's1')[0]}/properties", {"property": "city", "value": "Delhi"})
    assert _at(w, "s1") == [None, "Delhi", None]
    w.group({"name": "Address", "properties": ["street", "city"]})
    assert _at(w, "s1") == [None, "Delhi", "411001"]


def test_who_may_not_see_a_part_does_not_decide_about_it(w):
    w.group()
    w.up("moves.csv", "shop_id,city,pin\nS1,Mumbai,400001\n")
    hide(w, "Shop", "street", "owner")
    task = next(r for r in w.get("reviews")["items"] if r["kind"] == "conflict" and r["payload"]["property"] == "city")
    body = {"decision": "approve", "value_index": 0}
    said = w.call("POST", f"reviews/{task['id']}/resolve", body, 403, client=w.member("e@example.com", "editor"))
    assert "may not see" in said["detail"] and "street" not in said["detail"]
    w.call("POST", f"reviews/{task['id']}/resolve", body)


def test_a_group_with_a_slash_in_its_name_can_be_taken_apart(w):
    w.group({**ADDRESS, "name": "Street / City"})
    hide(w, "Shop", "phone", "owner")
    editor = w.member("e@example.com", "editor")
    w.call("DELETE", f"ontology/types/{w.t}/property-groups/Street%20%2F%20City", client=editor)
    assert together.of(_type(w)["properties"]) == {}

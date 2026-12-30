"""Properties that hold several values, from a file, a person or a function, and everywhere a value is looked at."""
from __future__ import annotations

import pytest

from dragdata.datagram import lists
from dragdata.datagram.conditions import compare

from .conftest import H
from .test_actions import Client, _mcp


@pytest.fixture
def w(dg):
    c = Client(dg)
    c.a = c.call("PUT", "ontology/types", {"name": "Asset", "key": "tag", "title": "label", "properties": [
        {"name": "label"}, {"name": "uses", "type": "list of text"}, {"name": "readings", "type": "list of decimal"},
        {"name": "checked", "type": "list of date"}, {"name": "site"}]})["id"]
    dg.upload(c.ws, [("assets.csv", b"tag,label,uses,readings,checked,site\n"
                      b'A1,Pump one,Water; Spare ;water,"1,200; 30",05/01/2026; 2026-02-20,Goa\n'
                      b"A2,Pump two,Oil|Water,7,,Pune\nA3,Lamp,,,,Goa\nA4,Fan,Air,x; 4,,Goa\n")])
    return c


def _all(w, client=None):
    return {o["key"]: w.get(f"objects/{o['id']}", client)["object"] for o in w.get("objects?size=100", client)["items"] if o["type"] == "Asset"}


def _uses(w, key):
    return _all(w)[key]["properties"].get("uses")


def _explore(w, *conditions, **over):
    return w.call("POST", "explore", {"steps": [{"object_type_id": w.a, "conditions": list(conditions)}], **over})


def _titles(w, op, value=None, prop="uses"):
    return [o["title"] for o in _explore(w, {"property": prop, "op": op, **({} if value is None else {"value": value})})["objects"]]


@pytest.mark.parametrize(("given", "kind", "want"), [
    ("a; b;;A", "text", ["a", "b"]), ("a, b", "text", ["a", "b"]), ("a, b; c", "text", ["a, b", "c"]), ("a\nb", "text", ["a", "b"]),
    ('["a; b", 3, null]', "text", ["a; b", "3"]), ("[draft] a; b", "text", ["[draft] a", "b"]), ("1,200; 3", "decimal", [1200.0, 3.0]),
    (["x", "", None], "text", ["x"]), (5, "decimal", [5.0]), ("", "text", None), (None, "text", None), ("n/a", "text", None), ([], "date", None),
    ("2026-01-05; soon", "date", ["2026-01-05", "soon"])])
def test_reading_a_list(given, kind, want):
    assert lists.read(given, f"list of {kind}") == want
    assert want is None or ";" in str(want[0]) or lists.read(lists.text(want), f"list of {kind}") == want, "its text is read back as the same list"


def test_comparing_a_list():
    for op, right, want in [("eq", "B", True), ("eq", "c", False), ("ne", "b", False), ("ne", "c", True), ("in", ["c", "a"], True),
                            ("not_in", ["c", "a"], False), ("not_in", ["c"], True), ("is_set", None, True), ("is_empty", None, False), ("eq", ["b", "x"], True), ("ne", ["x"], True)]:
        assert compare(["a", "b"], op, right) is want, (op, right)
    assert compare([1, 9], "gt", 5) and not compare([1, 9], "gt", 9) and compare("b", "eq", ["a", "b"]) and compare([], "is_empty", None)


def test_a_file_fills_in_lists(w):
    got = _all(w)
    assert got["a1"]["properties"]["uses"] == ["Water", "Spare"] and got["a1"]["properties"]["readings"] == [1200.0, 30.0]
    assert got["a1"]["properties"]["checked"] == ["2026-01-05", "2026-02-20"]
    assert got["a2"]["properties"]["uses"] == ["Oil", "Water"] and got["a3"]["properties"].get("uses") is None
    d = w.get("datasets")["items"][0]["id"]
    assert w.get(f"datasets/{d}/rows")["items"][0]["data"]["uses"] == "Water; Spare ;water", "the table keeps the cell"
    told = [q["message"] for q in w.get(f"datasets/{d}")["dataset"]["quality"] if q["code"] == "NOT_AS_SAID"]
    assert told == ["1 value is not numbers, which is what readings was said to hold. The first is in row 4 of the table"]


def test_the_same_list_in_another_order_is_no_conflict(w):
    w.dg.upload(w.ws, [("assets.tsv", b"tag\tlabel\tuses\nA1\tPump one\tspare\nA2\tPump two\tWater; Oil\n")])
    got = _all(w)
    assert [c["property"] for c in got["a1"]["conflicts"]] == ["uses"] and got["a2"]["conflicts"] == []


def test_filters_charts_and_the_file(w):
    assert _titles(w, "eq", "water") == ["Pump one", "Pump two"] and _titles(w, "ne", "water") == ["Fan", "Lamp"]
    assert _titles(w, "in", ["air", "oil"]) == ["Fan", "Pump two"] and _titles(w, "is_empty") == ["Lamp"]
    assert _titles(w, "gt", 100, "readings") == ["Pump one"] and _titles(w, "gte", "2026-02-01", "checked") == ["Pump one"]
    d = _explore(w, charts=["uses", "readings"], columns=["uses"], sort="uses")
    uses, readings = d["charts"]
    assert {b["label"]: b["count"] for b in uses["bars"]} == {"Water": 2, "Spare": 1, "Oil": 1, "Air": 1} and uses["without"] == 1
    assert readings["kind"] == "text" and [o["title"] for o in d["objects"]] == ["Fan", "Pump two", "Pump one", "Lamp"]
    for b in uses["bars"]:
        assert _explore(w, *({"property": "uses", **o} for o in b["only"]))["total"] == b["count"], "each bar filters to what it counts"
    text = w.c.post(f"/api/dg/workspaces/{w.ws}/explore/export.csv", json={"steps": [{"object_type_id": w.a}], "columns": ["uses"]},
                    headers=H).text
    assert "Pump one,Water; Spare" in text


def test_a_metric_by_a_list(w):
    def value(**over):
        w.call("PUT", "measures", {"kind": "metric", "name": "uses", "title": "Assets by use", "object_type_id": w.a, **over})
        return w.get("measures/uses")["result"]
    r = value(aggregate="count", group_by="uses")
    assert r["value"] == 4 and {g["group"]: g["value"] for g in r["groups"]} == {"Water": 2, "Spare": 1, "Oil": 1, "Air": 1, None: 1}
    assert "more than one group" in r["warning"]
    assert value(aggregate="count_distinct", property="uses")["value"] == 4
    assert value(aggregate="sum", property="readings")["left_out"] == {"not_a_number": 3, "no_value": 1}


def test_a_person_an_action_and_a_function_write_lists(w):
    oid = _all(w)["a3"]["id"]
    w.call("POST", f"objects/{oid}/properties", {"property": "uses", "value": "Light; spare;light", "note": ""})
    assert _uses(w, "a3") == ["Light", "spare"]
    w.call("POST", f"objects/{oid}/properties", {"property": "uses", "value": "", "note": ""})
    assert _uses(w, "a3") is None
    w.call("PUT", "action-types", {"name": "buy", "title": "Buy", "starts_from": "nothing", "object_type_id": w.a, "requires_approval": False,
                                   "parameters": [{"name": "tag"}, {"name": "uses"}],
                                   "edits": [{"op": "create_object", "object_type_id": w.a, "key": "tag", "values": [{"property": "uses", "parameter": "uses"}]}]})
    w.call("POST", "action-types/buy/runs", {"parameters": {"tag": "A9", "uses": "Gas; Water"}})
    assert _uses(w, "a9") == ["Gas", "Water"]


def test_formulas_and_queries(w):
    w.call("PUT", f"ontology/types/{w.a}/formulas", {"name": "wet", "formula": 'contains(uses, "water")'})
    assert _titles(w, "eq", True, "wet") == ["Pump one", "Pump two"]
    rows = w.call("POST", "sql", {"query": "SELECT _title, uses FROM Asset WHERE uses LIKE '%water%' ORDER BY 1"})["rows"]
    assert rows == [["Pump one", "Water; Spare"], ["Pump two", "Oil; Water"]]


def test_a_function_finds_by_one_of_the_values(w):
    code = 'def used_for(use: text) -> list[Asset]:\n    return find("Asset", uses=use)\n'
    w.call("PUT", "functions", {"code": code, "examples": [], "replaces": 0})
    got = w.call("POST", "functions/used_for/ask", {"inputs": {"use": "Water"}})
    assert "Pump one" in str(got) and "Pump two" in str(got) and "Lamp" not in str(got)


def test_search_export_and_agents(w):
    assert {o["title"] for o in w.get("search?q=spare")["objects"]} == {"Pump one"}
    ttl = w.c.get(f"/api/dg/workspaces/{w.ws}/ontology/export?format=ttl&instances=true").text
    assert '"Spare"' in ttl and '"Water"' in ttl and "Water; Spare" not in ttl
    seen = next(x for x in _mcp(w)("datagram_ontology")[0]["object_types"] if x["name"] == "Asset")
    assert {"name": "uses", "type": "list of text"} in [{k: p[k] for k in ("name", "type")} for p in seen["properties"]]


def test_what_takes_one_value_refuses_a_list(w):
    w.call("PUT", "ontology/types", {"name": "Bin", "key": "code", "properties": [{"name": "code", "type": "list of text"}]}, 422)
    w.call("PUT", f"ontology/types/{w.a}/properties", {"name": "tag", "type": "list of text"}, 422)
    v = w.dg.new_user("v@example.test")
    w.call("POST", "members", {"email": "v@example.test", "role": "viewer"})
    uid = next(m["user_id"] if "user_id" in m else m["id"] for m in w.get("members")["items"] if m["email"] == "v@example.test")
    r = w.call("PUT", f"members/{uid}/limit", {"sees": [{"object_type_id": w.a, "property": "uses", "values": ["Water"]}]}, 422)
    assert "holds a list" in str(r) and v


def test_values_in_a_list_are_covered_by_a_label(w):
    w.call("PUT", f"ontology/types/{w.a}/properties", {"name": "askers", "type": "list of text"})
    w.dg.upload(w.ws, [("assets.csv", b"tag,label,askers\nA1,Pump one,a@x.test; b@x.test\nA2,Pump two,c@x.test\n")])
    p = next(p for t in w.get("ontology")["object_types"] if t["name"] == "Asset" for p in t["properties"] if p["name"] == "askers")
    assert "holds:email" in p["semantic"]


@pytest.mark.parametrize("values", [["Pune, India"], ["a; b", "c"], ["a", "b"], ["a, b", "c"], ["x|y"], ["[draft]"], ["7"], ["[1]"], ["[1]", "b"], [" a"]])
def test_a_list_as_one_text_is_read_back_as_the_same(values):
    assert lists.read(lists.text(values), "list of text") == [v.strip() for v in values]
    assert lists.text(["a", "b"]) == "a; b" and lists.text(["Pune, India"]) == '["Pune, India"]'


def test_a_record_counts_once_in_a_bar(w):
    from dragdata.datagram.explore import _chart
    chart = _chart("n", ([(["1", "1.0", "x"], 1), (["1"], 1)], 0), None, "list of text")  # each value with how many records have it
    assert {b["label"]: b["count"] for b in chart["bars"]} == {"1": 2, "x": 1}


def test_a_function_finds_by_a_number_in_a_list(w):
    w.call("PUT", "functions", {"code": 'def read_at(level: number) -> list[Asset]:\n    """With this reading."""\n    return find(Asset, readings=level)\n', "examples": [], "replaces": 0})
    out = w.call("POST", "functions/read_at/ask", {"inputs": {"level": 30}})
    assert [r["title"] for r in out["records"]] == ["Pump one"]

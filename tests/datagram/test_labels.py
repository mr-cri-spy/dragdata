"""Security labels: only the people who hold a label see what it covers, whatever their role."""
from __future__ import annotations

import pytest
import sqlalchemy as sa

from dragdata.datagram import ai, content
from dragdata.datagram import db as T
from dragdata.datagram.mcp_server import DataGramMCP

from .conftest import says
from .test_visibility import SECRET, Seeded, _leaks

PEOPLE = b"""employee_id,employee_name,city,monthly_salary,pan,reference,contact_number
E1,Asha Rao,Pune,7290215,ABCPR1234F,HDFC0001234,9820012345
E2,Ravi Shah,Goa,7290377,AAAPS5678K,ICIC0004321,9820054321
E3,Meera Nair,Pune,7290455,BBBPN4321L,SBIN0009876,9820099999
"""


@pytest.fixture
def s(dg):
    s = Seeded(dg, "viewer")
    s.label = lambda name="Private", people=(), kinds=(), props=("phone", "creditLimit"), lid=None, status=200, client=None: s.call(
        "PUT", "labels", {"id": lid, "name": name, "kinds": list(kinds), "people": list(people),
                          "properties": [{"object_type_id": s.type_id, "property": p} for p in props]}, status, client)
    s.person = lambda email: next(m["id"] for m in s.get("members")["items"] if m["email"] == email)
    return s


def test_only_who_holds_the_label_sees_it_whatever_the_role(s):
    editor, viewer = s.member("ed@example.com", "editor"), s.member("viewer@example.com", "viewer")
    assert _leaks(s.everything(viewer))
    s.label(people=[s.person("viewer@example.com")])
    assert _leaks(s.everything(editor)) == []
    assert _leaks(s.everything(viewer)) and _leaks(s.everything(s.c))
    assert s.get(f"objects/{s.ids['C1']}", editor)["object"]["hidden_properties"] == ["creditLimit", "phone"]
    s.call("POST", f"objects/{s.ids['C1']}/properties", {"property": "phone", "value": "1"}, 403, editor)
    s.call("GET", "graph/export", status=403, client=editor)


def test_every_label_on_a_property_is_needed(s):
    viewer = s.member("viewer@example.com", "viewer")
    me = s.person("viewer@example.com")
    s.label("One", [me])
    second = s.label("Two", [], props=["phone"])["id"]
    assert s.get(f"objects/{s.ids['C1']}", viewer)["object"]["hidden_properties"] == ["phone"]
    s.call("DELETE", f"labels/{second}")
    assert s.get(f"objects/{s.ids['C1']}", viewer)["object"]["hidden_properties"] == []
    s.limit("phone", "owner")  # a role is needed as well as the label
    assert s.get(f"objects/{s.ids['C1']}", viewer)["object"]["hidden_properties"] == ["phone"]


def test_agents_never_hold_a_label(s):
    s.member("viewer@example.com", "viewer")
    s.label(people=[s.person("viewer@example.com")])
    out = DataGramMCP(s.dg.rt.engine, s.ws, s.dg.settings, actor="agent-7").handle({
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "datagram_get_object", "arguments": {"object_id": s.ids["C1"]}}})
    assert not SECRET.search(str(out)) and "Pune" in str(out)


def test_a_kind_of_content_is_covered_in_files_that_come_later(s):
    viewer = s.member("viewer@example.com", "viewer")
    s.label("Payroll", kinds=["pay", "tax", "bank", "phone"], props=())
    assert "phone" in s.get(f"objects/{s.ids['C1']}", viewer)["object"]["hidden_properties"]
    s.dg.upload(s.ws, [("employees.csv", PEOPLE)])
    o = next(o for o in s.get("objects?size=200")["items"] if o["title"] == "Asha Rao")
    seen = s.get(f"objects/{o['id']}", viewer)
    assert seen["object"]["hidden_properties"] == ["contactNumber", "monthlySalary", "pan", "reference"]
    assert seen["object"]["properties"]["city"] == "Pune"
    text = "".join(t for _, t in s.everything(viewer).values())
    assert not [v for v in ("7290215", "ABCPR1234F", "HDFC0001234", "9820012345") if v in text]
    item = s.get("labels")["items"][0]
    assert {"pan", "reference"} <= {c["property"] for c in item["covers"]} and item["not_covered"] == []


def test_what_a_column_was_seen_to_hold_is_kept(s):
    """A later file with other text in the column does not uncover the numbers of the first."""
    viewer = s.member("viewer@example.com", "viewer")
    s.label("Bank", kinds=["bank"], props=())
    s.dg.upload(s.ws, [("employees.csv", PEOPLE.replace(b"HDFC0001234", b"to follow").replace(b"ICIC0004321", b"none yet"))])
    o = next(o for o in s.get("objects?size=200")["items"] if o["title"] == "Meera Nair")
    assert s.get(f"objects/{o['id']}", viewer)["object"]["hidden_properties"] == []
    s.dg.upload(s.ws, [("employees2.csv", PEOPLE)])  # now it shows
    s.dg.upload(s.ws, [("employees3.csv", PEOPLE.replace(b"HDFC0001234", b"asked").replace(b"ICIC0004321", b"asked"))])
    assert s.get(f"objects/{o['id']}", viewer)["object"]["hidden_properties"] == ["reference"]


def test_content_that_was_loaded_before_is_found_by_its_values(s):
    s.dg.upload(s.ws, [("employees.csv", PEOPLE)])
    with s.dg.rt.engine.begin() as conn:  # as files read before labels existed left it
        for t in conn.execute(sa.select(T.object_types)).all():
            conn.execute(T.object_types.update().where(T.object_types.c.id == t.id).values(
                properties=[{k: v for k, v in p.items() if k != "semantic"} for p in t.properties]))
    s.label("Bank", kinds=["bank"], props=())
    assert [c["property"] for c in s.get("labels")["items"][0]["covers"]] == ["reference"]


def test_a_calculated_property_and_a_new_name_stay_covered(s):
    viewer = s.member("viewer@example.com", "viewer")
    s.label(props=["creditLimit"])
    s.call("PUT", f"ontology/types/{s.type_id}/formulas", {"name": "twice", "formula": "creditLimit * 2"})
    assert "twice" in str(s.obj("C1")) and "96426" in str(s.obj("C1"))
    assert not says("96426", s.get(f"objects/{s.ids['C1']}", viewer))
    s.call("POST", f"ontology/types/{s.type_id}/rename-property", {"property": "creditLimit", "to": "ceiling"})
    d = s.get(f"objects/{s.ids['C1']}", viewer)
    assert "ceiling" in d["object"]["hidden_properties"]
    props = next(t for t in s.get("ontology")["object_types"] if t["id"] == s.type_id)["properties"]
    assert next(p for p in props if p["name"] == "ceiling")["labels"] == ["Private"]


def test_a_new_name_does_not_uncover_what_the_old_one_told(s):
    s.label("Payroll", kinds=["pay"], props=())
    s.dg.upload(s.ws, [("employees.csv", PEOPLE)])
    viewer = s.member("viewer@example.com", "viewer")
    o = next(o for o in s.get("objects?size=200")["items"] if o["title"] == "Asha Rao")
    s.call("POST", f"ontology/types/{o['type_id']}/rename-property", {"property": "monthlySalary", "to": "compensation"})
    assert s.get(f"objects/{o['id']}", viewer)["object"]["hidden_properties"] == ["compensation", "monthlySalary"]
    assert "7290215" not in "".join(t for _, t in s.everything(viewer).values())


def test_a_labelled_value_never_becomes_a_title(s):
    s.dg.upload(s.ws, [("staff.csv", b"staff_id,staff_name,city\nS1,Asha Rao,Pune\nS2,Ravi Shah,Goa\n")])
    t = next(t for t in s.get("ontology")["object_types"] if t["key_property"] == "staffId")
    with s.dg.rt.engine.begin() as conn:  # the type is named by another property than the one the next file is named by
        conn.execute(T.object_types.update().where(T.object_types.c.id == t["id"]).values(title_property="city"))
    s.call("PUT", "labels", {"id": None, "name": "Names", "kinds": [], "people": [], "properties": [
        {"object_type_id": t["id"], "property": "staffName"}]})
    s.dg.upload(s.ws, [("staff.csv", b"staff_id,staff_name\nS3,Secret Name\nS4,Other Name\n")])
    titles = {n["title"] for n in s.get("graph")["nodes"]}
    assert not {"Secret Name", "Other Name"} & titles


def test_a_file_that_was_not_read_is_only_for_owners(s):
    viewer = s.member("viewer@example.com", "viewer")
    fid = s.get("files")["items"][0]["id"]
    f = T.files
    for status, kinds, code in (("QUEUED", ["pay"], 403), ("COMPLETED", ["pay"], 200), ("QUEUED", [], 200)):
        for item in s.get("labels")["items"]:
            s.call("DELETE", f"labels/{item['id']}")
        if kinds:
            s.label("Payroll", kinds=kinds, props=())
        with s.dg.rt.engine.begin() as conn:
            conn.execute(f.update().where(f.c.id == fid).values(status=status))
        s.call("GET", f"files/{fid}/download", status=code, client=viewer)
        s.call("GET", f"files/{fid}/download")


def test_external_ai_gets_the_answer_without_labels(s, monkeypatch):
    s.dg.upload(s.ws, [("prices.csv", b"contract_id,contract_name,monthly_salary,valid_from,valid_to\nK1,Harbour,7290215,2026-01-01,2026-12-31\n")])
    s.label("Payroll", kinds=["pay"], props=())
    sent = []
    monkeypatch.setattr(ai, "provider_status", lambda settings: {"configured": True})
    monkeypatch.setattr(ai, "_external_summary", lambda settings, q, result: sent.append(str(result)) or "ok")
    s.call("PATCH", "", {"settings": {"external_ai": True}})
    r = s.call("POST", "ask", {"question": "salary of Harbour on 2026-03-01", "use_ai": True})
    assert "7290215" in r["answer"] and r["ai_summary"] == "ok"
    assert sent and "7290215" not in sent[0]


def test_only_an_owner_sets_labels_and_mistakes_are_refused(s):
    editor = s.member("ed@example.com", "editor")
    s.label(status=403, client=editor)
    s.call("GET", "labels", status=403, client=editor)
    lid = s.label()["id"]
    s.call("DELETE", f"labels/{lid}", status=403, client=editor)
    s.label("private", status=422)  # the same name
    s.label(" ", status=422)
    s.label("Names", props=["name"], status=422)
    s.label("Wrong", props=["nope"], status=404)
    s.label("Wrong", kinds=["shoe size"], status=422)
    s.label("Wrong", people=["usr_x"], status=404)
    s.label("Renamed", lid=lid)
    assert [i["name"] for i in s.get("labels")["items"]] == ["Renamed"]
    s.call("DELETE", "labels/lab_x", status=404)


def test_who_leaves_the_workspace_gives_the_label_back(s):
    s.member("viewer@example.com", "viewer")
    uid = s.person("viewer@example.com")
    s.label(people=[uid])
    s.call("DELETE", f"members/{uid}")
    s.call("POST", "members", {"email": "viewer@example.com", "role": "viewer"})
    assert s.get("labels")["items"][0]["people"] == []


@pytest.mark.parametrize("name, holds", [
    ("mobile_no", {"phone"}), ("Contact Number", {"phone"}), ("work_email_address", {"email"}), ("shipping_address", {"address"}),
    ("ip_address", set()), ("GSTIN", {"tax"}), ("gst_amount", set()), ("company", set()), ("panel", set()), ("date_of_birth", {"birth"}),
    ("dob", {"birth"}), ("bank_account_number", {"bank"}), ("account_number", set()), ("ctc", {"pay"}), ("paid", set()),
    ("aadhaarNumber", {"identity"}), ("voter_id", {"identity"}), ("payment_date", set())])
def test_names(name, holds):
    assert content.by_name(name) == holds


@pytest.mark.parametrize("values, holds", [
    (["ABCPR1234F", "AAAPS5678K"], {"tax"}), (["27ABCPR1234F1Z5"], {"tax"}), (["HDFC0001234", "SBIN0009876"], {"bank"}),
    (["GB29NWBK60161331926819"], {"bank"}), (["+91 98200 12345", "+44 20 7946 0958"], {"phone"}), (["a@b.com", None, ""], {"email"}),
    (["2341 2341 2346"], {"identity"}), (["2341 2341 2345"], set()), (["9820012345"], set()), ([], set()),
    (["ABCPR1234F", "x", "y"], set()), (["INV-2026-001"], set())])
def test_values(values, holds):
    assert content.by_values(values) == holds

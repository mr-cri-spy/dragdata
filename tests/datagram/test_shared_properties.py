"""One property that several types have: one name, one meaning and one answer to who may see it."""
from __future__ import annotations

import pytest
import sqlalchemy as sa
from rdflib import OWL, RDF, RDFS, Literal

from dragdata.datagram import combine
from dragdata.datagram import db as T
from dragdata.datagram.semantic_export import ontology_rdf, workspace_ns

from .conftest import H
from .test_actions import Client, _mcp
from .test_interfaces import CUSTOMERS, SUPPLIERS

STAFF = b"staff_id,name,mobile_no,joined\nE1,Ira Rao,98200 55555,2024-04-01\n"


@pytest.fixture
def w(dg):
    c = Client.__new__(Client)
    c.dg, c.c, c.ws = dg, dg.client, dg.workspace()
    dg.upload(c.ws, [("customers.csv", CUSTOMERS), ("suppliers.csv", SUPPLIERS), ("staff.csv", STAFF)])
    c.types = {t["name"]: t["id"] for t in c.get("ontology")["object_types"]}
    return c


def _own(w, kind):
    """Which property of the type holds a phone number."""
    t = next(t for t in w.get("ontology")["object_types"] if t["name"] == kind)
    return next(p["name"] for p in t["properties"] if p["name"].lower().startswith(("phone", "mobile", "telephone")))


def _share(w, *kinds, status=200, client=None, **over):
    body = {"name": "phone", "description": "Where to call them", "used_by": [
        {"object_type_id": w.types[k], "property": _own(w, k)} for k in kinds or ("Customer", "Supplier")], **over}
    return w.call("PUT", "ontology/shared-properties", body, status, client)


def _property(w, kind, name="phone"):
    t = next(t for t in w.get("ontology")["object_types"] if t["name"] == kind)
    return next((p for p in t["properties"] if p["name"] == name), None)


def _see(w, kind, visible_to, status=200, prop="phone"):
    return w.call("PUT", f"ontology/types/{w.types[kind]}/visibility", {"property": prop, "visible_to": visible_to}, status)


def _member(w, role):
    client = w.dg.new_user(f"{role}@example.com")
    w.call("POST", "members", {"email": f"{role}@example.com", "role": role})
    return client


def test_a_type_that_joins_gets_the_shared_name_and_what_used_the_old_one_follows(w):
    own = _own(w, "Supplier")
    assert own != "phone"
    w.call("PUT", "measures", {"kind": "metric", "name": "reach", "title": "Can be called", "object_type_id": w.types["Supplier"],
                               "conditions": [{"property": own, "op": "is_set"}]})
    done = _share(w)
    assert done["objects"] == 2 and done["updated"] == ["Can be called"]
    assert w.get("measures/reach")["result"]["value"] == 2
    one, = w.get("ontology")["shared_properties"]
    assert (one["name"], one["description"], one["type"], one["problem"]) == ("phone", "Where to call them", "text", None)
    assert set(one["used_by"]) == {w.types["Customer"], w.types["Supplier"]}
    # A later file under the old column feeds the shared property.
    w.dg.upload(w.ws, [("suppliers2.csv", SUPPLIERS.replace(b"98200 33333", b"98200 77777"))])
    assert _property(w, "Supplier", own) is None
    assert "98200 77777" in str(w.get(f"objects?type_id={w.types['Supplier']}")["items"])


def test_one_rename_reaches_every_type_and_a_single_type_cannot_be_renamed_alone(w):
    _share(w)
    for kind in ("Customer", "Supplier"):
        r = w.call("POST", f"ontology/types/{w.types[kind]}/rename-property", {"property": "phone", "to": "telephone"}, 409)
        assert "shared property of Customer and Supplier" in r["detail"]
    mapping = next(m for m in w.get("ontology")["mappings"] if m["object_type_id"] == w.types["Customer"] and m["property_name"] == "phone")
    w.call("PATCH", f"ontology/mappings/{mapping['id']}", {"property_name": "telephone"}, 409)
    _share(w, name="telephone", was="phone")
    assert _property(w, "Customer", "telephone") and _property(w, "Supplier", "telephone")
    assert _property(w, "Customer") is None and _property(w, "Supplier") is None
    one, = w.get("ontology")["shared_properties"]
    assert one["name"] == "telephone"
    _share(w, name="other", was="phone", used_by=[{"object_type_id": w.types["Customer"], "property": "telephone"}], status=404)


def test_a_rename_that_one_type_refuses_changes_none(w):
    _share(w)
    _share(w, name="city", was="phone", status=409)  # Customer has a city already
    assert _property(w, "Customer") and _property(w, "Supplier")


def test_who_sees_it_is_set_once_for_every_type(w):
    _share(w)
    assert _see(w, "Customer", "owner")["also"] == ["Supplier"]
    assert _property(w, "Supplier")["visible_to"] == "owner"
    viewer = _member(w, "viewer")
    for kind in ("Customer", "Supplier"):
        assert "98200" not in viewer.get(f"/api/dg/workspaces/{w.ws}/objects?type_id={w.types[kind]}").text
    _see(w, "Supplier", "viewer")
    assert _property(w, "Customer")["visible_to"] == "viewer"
    assert _see(w, "Customer", "owner", prop="city") == {"ok": True}  # one that is not shared stays alone


def test_joining_takes_the_strictest_limit_and_only_an_owner_can_do_that(w):
    _see(w, "Customer", "editor")
    editor = _member(w, "editor")
    r = _share(w, client=editor, status=403)
    assert "An owner has to share it" in r["detail"]
    _share(w)
    assert _property(w, "Supplier")["visible_to"] == _property(w, "Customer")["visible_to"] == "editor"
    # An editor may still change what does not touch who sees it.
    _share(w, client=editor, description="A number that works")


def test_a_limit_that_comes_with_joining_reaches_what_was_made_from_the_values(w, monkeypatch):
    told = []
    monkeypatch.setattr(combine, "_withdraw", lambda conn, ws: told.append(ws))
    _share(w)
    assert told == []  # nothing got stricter
    _see(w, "Customer", "owner")
    _share(w, "Customer", "Supplier", "Staff")
    assert told == [w.ws, w.ws]  # when the owner limited it, and when Staff joined


def test_a_type_that_is_taken_off_and_a_deleted_one_stay_hidden(w):
    _share(w)
    _see(w, "Customer", "owner")
    _share(w, "Customer")
    assert _property(w, "Supplier")["visible_to"] == "owner"
    _see(w, "Customer", "viewer")
    assert _property(w, "Supplier")["visible_to"] == "owner"  # no longer changed with it
    w.call("POST", f"ontology/types/{w.types['Supplier']}/rename-property", {"property": "phone", "to": "mobile"})
    w.call("DELETE", "ontology/shared-properties/phone")
    assert w.get("ontology")["shared_properties"] == [] and _property(w, "Customer")
    w.call("DELETE", "ontology/shared-properties/phone", None, 404)


def test_a_security_label_covers_every_type_that_shares_it(w):
    def label(pairs, status=200, lid=None):
        return w.call("PUT", "labels", {"id": lid, "name": "Personal", "kinds": [], "people": [], "properties": [
            {"object_type_id": w.types[k], "property": "phone"} for k in pairs]}, status)
    _share(w)
    lid = label(["Customer"])["id"]
    assert _property(w, "Supplier")["labels"] == ["Personal"]
    editor = _member(w, "editor")
    assert "98200" not in editor.get(f"/api/dg/workspaces/{w.ws}/objects?type_id={w.types['Supplier']}").text
    assert "cannot be taken off Supplier alone" in label(["Customer"], 422, lid)["detail"]
    _share(w, "Customer", "Supplier", "Staff", client=editor, status=403)
    _share(w, "Customer", "Supplier", "Staff")
    assert _property(w, "Staff")["labels"] == ["Personal"]
    label([], lid=lid)
    assert _property(w, "Supplier")["labels"] == _property(w, "Staff")["labels"] == []


def test_a_property_that_names_its_objects_cannot_join_one_that_is_hidden(w):
    _share(w)
    _see(w, "Customer", "owner")
    r = _share(w, used_by=[{"object_type_id": w.types["Customer"], "property": "phone"}, {"object_type_id": w.types["Supplier"], "property": "phone"},
                           {"object_type_id": w.types["Staff"], "property": "name"}], status=422)
    assert "Staff" in r["detail"] and _property(w, "Staff", "name")
    label = w.call("PUT", "labels", {"name": "Private", "kinds": [], "people": [], "properties": [
        {"object_type_id": w.types["Customer"], "property": "city"}]})
    assert label["id"]


@pytest.mark.parametrize(("over", "status", "says"), [
    ({"name": "2 phones"}, 422, ""), ({"used_by": []}, 422, ""), ({"type": "date"}, 422, "phone is a"),
    ({"used_by": [{"object_type_id": "ot_none", "property": "phone"}]}, 404, "no longer in the ontology"),
])
def test_what_cannot_be_shared_is_refused(w, over, status, says):
    assert says in str(_share(w, **{"type": "text", **over}, status=status)["detail"])
    assert w.get("ontology")["shared_properties"] == []


def test_a_property_belongs_to_one_shared_property_and_names_are_unique(w):
    _share(w)
    taken = _share(w, name="contact", used_by=[{"object_type_id": w.types["Customer"], "property": "phone"}], status=409)
    assert "already belongs to the shared property phone" in taken["detail"]
    _share(w, "Staff", name="contact")
    assert "already a shared property contact" in _share(w, name="Contact", was="phone", status=409)["detail"]


def test_a_viewer_cannot_and_an_editor_asks_where_changes_are_reviewed(w):
    _share(w, client=_member(w, "viewer"), status=403)
    editor = _member(w, "editor")
    w.c.patch(f"/api/dg/workspaces/{w.ws}", json={"settings": {"review_definitions": True}}, headers=H)
    asked = _share(w, client=editor)
    assert asked["proposed"] and w.get("ontology")["shared_properties"] == []
    task = next(r for r in w.get("reviews")["items"] if r["id"] == asked["review_id"])
    assert task["title"] == "Add shared property phone"
    rows = {r[0]: r[1:] for r in task["payload"]["rows"]}
    assert rows["Used by"] == ["", "Customer, Supplier"] and rows["Property of Supplier"][1] == "phone"
    w.call("POST", f"reviews/{asked['review_id']}/resolve", {"decision": "approve"})
    assert _property(w, "Supplier") and len(w.get("ontology")["shared_properties"]) == 1


def test_a_draft_shows_it_before_it_is_made(w):
    draft = w.call("POST", "drafts", {"name": "Phones"})["id"]
    body = {"name": "phone", "used_by": [{"object_type_id": w.types[k], "property": _own(w, k)} for k in ("Customer", "Supplier")]}
    r = w.c.put(f"/api/dg/workspaces/{w.ws}/ontology/shared-properties", json=body, headers={**H, "X-DataGram-Draft": draft})
    assert r.status_code == 200, r.text
    assert w.get("ontology")["shared_properties"] == []
    seen = w.c.get(f"/api/dg/workspaces/{w.ws}/ontology", headers={**H, "X-DataGram-Draft": draft}).json()
    assert [s["name"] for s in seen["shared_properties"]] == ["phone"]
    w.call("POST", f"drafts/{draft}/finish", {})
    assert _property(w, "Supplier")


def test_agents_exports_and_usage_know_it(w):
    _share(w)
    types = {t["name"]: t for t in _mcp(w)("datagram_ontology")[0]["object_types"]}
    assert {"name": "phone", "type": _property(w, "Customer")["type"], "shared": True, "description": "Where to call them"} in types["Customer"]["properties"]
    assert all("shared" not in p for p in types["Staff"]["properties"])
    with w.dg.rt.engine.connect() as conn:
        g = ontology_rdf(conn, w.ws)
    ns = workspace_ns(w.ws)
    above = ns["shared/phone"]
    assert (above, RDF.type, OWL.DatatypeProperty) in g and (above, RDFS.comment, Literal("Where to call them")) in g
    assert set(g.subjects(RDFS.subPropertyOf, above)) == {ns["Customer.phone"], ns["Supplier.phone"]}
    used = w.get(f"ontology/types/{w.types['Customer']}/usage")["used_by"]
    assert {"kind": "shared property", "name": "phone", "title": "phone", "reads": [{"property": "phone", "how": "shared with Supplier"}]} in used


def test_a_type_that_is_rejected_is_named_as_the_problem(w):
    _share(w)
    w.call("PATCH", f"ontology/types/{w.types['Supplier']}", {"status": "rejected"})
    assert w.get("ontology")["shared_properties"][0]["problem"] == "Supplier is no longer in the ontology"
    _share(w, "Customer")
    assert w.get("ontology")["shared_properties"][0]["problem"] is None
    with w.dg.rt.engine.connect() as conn:
        assert conn.execute(sa.select(sa.func.count()).select_from(T.shared_properties)).scalar() == 1

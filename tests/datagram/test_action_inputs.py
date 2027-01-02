"""Inputs of an action that take several values, several records, or a file."""
from __future__ import annotations

from datetime import timedelta

import pytest
import sqlalchemy as sa

from dragdata.datagram import attached, conditions
from dragdata.datagram import db as T

from .conftest import H
from .test_actions import Client, _mcp

PDF = b"%PDF-1.7 signed\x00\xff"


@pytest.fixture
def w(dg):
    c = Client(dg)
    c.t = c.call("PUT", "ontology/types", {"name": "Deal", "key": "deal_id", "title": "label", "properties": [
        {"name": "label"}, {"name": "contract", "type": "file"}, {"name": "tags", "type": "list of text"}, {"name": "city"}]})["id"]
    dg.upload(c.ws, [("deals.csv", b"deal_id,label,city\nD1,Asha,Pune\nD2,Ravi,Goa\nD3,Mira,Pune\n")])
    c.ids |= {o["key"].upper(): o["id"] for o in c.get("objects?size=100")["items"] if o["type_id"] == c.t}
    return c


def _save(w, parameters, edits, status=200, **over):
    return w.call("PUT", "action-types", {"name": "close", "title": "Close the deal", "object_type_id": w.t, "requires_approval": False,
                                          "parameters": parameters, "edits": edits, **over}, status)


def _run(w, status=200, key="D1", client=None, **parameters):
    return w.call("POST", "action-types/close/runs", {"object_id": key and w.ids[key], "parameters": parameters}, status, client)


def _upload(w, name="contract.pdf", body=PDF, status=200, client=None):
    r = (client or w.c).post(f"/api/dg/workspaces/{w.ws}/action-files", params={"filename": name}, content=body, headers=H)
    assert r.status_code == status, r.text
    return r.json().get("value") or r.json()["detail"]


def _kept(w):
    root = w.dg.rt.store.root
    return sorted(p.name for p in (root / "ws" / w.ws / "attached").rglob("*") if p.is_file())


def _set(name, prop=None):
    return {"op": "set_property", "property": prop or name, "parameter": name}


TAGS = {"name": "tags", "several": True}
FILE = {"name": "contract", "type": "file"}


# ------------------------------------------------------------------ several values
def test_several_values_are_saved_as_a_list_and_undone(w):
    _save(w, [TAGS, {"name": "days", "type": "date", "several": True, "required": False}], [_set("tags"), _set("days")])
    run = _run(w, tags=["Urgent", " urgent", "", "Pune; India"], days=["2026-12-31"])
    p = w.props("D1")
    assert p["tags"] == ["Urgent", "Pune; India"] and p["days"] == ["2026-12-31"]
    kinds = {x["name"]: x["type"] for t in w.get("ontology")["object_types"] if t["id"] == w.t for x in t["properties"]}
    assert kinds["days"] == "list of date"  # a new property is a list, as its input is
    w.call("POST", f"action-runs/{run['id']}/undo")
    assert w.props("D1").get("tags") is None


@pytest.mark.parametrize("given, says", [
    ([], "required"), (["", None], "required"), ([["a"]], "must be text"), ([{"a": 1}], "must be text"), ([f"t{i}" for i in range(101)], "up to 100")])
def test_what_a_list_refuses(w, given, says):
    _save(w, [TAGS], [_set("tags")])
    assert says in _run(w, 422, tags=given)["detail"]


def test_a_list_needs_a_property_that_holds_one(w):
    assert "holds one" in _save(w, [TAGS], [_set("tags", "city")], 422)["detail"]
    _save(w, [TAGS], [_set("tags")])
    said = w.call("PUT", f"ontology/types/{w.t}/properties", {"name": "tags", "type": "text"}, 409)["detail"]
    assert "its kind stays" in said


@pytest.mark.parametrize("over", [
    {"parameters": [{"name": "tags", "type": "boolean", "several": True}]},
    {"parameters": [{"name": "done", "type": "boolean", "several": True}]},
    {"lookups": [{"name": "found", "formula": "tags", "type": "text", "inputs": [{"name": "tags", "parameter": "tags"}]}],
     "edits": [{"op": "set_property", "property": "city", "lookup": "found"}]},
    {"checks": [{"property": "city", "op": "gt", "with_parameter": "tags", "message": "not more"}]},
    {"starts_from": "nothing", "edits": [{"op": "create_object", "object_type_id": "T", "key": "tags"}]}])
def test_where_a_list_cannot_go(w, over):
    edits = [{**e, **({"object_type_id": w.t} if "object_type_id" in e else {})} for e in over.get("edits", [_set("tags")])]
    _save(w, over.get("parameters", [TAGS]), edits, 422, **{k: v for k, v in over.items() if k not in ("parameters", "edits")})


def test_every_value_has_to_pass_a_check(w):
    _save(w, [{"name": "sizes", "type": "number", "several": True}], [_set("sizes")], checks=[
        {"parameter": "sizes", "op": "lte", "value": 5, "message": "Each up to 5"}])
    assert "Each up to 5" in _run(w, 409, sizes=[3, 900])["detail"]
    _run(w, sizes=[3, 5])
    _save(w, [{"name": "cities", "several": True}], [_set("cities")], checks=[
        {"property": "city", "op": "eq", "with_parameter": "cities", "message": "Its own city has to be one of them"}])
    assert "one of them" in _run(w, 409, cities=["Goa"])["detail"]
    _run(w, cities=["Goa", "pune"])


def test_an_agent_sees_a_list_and_no_way_to_give_a_file(w):
    _save(w, [TAGS, {**FILE, "required": False}], [_set("tags"), _set("contract")])
    call = _mcp(w)
    action = next(a for a in call("datagram_actions")[0]["actions"] if a["name"] == "close")
    schema = action["input_schema"]["properties"]
    assert schema["tags"]["type"] == "array" and schema["tags"]["items"] == {"type": "string"} and "cannot give one" in schema["contract"]["description"]
    value = _upload(w)
    said, err = call("datagram_submit_action", action="close", object_id=w.ids["D1"], parameters={"tags": ["a"], "contract": value}, rationale="A test of its inputs.")
    assert err and "A person has to" in str(said)
    said, err = call("datagram_submit_action", action="close", object_id=w.ids["D1"], parameters={"tags": ["a", "b"]}, rationale="A test of its inputs.")
    assert not err
    w.call("POST", f"reviews/{said['review_task_id']}/resolve", {"decision": "approve"})
    assert w.props("D1")["tags"] == ["a", "b"]


# ------------------------------------------------------------------ several records
def test_several_records_are_linked_and_unlinked(w):
    other = {"name": "with", "type": "object", "several": True, "object_type_id": w.t, "only": [{"property": "city", "op": "ne", "value": "Delhi"}]}
    _save(w, [other], [{"op": "add_link", "name": "sold together", "parameter": "with"}])
    d1, d2, d3 = (w.ids[k] for k in ("D1", "D2", "D3"))
    w.call("POST", "links", {"source_id": d1, "target_id": d2, "name": "sold together"})
    run = _run(w, **{"with": [d3, d2, d3]})
    assert [e["target_id"] for e in run["effects"]] == [d3]  # the other one was linked already, and stays so
    assert len(w.obj("D1")["links"]) == 2
    assert set(w.get("action-runs")["items"][0]["names"]) == {d2, d3}
    w.call("POST", f"action-runs/{run['id']}/undo")
    assert len(w.obj("D1")["links"]) == 1
    _run(w, 404, **{"with": [d3, "obj_none"]})
    assert "wrong type" in _run(w, 422, **{"with": [d3, w.ids["C1"]]})["detail"]
    assert len(w.obj("D1")["links"]) == 1  # all of them or none
    _run(w, **{"with": [d3]})
    lt = next(x["id"] for x in w.get("ontology")["link_types"] if x["name"] == "sold together")
    _save(w, [{**other, "only": []}], [{"op": "remove_link", "link_type_id": lt, "direction": "out", "parameter": "with"}])
    _run(w, **{"with": [d2, d3]})
    assert w.obj("D1")["links"] == []


# ------------------------------------------------------------------ a file
def test_a_file_goes_on_the_record(w):
    _save(w, [FILE], [_set("contract")])
    run = _run(w, contract=_upload(w))
    aid = attached.number(w.props("D1")["contract"])
    got = w.get(f"objects/{w.ids['D1']}/attachments")["items"]
    assert [(a["id"], a["filename"], a["property"], a["current"]) for a in got] == [(aid, "contract.pdf", "contract", True)]
    assert w.c.get(w.get(f"objects/{w.ids['D1']}/attachments/{aid}")["url"]).content == PDF
    w.call("POST", f"action-runs/{run['id']}/undo")
    assert w.props("D1").get("contract") is None and _kept(w) == ["contract.pdf"]  # still in its history
    assert "used already" in _run(w, 409, contract=got and attached.value("contract.pdf", aid))["detail"]


def test_a_file_on_a_record_that_the_action_creates(w):
    _save(w, [FILE, {"name": "label"}], [{"op": "create_object", "object_type_id": w.t, "values": [
        {"property": "contract", "parameter": "contract"}, {"property": "label", "parameter": "label"}]}], starts_from="nothing")
    run = _run(w, key=None, contract=_upload(w, "new.pdf"), label="Nila")
    items = w.get(f"objects/{run['object_id']}/attachments")["items"]
    assert [(a["filename"], a["current"]) for a in items] == [("new.pdf", True)]


def test_a_file_waits_with_its_request(w):
    _save(w, [FILE], [_set("contract")], requires_approval=True)
    editor, viewer = w.member("e@example.com", "editor"), w.member("v@example.com", "viewer")
    value = _upload(w, client=editor)
    aid = attached.number(value)
    assert "used already" in _run(w, 409, contract=value)["detail"]  # somebody else's
    run = _run(w, client=editor, contract=value)
    assert w.props("D1").get("contract") is None and w.get(f"objects/{w.ids['D1']}/attachments")["items"] == []
    assert w.c.get(w.get(f"action-runs/{run['id']}/files/{aid}")["url"]).content == PDF
    assert "used already" in _run(w, 409, key="D2", client=editor, contract=value)["detail"]
    r = w.c.post(f"/api/dg/workspaces/{w.ws}/objects/{w.ids['D2']}/properties", json={"property": "contract", "value": value}, headers=H)
    assert r.status_code == 422  # its number, written by hand, does not take it
    r = viewer.get(f"/api/dg/workspaces/{w.ws}/action-runs/run_none/files/{aid}")
    assert r.status_code == 404
    w.call("POST", f"reviews/{run['review_task_id']}/resolve", {"decision": "approve"})
    assert w.props("D1")["contract"] == value
    r = w.c.get(f"/api/dg/workspaces/{w.ws}/action-runs/{run['id']}/files/{aid}")
    assert r.status_code == 404 and "on the record" in r.json()["detail"]


def test_a_file_of_a_refused_request_is_deleted(w):
    _save(w, [FILE], [_set("contract")], requires_approval=True)
    run = _run(w, contract=_upload(w))
    kept = _upload(w, "later.pdf")
    w.call("POST", f"reviews/{run['review_task_id']}/resolve", {"decision": "reject"})
    assert _kept(w) == ["later.pdf"]
    _run(w, contract=kept)


def test_a_file_that_no_action_takes_goes_after_a_day(w):
    old = _upload(w, "old.pdf")
    f = T.attached_files
    with w.dg.rt.engine.begin() as conn:
        conn.execute(f.update().where(f.c.id == attached.number(old)).values(created_at=T.now() - timedelta(days=2)))
    _upload(w, "new.pdf")
    assert _kept(w) == ["new.pdf"]
    with w.dg.rt.engine.connect() as conn:
        assert attached.used(conn, w.ws) == len(PDF)
    _save(w, [FILE], [_set("contract")])
    assert "Choose it again" in _run(w, 409, contract=old)["detail"]


def test_a_refused_run_leaves_the_file_for_the_next_try(w):
    _save(w, [FILE], [_set("contract")], checks=[{"property": "city", "op": "eq", "value": "Goa", "message": "Only in Goa"}])
    value = _upload(w)
    assert "Only in Goa" in _run(w, 409, contract=value)["detail"]
    _run(w, key="D2", contract=value)
    assert w.props("D2")["contract"] == value


def test_who_can_upload_and_what(w):
    viewer = w.member("v@example.com", "viewer")
    _upload(w, status=403, client=viewer)
    assert "empty" in _upload(w, body=b"", status=422)
    _save(w, [FILE], [_set("contract")])
    for bad, status in (("contract.pdf", 422), ("contract.pdf [at_0000]", 409), (5, 422)):
        _run(w, status, contract=bad)
    value = _upload(w)
    _run(w, 409, contract=value.replace("contract", "harmless"))  # under another name
    assert _kept(w) == ["contract.pdf"]


@pytest.mark.parametrize("parameters, edits, says", [
    ([FILE], [_set("contract", "city")], "does not hold a file"),
    ([{"name": "contract"}], [_set("contract")], "has to fill it in"),
    ([FILE, {"name": "city"}], [_set("city")], "has to be saved"),
    ([FILE], [_set("contract"), _set("contract", "copy")], "has to be saved")])
def test_where_a_file_can_go(w, parameters, edits, says):
    assert says in str(_save(w, parameters, edits, 422)["detail"])


def test_an_input_for_a_file_makes_a_new_property_for_one(w):
    _save(w, [{"name": "photo", "type": "file"}], [_set("photo")])
    _run(w, photo=_upload(w, "door.jpg"))
    assert w.props("D1")["photo"].startswith("door.jpg [at_")


def test_a_file_that_was_deleted_meanwhile(w):
    _save(w, [FILE], [_set("contract")], requires_approval=True)
    value = _upload(w)
    run = _run(w, contract=value)
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.attached_files.update().values(deleted_at=T.now()))
    said = w.call("POST", f"reviews/{run['review_task_id']}/resolve", {"decision": "approve"}, 409)
    assert "not there any more" in said["detail"] and w.props("D1").get("contract") is None
    with w.dg.rt.engine.connect() as conn:
        assert conn.execute(sa.select(T.action_runs.c.status).where(T.action_runs.c.id == run["id"])).scalar() == "waiting"


def test_a_list_passes_a_check_with_alternatives_value_by_value(w):
    _save(w, [TAGS], [_set("tags")], checks=[{"parameter": "tags", "op": "eq", "value": "Pune", "either": [
        {"parameter": "tags", "op": "eq", "value": "Goa"}], "message": "Pune or Goa"}])
    _run(w, tags=["Pune", "Goa"])
    assert "Pune or Goa" in _run(w, 409, tags=["Pune", "Delhi"])["detail"]


def test_long_lists_pass_a_check_value_by_value_too():
    check = conditions.Check.model_validate({"parameter": "city", "op": "eq", "value": "Pune", "message": "Not these",
                                             "also": [{"parameter": n, "op": "ne", "value": "no"} for n in ("one", "two")], "either": [
                                                 {"parameter": "city", "op": "eq", "value": "Goa"}]})
    many = [str(i) for i in range(200)]
    assert check.passes({}, {"city": ["Pune", "Goa"], "one": many, "two": many}, {})
    assert not check.passes({}, {"city": ["Pune", "Goa"], "one": [*many, "no"], "two": many}, {})
    assert not check.passes({}, {"city": ["Pune", "Delhi"], "one": many, "two": many}, {})


def test_many_lists_of_mixed_values_pass_a_check():
    others = [f"input_{i}" for i in range(15)]
    either = [{"parameter": "city", "op": "eq", "value": "Goa"},
              *({"parameter": a, "op": "eq", "value": "yes", "also": [{"parameter": n, "op": "eq", "value": "yes"} for n in rest]}
                for a, *rest in (others[i:i + 4] for i in range(0, 15, 4)))]
    check = conditions.Check.model_validate({"parameter": "city", "op": "eq", "value": "Pune", "message": "Not these", "either": either})
    given = {n: ["yes", "no"] for n in others}
    assert check.passes({}, {"city": ["Pune", "Goa"], **given}, {})
    assert not check.passes({}, {"city": ["Pune", "Delhi"], **given}, {})
    assert check.passes({}, {"city": ["Pune", "Delhi"], **given, **{n: ["yes"] for n in others[:4]}}, {})


def test_values_that_fail_only_together_fail_a_check():
    check = conditions.Check.model_validate({"parameter": "aa", "op": "eq", "value": "x", "message": "Not these", "either": [
        {"parameter": "bb", "op": "eq", "value": "x"}]})
    assert check.passes({}, {"aa": ["x", "y"], "bb": ["x"]}, {}) and check.passes({}, {"aa": ["x"], "bb": ["x", "y"]}, {})
    assert not check.passes({}, {"aa": ["x", "y"], "bb": ["x", "y"]}, {}) and not check.passes({}, {"aa": [], "bb": ["y"]}, {})


def test_a_choice_in_a_list_is_checked_as_it_is_kept(w):
    _save(w, [{**TAGS, "type": "choice", "choices": [" blocked ", "a  b"]}], [_set("tags")], requires_approval=True,
          checks=[{"parameter": "tags", "op": "ne", "value": "blocked", "message": "Not that one"}])
    _run(w, 409, tags=[" blocked "])
    run = _run(w, tags=["a  b"])
    w.call("POST", f"reviews/{run['review_task_id']}/resolve", {"decision": "approve"})
    assert w.props("D1")["tags"] == ["a b"]


def test_a_check_sees_a_list_as_it_is_kept(w):
    _save(w, [TAGS], [_set("tags")], checks=[{"parameter": "tags", "op": "ne", "value": "not this", "message": "Not that one"}])
    _run(w, 409, tags=[" not   this "])
    _run(w, tags=["a  b", "A b", "None"])
    assert w.props("D1")["tags"] == ["a b", "None"], "a word that a person gives is not how a file says that there is nothing"
    _save(w, [{**TAGS, "type": "choice", "choices": ["None", "Some"]}], [_set("tags")])
    _run(w, key="D2", tags=["None"])
    assert w.props("D2")["tags"] == ["None"]


def test_a_number_in_a_list_keeps_its_digits(w):
    big = 2 ** 53 + 1
    _save(w, [{"name": "ids", "type": "number", "several": True, "start": {"value": str(big)}}], [_set("ids")])
    form = w.call("POST", "action-types/close/form", {"object_id": w.ids["D1"], "parameters": {}})
    assert form["start"]["ids"] == [str(big)], "a browser cannot hold it as a number"
    _run(w, ids=[*form["start"]["ids"], 5, "0.12345678901234567891", 2.5])
    assert w.props("D1")["ids"] == [big, 5, "0.12345678901234567891", 2.5]


def test_a_file_goes_after_a_day_without_another_upload(w, monkeypatch):
    old, f, store = _upload(w, "old.pdf"), T.attached_files, w.dg.rt.store
    with w.dg.rt.engine.begin() as conn:
        conn.execute(f.update().where(f.c.id == attached.number(old)).values(created_at=T.now() - timedelta(days=2)))

    def used():
        with w.dg.rt.engine.connect() as conn:
            return attached.used(conn, w.ws)
    with monkeypatch.context() as m:
        m.setattr(store, "delete", lambda key: (_ for _ in ()).throw(OSError("no answer")))
        attached.clear_away(w.dg.rt.engine, store)
    assert used() == len(PDF) and _kept(w) == ["old.pdf"], "it is tried again, and counts until then"
    attached.clear_away(w.dg.rt.engine, store)
    assert used() == 0 and _kept(w) == []


def test_a_file_is_not_taken_and_cleared_away_at_once(w, monkeypatch):
    """SQLite has no locks on rows, so each side asks again as it writes."""
    v, f, store, engine = _upload(w), T.attached_files, w.dg.rt.store, w.dg.rt.engine
    with engine.begin() as conn:
        conn.execute(f.update().values(created_at=T.now() - timedelta(days=2)))
    said = []

    def late(key, was=store.delete):  # an action asks for it while the storage deletes it
        with engine.begin() as conn:
            said.append(attached.hold(conn, w.ws, v, "run_x", "contract", "admin@example.com"))
        was(key)
    monkeypatch.setattr(store, "delete", late)
    attached.clear_away(engine, store)
    assert len(said) == 1 and "not there any more" in said[0] and _kept(w) == []


def test_an_old_file_makes_room_for_a_new_one(w, monkeypatch):
    old, f = _upload(w, "old.pdf", b"x" * 5000), T.attached_files
    with w.dg.rt.engine.begin() as conn:
        conn.execute(f.update().where(f.c.id == attached.number(old)).values(created_at=T.now() - timedelta(days=2)))
        rest = attached.stored(conn, w.ws) - 5000
    monkeypatch.setattr(attached, "room", lambda conn, ws, size, quota, was=attached.room: was(conn, ws, size, rest + 100))
    _upload(w)
    assert _kept(w) == ["contract.pdf"]


# ------------------------------------------------------------------ several files in one input
SCANS = {"name": "scans", "type": "file", "several": True}


def _names(w, key="D1", prop="scans"):
    return [attached.named(v) for v in w.props(key).get(prop) or []]


def _holders(w):
    with w.dg.rt.engine.connect() as conn:
        return {r.filename: r.object_id for r in conn.execute(sa.select(T.attached_files))}


def test_several_files_go_beside_those_that_are_there_and_are_undone(w):
    _save(w, [SCANS], [_set("scans")])
    kinds = {p["name"]: p["type"] for p in next(t for t in w.get("ontology")["object_types"] if t["id"] == w.t)["properties"]}
    assert kinds["scans"] == "list of file", "the first action that fills it in makes it"
    first = _upload(w, "a.pdf")
    _run(w, scans=[first, first])
    assert w.props("D1")["scans"] == [first]
    more = [_upload(w, "b, signed; new.pdf"), _upload(w, "a.pdf", b"another")]
    run = _run(w, scans=more)
    assert w.props("D1")["scans"] == [first, *more]
    for v, body in zip([first, *more], (PDF, PDF, b"another"), strict=True):
        r = w.c.get(w.get(f"objects/{w.ids['D1']}/attachments/{attached.number(v)}")["url"])
        assert r.content == body
    w.call("POST", f"action-runs/{run['id']}/undo")
    assert w.props("D1")["scans"] == [first]
    assert {i["filename"]: i["current"] for i in w.get(f"objects/{w.ids['D1']}/attachments")["items"] if i["id"] != attached.number(more[1])} == {
        "a.pdf": True, "b, signed; new.pdf": False}


def test_several_files_wait_for_approval_and_can_be_opened(w):
    _save(w, [{**SCANS, "required": False}], [_set("scans")], requires_approval=True)
    files = [_upload(w, "a.pdf"), _upload(w, "b.pdf", b"second")]
    run = _run(w, scans=files)
    assert set(_holders(w).values()) == {run["id"]} and _names(w) == []
    opened = [w.c.get(w.get(f"action-runs/{run['id']}/files/{attached.number(v)}")["url"]).content for v in files]
    assert opened == [PDF, b"second"]
    w.call("POST", f"reviews/{run['review_task_id']}/resolve", {"decision": "approve"})
    assert w.props("D1")["scans"] == files and set(_holders(w).values()) == {w.ids["D1"]}
    run = _run(w, scans=[_upload(w, "c.pdf"), _upload(w, "d.pdf")])
    w.call("POST", f"reviews/{run['review_task_id']}/resolve", {"decision": "reject"})
    assert _kept(w) == ["a.pdf", "b.pdf"] and _names(w) == ["a.pdf", "b.pdf"]
    _run(w)  # without any


def test_several_files_are_taken_all_or_none(w):
    _save(w, [SCANS], [_set("scans")])
    here, used = _upload(w, "here.pdf"), _upload(w, "used.pdf")
    _run(w, key="D2", scans=[used])
    said = _run(w, 409, scans=[here, used])["detail"]
    assert "used.pdf: this file was used already" in said and "[at_" not in said
    assert _holders(w)["here.pdf"] == "" and _names(w) == []
    for bad in (["here.pdf"], [5], [here, None, "x"]):
        _run(w, 422, scans=bad)
    _run(w, 422, scans=[])
    _run(w, scans=here)  # one alone, not in a list
    assert w.props("D1")["scans"] == [here]


def test_a_file_of_several_that_went_meanwhile_stops_the_approval(w):
    _save(w, [SCANS], [_set("scans")], requires_approval=True)
    files = [_upload(w, "a.pdf"), _upload(w, "b.pdf")]
    run = _run(w, scans=files)
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.attached_files.update().where(T.attached_files.c.id == attached.number(files[1])).values(deleted_at=T.now()))
    assert "not there any more" in w.call("POST", f"reviews/{run['review_task_id']}/resolve", {"decision": "approve"}, 409)["detail"]
    assert _names(w) == [] and _holders(w)["a.pdf"] == run["id"]


def test_there_is_room_for_so_many_files(w, monkeypatch):
    monkeypatch.setattr(attached, "MOST", 3)
    _save(w, [SCANS], [_set("scans")])
    files = [_upload(w, f"{i}.pdf") for i in range(4)]
    assert "up to 3 files" in _run(w, 422, scans=files)["detail"]
    _run(w, scans=files[:2])
    assert "this one has 2" in _run(w, 409, scans=files[2:])["detail"] and _names(w) == ["0.pdf", "1.pdf"]
    _run(w, scans=files[2:3])
    assert len(_names(w)) == 3


def test_several_files_on_a_new_record(w):
    w.call("PUT", "action-types", {"name": "open_deal", "title": "Open a deal", "object_type_id": w.t, "starts_from": "nothing", "requires_approval": False,
                                   "parameters": [{"name": "number"}, SCANS], "edits": [{"op": "create_object", "object_type_id": w.t, "key": "number", "if_exists": "change", "values": [
                                       {"property": "scans", "parameter": "scans"}]}]})
    for names in (("a.pdf", "b.pdf"), ("c.pdf", "d.pdf")):  # the second time it is there, and keeps what it has
        files = [_upload(w, n) for n in names]
        fits = w.call("POST", "action-types/open_deal/fits", {"object_id": None, "parameters": {"number": "D9", "scans": files}})["items"]
        run = w.call("POST", "action-types/open_deal/runs", {"object_id": None, "parameters": {"number": "D9", "scans": files},
                                                             "fits": [x["record"] and x["record"]["id"] for x in fits]})
    with w.dg.rt.engine.connect() as conn:
        now = conn.execute(sa.select(T.objects.c.properties).where(T.objects.c.id == run["object_id"])).scalar()
    assert [attached.named(v) for v in now["scans"]] == ["a.pdf", "b.pdf", "c.pdf", "d.pdf"]


@pytest.mark.parametrize("name, says", [("contract", "holds one"), ("tags", "does not hold a file")])
def test_where_several_files_can_go(w, name, says):
    assert says in str(_save(w, [SCANS], [_set("scans", name)], 422)["detail"])


def test_one_file_still_goes_beside_the_others(w):
    _save(w, [SCANS], [_set("scans")])
    _run(w, scans=[_upload(w, "a.pdf"), _upload(w, "b.pdf")])
    _save(w, [{"name": "scans", "type": "file"}], [_set("scans")])
    _run(w, 422, scans=[_upload(w, "x.pdf"), _upload(w, "y.pdf")])
    _run(w, scans=_upload(w, "c.pdf"))
    assert _names(w) == ["a.pdf", "b.pdf", "c.pdf"]


def test_an_agent_is_told_that_it_cannot_give_several_files(w):
    _save(w, [SCANS], [_set("scans")])
    call = _mcp(w)
    schema = next(a for a in call("datagram_actions")[0]["actions"] if a["name"] == "close")["input_schema"]["properties"]["scans"]
    assert schema["type"] == "array" and schema["maxItems"] == attached.MOST and "cannot give one" in schema["description"]
    said, err = call("datagram_submit_action", action="close", object_id=w.ids["D1"], parameters={"scans": [_upload(w)]}, rationale="A test of its inputs.")
    assert err and "A person has to" in str(said)

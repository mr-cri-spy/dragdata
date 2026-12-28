"""Properties that hold several files or several places."""
from __future__ import annotations

import pytest

from dragdata.datagram import attached, lists
from dragdata.datagram import attached_text as X
from dragdata.datagram.samples import minimal_pdf

from .test_attached import _open, _picture, _set
from .test_attached import w as one  # noqa: F401
from .test_combine import hide

MUMBAI, PUNE = "19.076, 72.8777", "18.5204, 73.8567"


@pytest.fixture
def w(one):  # noqa: F811
    one.call("PUT", f"ontology/types/{one.t}/properties", {"name": "photos", "type": "list of file"})
    one.call("PUT", f"ontology/types/{one.t}/properties", {"name": "sites", "type": "list of place"})
    one.add = lambda name="a.pdf", key="D1", **x: one.attach(key, "photos", name, **x)
    return one


def _names(c, key="D1"):
    return [v.rsplit(" [", 1)[0] for v in c.now(key).get("photos") or []]


def test_each_file_goes_beside_the_others(w):
    a, b, c = w.add("a, the first; new.pdf"), w.add("b.pdf"), w.add("b.pdf", body=b"another")
    assert _names(w) == ["a, the first; new.pdf", "b.pdf", "b.pdf"]
    assert _open(w, a["id"]).content != _open(w, c["id"]).content == b"another"
    w.call("POST", f"action-runs/{c['run_id']}/undo")
    assert _names(w) == ["a, the first; new.pdf", "b.pdf"]
    _set(w, w.now()["photos"][1:], "photos")  # the first one is taken off
    assert _names(w) == ["b.pdf"] and [i["filename"] for i in w.get(f"objects/{w.d['D1']}/attachments")["items"] if i["current"]] == ["b.pdf"]
    assert "Take it off" in w.call("DELETE", f"objects/{w.d['D1']}/attachments/{b['id']}", status=409)["detail"]
    w.call("DELETE", f"objects/{w.d['D1']}/attachments/{c['id']}")
    _set(w, None, "photos")
    assert _names(w) == []


def test_only_attaching_names_a_file(w):
    a = w.add()
    copied = w.now()["photos"][0]
    for wrong in ([copied, "made up [at_12345678]"], ["x"], "x", copied + "; x"):
        assert "Attach one" in _set(w, wrong, "photos", status=422)["detail"]
    _set(w, [copied], "photos", "D2", 422)  # another record
    _open(w, a["id"], "D2", 404)
    _set(w, [copied, copied], "photos")
    assert w.now()["photos"] == [copied]


def test_a_most(w, monkeypatch):
    monkeypatch.setattr(attached, "MOST", 2)
    w.add(), w.add()
    assert "up to 2 files" in w.add(status=409)["detail"] and len(_names(w)) == 2


def test_who_sees_them(w):
    a, b = w.add("a.png", body=b"\x89PNG\r\n\x1a\n made up"), w.add("b.pdf")
    _set(w, w.now()["photos"][:1], "photos")
    viewer = w.member("s@example.com", "viewer")
    uid = next(m["id"] for m in w.get("members")["items"] if m["email"] == "s@example.com")
    w.call("PUT", f"members/{uid}/limit", {"sees": [{"object_type_id": w.t, "property": "city", "values": ["Pune"]}], "measures": []})
    _picture(w, a["id"], client=viewer)
    _open(w, b["id"], status=404, client=viewer)  # not what the record has now
    other = w.member("v@example.com", "viewer")
    _open(w, b["id"], client=other)
    hide(w, "Deal", "photos")
    _open(w, a["id"], status=404, client=other)


def test_a_search_finds_the_words_of_those_it_has(w):
    w.add("lease.pdf", body=minimal_pdf(["A penalty applies"])), w.add("deed.pdf", body=minimal_pdf(["The penalty is waived"]))
    while X.read_one(w.dg.rt.engine, w.dg.rt.store):
        pass
    assert {f["filename"] for f in w.get("search?q=penalty")["attached"]} == {"lease.pdf", "deed.pdf"}
    _set(w, w.now()["photos"][:1], "photos")
    assert [f["filename"] for f in w.get("search?q=penalty")["attached"]] == ["lease.pdf"]


def test_an_action_adds_one(w):
    w.add("first.pdf")
    w.call("PUT", "action-types", {"name": "visit", "title": "Record a visit", "object_type_id": w.t, "requires_approval": True,
                                   "parameters": [{"name": "photo", "type": "file"}], "edits": [{"op": "set_property", "property": "photos", "parameter": "photo"}]})
    given = w.c.post(f"/api/dg/workspaces/{w.ws}/action-files", params={"filename": "door.jpg"}, content=b"x", headers={"x-datagram-client": "web"}).json()["value"]
    run = w.call("POST", "action-types/visit/runs", {"object_id": w.d["D1"], "parameters": {"photo": given}})
    w.add("meanwhile.pdf")
    w.call("POST", f"reviews/{run['review_task_id']}/resolve", {"decision": "approve"})
    assert _names(w) == ["first.pdf", "meanwhile.pdf", "door.jpg"]
    assert _open(w, attached.number(given)).content == b"x"
    w.call("PUT", "action-types", {"name": "bad", "title": "By a text", "object_type_id": w.t, "parameters": [{"name": "photo"}],
                                   "edits": [{"op": "set_property", "property": "photos", "parameter": "photo"}]}, 422)


def test_files_do_not_name_a_record(w):
    w.call("PATCH", f"ontology/types/{w.t}", {"title_property": "photos"}, 422)
    w.call("PUT", "ontology/types", {"name": "Plot", "key": "code", "title": "photos", "properties": [{"name": "photos", "type": "list of file"}]}, 422)


@pytest.mark.parametrize("given, kept", [
    (MUMBAI, [MUMBAI]), (f"{MUMBAI}; 18.5204 N 73.8567 E", [MUMBAI, PUNE]), (f"{MUMBAI}\nPOINT(73.8567 18.5204)", [MUMBAI, PUNE]), ("19.076; 72.8777", [MUMBAI]),
    ([MUMBAI, "19.0760,72.8777"], [MUMBAI]), ("near the lake", ["near the lake"]), ("", None)])
def test_how_places_are_written(given, kept):
    assert lists.read(given, "list of place") == kept


def test_places_on_a_map_and_in_a_condition(w):
    _set(w, f"{MUMBAI}; {PUNE}", "sites")
    _set(w, PUNE, "sites", "D2")
    [c] = w.call("POST", "explore", {"steps": [{"object_type_id": w.t, "conditions": []}], "charts": ["sites"]})["charts"]
    assert c["kind"] == "place" and {b["label"]: b["count"] for b in c["bars"]} == {MUMBAI: 1, PUNE: 2}
    for value, n in ((f"5 km of {MUMBAI}", 1), (f"5 km of {PUNE}", 2)):
        assert w.call("POST", "explore", {"steps": [{"object_type_id": w.t, "conditions": [{"property": "sites", "op": "near", "value": value}]}]})["total"] == n


def test_taking_one_off_leaves_what_somebody_else_attached(w):
    a, _ = w.add("a.pdf"), w.add("b.pdf")
    first = w.now()["photos"][0]
    w.add("c.pdf")  # after the page was loaded
    at = f"objects/{w.d['D1']}/properties"
    w.call("POST", at, {"property": "photos", "without": first})
    assert _names(w) == ["b.pdf", "c.pdf"] and a["id"] in first
    assert "Load the page again" in w.call("POST", at, {"property": "photos", "without": first}, 409)["detail"]
    w.call("POST", at, {"property": "photos", "without": first, "value": None}, 422)
    w.call("POST", at, {"property": "photos"}, 422)

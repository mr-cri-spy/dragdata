"""Dashboards in folders, the team of a folder, and a label on a folder that holds dashboards."""
from __future__ import annotations

import hashlib

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T

from . import test_label_files as files_tests
from .conftest import H
from .test_folders import _at, _folder, _move, _upload
from .test_label_files import OTHER, PAY

s = files_tests.s


@pytest.fixture
def t(s):
    s.editor, s.other = s.member("editor@example.com", "editor"), s.member("other@example.com", "viewer")

    def board(name, folder=None, client=None, status=200, did=None, version=None, text="hello"):
        body = {"name": name, "tiles": [{"kind": "note", "text": text}], "version": version}
        return s.call("PUT" if did else "POST", f"dashboards/{did}" if did else "dashboards" + (f"?folder_id={folder}" if folder else ""), body, status, client).get("id")

    def team(folder, *people, only=False, status=200, client=None):
        return s.call("PUT", f"folders/{folder}/team", {"people": [s.person(f"{p}@example.com") for p in people], "only_team": only}, status, client)
    s.board, s.team = board, team
    s.put = lambda did, to, status=200, client=None: s.call("POST", "folders/dashboards", {"dashboard_id": did, "folder_id": to}, status, client)
    s.boards = lambda client=None: {b["name"]: (b["folder_id"], b["may_change"]) for b in s.get("dashboards", client)["items"] if b["name"] != "Limits"}
    return s


def test_somebody_who_only_reads_works_in_the_folder_of_their_team(t):
    top = _folder(t, "Sales")
    low, away = _folder(t, "2026", top), _folder(t, "Finance")
    t.team(top, "viewer", status=403, client=t.editor)
    t.team(top, "viewer")
    t.board("Mine", status=403, client=t.viewer)
    t.board("Mine", away, status=403, client=t.viewer)
    t.board("Mine", low, status=403, client=t.other)
    did = t.board("Mine", low, client=t.viewer)
    t.board("Mine", did=did, version=1, client=t.viewer, text="more")
    t.board("Mine", did=did, version=2, client=t.other, status=403)
    assert t.boards(t.viewer) == {"Mine": (low, True)} and t.boards(t.other) == {"Mine": (low, False)}
    for to in (away, None):  # neither out of it, nor in from elsewhere
        t.put(did, to, 403, t.viewer)
    mine = t.board("Everyone's")
    t.put(mine, low, 403, t.viewer)
    t.call("DELETE", f"dashboards/{mine}", status=403, client=t.viewer)
    t.put(did, top, client=t.viewer)
    t.call("DELETE", f"dashboards/{did}", client=t.viewer)
    seen = {f["id"]: f for f in t.get("folders", t.viewer)["items"]}
    assert [seen[i]["may_change"] for i in (top, low, away)] == [True, True, False] and "people" not in seen[top]
    assert next(f for f in t.get("folders")["items"] if f["id"] == top)["people"] == [t.person("viewer@example.com")]
    _folder(t, "New", top, status=403, client=t.viewer)  # folders are for editors
    t.team(top, status=200)
    t.board("Again", low, status=403, client=t.viewer)


def test_an_upload_that_was_moved_away_while_it_was_checked_is_not_loaded(t, monkeypatch):
    top, away = _folder(t, "Staff"), _folder(t, "Finance")
    t.team(top, "viewer")
    at, store = f"/api/dg/workspaces/{t.ws}", t.dg.rt.store
    file = {"filename": "pay.csv", "size": len(PAY), "sha256": hashlib.sha256(PAY).hexdigest()}
    [it] = t.viewer.post(f"{at}/uploads", json={"folder_id": top, "files": [file]}, headers=H).json()["items"]
    t.viewer.put(it["upload"]["url"], content=PAY)
    real = store.read

    def read(*a, **kw):
        monkeypatch.setattr(store, "read", real)
        _move(t, "pay.csv", away)
        return real(*a, **kw)
    monkeypatch.setattr(store, "read", read)
    assert t.viewer.post(f"{at}/files/{it['file_id']}/finalize", headers=H).status_code == 403
    with t.dg.rt.engine.connect() as conn:
        assert conn.execute(sa.select(sa.func.count()).select_from(T.jobs).where(T.jobs.c.file_id == it["file_id"])).scalar() == 0
    _move(t, "pay.csv", top)
    assert t.viewer.post(f"{at}/files/{it['file_id']}/finalize", headers=H).status_code == 200


def test_the_team_uploads_to_its_folder_and_to_no_other(t):
    top, away = _folder(t, "Staff"), _folder(t, "Finance")
    at = f"/api/dg/workspaces/{t.ws}"
    file = {"filename": "pay.csv", "size": 5, "sha256": "0" * 64}
    assert t.viewer.post(f"{at}/batches", json={"name": "x"}, headers=H).status_code == 403
    t.team(top, "viewer")
    assert t.viewer.post(f"{at}/batches", json={"name": "x"}, headers=H).status_code == 200
    for folder in (None, away):
        assert t.viewer.post(f"{at}/uploads", json={"folder_id": folder, "files": [file]}, headers=H).status_code == 403
    assert _upload(t, "pay.csv", PAY, top, t.viewer)["status"] == "CREATED" and _at(t, "pay.csv") == top
    assert t.named("Asha Rao", t.viewer)["object"]["properties"]["city"] == "Pune"
    t.call("POST", f"files/{t.fid('pay.csv')}/reprocess", client=t.viewer)
    t.dg.drain()
    t.call("POST", f"files/{t.fid('pay.csv')}/reprocess", status=403, client=t.other)
    t.call("POST", f"files/{t.fid('orders.csv')}/reprocess", status=403, client=t.viewer)
    said = _upload(t, "orders.csv", OTHER, top, t.viewer)  # it is there, in no folder, so this would replace it
    assert said["status"] == "REJECTED" and _at(t, "orders.csv") is None
    _move(t, "orders.csv", away)
    said = _upload(t, "orders.csv", OTHER, top, t.viewer)
    assert said["status"] == "REJECTED" and "another folder" in said["error"] and _at(t, "orders.csv") == away
    _move(t, "pay.csv", None, 403, t.viewer)


def test_a_folder_that_only_its_team_changes(t):
    top = _folder(t, "Board")
    low, away = _folder(t, "Old", top), _folder(t, "Elsewhere")
    did = t.board("Figures", low)
    t.load(("pay.csv", PAY))
    _move(t, "pay.csv", low)
    t.team(top, "viewer", only=True)
    e = t.editor
    t.board("Figures", did=did, version=1, client=e, status=403)
    t.call("DELETE", f"dashboards/{did}", status=403, client=e)
    t.board("More", low, client=e, status=403)
    t.put(did, None, 403, e)
    _move(t, "pay.csv", None, 403, e)
    _move(t, "orders.csv", low, 403, e)
    t.call("POST", f"files/{t.fid('pay.csv')}/reprocess", status=403, client=e)
    assert _upload(t, "pay.csv", OTHER, None, e)["status"] == "REJECTED"  # the next version of a file there
    _folder(t, "Sub", top, status=403, client=e)
    _folder(t, "Renamed", top, low, 403, e)
    _folder(t, "Old", None, low, 403, e)
    _folder(t, "Elsewhere", top, away, 403, e)
    t.call("DELETE", f"folders/{low}", status=403, client=e)
    t.board("Figures", did=did, version=1, client=t.viewer)
    t.team(top, "viewer", "editor", only=True)
    t.board("Figures", did=did, version=2, client=e)
    _folder(t, "Older", top, low, client=e)
    _folder(t, "Older", None, low, 403, e)  # then other people could change what is in it, which owners decide
    t.call("DELETE", f"folders/{top}", status=403, client=e)
    t.call("DELETE", f"folders/{low}", client=e)  # the folder around it has the same people
    assert t.boards()["Figures"][0] == top and _at(t, "pay.csv") == top
    t.call("DELETE", f"folders/{top}")
    assert t.boards(e)["Figures"] == (None, True)


def test_a_draft_keeps_to_the_folders_too(t):
    top = _folder(t, "Board")
    did = t.board("Figures", top)
    rid = t.call("POST", "drafts", {"name": "Mine"}, client=t.editor)["id"]
    url, h = f"/api/dg/workspaces/{t.ws}/dashboards", {**H, "X-DataGram-Draft": rid}
    body = {"name": "Figures", "tiles": [{"kind": "note", "text": "changed"}], "version": 1}
    assert t.editor.post(f"{url}?folder_id={top}", json=body, headers=h).status_code == 409
    assert t.editor.put(f"{url}/{did}", json=body, headers=h).status_code == 200
    t.team(top, only=True)
    r = t.editor.post(f"/api/dg/workspaces/{t.ws}/drafts/{rid}/finish", headers=H)
    assert r.status_code == 409 and "team of that folder" in r.json()["detail"]
    t.team(top)
    t.label((), folders=[top])
    r = t.editor.put(f"{url}/{did}", json=body, headers=h)
    assert r.status_code in (404, 409)


def test_a_dashboard_moves_with_what_is_in_it_or_not_at_all(t):
    top, away = _folder(t, "Board"), _folder(t, "Finance")
    did = t.board("Figures", top)

    def put(folder, version, text, status=200, client=None):
        return t.call("PUT", f"dashboards/{did}?folder_id={folder}", {"name": "Figures", "tiles": [{"kind": "note", "text": text}], "version": version}, status, client)
    put(away, 7, "old", 409)
    t.team(away, only=True)
    put(away, 1, "not mine", 403, t.editor)
    put("fld_none", 1, "nowhere", 404)
    assert t.boards()["Figures"][0] == top and "hello" in str(t.get(f"dashboards/{did}"))
    put(away, 1, "both")
    assert t.boards()["Figures"][0] == away and "both" in str(t.get(f"dashboards/{did}"))
    t.board("Figures", did=did, version=2)
    assert t.boards()["Figures"][0] == away  # nothing was said about it
    put("", 3, "out")
    assert t.boards()["Figures"][0] is None
    with t.dg.rt.engine.connect() as conn:
        a = T.audit_events.c
        assert conn.execute(sa.select(sa.func.count()).where(a.action == "dashboard.moved", a.target == did)).scalar() == 2
    t.board("New", "fld_none", status=404)
    t.put(did, "fld_none", 404)
    rid = t.call("POST", "drafts", {"name": "Mine"})["id"]
    r = t.c.put(f"/api/dg/workspaces/{t.ws}/dashboards/{did}?folder_id={top}", json={"name": "Figures", "tiles": [], "version": 4}, headers={**H, "X-DataGram-Draft": rid})
    assert r.status_code == 409 and "does not move one" in r.json()["detail"]


def test_the_name_of_a_deleted_dashboard_stays_with_its_label(t):
    second = t.member("second@example.com", "owner")
    top = _folder(t, "Board")
    me = next(m["id"] for m in t.get("members")["items"] if m["role"] == "owner" and m["email"] != "second@example.com")
    t.call("PUT", "labels", {"id": None, "name": "Kept", "folders": [top], "people": [me], "keepers": [me]})
    did = t.board("Take over Zebra Ltd", top)
    t.call("DELETE", f"dashboards/{did}")
    told = lambda c=None: str([x for x in t.get("audit", c)["items"] if x["target"] == did])  # noqa: E731
    assert "Zebra" in told() and "Zebra" not in told(second)


def test_a_label_on_the_folder_hides_its_dashboards(t):
    top = _folder(t, "Board")
    low = _folder(t, "Plans", top)
    did = t.board("Take over Zebra Ltd", low)
    t.board("Open to all")
    lid = t.label((), folders=[top], people=[t.person("editor@example.com")])["id"]

    def tells(client):
        seen = t.everything(client)
        return sorted(u.split(f"{t.ws}/")[-1] for u, (_, text) in seen.items() if "Zebra" in text)
    assert tells(t.viewer) == [] and {"dashboards", "flow"} <= set(tells(t.c)) and "dashboards" in tells(t.editor)
    t.get(f"dashboards/{did}")
    for method, path in (("GET", f"dashboards/{did}"), ("DELETE", f"dashboards/{did}")):
        t.call(method, path, status=404, client=t.viewer)
    t.put(did, None, 404, t.viewer)
    t.put(did, None, 403, t.editor)  # it would open what the label covers
    t.team(top, "viewer")
    t.board("New one", low, status=403, client=t.viewer)  # they would not see it themselves
    t.board("Take over Zebra Ltd", did=did, version=1, status=404, client=t.viewer)
    t.label((), lid=lid, folders=[top], people=[t.person("viewer@example.com")])
    t.board("New one", low, client=t.viewer)
    assert t.boards(t.viewer).keys() == {"New one", "Open to all", "Take over Zebra Ltd"} and t.boards(t.editor).keys() == {"Open to all"}


def test_who_leaves_the_workspace_leaves_the_team(t):
    top = _folder(t, "Sales")
    t.team(top, "viewer")
    who = t.person("viewer@example.com")
    t.call("DELETE", f"members/{who}")
    t.call("POST", "members", {"email": "viewer@example.com", "role": "viewer"})
    t.board("Mine", top, status=403, client=t.viewer)
    t.call("PUT", f"folders/{top}/team", {"people": ["usr_none"], "only_team": False}, 404)
    t.call("PUT", "folders/fdr_none/team", {"people": [], "only_team": False}, 404)
    with t.dg.rt.engine.connect() as conn:
        assert conn.execute(sa.select(sa.func.count()).select_from(T.folder_people)).scalar() == 0


def test_a_team_gives_nobody_a_look_at_more(t):
    """Somebody who sees only some records still changes nothing."""
    top = _folder(t, "Sales")
    t.board("Figures", top)
    who = t.person("viewer@example.com")
    kind = t.get("ontology")["object_types"][0]["id"]
    t.call("PUT", f"members/{who}/limit", {"sees": [{"object_type_id": kind, "property": None, "values": []}], "measures": []})
    t.team(top, "viewer")
    t.board("Mine", top, status=403, client=t.viewer)
    assert t.boards(t.viewer) == {}

"""Folders for files, and labels on whole folders."""
from __future__ import annotations

import hashlib
import threading

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T
from dragdata.datagram import folders, labels

from . import test_label_files as files_tests
from .conftest import H
from .test_label_files import OTHER, PAY, _tells

s = files_tests.s


def _folder(s, name, parent=None, fid=None, status=200, client=None):
    return s.call("PUT", "folders", {"id": fid, "name": name, "parent_id": parent}, status, client).get("id")


def _move(s, name, to, status=200, client=None):
    return s.call("POST", "folders/files", {"files": [s.fid(name)], "folder_id": to}, status, client)


def _upload(s, name, body, folder, client=None):
    c = client or s.c
    url = f"/api/dg/workspaces/{s.ws}"
    r = c.post(f"{url}/uploads", json={"folder_id": folder, "files": [{"filename": name, "size": len(body), "sha256": hashlib.sha256(body).hexdigest()}]}, headers=H)
    assert r.status_code == 200, r.text
    it = r.json()["items"][0]
    if it["status"] == "CREATED":
        c.put(it["upload"]["url"], content=body)
        assert c.post(f"{url}/files/{it['file_id']}/finalize", headers=H).status_code == 200
        s.dg.drain()
    return it


def _at(s, name):
    return next(f["folder_id"] for f in s.get("files")["items"] if f["filename"] == name)


def _hidden(s, client=None):
    return s.named("Asha Rao", client or s.viewer)["object"]["hidden_properties"]


def test_a_tree_of_folders(s):
    a = _folder(s, " HR  files ")
    b = _folder(s, "2026", a)
    assert [(f["name"], f["parent_id"]) for f in s.get("folders", s.viewer)["items"]] == [("2026", a), ("HR files", None)]
    for name, parent, fid in (("hr FILES", None, None), ("HR files", b, a), ("HR files", a, a), ("a/b", None, None), ("  ", None, None)):
        _folder(s, name, parent, fid, 422)
    _folder(s, "x", "fdr_none", status=404)
    _folder(s, "x", fid="fdr_none", status=404)
    _folder(s, "Mine", status=403, client=s.viewer)
    _move(s, "orders.csv", b)
    assert _at(s, "orders.csv") == b
    _folder(s, "2026")
    s.call("DELETE", f"folders/{a}", status=422)  # there would be two of that name
    _folder(s, "Year 2026", a, b)
    s.call("DELETE", f"folders/{a}")
    assert _at(s, "orders.csv") == b and next(f for f in s.get("folders")["items"] if f["id"] == b)["parent_id"] is None
    s.call("DELETE", f"folders/{b}")
    assert _at(s, "orders.csv") is None
    _move(s, "orders.csv", "fdr_none", 404)
    top = None
    for i in range(folders.DEEPEST):
        top = _folder(s, f"d{i}", top)
    _folder(s, "deeper", top, status=422)
    low = _folder(s, "low", _folder(s, "high"))
    _folder(s, "high", s.get("folders")["items"] and next(f["parent_id"] for f in s.get("folders")["items"] if f["id"] == top), next(f["parent_id"] for f in s.get("folders")["items"] if f["id"] == low), 422)


def test_a_label_on_a_folder_covers_what_is_and_what_comes_in_it(s):
    s.load(("pay.csv", PAY))
    before = _tells(s, s.viewer)
    top = _folder(s, "Staff")
    inner = _folder(s, "Pay", top)
    lid = s.label((), folders=[top])["id"]
    assert _tells(s, s.viewer) == before
    _move(s, "pay.csv", inner)
    assert _tells(s, s.viewer) == [] and _tells(s, s.c)
    assert _hidden(s) == ["city", "gradePoints", "notes"]
    s.call("GET", f"files/{s.fid('pay.csv')}/download", status=403, client=s.viewer)
    item = s.get("labels")["items"][0]
    assert item["folders"] == [top] and item["files"] == [] and {c["property"] for c in item["covers"]} == {"city", "gradePoints", "notes"}
    s.load(("PAY.csv", PAY.replace(b"notes", b"remarks")))  # the next version, uploaded to no folder
    assert _hidden(s) == ["city", "gradePoints", "notes", "remarks"]
    assert {f["name"]: f["labels"] for f in s.get("folders", s.viewer)["items"]} == {"Staff": ["Board only"], "Pay": []}
    s.label(None, lid=lid)  # a request that does not know of folders leaves them
    assert s.get("labels")["items"][0]["folders"] == [top]
    _move(s, "pay.csv", None)
    assert _hidden(s) == [] and _tells(s, s.viewer)
    s.label((), folders=["fdr_none"], name="Other", status=404)


def test_a_file_uploaded_to_a_labelled_folder_is_never_open(s):
    editor = s.member("ed@example.com", "editor")
    fid = _folder(s, "Staff")
    s.label((), folders=[fid])
    assert _upload(s, "pay.csv", PAY, fid, editor)["status"] == "CREATED"
    assert _at(s, "pay.csv") == fid and _tells(s, editor) == [] and _hidden(s, editor) == ["city", "gradePoints", "notes"]
    _upload(s, "pay.csv", PAY.replace(b"zebrafish one", b"zebrafish 1"), fid, editor)
    assert _tells(s, editor) == []
    again = _upload(s, "copy.csv", OTHER, None)
    assert again["status"] == "CREATED"
    same = _upload(s, "same.csv", OTHER, fid)
    assert same["status"] == "DUPLICATE" and "not in this folder" in same["message"]
    taken = _upload(s, "copy.csv", OTHER + b"E2,Ravi Shah,D-15\n", fid, editor)
    assert taken["status"] == "REJECTED" and "Only an owner" in taken["error"] and _at(s, "copy.csv") is None
    assert _upload(s, "copy.csv", OTHER + b"E2,Ravi Shah,D-15\n", fid)["status"] == "CREATED" and _at(s, "copy.csv") == fid
    url = f"/api/dg/workspaces/{s.ws}/uploads"
    assert s.c.post(url, json={"folder_id": "fdr_none", "files": [{"filename": "a.csv", "size": 1, "sha256": "0" * 64}]}, headers=H).status_code == 404


@pytest.mark.parametrize("how", ["out", "to another", "move the folder", "move one inside", "delete the folder", "in"])
def test_only_who_may_change_the_label_opens_or_closes_a_file(s, how):
    s.load(("pay.csv", PAY))
    editor, other = s.member("ed@example.com", "editor"), s.member("two@example.com", "owner")
    outside, top = _folder(s, "Open"), _folder(s, "Staff")
    inner = _folder(s, "Pay", top)
    if how != "in":
        _move(s, "pay.csv", inner)
    s.label((), folders=[top], keepers=[s.me], people=[s.me])

    def act(client=None, status=200):
        if how == "move the folder":  # out of the one that has the label
            _folder(s, "Pay", outside, inner, status, client)
        elif how == "move one inside":
            _folder(s, "Open", top, outside, status, client)
        elif how == "delete the folder":
            s.call("DELETE", f"folders/{top}", status=status, client=client)
        else:
            _move(s, "pay.csv", {"out": None, "to another": outside, "in": top}[how], status, client)
    before = _hidden(s)
    act(editor, 403)
    act(other, 403)
    assert _hidden(s) == before
    act()
    assert _hidden(s) == ([] if how not in ("in", "move one inside") else ["city", "gradePoints", "notes"])


def test_moving_within_what_a_label_covers_is_for_editors(s):
    s.load(("pay.csv", PAY))
    editor = s.member("ed@example.com", "editor")
    top = _folder(s, "Staff")
    inner = _folder(s, "Pay", top)
    _move(s, "pay.csv", top)
    s.label((), folders=[top])
    _move(s, "pay.csv", inner, client=editor)
    _folder(s, "Salaries", top, inner, client=editor)
    s.call("DELETE", f"folders/{inner}", client=editor)
    assert _at(s, "pay.csv") == top and _hidden(s, editor) == ["city", "gradePoints", "notes"]


def test_a_folder_takes_its_own_label_with_it(s):
    s.load(("pay.csv", PAY))
    editor, top = s.member("ed@example.com", "editor"), _folder(s, "Staff")
    inner = _folder(s, "Pay", top)
    _move(s, "pay.csv", inner)
    s.label((), folders=[top, inner])
    _folder(s, "Pay", None, inner, client=editor)  # the label covers the same as before
    assert _hidden(s, editor) == ["city", "gradePoints", "notes"]
    s.label((), folders=[top], name="Other")
    _folder(s, "Pay", top, inner, 403, editor)


def test_the_files_of_a_folder_are_found_before_the_limit(s, monkeypatch):
    s.load(("Pay.csv", PAY), ("new.csv", OTHER))
    top = _folder(s, "Staff")
    inner = _folder(s, "Pay", top)
    _move(s, "Pay.csv", inner)
    assert {f["name"]: f["files"] for f in s.get("folders")["items"]} == {"Staff": 0, "Pay": 1}
    real = folders.files_in
    monkeypatch.setattr(folders, "files_in", lambda conn, ws, fid, most: real(conn, ws, fid, 1))
    assert [f["filename"] for f in s.get(f"files?folder_id={top}")["items"]] == ["Pay.csv"]
    assert s.get(f"files?folder_id={_folder(s, 'Empty')}")["items"] == []
    s.call("GET", "files?folder_id=fdr_none", status=404)
    s.call("DELETE", f"files/{s.fid('Pay.csv')}")
    assert not any(f["files"] for f in s.get("folders")["items"])


def _meanwhile(s, first, then):
    """``then`` starts while the transaction of ``first`` is open, and has to wait for its end."""
    done, went = [], []

    def later():
        try:
            with s.dg.rt.engine.begin() as conn:
                then(conn)
        except (PermissionError, ValueError, LookupError) as exc:
            went.append(exc)
        done.append(1)
    t = threading.Thread(target=later)
    with s.dg.rt.engine.begin() as conn:
        first(conn)
        t.start()
        t.join(1)
        assert not done
    t.join(20)
    assert done
    return went


def test_two_moves_at_once_make_no_circle(s):
    a, b = _folder(s, "A"), _folder(s, "B")
    went = _meanwhile(s, lambda c: (folders.in_turn(c, s.ws), folders.save(c, s.ws, a, "A", b, s.me, "owner")),
                      lambda c: folders.save(c, s.ws, b, "B", a, s.me, "owner"))
    assert "inside itself" in str(went[0]) and [f["parent_id"] for f in s.get("folders")["items"]] == [b, None]


def test_a_file_that_is_taken_out_waits_for_a_label_that_is_being_saved(s):
    s.load(("pay.csv", PAY))
    fid = _folder(s, "Staff")
    _move(s, "pay.csv", fid)
    went = _meanwhile(s, lambda c: labels.save(c, s.ws, None, "Payroll", [], [], [], s.me, in_folders=[fid]),
                      lambda c: folders.put(c, s.ws, ["pay.csv"], None, s.me, "editor"))
    assert isinstance(went[0], PermissionError) and _at(s, "pay.csv") == fid


def test_a_name_that_came_from_a_value_goes_with_the_move(s):
    """Like a label that is saved, a move does not leave a covered value behind as the name of a record."""
    s.load(("desk.csv", b"desk_id,label,grade\nK1,,7290215\n"))
    fid = _folder(s, "Staff")
    s.label((), folders=[fid])
    _move(s, "desk.csv", fid)
    assert _tells(s, s.viewer) == []


def test_nobody_reaches_into_another_workspace(s):
    mine = _folder(s, "Staff")
    there = s.c.post("/api/dg/workspaces", json={"name": "Other"}, headers=H).json()["id"]
    url = f"/api/dg/workspaces/{there}"
    for body in ({"id": mine, "name": "X"}, {"name": "X", "parent_id": mine}):
        assert s.c.put(f"{url}/folders", json=body, headers=H).status_code == 404
    assert s.c.delete(f"{url}/folders/{mine}", headers=H).status_code == 404
    assert s.c.post(f"{url}/folders/files", json={"files": [s.fid("orders.csv")], "folder_id": None}, headers=H).status_code == 404
    assert s.c.put(f"{url}/labels", json={"name": "L", "folders": [mine]}, headers=H).status_code == 404
    with s.dg.rt.engine.connect() as conn:
        assert conn.execute(sa.select(T.folders.c.name)).scalars().all() == ["Staff"]

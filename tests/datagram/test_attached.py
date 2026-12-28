"""Files attached to a record: who can add, open and delete one, and that a number alone opens nothing."""
from __future__ import annotations

import hashlib

import pytest
import sqlalchemy as sa

from dragdata.datagram import attached
from dragdata.datagram import db as T
from dragdata.datagram.storage import StorageError

from .conftest import H
from .test_actions import Client, _mcp
from .test_combine import hide

PDF = b"%PDF-1.7 signed\x00\xff"


@pytest.fixture
def w(dg):
    c = Client(dg)
    c.t = c.call("PUT", "ontology/types", {"name": "Deal", "key": "deal_id", "title": "label", "properties": [
        {"name": "label"}, {"name": "contract", "type": "file"}, {"name": "photo", "type": "file"}, {"name": "city"}]})["id"]
    dg.upload(c.ws, [("deals.csv", b"deal_id,label,city\nD1,Asha,Pune\nD2,Ravi,Goa\n")])
    c.d = {o["key"].upper(): o["id"] for o in c.get("objects?size=100")["items"] if o["type_id"] == c.t}
    c.url = f"/api/dg/workspaces/{c.ws}/objects"

    def attach(key="D1", prop="contract", name="contract.pdf", body=PDF, status=200, client=None):
        r = (client or c.c).post(f"{c.url}/{c.d.get(key, key)}/attachments", params={"property": prop, "filename": name}, content=body, headers=H)
        assert r.status_code == status, r.text
        return r.json()
    c.attach = attach
    c.now = lambda key="D1": c.get(f"objects/{c.d[key]}")["object"]["properties"]
    return c


def _open(c, aid, key="D1", status=200, client=None):
    r = (client or c.c).get(f"{c.url}/{c.d.get(key, key)}/attachments/{aid}")
    assert r.status_code == status, r.text
    return (client or c.c).get(r.json()["url"]) if status == 200 else r.json()["detail"]


def _set(c, value, prop="contract", key="D1", status=200):
    return c.call("POST", f"objects/{c.d[key]}/properties", {"property": prop, "value": value}, status)


def _kept(c):
    root = c.dg.rt.store.root
    return sorted(str(p.relative_to(root)) for p in (root / "ws" / c.ws / "attached").rglob("*") if p.is_file())


@pytest.mark.parametrize("given, name", [
    ("a.pdf", "a.pdf"), ("C:\\x\\a b.pdf", "a b.pdf"), ("../../etc/passwd", "passwd"), ("करार 1.pdf", "करार 1.pdf"), ("x [at_1234].pdf", "x _at_1234_.pdf"),
    ("a\r\nb.pdf", "a_b.pdf"), ("invoice\u202efdp.exe", "invoice_fdp.exe"), ("", "file"), ("/", "file")])
def test_a_name(given, name):
    assert attached.clean_name(given) == name
    assert attached.number(attached.value(name, "at_12ab34")) == "at_12ab34"


@pytest.mark.parametrize("v", [None, "", "contract.pdf", " [at_1234]", 5, ["a [at_1234]"], "a [at_1234] b", "a [AT_1234]"])
def test_what_names_no_file(v):
    assert attached.number(v) is None


def test_a_file_is_kept_opened_and_undone(w):
    at = w.attach(name="करार.pdf")
    assert w.now()["contract"] == at["value"] == f"करार.pdf [{at['id']}]"
    got = _open(w, at["id"])
    assert got.content == PDF and got.headers["content-disposition"].startswith("attachment")
    second = w.attach(name="new.pdf", body=b"2")
    items = w.get(f"objects/{w.d['D1']}/attachments")["items"]
    assert [(i["filename"], i["current"]) for i in items] == [("new.pdf", True), ("करार.pdf", False)] and "storage_key" not in items[0]
    assert _open(w, at["id"]).content == PDF  # an earlier one stays
    w.call("POST", f"action-runs/{second['run_id']}/undo")
    assert w.now()["contract"] == at["value"]
    assert w.get("objects?q=new.pdf")["total"] == 0


def test_nothing_in_it_becomes_data(w):
    before = w.dg.count(T.objects), w.dg.count(T.records), w.dg.count(T.files)
    w.attach(name="customers.csv", body=b"customer_id,name\nC99,New\n")
    assert (w.dg.count(T.objects), w.dg.count(T.records), w.dg.count(T.files)) == before


def test_only_attaching_names_a_file(w):
    at = w.attach()
    for value, prop, key in (("other.pdf", "contract", "D1"), (at["value"], "contract", "D2"), (at["value"], "photo", "D1")):
        assert "Attach one" in _set(w, value, prop, key, 422)["detail"]
    _set(w, None)
    assert w.now().get("contract") is None
    _set(w, at["value"])  # back again
    assert w.now()["contract"] == at["value"]
    task, err = _mcp(w)("datagram_propose_change", title="x", change="set_property", object_id=w.d["D2"], property="contract", value=at["value"], rationale="Copied from the other deal.")
    if not err:
        assert w.c.post(f"/api/dg/workspaces/{w.ws}/reviews/{task['task_id']}/resolve", json={"decision": "approve"}, headers=H).status_code == 422
    assert w.now("D2").get("contract") is None


def test_a_number_copied_by_a_file_or_into_a_text_opens_nothing(w):
    at = w.attach()
    _set(w, at["value"], "city", "D2")
    w.dg.upload(w.ws, [("copies.csv", f"deal_id,contract\nD2,{at['value']}\n".encode())])
    assert w.now("D2")["contract"] == w.now("D2")["city"] == at["value"]
    _open(w, at["id"], "D2", 404)
    assert w.get(f"objects/{w.d['D2']}/attachments")["items"] == []
    other = w.dg.workspace("Other")
    assert w.c.get(f"/api/dg/workspaces/{other}/objects/{w.d['D1']}/attachments/{at['id']}").status_code == 404


def test_what_is_refused(w):
    assert "does not hold a file" in w.attach(prop="city", status=422)["detail"]
    assert "does not hold a file" in w.attach(prop="nope", status=422)["detail"]
    assert "empty" in w.attach(body=b"", status=422)["detail"]
    w.attach(key="obj_none", status=404)
    viewer = w.member("v@example.com", "viewer")
    w.attach(client=viewer, status=403)
    at = w.attach()
    assert _open(w, at["id"], client=viewer).content == PDF
    assert viewer.delete(f"{w.url}/{w.d['D1']}/attachments/{at['id']}", headers=H).status_code == 403
    assert len(_kept(w)) == 1


def test_size_and_storage(w, monkeypatch):
    monkeypatch.setattr(attached, "MAX_BYTES", 1024 * 1024)
    assert "up to 1 MB" in w.attach(body=b"x" * (1024 * 1024 + 1), status=413)["detail"]
    used = w.get("overview")["storage_bytes"]
    w.attach(body=b"x" * 100)
    assert w.get("overview")["storage_bytes"] == used + 100
    with w.dg.rt.engine.connect() as conn:
        with pytest.raises(attached.AttachError):
            attached.room(conn, w.ws, 11, used + 110)
        attached.room(conn, w.ws, 10, used + 110)


def test_a_file_that_cannot_be_recorded_is_not_left_behind(w, monkeypatch):
    def fails(*a, **k):
        raise RuntimeError("no")
    monkeypatch.setattr(attached, "put_on", fails)
    with pytest.raises(RuntimeError):
        w.attach()
    assert _kept(w) == [] and w.now().get("contract") is None


def test_deleting_for_good(w, monkeypatch):
    at = w.attach()
    path = f"objects/{w.d['D1']}/attachments/{at['id']}"
    assert "still has" in w.call("DELETE", path, status=409)["detail"]
    _set(w, None)

    def down(key):
        raise StorageError("down")
    with monkeypatch.context() as m:
        m.setattr(w.dg.rt.store, "delete", down)
        w.call("DELETE", path, status=502)
    assert _open(w, at["id"]).content == PDF
    w.call("DELETE", path)
    assert _kept(w) == [] and "deleted for good" in _open(w, at["id"], status=410)
    w.call("DELETE", path, status=410)


def test_who_sees_it(w):
    at, photo = w.attach(), w.attach(prop="photo", name="p.jpg")
    hide(w, "Deal", "contract")
    viewer = w.member("v@example.com", "viewer")
    assert [i["property"] for i in w.get(f"objects/{w.d['D1']}/attachments", viewer)["items"]] == ["photo"]
    _open(w, at["id"], status=404, client=viewer)
    assert _open(w, photo["id"], client=viewer).content == PDF
    editor = w.member("e@example.com", "editor")
    w.attach(client=editor, status=403)


def test_a_limited_member_opens_what_the_record_has_now(w):
    old, new = w.attach(), w.attach(name="new.pdf")
    other = w.attach("D2")
    viewer = w.member("s@example.com", "viewer")
    uid = next(m["id"] for m in w.get("members")["items"] if m["email"] == "s@example.com")
    w.call("PUT", f"members/{uid}/limit", {"sees": [{"object_type_id": w.t, "property": "city", "values": ["Pune"]}], "measures": []})
    assert _open(w, new["id"], client=viewer).content == PDF
    _open(w, old["id"], status=404, client=viewer)
    _picture(w, new["id"], status=415, client=viewer)  # no picture, and the one before it is not there at all
    _picture(w, old["id"], status=404, client=viewer)
    _open(w, other["id"], "D2", 404, client=viewer)


def test_content_that_a_label_covers_closes_what_nobody_read(w):
    at = w.attach()
    w.call("PUT", "labels", {"name": "Personal", "kinds": ["email"], "groups": [], "properties": []})
    viewer = w.member("v@example.com", "viewer")
    _open(w, at["id"], status=403, client=viewer)
    assert _open(w, at["id"]).content == PDF


def test_a_rename_and_a_merge_keep_it(w):
    at = w.attach()
    w.call("POST", f"ontology/types/{w.t}/rename-property", {"property": "contract", "to": "agreement"})
    assert _open(w, at["id"]).content == PDF
    w.call("POST", f"objects/{w.d['D2']}/merge", {"other_id": w.d["D1"]})
    assert _open(w, at["id"], "D2").content == PDF
    assert w.now("D2")["agreement"] == at["value"]


def test_a_file_never_identifies_or_names_a_record(w):
    for body in ({"key": "scan", "properties": [{"name": "scan", "type": "file"}]},
                 {"key": "code", "title": "scan", "properties": [{"name": "scan", "type": "file"}]}):
        w.call("PUT", "ontology/types", {"name": "Paper", **body}, 422)
    w.call("PUT", f"ontology/types/{w.t}/properties", {"name": "deal_id", "type": "file"}, 422)
    w.call("PUT", f"ontology/types/{w.t}/properties", {"name": "name", "type": "file"}, 422)
    w.call("PATCH", f"ontology/types/{w.t}", {"title_property": "contract"}, 422)


def test_a_file_with_data_says_so_when_it_fills_one(w):
    w.dg.upload(w.ws, [("more.csv", b"deal_id,contract\nD2,paper.pdf\n")])
    assert w.now("D2")["contract"] == "paper.pdf"
    with w.dg.rt.engine.connect() as conn:
        assert "attached files" in str(conn.execute(sa.select(T.datasets.c.quality).where(T.datasets.c.workspace_id == w.ws)).all())


def test_deleting_the_workspace_deletes_its_files(w):
    w.attach()
    assert len(_kept(w)) == 1
    assert w.c.delete(f"/api/dg/workspaces/{w.ws}", headers=H).status_code == 200
    assert _kept(w) == [] and w.dg.count(T.attached_files) == 0


def test_a_deleted_workspace_is_gone_only_once_its_files_are(w, monkeypatch):
    w.attach()
    store, engine = w.dg.rt.store, w.dg.rt.engine
    files = w.dg.count(T.files, workspace_id=w.ws) + 1
    with monkeypatch.context() as m:
        m.setattr(store, "delete", lambda key: (_ for _ in ()).throw(StorageError("down")))
        said = w.c.delete(f"/api/dg/workspaces/{w.ws}", headers=H).json()
        assert said["files_left"] == files and attached.erase_workspaces(engine, store) == files
    w.call("GET", "overview", status=404)
    assert len(_kept(w)) == 1 and w.dg.count(T.attached_files) == 1
    assert attached.erase_workspaces(engine, store) == 0
    assert _kept(w) == [] and w.dg.count(T.workspaces, id=w.ws) == 0


def test_a_file_that_the_storage_refuses_is_forgotten(w, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(w.dg.rt.store, "write", lambda *a: (_ for _ in ()).throw(StorageError("down")))
        w.attach(status=502)
    attached.clear_away(w.dg.rt.engine, w.dg.rt.store)
    with w.dg.rt.engine.connect() as conn:
        assert attached.used(conn, w.ws) == 0
    assert w.now().get("contract") is None


def test_an_upload_with_data_fits_when_it_is_finished_too(w, monkeypatch):
    body = b"deal_id,label\nD9,Zoya\n"
    meta = {"filename": "more.csv", "size": len(body), "sha256": hashlib.sha256(body).hexdigest()}
    item = w.call("POST", "uploads", {"files": [meta]})["items"][0]
    w.c.put(item["upload"]["url"], content=body)
    w.attach()
    with monkeypatch.context() as m:
        m.setattr(attached, "stored", lambda *a: 10 ** 15)
        assert "full" in w.call("POST", f"files/{item['file_id']}/finalize", {}, 409)["detail"]
    f = next(f for f in w.get("files")["items"] if f["id"] == item["file_id"])
    assert f["status"] == "FAILED" and "full" in f["error"]
    root = w.dg.rt.store.root
    assert not [p for p in root.rglob("more.csv") if p.is_file()]


PNG = b"\x89PNG\r\n\x1a\n made up"


@pytest.mark.parametrize("body, kind", [(PNG, "image/png"), (b"\xff\xd8\xff\xe0 x", "image/jpeg"), (b"GIF89a x", "image/gif"), (b"RIFF\x00\x00\x00\x00WEBPVP8 ", "image/webp"),
                                        (b"<svg xmlns='http://www.w3.org/2000/svg'><script>1</script></svg>", None), (b"<html>", None), (PDF, None), (b"RIFF\x00\x00\x00\x00WAVE", None), (b"", None)])
def test_what_is_a_picture(body, kind):
    assert attached.picture(body) == kind


def _picture(c, aid, key="D1", status=200, client=None):
    r = (client or c.c).get(f"{c.url}/{c.d[key]}/attachments/{aid}/picture")
    assert r.status_code == status, r.text
    return r


def test_a_picture_is_shown_on_the_record(w, monkeypatch):
    aid = attached.number(w.attach(prop="photo", name="site.png", body=PNG)["value"])
    r = _picture(w, aid)
    assert r.content == PNG and r.headers["content-type"] == "image/png" and "sandbox" in r.headers["content-security-policy"]
    assert "no-store" in r.headers["cache-control"]
    _picture(w, aid, key="D2", status=404)
    assert _picture(w, attached.number(w.attach(name="page.png", body=b"<html><script>1</script>")["value"]), status=415).headers["content-type"] == "application/json"
    assert any(e["action"] == "object.file_shown" for e in w.get("audit")["items"])
    monkeypatch.setattr(attached, "MAX_SHOWN", 5)
    _picture(w, aid, status=413)


def test_a_picture_is_closed_to_whom_the_file_is(w):
    aid = attached.number(w.attach(prop="photo", name="site.png", body=PNG)["value"])
    viewer = w.member("v@example.com", "viewer")
    _picture(w, aid, client=viewer)
    hide(w, "Deal", "photo")
    _picture(w, aid, status=404, client=viewer)
    _picture(w, aid)

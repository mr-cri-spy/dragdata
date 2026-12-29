"""Files attached to a record, read by programs and by web pages of a customer's own."""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T
from dragdata.datagram.storage import StorageError

from . import test_attached as attached_to
from . import test_library as lib_tests
from .test_agent_access import _token
from .test_attached import PDF, _set
from .test_combine import hide
from .test_library import _api, _compiles, _file, _load, _needs
from .test_oauth import BASE
from .test_own_pages import BACK, SITE, _in

address = lib_tests.address


@pytest.fixture
def w(dg_with):
    return attached_to.w.__wrapped__(dg_with(public_url=BASE))


def _get(w, token, aid, status=200, key="D1", type_id=None, **headers):
    return _api(w, token, f"objects/{type_id or w.t}/{w.d.get(key, key)}/files/{aid}", status=status, **headers)


def test_a_program_reads_the_file_that_the_record_has_now(w):
    token = _token(w)["token"]
    old, new = w.attach(), w.attach(name="new.pdf", body=b"2")
    photo = w.attach("D2", "photo", "p.png", b"3")
    got = _get(w, token, new["id"])
    assert got.content == b"2" and got.headers["content-type"] == "application/octet-stream"
    assert (got.headers["content-disposition"], got.headers["x-content-type-options"], got.headers["cache-control"]) == ("attachment", "nosniff", "private, no-store")
    _get(w, token, old["id"], 404)  # an earlier one is for the people who work in DataGram
    _get(w, token, photo["id"], 404)  # of another record
    _get(w, token, photo["id"], key="D2")
    _get(w, token, new["id"], 404, type_id="ot_none")
    _get(w, token, new["id"], 404, key="ob_none")
    _get(w, None, new["id"], 401)
    with w.dg.rt.engine.connect() as conn:
        seen = [(r.actor_id, r.target, r.detail) for r in conn.execute(sa.select(T.audit_events).where(T.audit_events.c.action == "object.file_downloaded").order_by(T.audit_events.c.id))]
    assert seen == [(None, w.d["D1"], {"property": "contract", "attachment": new["id"], "through": "Claude"}),
                    (None, w.d["D2"], {"property": "photo", "attachment": photo["id"], "through": "Claude"})]
    _set(w, None)
    _get(w, token, new["id"], 404)


def test_text_that_names_the_file_of_another_record_opens_nothing(w):
    at, token = w.attach(), _token(w)["token"]
    w.dg.upload(w.ws, [("more.csv", f"deal_id,contract,city\nD2,{at['value']},{at['value']}\n".encode())])
    _get(w, token, at["id"], 404, key="D2")


def test_what_is_closed_to_a_program_has_no_files_either(w):
    at, token = w.attach(), _token(w)["token"]
    other = w.call("PUT", "ontology/types", {"name": "Other", "key": "code", "properties": [{"name": "code"}]})["id"]
    few = w.call("POST", "agent-tokens", {"name": "Few", "scopes": ["read"], "only": {"types": [other]}})["token"]
    _get(w, few, at["id"], 403)
    hide(w, "Deal", "contract")
    _get(w, token, at["id"], 404)
    hide(w, "Deal", "contract", "viewer")
    _get(w, token, at["id"])
    w.call("PUT", "labels", {"name": "Personal", "kinds": ["email"], "groups": [], "properties": []})
    assert "label" in _get(w, token, at["id"], 403).json()["detail"]


def test_a_store_that_does_not_answer(w, monkeypatch):
    at, token = w.attach(), _token(w)["token"]

    def fails(*_):
        raise StorageError("secret-host refused")
    monkeypatch.setattr(w.dg.rt.store, "read", fails)
    assert "secret" not in _get(w, token, at["id"], 502).text


def _page(w):
    w.page = w.call("POST", "web-pages", {"name": "Deals", "returns": [BACK], "only": {"types": [w.t], "actions": [], "functions": [], "metrics": []}})["id"]


def test_a_web_page_opens_what_its_visitor_may_see(w):
    _page(w)
    mine, other = w.attach(), w.attach("D2")
    viewer = w.member("s@example.com", "viewer")
    uid = next(m["id"] for m in w.get("members")["items"] if m["email"] == "s@example.com")
    w.call("PUT", f"members/{uid}/limit", {"sees": [{"object_type_id": w.t, "property": "city", "values": ["Pune"]}], "measures": []})
    token = _in(w, viewer)
    got = _get(w, token, mine["id"], origin=SITE)
    assert got.content == PDF and got.headers["access-control-allow-origin"] == SITE
    _get(w, token, other["id"], 404, key="D2", origin=SITE)
    with w.dg.rt.engine.connect() as conn:
        r = conn.execute(sa.select(T.audit_events).where(T.audit_events.c.action == "object.file_downloaded")).one()
    assert (r.actor_id, r.detail["through"]) == (uid, "Deals")
    hide(w, "Deal", "contract")
    _get(w, token, mine["id"], 404, origin=SITE)
    owner = _in(w)
    assert _get(w, owner, mine["id"], origin=SITE).content == PDF


def test_the_python_library_reads_a_file(w, tmp_path, address):
    w.attach(name="करार [1].pdf")
    lib = _load(_file(w), tmp_path)
    dg = lib.DataGram(_token(w)["token"], address)
    deal = dg.objects(lib.Deal).get("D1")
    assert deal.contract.name.startswith("करार") and deal.contract.read() == PDF and deal.photo is None
    assert dg.objects(lib.Deal).where(lib.Deal.props.contract.is_set()).count() == 1
    held = deal.contract
    w.attach(name="new.pdf", body=b"2")
    with pytest.raises(lib.DataGramError, match="no such file"):
        held.read()
    w.dg.upload(w.ws, [("more.csv", b"deal_id,contract\nD2,paper.pdf\n")])
    paper = dg.objects(lib.Deal).get("D2").contract
    assert (paper.name, paper.file_id) == ("paper.pdf", None)
    with pytest.raises(lib.DataGramError, match="only a name"):
        paper.read()


APP = """
import { DataGram, Deal, type AttachedFile } from "./datagram_client.ts";
const dg = new DataGram({ token: process.env.TOKEN ?? "", url: process.env.ADDRESS ?? "" });
const deal = await dg.objects(Deal).get("D1");
const file: AttachedFile | null = deal?.contract ?? null;
if (!file) throw new Error("no file");
const body: Blob = await dg.read(file);
const wrong = await dg.read({ ...file, fileId: "at_none" }).catch((e: unknown) => String(e));
// @ts-expect-error a file is not text
const text: string = file;
console.log(JSON.stringify({ name: file.name, size: body.size, bytes: [...new Uint8Array(await body.arrayBuffer())], none: deal?.photo, wrong, text: typeof text }));
"""


def test_the_typescript_library_reads_a_file(w, tmp_path, address):
    w.attach()
    (tmp_path / "datagram_client.ts").write_text(_file(w, "typescript"))
    (tmp_path / "app.ts").write_text(APP)
    (tmp_path / "package.json").write_text('{"type": "module"}')
    _compiles(tmp_path)
    node = shutil.which("node")
    version = subprocess.run([node, "-p", "process.versions.node"], capture_output=True, text=True).stdout.split(".") if node else ["0", "0"]
    _needs((int(version[0]), int(version[1])) >= (22, 6), "Node 22.6 or later")
    r = subprocess.run([node, "--experimental-strip-types", "--no-warnings", "app.ts"], cwd=tmp_path, capture_output=True, text=True, timeout=120,
                       env={"PATH": os.environ["PATH"], "TOKEN": _token(w)["token"], "ADDRESS": address})
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert (out["name"], out["size"], bytes(out["bytes"]), out["none"]) == ("contract.pdf", len(PDF), PDF, None) and "no such file" in out["wrong"]

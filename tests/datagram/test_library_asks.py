"""Programs that give a file to an action, and that ask for several actions at once."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
from datetime import timedelta

import pytest
import sqlalchemy as sa
from fastapi import Response
from fastapi.testclient import TestClient

from dragdata.datagram import attached, programs
from dragdata.datagram import db as T
from dragdata.datagram.storage import StorageError

from . import test_attached as attached_to
from . import test_library as lib_tests
from .test_agent_access import _token
from .test_attached import PDF, _kept
from .test_combine import hide
from .test_library import _api, _compiles, _file, _load, _needs
from .test_library_java import _compile, _run
from .test_oauth import BASE
from .test_own_pages import BACK, SITE, _in

address_of = lib_tests.address.__wrapped__
WHY = "The buyer signed today"


@pytest.fixture
def w(dg_with):
    w = attached_to.w.__wrapped__(dg_with(public_url=BASE))
    w.call("PUT", "action-types", {"name": "sign", "title": "Sign the deal", "object_type_id": w.t, "requires_approval": False, "parameters": [
        {"name": "contract", "type": "file"}, {"name": "photo", "type": "file", "required": False}],
        "edits": [{"op": "set_property", "property": p, "parameter": p} for p in ("contract", "photo")]})
    w.call("PUT", "action-types", {"name": "scan", "title": "Keep the scans", "object_type_id": w.t, "requires_approval": False, "parameters": [
        {"name": "scans", "type": "file", "several": True}], "edits": [{"op": "set_property", "property": "scans", "parameter": "scans"}]})
    w.call("PUT", "action-types", {"name": "move", "title": "Move the deal", "object_type_id": w.t, "requires_approval": False, "parameters": [{"name": "city"}],
                                   "edits": [{"op": "set_property", "property": "city", "parameter": "city"}],
                                   "checks": [{"parameter": "city", "op": "ne", "value": "Nowhere", "message": "That is no city"}]})
    return w


def _writer(w, **more):
    return _token(w, "read", "propose", **more)["token"]


def _send(w, token, action="sign", name="contract.pdf", body=PDF, status=200, **headers):
    r = TestClient(w.dg.app).post(f"/api/dg/v1/actions/{action}/files", params={"filename": name}, content=body, headers={"authorization": f"Bearer {token}", **headers})
    assert r.status_code == status, r.text
    return r.json() if status == 200 else r.json()["detail"]


def _ask(w, token, action="sign", key="D1", status=200, headers=None, more=None, **parameters):
    return _api(w, token, f"actions/{action}", {"object_id": w.d[key], "parameters": parameters, "why": WHY, **(more or {})}, status, **(headers or {})).json()


def _one(w, action="move", key="D1", **parameters):
    return {"action": action, "object_id": w.d[key], "parameters": parameters, "why": WHY}


def _batch(w, token, *asks, status=200, **more):
    return _api(w, token, "batch", {"asks": list(asks), **more}, status).json()


def _runs(w):
    return w.dg.count(T.action_runs)


def _decide(w, decision, n=1):
    items = [i for i in w.get("reviews")["items"] if i["kind"] == "action_run"]
    assert len(items) == n
    for i in items:
        w.call("POST", f"reviews/{i['id']}/resolve", {"decision": decision})


# --------------------------------------------------------------------------- a file
def test_a_file_that_a_program_sent_is_attached_once_it_is_approved(w):
    token = _writer(w)
    got = _send(w, token, name="करार.pdf")
    assert (got["filename"], got["size_bytes"]) == ("करार.pdf", len(PDF)) and got["value"].startswith("करार.pdf [at_")
    assert _ask(w, token, contract=got["value"], more={"check_only": True})["status"] == "possible"
    assert _ask(w, token, contract=got["value"])["status"] == "waiting" and w.now().get("contract") is None
    _decide(w, "approve")
    assert w.now()["contract"] == got["value"]
    assert _api(w, token, f"objects/{w.t}/{w.d['D1']}/files/{attached.number(got['value'])}").content == PDF
    assert _ask(w, token, contract=got["value"], key="D2", status=409)["detail"]  # it belongs to the first record
    with w.dg.rt.engine.connect() as conn:
        r = conn.execute(sa.select(T.audit_events).where(T.audit_events.c.action == "action.file_uploaded")).one()
    assert (r.actor_id, r.detail) == (None, {"action": "sign", "through": "Claude"})


def test_a_refused_run_deletes_its_file(w):
    token = _writer(w)
    _ask(w, token, contract=_send(w, token)["value"])
    _decide(w, "reject")
    attached.clear_away(w.dg.rt.engine, w.dg.rt.store, w.ws)
    assert _kept(w) == [] and w.now().get("contract") is None


def test_only_who_sent_a_file_can_use_it(w):
    one, other = _writer(w, name="One"), _writer(w, name="Other")
    value = _send(w, one)["value"]
    _ask(w, other, contract=value, status=409)
    _ask(w, one, contract="contract.pdf [at_none]", status=409)
    w.call("POST", "action-types/sign/runs", {"object_id": w.d["D1"], "parameters": {"contract": value}}, 409)
    assert _runs(w) == 0
    _ask(w, one, contract=value)


def test_what_cannot_be_sent(w, monkeypatch):
    token = _writer(w)
    assert "can only read" in _send(w, _token(w)["token"], status=403)
    assert "no action named" in _send(w, token, "none", status=404)
    assert "takes no file" in _send(w, token, "move", status=422)
    assert "empty" in _send(w, token, body=b"", status=422)
    _send(w, "dgat_wrong", status=401)
    few = w.call("POST", "agent-tokens", {"name": "Few", "scopes": ["read", "propose"], "only": {"types": [w.t], "actions": ["move"]}})["token"]
    _send(w, few, status=403)
    monkeypatch.setattr(attached, "MAX_BYTES", 1024 * 1024)
    assert "up to 1 MB" in _send(w, token, body=b"x" * (1024 * 1024 + 1), status=413)
    monkeypatch.setattr(programs, "MAX_FILES", 1)
    _send(w, token)
    assert "wait for an action already" in _send(w, token, status=409)
    assert len(_kept(w)) == 1


def test_a_storage_that_does_not_answer_keeps_nothing(w, monkeypatch):
    def fails(*_):
        raise StorageError("secret-host refused")
    token = _writer(w)
    with monkeypatch.context() as m:
        m.setattr(w.dg.rt.store, "write", fails)
        assert "secret" not in _send(w, token, status=502)
    with w.dg.rt.engine.connect() as conn:
        assert attached.waiting(conn, w.ws, "agent:Claude") == 0


def test_a_file_that_no_action_took_goes_after_a_day(w):
    token = _writer(w)
    value = _send(w, token)["value"]
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.attached_files.update().values(created_at=T.now() - attached.WAITS - timedelta(minutes=1)))
    _send(w, token, name="new.pdf")  # which clears away first
    assert len(_kept(w)) == 1
    _ask(w, token, contract=value, status=409)


def test_a_member_on_a_page_gives_a_file(w):
    w.page = w.call("POST", "web-pages", {"name": "Deals", "returns": [BACK], "only": {"types": [w.t], "actions": ["sign"], "functions": [], "metrics": []}})["id"]
    editor, viewer = w.member("e@example.com", "editor"), w.member("v@example.com", "viewer")
    token = _in(w, editor)
    value = _send(w, token, origin=SITE)["value"]
    assert _ask(w, token, contract=value, headers={"origin": SITE})["status"] == "applied" and w.now()["contract"] == value
    _send(w, token, "move", status=403, origin=SITE)  # the page has not chosen it
    _send(w, _in(w, viewer), status=403, origin=SITE)
    hide(w, "Deal", "contract")
    assert _ask(w, token, contract=_send(w, token, origin=SITE)["value"], headers={"origin": SITE}, status=403)["detail"]


# --------------------------------------------------------------------------- several at once
def test_all_are_asked_for_or_none(w):
    token = _writer(w)
    said = _batch(w, token, _one(w, city="Surat"), _one(w, key="D2", city="Nowhere"), status=409)["detail"]
    assert said.startswith("Nothing was asked for, because of number 2, move: ") and "no city" in said and _runs(w) == 0
    _decide(w, "approve", 0)
    assert [r["status"] for r in _batch(w, token, _one(w, city="Surat"), _one(w, key="D2", city="Agra"), check_only=True)["runs"]] == ["possible"] * 2 and _runs(w) == 0
    runs = _batch(w, token, _one(w, city="Surat"), _one(w, key="D2", city="Agra"))["runs"]
    assert [(r["action"], r["status"], r["object_id"]) for r in runs] == [("move", "waiting", w.d["D1"]), ("move", "waiting", w.d["D2"])]
    _decide(w, "approve", 2)
    assert (w.now("D1")["city"], w.now("D2")["city"]) == ("Surat", "Agra")


def test_the_same_batch_again_asks_for_nothing_new(w):
    token = _writer(w)
    asks = [{**_one(w, city="Surat"), "key": "december-a"}, {**_one(w, key="D2", city="Agra"), "key": "december-b"}]
    assert _batch(w, token, *asks) == _batch(w, token, *asks) and _runs(w) == 2
    _batch(w, token, {**_one(w, city="Delhi"), "key": "december-c"}, {**_one(w, city="Kochi"), "key": "december-b"}, status=409)
    assert _runs(w) == 2


@pytest.mark.parametrize("asks", [[], [{"action": "move", "why": WHY}] * 21, [{"why": WHY}], [{"action": "move", "why": WHY, "check_only": True}]])
def test_what_a_batch_cannot_be(w, asks):
    _batch(w, _writer(w), *asks, status=422)


def test_a_batch_opens_nothing_more_than_one_action_does(w):
    assert "can only read" in _batch(w, _token(w)["token"], _one(w, city="Surat"), status=403)["detail"]
    few = w.call("POST", "agent-tokens", {"name": "Few", "scopes": ["read", "propose"], "only": {"types": [w.t], "actions": ["move"]}})["token"]
    value = _send(w, _writer(w))["value"]
    _batch(w, few, _one(w, city="Surat"), _one(w, "sign", contract=value), status=403)
    assert _runs(w) == 0
    _api(w, None, "batch", {"asks": [_one(w, city="Surat")]}, 401)


def test_a_batch_of_a_page_is_done_in_order(w):
    w.page = w.call("POST", "web-pages", {"name": "Deals", "returns": [BACK], "only": {"types": [w.t], "actions": ["move"], "functions": [], "metrics": []}})["id"]
    token = _in(w, w.member("e@example.com", "editor"))
    _batch(w, token, _one(w, city="Surat"), _one(w, city="Nowhere"), status=409)
    assert w.now()["city"] == "Pune" and _runs(w) == 0
    assert [r["status"] for r in _batch(w, token, _one(w, city="Surat"), _one(w, city="Agra"))["runs"]] == ["applied"] * 2
    assert w.now()["city"] == "Agra"


def test_two_batches_that_wait_for_each_other(w, monkeypatch):
    if w.dg.rt.engine.dialect.name != "postgresql":
        pytest.skip("SQLite lets one write at a time")
    w.page = w.call("POST", "web-pages", {"name": "Deals", "returns": [BACK], "only": {"types": [w.t], "actions": ["move"], "functions": [], "metrics": []}})["id"]
    token, meet, real, said = _in(w, w.member("e@example.com", "editor")), threading.Barrier(2), programs.ask, []

    def first_then_wait(conn, g, name, body, only_try):
        out = real(conn, g, name, body, only_try)
        if body.parameters["city"] == "Surat":
            meet.wait(20)
        return out
    monkeypatch.setattr(programs, "ask", first_then_wait)

    def send(one, other):
        r = TestClient(w.dg.app).post("/api/dg/v1/batch", json={"asks": [_one(w, key=one, city="Surat"), _one(w, key=other, city="Agra")]},
                                      headers={"authorization": f"Bearer {token}"})
        said.append((r.status_code, r.json()))
    both = [threading.Thread(target=send, args=a) for a in (("D1", "D2"), ("D2", "D1"))]
    for t in both:
        t.start()
    for t in both:
        t.join(60)
    said.sort(key=lambda s: s[0])
    assert [code for code, _ in said] == [200, 409] and "Send it again" in said[1][1]["detail"] and _runs(w) == 2


# --------------------------------------------------------------------------- the libraries
def _lose_one(w, path):
    """The next answer of this path is lost, after DataGram did what was asked."""
    app, lost = w.dg.app, []
    real = app.middleware_stack

    async def loses(scope, receive, send):
        if scope["type"] != "http" or not scope["path"].endswith(path) or lost:
            return await real(scope, receive, send)
        lost.append(1)

        async def nowhere(_):
            pass
        await real(scope, receive, nowhere)
        await Response(status_code=503)(scope, receive, send)
    app.middleware_stack = loses
    return lost


def test_the_python_library(w, tmp_path):
    lost = _lose_one(w, "/actions/sign")
    serve = address_of(w)
    at = next(serve)
    try:
        lib = _load(_file(w), tmp_path)
        dg = lib.DataGram(_writer(w), at)
        d1, d2 = (dg.objects(lib.Deal).get(k) for k in ("D1", "D2"))
        path = tmp_path / "करार.pdf"
        path.write_bytes(PDF)
        file = lib.NewFile.of(path)
        assert file.name == "करार.pdf" and "%PDF" not in repr(file)
        with pytest.raises(lib.DataGramError):
            dg.actions.sign(d1, contract=file, why=WHY, key="december-k")
        assert lost and _runs(w) == 1
        run = dg.actions.sign(d1, contract=file, why=WHY, key="december-k")  # the same one, with the file that it holds
        assert run.status == "waiting" and _runs(w) == 1 and len(_kept(w)) == 1 and not dg._files
        _decide(w, "approve")
        assert dg.objects(lib.Deal).get("D1").contract.read() == PDF
        with dg.together() as many:
            assert dg.actions.sign(d2, contract=file, photo=lib.NewFile("p.png", b"2"), why=WHY).status == "collected"
            dg.actions.move(d2, city="Agra", why=WHY)
        assert [(r.action, r.status) for r in many.runs] == [("sign", "waiting"), ("move", "waiting")] and _runs(w) == 3
        _decide(w, "approve", 2)
        now = dg.objects(lib.Deal).get("D2")
        assert (now.city, now.photo.read()) == ("Agra", b"2")
        with dg.together(check_only=True) as tried:
            dg.actions.move(d2, city="Surat", why=WHY)
        assert tried.runs[0].status == "possible" and _runs(w) == 3
        with pytest.raises(lib.DataGramError, match="number 2"):
            with dg.together():
                dg.actions.move(d1, city="Surat", why=WHY)
                dg.actions.move(d1, city="Nowhere", why=WHY)
        with pytest.raises(ZeroDivisionError):  # nothing is sent of a block that failed
            with dg.together():
                dg.actions.move(d1, city="Surat", why=WHY)
                1 / 0
        with pytest.raises(lib.DataGramError, match="inside another"):
            with dg.together():
                with dg.together():
                    pass
        with pytest.raises(lib.DataGramError, match="for all of them"):
            with dg.together():
                dg.actions.move(d1, city="Surat", why=WHY, check_only=True)
        with dg.together() as none:
            pass
        assert none.runs == [] and _runs(w) == 3
        assert dg.actions.move(d1, city="Surat", why=WHY).status == "waiting"  # no longer collected
        lost, scans = _lose_one(w, "/actions/scan"), [lib.NewFile("1.pdf", b"one"), lib.NewFile("2.pdf", b"two")]
        before = len(_kept(w))
        with pytest.raises(lib.DataGramError):
            dg.actions.scan(d1, scans=scans, why=WHY, key="scans-key")
        assert dg.actions.scan(d1, scans=scans, why=WHY, key="scans-key").status == "waiting" and len(_kept(w)) == before + 2
        assert lost and not dg._files and [type(x).__name__ for x in scans] == ["NewFile"] * 2
        _decide(w, "approve", 2)
        assert [(f.name, f.read()) for f in dg.objects(lib.Deal).get("D1").scans] == [("1.pdf", b"one"), ("2.pdf", b"two")]
    finally:
        next(serve, None)


APP = """
import { DataGram, Deal, NewFile, type Run } from "./datagram_client.ts";
const dg = new DataGram({ token: process.env.TOKEN ?? "", url: process.env.ADDRESS ?? "" });
const d1 = await dg.objects(Deal).get("D1"), d2 = await dg.objects(Deal).get("D2");
if (!d1 || !d2) throw new Error("no deals");
const why = "The buyer signed today", file = new NewFile("\\u0915.pdf", new Blob(["signed"]));
const lost = await dg.actions.sign(d1, { contract: file }, { why, key: "december-k" }).catch((e: unknown) => String(e));
const one = await dg.actions.sign(d1, { contract: file }, { why, key: "december-k" });
const runs: Run[] = await dg.together(() => {
  void dg.actions.sign(d2, { contract: file, photo: new NewFile("p.png", new Blob(["2"])) }, { why });
  void dg.actions.move(d2, { city: "Agra" }, { why });
});
const tried = await dg.together(() => { void dg.actions.move(d2, { city: "Surat" }, { why }); }, { checkOnly: true });
const wrong = await dg.together(() => { void dg.actions.move(d2, { city: "Nowhere" }, { why }); }).catch((e: unknown) => String(e));
const inside = await dg.together(() => { void dg.together(() => {}).catch(() => {}); });
const scans = [new NewFile("1.pdf", new Blob(["one"])), new NewFile("2.pdf", new Blob(["two"]))];
const scanned = await dg.actions.scan(d1, { scans }, { why });
// @ts-expect-error one file is not a list
const nor = () => dg.actions.scan(d1, { scans: file }, { why });
// @ts-expect-error a file is not text
const no = () => dg.actions.sign(d1, { contract: "contract.pdf" }, { why });
console.log(JSON.stringify({ lost, one: one.status, runs: runs.map((r) => [r.action, r.status]), tried: tried[0]?.status, wrong, inside: inside.length, no: typeof no, nor: typeof nor, scanned: scanned.status, scans: scans.every((x) => x instanceof NewFile) }));
"""


def test_the_typescript_library(w, tmp_path):
    _lose_one(w, "/actions/sign")
    serve = address_of(w)
    at = next(serve)
    try:
        (tmp_path / "datagram_client.ts").write_text(_file(w, "typescript"))
        (tmp_path / "app.ts").write_text(APP)
        (tmp_path / "package.json").write_text('{"type": "module"}')
        _compiles(tmp_path)
        node = shutil.which("node")
        version = subprocess.run([node, "-p", "process.versions.node"], capture_output=True, text=True).stdout.split(".") if node else ["0", "0"]
        _needs((int(version[0]), int(version[1])) >= (22, 6), "Node 22.6 or later")
        r = subprocess.run([node, "--experimental-strip-types", "--no-warnings", "app.ts"], cwd=tmp_path, capture_output=True, text=True, timeout=120,
                           env={"PATH": os.environ["PATH"], "TOKEN": _writer(w), "ADDRESS": at})
        assert r.returncode == 0, r.stderr
    finally:
        next(serve, None)
    out = json.loads(r.stdout)
    assert "503" in out.pop("lost") and "number 1, move" in out.pop("wrong")
    assert out == {"one": "waiting", "runs": [["sign", "waiting"], ["move", "waiting"]], "tried": "possible", "inside": 0, "no": "function", "nor": "function", "scanned": "waiting", "scans": True}
    assert _runs(w) == 4 and len(_kept(w)) == 5
    _decide(w, "approve", 4)
    assert [attached.named(v) for v in w.now("D1")["scans"]] == ["1.pdf", "2.pdf"]
    assert w.now("D1")["contract"].startswith("\u0915.pdf [") and w.now("D2")["city"] == "Agra"


JAVA = '''import datagram.DataGramClient.*;
import java.nio.file.Path;
import java.util.List;

public class App {
  static void say(String name, Object value) { System.out.println(name + " = " + value); }
  public static void main(String[] args) throws Exception {
    DataGram dg = new DataGram();
    String why = "The buyer signed today";
    Deal d1 = dg.objects(Deal.kind).get("D1").get(), d2 = dg.objects(Deal.kind).get("D2").get();
    NewFile file = NewFile.of(Path.of("contract.pdf"));
    var one = dg.actions.sign(d1).contract(file).key("december-k");
    try { one.ask(why); } catch (DataGramException exc) { say("lost", exc.status()); }
    say("one", one.ask(why).status());
    List<Run> runs = dg.together(why, dg.actions.sign(d2).contract(file).photo(new NewFile("p.png", new byte[] {50})), dg.actions.move(d2).city("Agra"));
    say("runs", runs.stream().map(Run::status).toList());
    say("tried", dg.checkTogether(why, dg.actions.move(d2).city("Surat")).get(0).status());
    try { dg.together(why, dg.actions.move(d2).city("Nowhere")); } catch (DataGramException exc) { say("wrong", exc.getMessage()); }
    say("none", dg.together(why).size());
    say("scanned", dg.actions.scan(d1).scans(List.of(new NewFile("1.pdf", new byte[] {49}), new NewFile("2.pdf", new byte[] {50}))).ask(why).status());
  }
}
'''


def test_the_java_library(w, tmp_path):
    _lose_one(w, "/actions/sign")
    serve = address_of(w)
    at = next(serve)
    try:
        assert _compile(tmp_path, _file(w, "java"), App=JAVA) == ""
        (tmp_path / "contract.pdf").write_bytes(PDF)
        out = _run(tmp_path, DATAGRAM_TOKEN=_writer(w), DATAGRAM_URL=at)
    finally:
        next(serve, None)
    assert "number 1, move" in out.pop("wrong")
    assert out == {"lost": "503", "one": "waiting", "runs": "[waiting, waiting]", "tried": "possible", "none": "0", "scanned": "waiting"}
    assert _runs(w) == 4 and len(_kept(w)) == 5

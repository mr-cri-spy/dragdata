"""Interfaces in the libraries: customers and suppliers read as parties, by programs and by web pages of a customer's own."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from copy import deepcopy

import pytest

from dragdata.datagram import library, packages

from . import test_interfaces as base
from . import test_library as lib_tests
from .test_agent_access import _token
from .test_combine import hide
from .test_library import NASTY, _api, _compiles, _file, _load, _needs, _strict
from .test_library_java import _compile, _run
from .test_oauth import BASE
from .test_own_pages import BACK, SITE, _in

address = lib_tests.address
WHY = "The number was wrong on the invoice"


@pytest.fixture
def w(dg_with):
    w = base.party.__wrapped__(base.w.__wrapped__(dg_with(public_url=BASE)))
    w.call("PUT", "action-types", {"name": "correct_phone", "title": "Correct the phone", "object_type_id": w.party, "requires_approval": False,
                                   "parameters": [{"name": "phone"}], "edits": [{"op": "set_property", "property": "phone", "parameter": "phone"}]})
    w.call("PUT", "action-types", {"name": "refer", "title": "Say who referred them", "object_type_id": w.types["Customer"]["id"], "requires_approval": False,
                                   "parameters": [{"name": "by", "type": "object", "object_type_id": w.party}],
                                   "edits": [{"op": "add_link", "name": "referred by", "parameter": "by"}]})
    w.maps = next(i["properties"] for i in w.get("ontology")["interfaces"][0]["implementations"] if i["object_type_id"] == w.types["Supplier"]["id"])
    return w


def _of(w, **more):
    return {"steps": [{"object_type_id": w.party}], **more}


def _said(w, token, **headers):
    return _api(w, token, "ontology", **headers).json()


def _only(w, *types):
    return {"types": [w.types[t]["id"] for t in types], "actions": [], "functions": [], "metrics": []}


def test_what_a_program_is_told(w):
    said = _said(w, _token(w)["token"])
    both = {w.types["Customer"]["id"], w.types["Supplier"]["id"]}
    assert [(i["name"], {p["name"] for p in i["properties"]}, set(i["types"])) for i in said["interfaces"]] == [("Party", {"name", "phone", "city"}, both)]
    assert set(said["actions"][0]["applies_to"]) == both | {w.party}
    assert w.party not in {t["id"] for t in said["types"]}


def test_a_token_for_chosen_parts_needs_every_type_of_the_interface(w):
    def token(*types, name):
        return w.call("POST", "agent-tokens", {"name": name, "scopes": ["read"], "expires_in_days": 5, "only": _only(w, *types)})["token"]
    one, both = token("Customer", name="one"), token("Customer", "Supplier", name="both")
    assert _said(w, one)["interfaces"] == [] and [i["name"] for i in _said(w, both)["interfaces"]] == ["Party"]
    _api(w, one, "objects", _of(w), 403)
    _api(w, one, "aggregate", _of(w), 403)
    _api(w, one, "watch", _of(w), 403)
    _api(w, one, "objects", {"steps": [{"object_type_id": w.types["Customer"]["id"]}], "among": {"op": "union", "sets": [_of(w), _of(w)]}}, 422)
    assert len(_api(w, both, "objects", _of(w)).json()["objects"]) == 4


def test_a_hidden_property_of_one_type_is_hidden_on_the_interface(w):
    hide(w, "Supplier", w.maps["phone"])
    token = _token(w)["token"]
    assert {p["name"] for p in _said(w, token)["interfaces"][0]["properties"]} == {"name", "city"}
    assert "phone" not in _api(w, token, "objects", _of(w)).text
    _api(w, token, "objects", _of(w, columns=["phone"]), 422)


def test_a_broken_interface_is_left_out(w):
    supplier = w.types["Supplier"]["id"]
    w.call("POST", f"ontology/types/{supplier}/rename-property", {"property": w.maps["city"], "to": "town"})
    if w.get("ontology")["interfaces"][0]["problem"]:
        assert _said(w, _token(w)["token"])["interfaces"] == []
    else:  # it follows the new name
        assert _said(w, _token(w)["token"])["interfaces"]


def test_a_page_of_someone_who_sees_only_some_records(w):
    w.page = w.call("POST", "web-pages", {"name": "Desk", "returns": [BACK], "only": _only(w, "Customer", "Supplier")})["id"]
    viewer = w.member("v@example.com", "viewer")
    token = _in(w, viewer)
    assert _said(w, token, origin=SITE)["interfaces"] and len(_api(w, token, "objects", _of(w), origin=SITE).json()["objects"]) == 4
    uid = next(m["id"] for m in w.get("members")["items"] if m["email"] == "v@example.com")
    w.call("PUT", f"members/{uid}/limit", {"sees": [{"object_type_id": w.types["Customer"]["id"], "property": "city", "values": ["Pune"]}], "measures": []})
    token = _in(w, viewer)
    assert _said(w, token, origin=SITE)["interfaces"] == []
    _api(w, token, "objects", _of(w), 404, origin=SITE)


def test_what_a_change_of_an_interface_means():
    old = {**NASTY, "interfaces": [{"id": "if_1", "name": "Party", "description": "", "types": ["ot_1", "ot_2"], "properties": [{"name": "name", "type": "text", "description": ""}]}]}

    def said(change):
        new = deepcopy(old)
        change(new["interfaces"][0])
        return [(c["text"], c["breaks"]) for c in packages.changes(old, new)]
    assert packages.changes(NASTY, old) == [{"text": "Interface Party is new", "breaks": False}]  # also after a version from before there were any
    assert packages.changes(old, NASTY) == [{"text": "Interface Party is gone", "breaks": True}]
    assert said(lambda i: i.update(name="Partner")) == [("Interface Party is now called Partner", True)]
    assert said(lambda i: i["types"].append("ot_3")) == [("Interface Party covers more types", False)]
    assert said(lambda i: i.update(types=["ot_1", "ot_3"])) == [("Interface Party covers other types", True)]
    assert said(lambda i: i["properties"][0].update(type="date")) == [("Property name of Party was text and is now date", True)]


def test_a_package_with_an_interface_is_only_for_who_reads_all_of_it(w):
    w.call("POST", "packages", {"name": "acme"})
    token = _token(w)["token"]
    _api(w, token, "packages/npm/@datagram/acme")
    hide(w, "Supplier", w.maps["phone"])
    _api(w, token, "packages/npm/@datagram/acme", status=403)


def test_an_interface_never_takes_the_name_of_a_type(tmp_path):
    odd = {**NASTY, "interfaces": [{"id": "if_1", "name": "List", "description": '"""*/', "types": ["ot_1"], "properties": [{"name": "class", "type": "text", "description": ""}]},
                                   {"id": "if_2", "name": "Props", "description": "", "types": ["ot_2", "ot_3"], "properties": []}]}
    lib = _load(library.write("python", odd, ""), tmp_path, "odd_client")
    assert lib.DataGram._types["ot_2"].__name__ == _load(library.write("python", NASTY, ""), tmp_path, "nasty_client").DataGram._types["ot_2"].__name__
    assert _strict(tmp_path / "odd_client.py") == ""
    (tmp_path / "datagram_client.ts").write_text(library.write("typescript", odd, ""))
    _compiles(tmp_path)
    assert _compile(tmp_path, library.write("java", odd, "")) == ""


PYTHON = """
from datagram_client import Customer, DataGram, Party, Supplier
def ask(dg: DataGram, c: Customer, s: Supplier, p: Party) -> None:
    for by in (c, s, p):
        dg.actions.refer(c, by=by, why="They said so")
    dg.actions.refer(c, by=s, why="They said so")
    dg.actions.refer(c, by="S1", why="They said so")  # type: ignore[arg-type]
"""
JAVA = """import datagram.DataGramClient.*;
class Ask {
  static void ask(DataGram dg, Customer c, Supplier s, Party p) {
    for (Row by : java.util.List.of(c, s, p)) dg.actions.refer(c).by(by).ask("They said so");
    dg.actions.refer(c).by(s).by(p).ask("They said so");
  }
}
"""


def test_an_input_of_an_interface_takes_a_record_of_each_of_its_types(w, tmp_path, address):
    lib = _load(_file(w), tmp_path)
    (tmp_path / "app.py").write_text(PYTHON)
    assert _strict(tmp_path / "app.py") == ""
    dg = lib.DataGram(_token(w, "read", "propose")["token"], address)
    first = dg.objects(lib.Customer).get("C1")
    kohinoor = dg.objects(lib.Supplier).get("S1")
    assert dg.actions.refer(first, by=kohinoor, why=WHY).status == "waiting"
    assert dg.actions.refer(first, by=dg.objects(lib.Party, [kohinoor.object_id]).first(), why=WHY, check_only=True)
    assert _compile(tmp_path, _file(w, "java"), Ask=JAVA) == ""
    (tmp_path / "datagram_client.ts").write_text(_file(w, "typescript"))
    (tmp_path / "ask.ts").write_text('''import { Customer, DataGram, Party, Supplier } from "./datagram_client.ts";
export async function ask(dg: DataGram, c: Customer, s: Supplier, p: Party) {
  for (const by of [c, s, p]) await dg.actions.refer(c, { by }, { why: "They said so" });
  // @ts-expect-error a key is not a record
  await dg.actions.refer(c, { by: "S1" }, { why: "They said so" });
}
''')
    _compiles(tmp_path)


def test_the_python_library(w, tmp_path, address):
    lib = _load(_file(w), tmp_path)
    dg = lib.DataGram(_token(w, "read", "propose")["token"], address)
    Party, Customer = lib.Party, lib.Customer
    parties = dg.objects(Party)
    assert sorted(p.name for p in parties) == ["Asha Traders", "Bose Metals", "Dev Alloys", "Kohinoor Plastics"]
    pune = parties.where(Party.props.city.eq("Pune"))
    assert {p.name for p in pune} == {"Asha Traders", "Kohinoor Plastics"} and pune.count() == 2
    assert [p.name for p in parties.order_by(Party.props.name).take(2)] == ["Asha Traders", "Bose Metals"]
    assert {g.name: g.records for g in parties.split(Party.props.city).groups("count")} == {"Pune": 2, "Goa": 1, None: 1}
    assert len(parties.page(3)[0]) == 3 and parties.subtract(pune).count() == 2
    kohinoor = parties.where(Party.props.name.eq("Kohinoor Plastics")).first()
    assert dg.objects(Customer).with_id(kohinoor.object_id) is None  # it is a supplier
    supplier = dg.objects(lib.Supplier).with_id(kohinoor.object_id)
    assert supplier.supplier_id == "S1" and supplier == kohinoor
    assert dg.objects(Party, [supplier.object_id]).first().phone == "98200 33333"
    first = next(iter(pune.watch()))
    assert len(first.added) == 2
    run = dg.actions.correct_phone(kohinoor, phone="98200 99999", why=WHY)
    w.call("POST", f"reviews/{run_review(w)}/resolve", {"decision": "approve"})
    assert dg.run(run.id).status == "applied" and dg.objects(lib.Supplier).get("S1").mobile_no == "98200 99999"
    dg.actions.correct_phone(dg.objects(Customer).get("C1"), phone="98200 88888", why=WHY)
    with pytest.raises(lib.DataGramError, match="key"):
        parties.get("S1")
    assert _strict(tmp_path / "datagram_client.py") == ""


def run_review(w):
    return next(i["id"] for i in w.get("reviews")["items"] if i["kind"] == "action_run")


APP = """
import { Customer, DataGram, Party, Supplier } from "./datagram_client.ts";
const dg = new DataGram({ token: process.env.TOKEN ?? "", url: process.env.ADDRESS ?? "" });
const pune = dg.objects(Party).where(Party.props.city.eq("Pune"));
const names: (string | null)[] = [];
for await (const p of pune) names.push(p.name);
const k = await pune.where(Party.props.name.eq("Kohinoor Plastics")).first();
if (!k) throw new Error("nobody");
const as: string[] = [k.$typeId === Supplier.typeId ? "supplier" : "", String(await dg.objects(Customer, [k.$id]).first()), (await dg.objects(Supplier, [k.$id]).first())?.supplierId ?? ""];
const run = await dg.actions.correctPhone(k, { phone: "1" }, { why: "The number was wrong on the invoice" });
// @ts-expect-error a party has no number of its own
const no = k.supplierId;
console.log(JSON.stringify({ names: names.sort(), as, run: run.status, no: typeof no }));
"""


def test_the_typescript_library(w, tmp_path, address):
    (tmp_path / "datagram_client.ts").write_text(_file(w, "typescript"))
    (tmp_path / "app.ts").write_text(APP)
    (tmp_path / "package.json").write_text('{"type": "module"}')
    _compiles(tmp_path)
    node = shutil.which("node")
    version = subprocess.run([node, "-p", "process.versions.node"], capture_output=True, text=True).stdout.split(".") if node else ["0", "0"]
    _needs((int(version[0]), int(version[1])) >= (22, 6), "Node 22.6 or later")
    r = subprocess.run([node, "--experimental-strip-types", "--no-warnings", "app.ts"], cwd=tmp_path, capture_output=True, text=True, timeout=120,
                       env={"PATH": os.environ["PATH"], "TOKEN": _token(w, "read", "propose")["token"], "ADDRESS": address})
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == {"names": ["Asha Traders", "Kohinoor Plastics"], "as": ["supplier", "null", "S1"], "run": "waiting", "no": "undefined"}


def test_the_java_library(w, tmp_path, address):
    assert _compile(tmp_path, _file(w, "java"), App='''import datagram.DataGramClient.*;

public class App {
  public static void main(String[] args) {
    DataGram dg = new DataGram();
    Records<Party> pune = dg.objects(Party.kind).where(Party.props.city.eq("Pune"));
    Party k = pune.where(Party.props.name.eq("Kohinoor Plastics")).first().get();
    System.out.println("out = " + pune.count() + " " + k.phone() + " " + dg.objects(Customer.kind).withId(k.objectId()).isPresent() + " "
        + dg.objects(Supplier.kind).withId(k.objectId()).get().supplierId() + " " + dg.actions.correctPhone(k).phone("1").ask("The number was wrong on the invoice").status());
  }
}
''') == ""
    assert _run(tmp_path, DATAGRAM_TOKEN=_token(w, "read", "propose")["token"], DATAGRAM_URL=address) == {"out": "2 98200 33333 false S1 waiting"}

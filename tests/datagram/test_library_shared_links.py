"""The links that the types of an interface share, followed by programs and in the libraries."""
from __future__ import annotations

from copy import copy, deepcopy

import pytest

from dragdata.datagram import packages

from . import test_interface_links as shared
from . import test_library as lib_tests
from .test_agent_access import _token
from .test_library import _api, _compiles, _file, _load, _strict
from .test_library_interfaces import _only, _said
from .test_library_java import _compile, _run
from .test_oauth import BASE

address = lib_tests.address


@pytest.fixture
def w(dg_with):
    w = shared.w.__wrapped__(dg_with(public_url=BASE))
    w.types = {n: {"id": i} for n, i in w.types.items()}
    return w


def _with_document(w):
    return shared._document(_plain(w))


def _plain(w):
    """As ``test_interface_links`` has it: the ids of the types alone."""
    c = copy(w)
    c.types = {n: t["id"] for n, t in w.types.items()}
    return c


def _shared(what):
    names = {t["id"]: t["name"] for t in (*what["types"], *what["interfaces"])}
    return {i["name"]: [(x["id"], names[x["type_id"]]) for x in i["links"]] for i in what["interfaces"]}


def _to(w, *steps, **more):
    return {"steps": [{"object_type_id": t, **({"link": x} if x else {})} for t, x in steps], **more}


def test_a_program_follows_a_shared_link(w):
    token = _token(w)["token"]
    bill, invoice = w.types["Bill"]["id"], w.types["Invoice"]["id"]
    assert _shared(_said(w, token)) == {"Party": [("documents", "Bill"), ("documents", "Invoice")]}
    assert len(_api(w, token, "objects", _to(w, (w.party, None), (bill, "documents"))).json()["objects"]) == 3
    document = _with_document(w)
    assert _shared(_said(w, token)) == {"Party": [("documents", "Document")], "Document": [("party", "Customer"), ("party", "Supplier")]}
    over = _to(w, (w.party, None), (document, "documents"))
    assert len(_api(w, token, "objects", over).json()["objects"]) == 6
    assert _api(w, token, "objects", {**over, "ids": [w.ids["C1"]]}).json()["objects"][0]["values"].keys() == {"amount", "status"}
    assert _api(w, token, "aggregate", {**over, "aggregate": "sum", "property": "amount"}).json()["value"] in (780, "780")
    assert len(_api(w, token, "watch", over).json()["objects"]) == 6
    _api(w, token, "objects", _to(w, (w.party, None), (invoice, "documents")), 422)


def test_a_token_for_chosen_parts_follows_a_shared_link_to_what_it_opens(w):
    def token(*types):
        return w.call("POST", "agent-tokens", {"name": "-".join(types), "scopes": ["read"], "expires_in_days": 5, "only": _only(w, *types)})["token"]
    some, all_ = token("Customer", "Supplier", "Bill"), token("Customer", "Supplier", "Bill", "Invoice")
    assert _shared(_said(w, some)) == {"Party": [("documents", "Bill")]}
    assert len(_api(w, some, "objects", _to(w, (w.party, None), (w.types["Bill"]["id"], "documents"))).json()["objects"]) == 3
    _api(w, some, "objects", _to(w, (w.party, None), (w.types["Invoice"]["id"], "documents")), 403)
    document = _with_document(w)
    assert _shared(_said(w, some)) == {"Party": []} and len(_shared(_said(w, all_))) == 2
    _api(w, some, "objects", _to(w, (w.party, None), (document, "documents")), 403)
    assert len(_api(w, all_, "objects", _to(w, (w.party, None), (document, "documents"))).json()["objects"]) == 6


def test_what_a_change_of_a_shared_link_means(w):
    old = _said(w, _token(w)["token"])
    before = deepcopy(old)
    del before["interfaces"][0]["links"]  # a version that was made when the library had none
    assert packages.changes(before, old) == [{"text": "Link documents of Party is new", "breaks": False}] * 2
    _with_document(w)
    now = packages.changes(old, _said(w, _token(w, name="again")["token"]))
    assert {"text": "Link documents of Party is gone", "breaks": True} in now and {"text": "Link documents of Party is new", "breaks": False} in now


def test_the_python_library_follows_a_shared_link(w, tmp_path, address):
    _with_document(w)
    lib = _load(_file(w), tmp_path)
    dg = lib.DataGram(_token(w)["token"], address)
    Party, Document = lib.Party, lib.Document
    pune = dg.objects(Party).where(Party.props.city.eq("Pune"))
    papers = pune.to(Party.links.documents)
    assert sorted(d.amount for d in papers) == [50, 60, 70, 100, 200] and papers.where(Document.props.status.eq("open")).sum(Document.props.amount) == 280
    kohinoor = pune.where(Party.props.name.eq("Kohinoor Plastics")).first()
    assert kohinoor.linked(Party.links.documents).count() == 3
    assert [s.supplier_name for s in papers.to(Document.links.party_supplier)] == ["Kohinoor Plastics"]
    assert _strict(tmp_path / "datagram_client.py") == ""


def test_the_other_libraries_follow_a_shared_link(w, tmp_path, address):
    _with_document(w)
    (tmp_path / "datagram_client.ts").write_text(_file(w, "typescript"))
    (tmp_path / "app.ts").write_text("""import { DataGram, Document, Party } from "./datagram_client.ts";
export async function ask(dg: DataGram, p: Party): Promise<(number | null)[]> {
  const papers = dg.objects(Party).to(Party.links.documents).where(Document.props.status.eq("open"));
  const theirs = await dg.linked(p, Party.links.documents).take(10);
  const from: (string | null)[] = (await papers.to(Document.links.partySupplier).take(3)).map((s) => s.supplierName);
  return [...theirs.map((d) => d.amount), from.length];
}
""")
    _compiles(tmp_path)
    assert _compile(tmp_path, _file(w, "java"), App="""import datagram.DataGramClient.*;

public class App {
  public static void main(String[] args) {
    DataGram dg = new DataGram();
    Records<Document> papers = dg.objects(Party.kind).to(Party.links.documents);
    Party k = dg.objects(Party.kind).where(Party.props.name.eq("Kohinoor Plastics")).first().get();
    System.out.println("out = " + papers.count() + " " + k.linked(Party.links.documents).count() + " " + papers.to(Document.links.partySupplier).first().get().supplierName());
  }
}
""") == ""
    assert _run(tmp_path, DATAGRAM_TOKEN=_token(w)["token"], DATAGRAM_URL=address) == {"out": "6 3 Kohinoor Plastics"}

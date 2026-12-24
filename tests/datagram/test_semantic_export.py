"""OWL/SHACL and Open Knowledge Format exports of a discovered workspace ontology."""
from __future__ import annotations

import io
import zipfile

import yaml
from pyshacl import validate
from rdflib import OWL, RDF, RDFS, Graph, URIRef

from dragdata.datagram import semantic_export as SX

H = {"x-datagram-client": "web"}


def _banking(dg) -> str:
    ws = dg.workspace()
    dg.upload(ws, dg.examples("banking"))
    return ws


def test_turtle_export_is_owl_with_shacl_shapes(dg):
    ws = _banking(dg)
    r = dg.client.get(f"/api/dg/workspaces/{ws}/ontology/export", params={"format": "ttl"}, headers=H)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/turtle")
    g = Graph().parse(data=r.text, format="turtle")
    ns = SX.workspace_ns(ws)
    classes = {str(g.value(c, RDFS.label)) for c in g.subjects(RDF.type, OWL.Class)}
    assert {"Account", "Transaction", "Product"} <= classes
    # The cross-file link discovered from transactions.customer/account id is an object property
    # with the right domain and range, and a SHACL class constraint.
    account, tx = ns["Account"], ns["Transaction"]
    links = [p for p in g.subjects(RDF.type, OWL.ObjectProperty)
             if g.value(p, RDFS.domain) == tx and g.value(p, RDFS.range) == account]
    assert links, "Transaction -> Account link missing"
    shape = ns["TransactionShape"]
    assert (shape, URIRef("http://www.w3.org/ns/shacl#targetClass"), tx) in g


def test_turtle_with_instances_validates_against_its_own_shapes(dg):
    ws = _banking(dg)
    r = dg.client.get(f"/api/dg/workspaces/{ws}/ontology/export",
                      params={"format": "ttl", "instances": "true"}, headers=H)
    g = Graph().parse(data=r.text, format="turtle")
    ns = SX.workspace_ns(ws)
    accounts = set(g.subjects(RDF.type, ns["Account"]))
    assert len(accounts) == 3
    # Every instance carries PROV lineage back to the uploaded file(s).
    prov = URIRef("http://www.w3.org/ns/prov#wasDerivedFrom")
    assert all(list(g.objects(a, prov)) for a in accounts)
    conforms, _, report = validate(g, shacl_graph=g, inference="none", advanced=True)
    assert conforms, report


def test_export_is_deterministic(dg):
    ws = _banking(dg)
    with dg.rt.engine.connect() as conn:
        a = SX.okf_zip(SX.okf_bundle(conn, ws))
        b = SX.okf_zip(SX.okf_bundle(conn, ws))
        g1, g2 = SX.ontology_rdf(conn, ws), SX.ontology_rdf(conn, ws)
    assert a == b
    assert g1.isomorphic(g2)


def _frontmatter(text: str) -> dict:
    assert text.startswith("---\n")
    block = text.split("\n---\n", 1)[0][4:]
    return yaml.safe_load(block)


def test_okf_bundle_is_conformant_v03(dg):
    ws = _banking(dg)
    r = dg.client.get(f"/api/dg/workspaces/{ws}/ontology/export", params={"format": "okf"}, headers=H)
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = z.namelist()
    files = {n.split("/", 1)[1]: z.read(n).decode() for n in names}
    root = _frontmatter(files["index.md"])
    assert root["okf_version"] == "0.3" and root["title"]
    # OKF v0.3 section 11: every concept's front matter parses as a YAML mapping with a type;
    # index.md and log.md are reserved and are not concepts.
    concepts = {p: t for p, t in files.items() if p.split("/")[-1] not in ("index.md", "log.md")}
    assert concepts
    for path, text in concepts.items():
        fm = _frontmatter(text)
        assert isinstance(fm, dict) and fm.get("type"), path
        assert fm["generated"]["by"].startswith("datagram/")
    assert not files["log.md"].startswith("---")
    assert not files["object-types/index.md"].startswith("---")
    account = files["object-types/Account.md"]
    assert _frontmatter(account)["type"] == "DataGram Object Type"
    assert "# Schema" in account and "(/object-types/" in files["object-types/Transaction.md"]
    # Links between concepts point at files that exist in the bundle.
    for target in [line.split("](/", 1)[1].split(")", 1)[0] for line in files["object-types/Transaction.md"].splitlines()
                   if "](/" in line]:
        assert target in files, target


def test_okf_does_not_leak_editor_emails(dg):
    ws = _banking(dg)
    onto = dg.client.get(f"/api/dg/workspaces/{ws}/ontology").json()
    tid = next(t["id"] for t in onto["object_types"] if t["name"] == "Account")
    r = dg.client.patch(f"/api/dg/workspaces/{ws}/ontology/types/{tid}", json={"description": "Bank accounts"},
                        headers=H)
    assert r.status_code == 200, r.text
    with dg.rt.engine.connect() as conn:
        files = SX.okf_bundle(conn, ws)
    assert "admin@example.com" not in "".join(files.values())
    assert "a workspace editor" in files["log.md"]


def test_export_requires_workspace_access(dg):
    ws = _banking(dg)
    other = dg.new_user("viewer@example.com")
    r = other.get(f"/api/dg/workspaces/{ws}/ontology/export", headers=H)
    assert r.status_code in (403, 404)


def test_stub_objects_still_satisfy_key_shape(dg):
    """A Product referenced only by transactions is a stub; its key must still be exported."""
    ws = dg.workspace()
    files = dg.examples("banking")
    dg.upload(ws, [f for f in files if f[0] in ("accounts.csv", "transactions.csv")])
    with dg.rt.engine.connect() as conn:
        g = SX.ontology_rdf(conn, ws, instances=True)
    conforms, _, report = validate(g, shacl_graph=g, inference="none", advanced=True)
    assert conforms, report

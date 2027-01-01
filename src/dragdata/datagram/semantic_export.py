"""Open-standard exports of a workspace's discovered ontology.

Two read-only projections of what is already stored in Postgres. Neither changes the system of
record, and neither is used by the upload or graph paths.

* :func:`ontology_rdf` builds an OWL 2 vocabulary plus SHACL shapes (and, optionally, the
  instances with their source files as PROV links) as an ``rdflib`` graph. Tools that import
  RDF/Turtle/OWL, such as Microsoft Fabric IQ's ontology item, Protege, or any SPARQL store,
  can read the Turtle serialisation.
* :func:`okf_bundle` builds an Open Knowledge Format v0.3 bundle (Markdown with YAML front
  matter) that agents and knowledge catalogues can read without an SDK.

Identifiers are derived from stable DataGram IDs, so re-exporting an unchanged workspace gives the
same IRIs and file paths.
"""
from __future__ import annotations

import io
import json
import re
from urllib.parse import quote
import zipfile
from collections import Counter, defaultdict
from datetime import UTC, date, datetime

import sqlalchemy as sa
from rdflib import OWL, RDF, RDFS, XSD, BNode, Graph, Literal, Namespace, URIRef
from rdflib.collection import Collection
from sqlalchemy.engine import Connection

from .. import __version__
from . import db as T
from . import areas, places
from .detailed_links import listed as detailed
from .shared_properties import listed as shared_properties
from .interfaces import list_interfaces
from .link_limits import limits
from .lists import each, element
from .together import of as groups_of
from .visibility import EVERYTHING, View

DG = Namespace("https://dragdata.mashnu.ai/ontology/datagram#")
SH = Namespace("http://www.w3.org/ns/shacl#")
PROV = Namespace("http://www.w3.org/ns/prov#")
DCT = Namespace("http://purl.org/dc/terms/")
BASE = "https://dragdata.mashnu.ai/datagram/"
OKF_VERSION = "0.3"
PRODUCER = f"datagram/{__version__}"
MAX_INSTANCES = 5000

# Profiled column kinds -> XSD datatypes. Anything not listed is a string.
_WKT = URIRef("http://www.opengis.net/ont/geosparql#wktLiteral")
XSD_FOR_KIND = {"integer": XSD.integer, "decimal": XSD.decimal, "boolean": XSD.boolean,
                "date": XSD.date, "datetime": XSD.dateTime, "url": XSD.anyURI,
                "place": _WKT, "area": _WKT}
# DataGram type status -> OKF lifecycle status. Rejected types are not exported at all.
OKF_STATUS = {"approved": "stable", "auto_approved": "draft", "proposed": "draft"}


def workspace_ns(ws: str) -> Namespace:
    return Namespace(f"{BASE}{ws}/")


def _local(name: str) -> str:
    """A safe IRI local name / file name from a human label."""
    s = re.sub(r"[^A-Za-z0-9_-]+", "_", name).strip("_")
    return s or "unnamed"


def _load(conn: Connection, ws: str) -> dict:
    wsrow = conn.execute(sa.select(T.workspaces).where(T.workspaces.c.id == ws)).mappings().first()
    if wsrow is None:
        raise LookupError(ws)
    types = [dict(r) for r in conn.execute(
        sa.select(T.object_types).where(T.object_types.c.workspace_id == ws, T.object_types.c.status != "rejected")
        .order_by(T.object_types.c.name)).mappings()]
    type_ids = {t["id"] for t in types}
    links = [dict(r) for r in conn.execute(
        sa.select(T.link_types).where(T.link_types.c.workspace_id == ws, T.link_types.c.status != "rejected")
        .order_by(T.link_types.c.name, T.link_types.c.id)).mappings()
        if r["source_type_id"] in type_ids and r["target_type_id"] in type_ids]
    counts = dict(conn.execute(sa.select(T.objects.c.object_type_id, sa.func.count()).where(
        T.objects.c.workspace_id == ws, T.objects.c.status == "active").group_by(T.objects.c.object_type_id)).all())
    datasets = [dict(r) for r in conn.execute(
        sa.select(T.datasets, T.files.c.filename, T.files.c.created_at.label("file_created_at"),
                  T.files.c.sha256).select_from(T.datasets.outerjoin(T.files, T.files.c.id == T.datasets.c.file_id))
        .where(T.datasets.c.workspace_id == ws).order_by(T.datasets.c.name, T.datasets.c.id)).mappings()]
    mappings = [dict(r) for r in conn.execute(
        sa.select(T.mappings).where(T.mappings.c.workspace_id == ws)
        .order_by(T.mappings.c.dataset_id, T.mappings.c.source_column)).mappings()]
    changes = [dict(r) for r in conn.execute(
        sa.select(T.ontology_changes).where(T.ontology_changes.c.workspace_id == ws)
        .order_by(T.ontology_changes.c.version)).mappings()]
    return {"workspace": dict(wsrow), "types": types,
            "shared": [x for x in shared_properties(conn, ws) if not x["problem"]],
            "interfaces": [i for i in list_interfaces(conn, ws) if i["problem"] is None], "links": links, "limits": limits(conn, ws), "detailed": [x for x in detailed(conn, ws) if not x["problem"]], "counts": counts,
            "datasets": datasets, "mappings": mappings, "changes": changes}


def _type_iri(ns: Namespace, t: dict) -> URIRef:
    return ns[_local(t["name"])]


def _prop_iri(ns: Namespace, t: dict, prop: str) -> URIRef:
    # Scoped by type: 'name' on Customer and 'name' on Product are different properties. A shared property sits above both.
    return ns[f"{_local(t['name'])}.{_local(prop)}"]


def _link_iri(ns: Namespace, lt: dict, types: dict) -> URIRef:
    src = types[lt["source_type_id"]]["name"]
    return ns[f"{_local(src)}.{_local(lt['via_property'] or lt['name'])}"]


def _literal(value, kind: str | None) -> Literal:
    dtype = XSD_FOR_KIND.get(kind or "")
    if isinstance(value, bool):
        return Literal(value, datatype=XSD.boolean)
    if dtype is None:
        return Literal(value if isinstance(value, str) else json.dumps(value, default=str))
    try:
        if kind == places.KIND:  # GeoSPARQL puts the longitude first
            at = places.point(value)
            return Literal(f"POINT({at[1]} {at[0]})", datatype=dtype) if at else Literal(value)
        if kind == areas.KIND:
            return Literal(value, datatype=dtype) if areas.shape(value) else Literal(value)
        if dtype == XSD.integer:
            return Literal(int(value), datatype=XSD.integer)
        if dtype == XSD.decimal:
            return Literal(str(value), datatype=XSD.decimal)
        if dtype == XSD.date:
            return Literal(date.fromisoformat(str(value)[:10]).isoformat(), datatype=XSD.date)
        if dtype == XSD.dateTime:
            return Literal(datetime.fromisoformat(str(value)).isoformat(), datatype=XSD.dateTime)
    except (TypeError, ValueError):
        # Keep the value as text. SHACL then reports it as a datatype violation, which is the
        # honest result for a value that does not match its column's profiled type.
        return Literal(str(value))
    return Literal(str(value), datatype=dtype)


def ontology_rdf(conn: Connection, ws: str, *, instances: bool = False,
                 max_instances: int = MAX_INSTANCES, view: View | None = None) -> Graph:
    """OWL classes and properties, SHACL node shapes and (optionally) instance data. Without the actions that ``view`` hides."""
    d = _load(conn, ws)
    ns = workspace_ns(ws)
    g = Graph()
    for prefix, n in (("dg", DG), ("sh", SH), ("prov", PROV), ("dct", DCT), ("ws", ns)):
        g.bind(prefix, n)
    onto = URIRef(f"{BASE}{ws}")
    g.add((onto, RDF.type, OWL.Ontology))
    g.add((onto, RDFS.label, Literal(d["workspace"]["name"])))
    g.add((onto, OWL.versionInfo, Literal(str(len(d["changes"])))))
    g.add((onto, DCT.creator, Literal(PRODUCER)))

    types = {t["id"]: t for t in d["types"]}
    for t in d["types"]:
        c = _type_iri(ns, t)
        shape = ns[f"{_local(t['name'])}Shape"]
        g.add((c, RDF.type, OWL.Class))
        g.add((c, RDFS.label, Literal(t["name"])))
        if t.get("description"):
            g.add((c, RDFS.comment, Literal(t["description"])))
        g.add((c, DG.status, Literal(t["status"])))
        g.add((c, DG.origin, Literal(t["origin"])))
        g.add((c, DG.typeVersion, Literal(t["version"], datatype=XSD.integer)))
        g.add((c, DG.objectCount, Literal(d["counts"].get(t["id"], 0), datatype=XSD.integer)))
        g.add((shape, RDF.type, SH.NodeShape))
        g.add((shape, SH.targetClass, c))
        together = {name: ns[f"{_local(t['name'])}Group/{quote(name, safe='')}"] for name in groups_of(t["properties"])}
        for name, giri in together.items():
            g.add((giri, RDF.type, SH.PropertyGroup))
            g.add((giri, RDFS.label, Literal(name)))
        for p in t["properties"] if view is None else view.sourced(t["properties"]):
            piri = _prop_iri(ns, t, p["name"])
            g.add((piri, RDF.type, OWL.DatatypeProperty))
            g.add((piri, RDFS.label, Literal(p["name"])))
            g.add((piri, RDFS.domain, c))
            if p.get("description"):
                g.add((piri, RDFS.comment, Literal(p["description"])))
            kind = element(p.get("type")) or p.get("type", "")
            dtype = XSD_FOR_KIND.get(kind, XSD.string)
            g.add((piri, RDFS.range, dtype))
            for col in p.get("sources", []):
                g.add((piri, DG.sourceColumn, Literal(col)))
            ps = BNode()
            g.add((shape, SH.property, ps))
            g.add((ps, SH.path, piri))
            if p.get("group"):
                g.add((ps, SH.group, together[p["group"]["name"]]))
                g.add((ps, SH.order, Literal(p["group"]["at"])))
            if not element(p.get("type")):
                g.add((ps, SH.maxCount, Literal(1)))
            if kind not in (None, "", "text", "mixed", "empty", "email"):
                g.add((ps, SH.datatype, dtype))
            if p["name"] == t.get("key_property"):
                g.add((piri, DG.isKey, Literal(True)))
                g.add((ps, SH.minCount, Literal(1)))
        if t.get("key_property"):
            g.add((c, DG.keyProperty, _prop_iri(ns, t, t["key_property"])))
        if t.get("title_property"):
            g.add((c, DG.titleProperty, _prop_iri(ns, t, t["title_property"])))

    for x in d["shared"]:
        above_them = ns[f"shared/{_local(x['name'])}"]  # with a slash, so it is never a property of a type called shared
        g.add((above_them, RDF.type, OWL.DatatypeProperty))
        g.add((above_them, RDFS.label, Literal(x["name"])))
        if x["description"]:
            g.add((above_them, RDFS.comment, Literal(x["description"])))
        kinds = {XSD_FOR_KIND.get(p.get("type", ""), XSD.string) for tid in x["used_by"] for p in types[tid]["properties"] if p["name"] == x["name"]}
        if len(kinds) == 1:  # a range that some of the values are not in would make them wrong to a reasoner
            g.add((above_them, RDFS.range, kinds.pop()))
        for tid in x["used_by"]:
            g.add((_prop_iri(ns, types[tid], x["name"]), RDFS.subPropertyOf, above_them))

    # An interface is a class above its types, and each of its properties sits above theirs.
    by_id = {lt["id"]: lt for lt in d["links"]}
    for i in d["interfaces"]:
        c = ns[f"interface.{_local(i['name'])}"]
        g.add((c, RDF.type, OWL.Class))
        g.add((c, RDFS.label, Literal(i["name"])))
        g.add((c, DG.isInterface, Literal(True)))
        if i["description"]:
            g.add((c, RDFS.comment, Literal(i["description"])))
        above = [x for x in d["interfaces"] if x["id"] in i["extends"]]
        for x in above:
            g.add((c, RDFS.subClassOf, ns[f"interface.{_local(x['name'])}"]))
        for p in i["properties"]:
            for x in above:
                if any(q["name"] == p["name"] for q in x["properties"]):
                    g.add((ns[f"interface.{_local(i['name'])}.{_local(p['name'])}"], RDFS.subPropertyOf,
                           ns[f"interface.{_local(x['name'])}.{_local(p['name'])}"]))
            piri = ns[f"interface.{_local(i['name'])}.{_local(p['name'])}"]
            g.add((piri, RDF.type, OWL.DatatypeProperty))
            g.add((piri, RDFS.label, Literal(p["name"])))
            g.add((piri, RDFS.domain, c))
        for x in i["implementations"]:
            t = types[x["object_type_id"]]
            g.add((_type_iri(ns, t), RDFS.subClassOf, c))
            for shared, own in x["properties"].items():
                g.add((_prop_iri(ns, t, own), RDFS.subPropertyOf, ns[f"interface.{_local(i['name'])}.{_local(shared)}"]))
        for n in i["links"]:
            shared_link = ns[f"interface.{_local(i['name'])}.{_local(n['name'])}.link"]
            g.add((shared_link, RDF.type, OWL.ObjectProperty))
            g.add((shared_link, RDFS.label, Literal(n["name"])))
            g.add((shared_link, RDFS.domain, c))
            for x in above:
                if any(q["name"] == n["name"] for q in x["links"]):
                    g.add((shared_link, RDFS.subPropertyOf, ns[f"interface.{_local(x['name'])}.{_local(n['name'])}.link"]))
            if n.get("to"):  # an interface that needs repair is not in the export
                to = types.get(n["to"])
                far = next((f"interface.{_local(x['name'])}" for x in d["interfaces"] if x["id"] == n["to"]), None)
                if to or far:
                    g.add((shared_link, RDFS.range, _type_iri(ns, to) if to else ns[far or ""]))
            # Notes, not axioms: a reasoner would take two links over the limit as proof that both records are the same one.
            # The limit itself is checked by the shape of each type's own link, below.
            g.add((shared_link, DG.atMostOne, Literal(bool(n.get("one")))))
            g.add((shared_link, DG.everyTypeHasIt, Literal(n.get("required", True))))
            for x in i["implementations"]:
                if (own := x["links"].get(n["name"])) is None:
                    continue
                way = _link_iri(ns, by_id[own["link_type_id"]], types)
                if own["direction"] == "in":  # the type is at the far end, so its way back is the shared one
                    g.add((way + ".back", RDF.type, OWL.ObjectProperty))
                    g.add((way + ".back", OWL.inverseOf, way))
                    way += ".back"
                g.add((way, RDFS.subPropertyOf, shared_link))

    uses = Counter(_link_iri(ns, lt, types) for lt in d["links"])
    for lt in d["links"]:
        p = _link_iri(ns, lt, types)
        src, tgt = types[lt["source_type_id"]], types[lt["target_type_id"]]
        g.add((p, RDF.type, OWL.ObjectProperty))
        g.add((p, RDFS.label, Literal(lt["name"])))
        g.add((p, RDFS.domain, _type_iri(ns, src)))
        g.add((p, RDFS.range, _type_iri(ns, tgt)))
        if lt.get("via_property"):
            g.add((p, DG.viaColumn, Literal(lt["via_property"])))
        if lt.get("rationale"):
            g.add((p, DG.rationale, Literal(lt["rationale"])))
        g.add((p, DG.status, Literal(lt["status"])))
        ps = BNode()
        g.add((ns[f"{_local(src['name'])}Shape"], SH.property, ps))
        g.add((ps, SH.path, p))
        g.add((ps, SH["class"], _type_iri(ns, tgt)))
        limit = d["limits"].get(lt["id"], {})
        if uses[p] > 1:
            continue  # links that share a name here would be counted together
        if limit.get("one_target"):
            g.add((ps, SH.maxCount, Literal(1)))
        if limit.get("one_source"):
            back, path = BNode(), BNode()
            g.add((ns[f"{_local(tgt['name'])}Shape"], SH.property, back))
            g.add((back, SH.path, path))
            g.add((path, SH.inversePath, p))
            g.add((back, SH.maxCount, Literal(1)))

    # A link with details is the way over the records in between, which OWL can say.
    for x in d["detailed"]:
        p, chain = ns[f"link.{_local(x['name'])}"], []
        for lid, along in ((x["from_link"], False), (x["to_link"], True)):
            step: URIRef | BNode = _link_iri(ns, by_id[lid], types)
            if (by_id[lid]["source_type_id"] == x["through"]) != along:
                step, forward = BNode(), step
                g.add((step, OWL.inverseOf, forward))
            chain.append(step)
        g.add((p, RDF.type, OWL.ObjectProperty))
        g.add((p, RDFS.label, Literal(x["name"])))
        g.add((p, RDFS.domain, _type_iri(ns, types[x["from_type"]])))
        g.add((p, RDFS.range, _type_iri(ns, types[x["to_type"]])))
        g.add((p, DG.detailsOn, _type_iri(ns, types[x["through"]])))
        Collection(g, head := BNode(), chain)
        g.add((p, OWL.propertyChainAxiom, head))

    # Mappings keep the bridge from physical columns to the model, with the written rationale.
    for m in d["mappings"]:
        node = ns[f"mapping/{m['id']}"]
        g.add((node, RDF.type, DG.ColumnMapping))
        g.add((node, DG.sourceColumn, Literal(m["source_column"])))
        g.add((node, DG.role, Literal(m["kind"])))
        g.add((node, DG.transform, Literal(m["transform"])))
        if m.get("rationale"):
            g.add((node, DG.rationale, Literal(m["rationale"])))
        g.add((node, DG.dataset, ns[f"dataset/{m['dataset_id']}"]))
        if m.get("object_type_id") in types:
            g.add((node, DG.mapsToType, _type_iri(ns, types[m["object_type_id"]])))

    if instances:
        _add_instances(conn, ws, g, ns, types, d["links"], max_instances)
    return g


def _add_instances(conn: Connection, ws: str, g: Graph, ns: Namespace, types: dict, links: list[dict],
                   limit: int) -> None:
    rows = conn.execute(sa.select(T.objects).where(
        T.objects.c.workspace_id == ws, T.objects.c.status == "active",
        T.objects.c.object_type_id.in_(list(types))).order_by(T.objects.c.id).limit(limit)).mappings().all()
    ids = {r["id"] for r in rows}
    files = dict(conn.execute(sa.select(T.files.c.id, T.files.c.filename).where(T.files.c.workspace_id == ws)).all())
    srcs: dict[str, set] = defaultdict(set)
    for chunk in _chunks(sorted(ids), 500):
        for oid, fid in conn.execute(sa.select(T.assertions.c.object_id, T.assertions.c.file_id).where(
                T.assertions.c.object_id.in_(chunk), T.assertions.c.active.is_(True),
                T.assertions.c.file_id.is_not(None)).distinct()):
            srcs[oid].add(fid)
    for r in rows:
        t = types[r["object_type_id"]]
        kinds = {p["name"]: p.get("type") for p in t["properties"]}
        s = ns[f"object/{r['id']}"]
        g.add((s, RDF.type, _type_iri(ns, t)))
        g.add((s, RDFS.label, Literal(r["title"])))
        g.add((s, DG.key, Literal(r["key_value"])))
        if r["is_stub"]:
            g.add((s, DG.isStub, Literal(True)))
        if r["conflicts"]:
            g.add((s, DG.hasConflicts, Literal(True)))
        props = dict(r["properties"] or {})
        key = t.get("key_property")
        if key and props.get(key) is None:
            # Stubs are known only by reference: their key lives on the object, not in a property.
            props[key] = r["key_value"]
        for k, v in props.items():
            if v is None or k not in kinds:
                continue
            for one in each(v) if element(kinds[k]) else (v,):
                g.add((s, _prop_iri(ns, t, k), _literal(one, element(kinds[k]) or kinds[k])))
        for fid in sorted(srcs.get(r["id"], ())):
            f = ns[f"file/{fid}"]
            g.add((s, PROV.wasDerivedFrom, f))
            g.add((f, RDF.type, PROV.Entity))
            if files.get(fid):
                g.add((f, RDFS.label, Literal(files[fid])))
    ltypes = {lt["id"]: lt for lt in links}
    for chunk in _chunks(sorted(ids), 500):
        for lk in conn.execute(sa.select(T.links.c.link_type_id, T.links.c.source_id, T.links.c.target_id).where(
                T.links.c.workspace_id == ws, T.links.c.status == "active", T.links.c.source_id.in_(chunk))):
            if lk.target_id in ids and lk.link_type_id in ltypes:
                g.add((ns[f"object/{lk.source_id}"], _link_iri(ns, ltypes[lk.link_type_id], types),
                       ns[f"object/{lk.target_id}"]))


def _chunks(items: list, n: int):
    for i in range(0, len(items), n):
        yield items[i:i + n]


def ontology_turtle(conn: Connection, ws: str, *, instances: bool = False, view: View | None = None) -> str:
    return ontology_rdf(conn, ws, instances=instances, view=view).serialize(format="turtle")


# ---------------------------------------------------------------------------
# Open Knowledge Format v0.3
# ---------------------------------------------------------------------------

def _ts(value) -> str:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return str(value)


def _yaml_scalar(value) -> str:
    """JSON strings, numbers and booleans are valid YAML 1.2 core-schema scalars."""
    return json.dumps(value, ensure_ascii=False)


def _frontmatter(fields: dict) -> str:
    lines = ["---"]
    for k, v in fields.items():
        if v is None or v == [] or v == "":
            continue
        if isinstance(v, list) and v and isinstance(v[0], dict):
            lines.append(f"{k}:")
            for item in v:
                inner = ", ".join(f"{ik}: {_yaml_scalar(iv)}" for ik, iv in item.items() if iv not in (None, ""))
                lines.append(f"  - {{ {inner} }}")
        elif isinstance(v, dict):
            inner = ", ".join(f"{ik}: {_yaml_scalar(iv)}" for ik, iv in v.items() if iv not in (None, ""))
            lines.append(f"{k}: {{ {inner} }}")
        elif isinstance(v, list):
            lines.append(f"{k}: [{', '.join(_yaml_scalar(x) for x in v)}]")
        else:
            lines.append(f"{k}: {_yaml_scalar(v)}")
    lines.append("---")
    return "\n".join(lines) + "\n"


def _cell(value) -> str:
    return str(value if value is not None else "").replace("|", "\\|").replace("\n", " ")


def _dataset_slug(ds: dict) -> str:
    return f"{_local(ds['name'])}-{ds['id'][-6:]}"


def okf_bundle(conn: Connection, ws: str, view: View = EVERYTHING) -> dict[str, str]:
    """Return {bundle-relative path: file text} for an OKF v0.3 bundle of the workspace."""
    d = _load(conn, ws)
    types = {t["id"]: t for t in d["types"]}
    type_path = {tid: f"object-types/{_local(t['name'])}.md" for tid, t in types.items()}
    ds_path = {ds["id"]: f"datasets/{_dataset_slug(ds)}.md" for ds in d["datasets"]}
    maps_by_ds: dict[str, list] = defaultdict(list)
    for m in d["mappings"]:
        maps_by_ds[m["dataset_id"]].append(m)
    ds_by_type: dict[str, list] = defaultdict(list)
    for ds in d["datasets"]:
        targets = {ds["object_type_id"]} | {m["object_type_id"] for m in maps_by_ds[ds["id"]]}
        for tid in targets:
            if tid in types:
                ds_by_type[tid].append(ds)
    out_links: dict[str, list] = defaultdict(list)
    in_links: dict[str, list] = defaultdict(list)
    for lt in d["links"]:
        out_links[lt["source_type_id"]].append(lt)
        in_links[lt["target_type_id"]].append(lt)
    ws_name = d["workspace"]["name"]
    files: dict[str, str] = {}

    for tid, t in types.items():
        status = OKF_STATUS.get(t["status"], t["status"])
        desc = t.get("description") or (f"{t['name']} objects discovered by DataGram from "
                                        f"{len(ds_by_type[tid])} dataset(s).")
        fm = {"type": "DataGram Object Type", "title": t["name"], "description": desc,
              "resource": f"{BASE}{ws}/{_local(t['name'])}",
              "tags": ["datagram", "object-type", t["origin"]], "status": status,
              "generated": {"by": PRODUCER, "at": _ts(t["updated_at"])},
              "sources": [{"id": f"ds-{ds['id'][-6:]}", "resource": "/" + ds_path[ds["id"]], "title": ds["name"]}
                          for ds in ds_by_type[tid]],
              "x-datagram-status": t["status"], "x-datagram-object-count": d["counts"].get(tid, 0),
              "x-datagram-type-version": t["version"]}
        body = [f"# {t['name']}", ""]
        if t.get("key_property"):
            body.append(f"Each object is identified by **{t['key_property']}**. Uploading the same key again "
                        "updates the same object; it never creates a duplicate.")
        else:
            body.append("No identifier column was found, so each row is its own object.")
        body += ["", "# Schema", "", "| Property | Type | Source columns |", "|---|---|---|"]
        for p in view.sourced(t["properties"]):
            name = f"**{p['name']}** (key)" if p["name"] == t.get("key_property") else p["name"]
            body.append(f"| {_cell(name)} | {_cell(p.get('type', 'text'))} | {_cell(', '.join(p.get('sources', [])))} |")
        if out_links[tid] or in_links[tid]:
            body += ["", "# Relationships", "", "| Direction | Relationship | Other type | Via column | Why |",
                     "|---|---|---|---|---|"]
            for lt in out_links[tid]:
                other = types[lt["target_type_id"]]
                body.append(f"| out | {_cell(lt['name'])} | [{other['name']}](/{type_path[other['id']]}) | "
                            f"{_cell(lt.get('via_property'))} | {_cell(lt.get('rationale'))} |")
            for lt in in_links[tid]:
                other = types[lt["source_type_id"]]
                body.append(f"| in | {_cell(lt['name'])} | [{other['name']}](/{type_path[other['id']]}) | "
                            f"{_cell(lt.get('via_property'))} | {_cell(lt.get('rationale'))} |")
        if ds_by_type[tid]:
            body += ["", "# Sources", ""]
            body += [f"* [{ds['name']}](/{ds_path[ds['id']]}) - {ds['row_count']} rows"
                     f"[^ds-{ds['id'][-6:]}]" for ds in ds_by_type[tid]]
            body += [""] + [f"[^ds-{ds['id'][-6:]}]: {ds['name']}" for ds in ds_by_type[tid]]
        files[type_path[tid]] = _frontmatter(fm) + "\n" + "\n".join(body) + "\n"

    for ds in d["datasets"]:
        maps = {m["source_column"]: m for m in maps_by_ds[ds["id"]]}
        target = types.get(ds["object_type_id"])
        fm = {"type": "DataGram Dataset", "title": ds["name"],
              "description": f"{ds['kind'].capitalize()} from {ds.get('filename') or 'an uploaded file'} "
                             f"with {ds['row_count']} rows.",
              "resource": f"{BASE}{ws}/dataset/{ds['id']}", "tags": ["datagram", "dataset", ds["kind"]],
              "generated": {"by": PRODUCER, "at": _ts(ds["updated_at"])},
              "sources": [{"id": "file", "resource": f"{BASE}{ws}/file/{ds['file_id']}",
                           "title": ds.get("filename"),
                           "last_modified": _ts(ds["file_created_at"]) if ds.get("file_created_at") else None}]
              if ds.get("file_id") else [],
              "x-datagram-schema-version": ds["schema_version"],
              "x-datagram-sha256": ds.get("sha256")}
        body = [f"# {ds['name']}", ""]
        if target:
            body.append(f"Rows become [{target['name']}](/{type_path[target['id']]}) objects.[^file]")
        body += ["", "# Schema", "", "| Column | Profiled type | Nulls | Unique | Semantic | Mapped as | Why |",
                 "|---|---|---|---|---|---|---|"]
        for col in ds["columns"] or []:
            name = col.get("name") if isinstance(col, dict) else str(col)
            prof = (ds["profile"] or {}).get(name, col if isinstance(col, dict) else {})
            m = maps.get(name, {})
            mapped = m.get("kind", "")
            if m.get("property_name") and mapped not in ("ignored", "period"):
                mapped = f"{mapped}: {m['property_name']}"
            body.append(f"| {_cell(name)} | {_cell(prof.get('type'))} | {_cell(prof.get('null_rate'))} | "
                        f"{_cell(prof.get('uniqueness'))} | {_cell(', '.join(prof.get('semantic', [])))} | "
                        f"{_cell(mapped)} | {_cell(m.get('rationale'))} |")
        if ds["quality"]:
            body += ["", "# Quality", ""]
            body += [f"* **{q.get('code')}** ({q.get('severity')}) {q.get('column', '')}: {q.get('message')}"
                     for q in ds["quality"]]
        if ds.get("file_id"):
            body += ["", f"[^file]: {ds.get('filename') or ds['file_id']}"]
        files[ds_path[ds["id"]]] = _frontmatter(fm) + "\n" + "\n".join(body) + "\n"

    def index(section: str, entries: list[tuple[str, str, str]]) -> str:
        return f"# {section}\n\n" + "\n".join(f"* [{title}]({href}) - {desc}" for title, href, desc in entries) + "\n"

    files["object-types/index.md"] = index("Object types", [
        (t["name"], type_path[tid].split("/", 1)[1], f"{d['counts'].get(tid, 0)} objects, {len(t['properties'])} properties")
        for tid, t in types.items()])
    files["datasets/index.md"] = index("Datasets", [
        (ds["name"], ds_path[ds["id"]].split("/", 1)[1], f"{ds['row_count']} rows from {ds.get('filename') or 'a file'}")
        for ds in d["datasets"]])
    root = _frontmatter({"okf_version": OKF_VERSION, "title": f"{ws_name} (DataGram)",
                         "description": f"Ontology DataGram discovered for the '{ws_name}' workspace: object types, "
                                        "relationships, datasets and how each column was mapped. Use it to understand "
                                        "or query this workspace's data.",
                         "x-datagram-workspace": ws})
    files["index.md"] = root + "\n" + index("Contents", [
        ("Object types", "object-types/", f"{len(types)} types discovered from the data"),
        ("Datasets", "datasets/", f"{len(d['datasets'])} tables and documents that feed them"),
        ("Change log", "log.md", f"{len(d['changes'])} ontology changes")])
    files["log.md"] = _log(d["changes"])
    return files


def _log(changes: list[dict]) -> str:
    by_day: dict[str, list[str]] = defaultdict(list)
    for c in sorted(changes, key=lambda x: x["version"], reverse=True):
        ch = c["change"] or {}
        op = ch.get("op", "change")
        # The bundle holds no metrics, rules and actions, and a label can hide their names from whoever reads it.
        what = "" if op.endswith(("_metric", "_rule", "_action_type")) else ch.get("type") or ch.get("name") or ch.get("column") or ""
        word = "Creation" if op.startswith("create") else "Update"
        detail = op.replace("_", " ")
        if ch.get("properties"):
            detail += f" ({', '.join(map(str, ch['properties'][:8]))})"
        actor = "system" if c["actor"] == "system" else "a workspace editor"
        by_day[_ts(c["created_at"])[:10]].append(f"* **{word}**: v{c['version']} {detail} {what} by {actor}.")
    out = ["# Ontology Update Log", ""]
    for day in sorted(by_day, reverse=True):
        out += [f"## {day}", *by_day[day], ""]
    return "\n".join(out).rstrip() + "\n"


def okf_zip(files: dict[str, str], root: str = "datagram-okf") -> bytes:
    """Deterministic zip: fixed member order and timestamps, so equal bundles give equal bytes."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted(files):
            info = zipfile.ZipInfo(f"{root}/{path}", date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, files[path].encode("utf-8"))
    return buf.getvalue()


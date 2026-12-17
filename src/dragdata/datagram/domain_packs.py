"""Domain packs: domain-specific ontologies and data that plug into DataGram Core.

The first pack is the existing IRS tax knowledge graph (``dragdata.tax_catalog``). Importing
it projects one tax year of the bitemporal catalogue into a workspace as typed objects and
links, keeping each node's IRS source reference as provenance. The tax calculation engine,
rule versions and Foundry exports stay in their original modules and endpoints (``/v2/*``).
"""
from __future__ import annotations

import sqlalchemy as sa

from . import db as T
from .pipeline import ensure_link_type, ensure_object_type, jsonable, link_type_id_for, object_id_for, type_id_for
from .profiling import norm_name

PACKS = {
    "irs-tax": {
        "id": "irs-tax", "name": "IRS tax knowledge graph (Form 1040, 2024–2025)",
        "description": "Tax years, IRS fields, rule versions, calculations, evidence and output fields from the "
                       "existing DragData temporal catalogue, with IRS source references. Synthetic/public data only; "
                       "not every tax calculation is supported (see SUPPORTED_SCOPE_FORM1040.md).",
        "years": [2024, 2025], "engine_endpoints": ["/v2/calculate/synthetic", "/v2/lineage/{node}", "/v2/compare/{node}"],
    }
}


def list_packs() -> list[dict]:
    return list(PACKS.values())


def import_pack(conn, ws: str, pack: str, tax_year: int = 2025) -> dict:
    if pack not in PACKS:
        raise KeyError(pack)
    from ..tax_catalog import build_catalog

    kg, _ = build_catalog()
    g = kg.snapshot(tax_year, None)
    kinds = sorted({d["kind"] for _, d in g.nodes(data=True)})
    type_ids = {}
    for kind in kinds:
        concept = "tax " + norm_name(kind)
        type_ids[kind] = ensure_object_type(
            conn, ws, concept, key_property="nodeId", title_property="label",
            properties=[{"name": n, "type": "text", "sources": ["irs-tax pack"]} for n in
                        ("nodeId", "label", "kind", "validFrom", "validTo", "sourceReference", "sourceTitle",
                         "verificationStatus", "formula")],
            origin="domain_pack", description=f"IRS tax pack: {kind}")
    existing = set(conn.execute(sa.select(T.objects.c.id).where(T.objects.c.workspace_id == ws)).scalars())
    created = 0
    obj_rows, as_rows = [], []
    for nid, d in g.nodes(data=True):
        tid = type_ids[d["kind"]]
        oid = object_id_for(ws, tid, nid.casefold())
        props = {"nodeId": nid, "label": d.get("label"), "kind": d["kind"], "validFrom": d.get("valid_from"),
                 "validTo": d.get("valid_to"), "sourceReference": d.get("source_reference"),
                 "sourceTitle": d.get("source_title"), "verificationStatus": d.get("verification_status")}
        if oid not in existing:
            created += 1
            obj_rows.append({"id": oid, "workspace_id": ws, "object_type_id": tid, "key_value": nid.casefold()[:300],
                             "title": (d.get("label") or nid)[:400], "properties": jsonable(props), "conflicts": [],
                             "status": "active", "version": 1, "source_count": 1, "is_stub": False,
                             "created_at": T.now(), "updated_at": T.now()})
            for k, v in props.items():
                as_rows.append({"id": T.new_id("as"), "workspace_id": ws, "object_id": oid, "original_object_id": oid,
                                "property": k, "value": jsonable(v), "record_id": None, "file_id": None,
                                "source_column": None, "transform": "domain_pack:irs-tax", "active": True,
                                "location": {"pack": pack, "tax_year": tax_year, "source": d.get("source_reference"),
                                             "source_title": d.get("source_title")}, "created_at": T.now()})
    if obj_rows:
        conn.execute(T.objects.insert(), obj_rows)
    for i in range(0, len(as_rows), 1000):
        conn.execute(T.assertions.insert(), as_rows[i:i + 1000])
    links = 0
    existing_links = set(conn.execute(sa.select(T.links.c.id).where(T.links.c.workspace_id == ws)).scalars())
    link_rows = []
    for s, t, d in g.edges(data=True):
        src_t, tgt_t = type_ids[g.nodes[s]["kind"]], type_ids[g.nodes[t]["kind"]]
        rel = d["relationship"]
        lt = link_type_id_for(ws, src_t, tgt_t, rel)
        ensure_link_type(conn, ws, src_t, tgt_t, rel, rel.replace("_", " ").title(), "IRS tax pack relationship",
                         status="approved")
        from .pipeline import _h
        sid, tid = object_id_for(ws, src_t, s.casefold()), object_id_for(ws, tgt_t, t.casefold())
        lid = f"lnk_{_h(lt, sid, tid)}"
        if lid in existing_links:
            continue
        existing_links.add(lid)
        links += 1
        link_rows.append({"id": lid, "workspace_id": ws, "link_type_id": lt, "source_id": sid, "target_id": tid,
                          "status": "active", "evidence": jsonable([{"pack": pack, "source": d.get("source_reference"),
                                                                     "formula": d.get("formula"),
                                                                     "rule_version": d.get("rule_version")}]),
                          "created_at": T.now(), "updated_at": T.now()})
    if link_rows:
        conn.execute(T.links.insert(), link_rows)
    _ = type_id_for
    return {"pack": pack, "tax_year": tax_year, "object_types": len(kinds), "objects_created": created,
            "links_created": links, "nodes_in_snapshot": g.number_of_nodes(), "edges_in_snapshot": g.number_of_edges()}

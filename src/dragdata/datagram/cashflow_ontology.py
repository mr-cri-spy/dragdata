"""Project CashFlow records into DataGram Core's governed ontology and graph.

CashFlow keeps its operational tables as the write model. This module creates a deterministic
semantic projection into the shared graph so Graph, Ontology, object detail and Lineage all use
the same workspace-scoped graph as ordinary DataGram ingestions.

No fuzzy identity merge or financial inference is performed here. Every projected assertion and
edge retains the source record, filename, row/sheet location and (when supplied) source column.
"""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import db as T
from . import knowledge, link_history
from .pipeline import ensure_link_type, ensure_object_type, jsonable, object_id_for, recompute_objects, type_id_for

ORIGIN = "cashflow_domain_pack"
PROJECTION_VERSION = "cashflow_ontology_v1"
STREAM = {"yield_per": 1000}


def _hash(*parts: str, size: int = 20) -> str:
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:size]


def _text(value: Any) -> str | None:
    if value is None:
        return None
    result = str(value).strip()
    return result or None


def _key(value: Any) -> str | None:
    value = _text(value)
    return value.casefold() if value else None


def _decimal(value: Any) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    raw = str(value).strip().replace(",", "").replace("₹", "").replace("$", "").replace("€", "")
    if not raw:
        return None
    negative = raw.startswith("(") and raw.endswith(")")
    raw = raw[1:-1] if negative else raw
    try:
        amount = Decimal(raw)
    except (InvalidOperation, ValueError):
        return _text(value)
    if negative:
        amount = -amount
    return format(amount, "f")


def _date(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    raw = str(value).strip()
    if not raw:
        return None
    try:
        return date.fromisoformat(raw[:10]).isoformat()
    except ValueError:
        return raw


def _present(value: Any) -> bool:
    return value is not None and (not isinstance(value, str) or bool(value.strip()))


def _json_key(value: Any) -> str:
    return json.dumps(jsonable(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


# Properties are deliberately explicit. Unknown fields remain in the CashFlow source record and
# are not silently promoted into business semantics.
TYPE_DEFS: dict[str, dict[str, Any]] = {
    "customer": {
        "name": "Customer", "key": "identity", "title": "name",
        "description": "A customer or remitting business referenced by order-to-cash evidence.",
        "properties": [("identity", "text", ["identifier"]), ("name", "text", ["entity_name"]), ("customer_id", "text", ["identifier"])],
    },
    "purchase_order": {
        "name": "Purchase Order", "key": "reference", "title": "reference",
        "description": "A customer purchase-order reference associated with a sales order or invoice.",
        "properties": [("reference", "text", ["identifier"]), ("amount", "decimal", ["monetary"]),
                       ("order_date", "date", ["temporal"])],
    },
    "sales_order": {
        "name": "Sales Order", "key": "reference", "title": "reference",
        "description": "A supplier sales order in the customer order-to-cash lifecycle.",
        "properties": [("reference", "text", ["identifier"]), ("order_date", "date", ["temporal"]),
                       ("po_amount", "decimal", ["monetary"]), ("po_reference", "text", ["identifier"])],
    },
    "delivery": {
        "name": "Delivery", "key": "reference", "title": "reference",
        "description": "A dispatch or delivery record associated with a sales order.",
        "properties": [("reference", "text", ["identifier"]), ("delivery_date", "date", ["temporal"]),
                       ("delivered_amount", "decimal", ["monetary"]), ("pod_reference", "text", ["identifier"])],
    },
    "proof_of_delivery": {
        "name": "Proof of Delivery", "key": "reference", "title": "reference",
        "description": "A proof-of-delivery reference. A reference alone is not treated as verified proof.",
        "properties": [("reference", "text", ["identifier"])],
    },
    "sales_invoice": {
        "name": "Sales Invoice", "key": "source_identity", "title": "invoice_number",
        "description": "A source-distinct sales invoice record; duplicate invoice numbers remain separate objects.",
        "properties": [("source_identity", "text", ["identifier"]), ("invoice_number", "text", ["identifier"]),
                       ("amount", "decimal", ["monetary"]), ("paid_amount", "decimal", ["monetary"]),
                       ("invoice_date", "date", ["temporal"]), ("due_date", "date", ["temporal"]),
                       ("order_reference", "text", ["identifier"]), ("po_reference", "text", ["identifier"]),
                       ("currency", "text", ["currency"])],
    },
    "invoice_number": {
        "name": "Invoice Number", "key": "number", "title": "number",
        "description": "A shared invoice-number identity used to join receipts to invoices without guessing.",
        "properties": [("number", "text", ["identifier"])],
    },
    "payment_receipt": {
        "name": "Payment Receipt", "key": "source_identity", "title": "payment_reference",
        "description": "A customer receipt or bank-receipt record. Allocation remains evidence-based.",
        "properties": [("source_identity", "text", ["identifier"]), ("payment_reference", "text", ["identifier"]),
                       ("invoice_reference", "text", ["identifier"]), ("order_reference", "text", ["identifier"]),
                       ("amount", "decimal", ["monetary"]), ("payment_date", "date", ["temporal"]),
                       ("bank_reference", "text", ["identifier"]), ("currency", "text", ["currency"])],
    },
    "bank_reference": {
        "name": "Bank Reference", "key": "reference", "title": "reference",
        "description": "A bank transaction reference or UTR recorded against a receipt.",
        "properties": [("reference", "text", ["identifier"])],
    },
    "source_record": {
        "name": "Source Record", "key": "identity", "title": "external_id",
        "description": "An immutable identity anchor for a row or voucher imported into CashFlow.",
        "properties": [("identity", "text", ["identifier"]), ("record_type", "text", ["categorical"]), ("external_id", "text", ["identifier"]),
                       ("source_file", "text", ["source_document"]), ("origin", "text", ["categorical"]),
                       ("source_location", "json", ["provenance"]), ("source_columns", "json", ["provenance"]),
                       ("mapping_status", "text", ["review_status"])],
    },
    "cashflow_exception": {
        "name": "CashFlow Exception", "key": "fingerprint", "title": "title",
        "description": "A deterministic, explainable order-to-cash exception requiring human review.",
        "properties": [("fingerprint", "text", ["identifier"]), ("kind", "text", ["categorical"]),
                       ("title", "text", ["label"]), ("customer", "text", ["entity_name"]),
                       ("reference", "text", ["identifier"]), ("order_reference", "text", ["identifier"]),
                       ("exposure", "decimal", ["monetary"]), ("age_days", "integer", ["duration"]),
                       ("priority_score", "integer", ["score"]), ("priority", "text", ["risk_band"]),
                       ("score_factors", "json", ["explanation"]), ("explanation", "text", ["explanation"]),
                       ("recommendation", "text", ["review_guidance"]), ("status", "text", ["workflow_status"])],
    },
}

# Relation definitions are part of the domain ontology, not inferred from display labels.
RELATIONS: dict[str, tuple[str, str, str, str, str]] = {
    "has_customer": ("sales_order", "customer", "has customer", "Has customer", "The source record names this customer."),
    "invoice_customer": ("sales_invoice", "customer", "has customer", "Has customer", "The invoice source record names this customer."),
    "delivery_customer": ("delivery", "customer", "has customer", "Has customer", "The delivery source record names this customer."),
    "receipt_customer": ("payment_receipt", "customer", "has customer", "Has customer", "The receipt source record names this customer."),
    "order_po": ("sales_order", "purchase_order", "references purchase order", "References purchase order", "The sales order contains this PO reference."),
    "invoice_po": ("sales_invoice", "purchase_order", "references purchase order", "References purchase order", "The invoice contains this PO reference."),
    "delivery_order": ("delivery", "sales_order", "fulfils order", "Fulfils order", "The delivery identifies this sales order."),
    "invoice_order": ("sales_invoice", "sales_order", "bills order", "Bills order", "The invoice identifies this sales order."),
    "delivery_pod": ("delivery", "proof_of_delivery", "has proof of delivery reference", "Has POD reference", "The delivery carries this proof-of-delivery reference."),
    "invoice_number": ("sales_invoice", "invoice_number", "has invoice number", "Has invoice number", "The invoice source record declares this invoice number."),
    "receipt_invoice_number": ("payment_receipt", "invoice_number", "references invoice number", "References invoice number", "The receipt allocation references this invoice number."),
    "receipt_allocated_invoice": ("payment_receipt", "sales_invoice", "allocated to invoice", "Allocated to invoice", "A receipt references an invoice number that resolves to exactly one invoice record."),
    "receipt_bank": ("payment_receipt", "bank_reference", "has bank reference", "Has bank reference", "The receipt source record contains this bank reference."),
    "exception_source": ("cashflow_exception", "source_record", "supported by source record", "Supported by source record", "The exception evidence identifies this imported source record."),
    "exception_customer": ("cashflow_exception", "customer", "affects customer", "Affects customer", "The exception analysis identifies this customer."),
    "exception_invoice": ("cashflow_exception", "sales_invoice", "affects invoice", "Affects invoice", "The exception evidence identifies this invoice."),
    "exception_order": ("cashflow_exception", "sales_order", "affects order", "Affects order", "The exception evidence identifies this sales order."),
    "exception_delivery": ("cashflow_exception", "delivery", "affects delivery", "Affects delivery", "The exception evidence identifies this delivery."),
    "exception_payment": ("cashflow_exception", "payment_receipt", "affects receipt", "Affects receipt", "The exception evidence identifies this receipt."),
    "exception_invoice_number": ("cashflow_exception", "invoice_number", "affects invoice number", "Affects invoice number", "The exception analysis uses this invoice-number identity."),
}


# Which imported field supplies each projected property. ``_source_columns`` is keyed by imported
# field, so lineage needs this to name the customer's own column ("Voucher Amount") for a property.
_SHARED_FIELDS = {"customer": {"identity": "customer_id", "name": "customer", "customer_id": "customer_id"},
                  "sales_order": {"reference": "order_ref"}, "purchase_order": {"reference": "po_ref"},
                  "proof_of_delivery": {"reference": "pod_ref"}, "bank_reference": {"reference": "bank_ref"}}
PROPERTY_FIELDS: dict[str, dict[str, dict[str, str]]] = {
    "order": {"sales_order": {"reference": "order_ref", "po_reference": "po_ref"},
              "purchase_order": {"reference": "po_ref", "amount": "po_amount"}},
    "delivery": {"delivery": {"reference": "delivery_ref", "pod_reference": "pod_ref"}},
    "invoice": {"sales_invoice": {"source_identity": "external_id", "amount": "invoice_amount",
                                  "order_reference": "order_ref", "po_reference": "po_ref"},
                "invoice_number": {"number": "invoice_number"}},
    "payment": {"payment_receipt": {"source_identity": "external_id", "payment_reference": "payment_ref",
                                    "invoice_reference": "invoice_ref", "order_reference": "order_ref",
                                    "amount": "payment_amount", "bank_reference": "bank_ref"},
                "invoice_number": {"number": "invoice_ref"}},
}


def _source_field(record_type: str | None, concept: str, prop: str, source_columns: dict[str, str]) -> str:
    """The customer's column for a projected property, or the imported field name when unmapped."""
    fields = PROPERTY_FIELDS.get(record_type or "", {}).get(concept) or _SHARED_FIELDS.get(concept, {})
    field = fields.get(prop, prop)
    if concept == "customer" and prop == "identity" and field not in source_columns:
        field = "customer"  # without a customer ID the identity is the customer name
    return source_columns.get(field) or field


def _type_name(label: str) -> str:
    """"Proof of Delivery" -> "ProofOfDelivery", keeping inner capitals such as "CashFlow"."""
    return "".join(word[:1].upper() + word[1:] for word in label.split())


def _property_definitions(concept: str) -> list[dict[str, Any]]:
    return [{"name": name, "type": kind, "semantic": semantic, "sources": ["CashFlow domain model"]}
            for name, kind, semantic in TYPE_DEFS[concept]["properties"]]


class _Nodes:
    """The pack's objects, read once and written in batches, so a large import is not one query per row."""

    def __init__(self, conn: Connection, ws: str, affected: set[str], stats: dict[str, int]) -> None:
        o = T.objects.c
        self.conn, self.ws, self.affected, self.stats = conn, ws, affected, stats
        self.types = {concept: type_id_for(ws, concept) for concept in TYPE_DEFS}
        self.known = {r.id: r for r in conn.execute(sa.select(o.id, o.is_stub, o.merged_into, o.status).where(
            o.workspace_id == ws, o.object_type_id.in_(self.types.values())))}
        self.new: dict[str, dict[str, Any]] = {}
        self.enriched: set[str] = set()

    def id_for(self, concept: str, key: str) -> str:
        return object_id_for(self.ws, self.types[concept], key)

    def exists(self, oid: str) -> bool:
        return oid in self.known or oid in self.new

    def ensure(self, concept: str, key: str, title: str, stub: bool) -> str:
        oid = self.id_for(concept, key)
        if oid in self.new:
            self.new[oid]["is_stub"] = self.new[oid]["is_stub"] and stub
            return oid
        row = self.known.get(oid)
        if row is None:
            self.new[oid] = {
                "id": oid, "workspace_id": self.ws, "object_type_id": self.types[concept], "key_value": key[:300],
                "title": title[:400], "properties": {}, "conflicts": [], "status": "active", "version": 0,
                "source_count": 0, "is_stub": stub, "created_at": T.now(), "updated_at": T.now()}
            self.affected.add(oid)
            self.stats["objects_created"] += 1
            return oid
        seen = {oid}
        while row and row.merged_into and row.merged_into not in seen:  # a person merged it: use the survivor
            seen.add(row.merged_into)
            oid, row = row.merged_into, self.known.get(row.merged_into)
        if row and row.status == "retired":
            self.affected.add(oid)
        if row and row.is_stub and not stub and oid not in self.enriched:
            self.enriched.add(oid)
            self.affected.add(oid)
            self.stats["stubs_enriched"] += 1
        return oid

    def write(self) -> None:
        for part in _parts(list(self.new.values())):
            self.conn.execute(T.objects.insert(), part)
        for part in _parts(sorted(self.enriched)):
            self.conn.execute(T.objects.update().where(T.objects.c.id.in_(part)).values(is_stub=False, updated_at=T.now()))
            self.conn.execute(T.object_described.insert(), [
                {"id": T.new_id("od"), "object_id": x, "since": T.now()} for x in part])


def _parts(items: list, size: int = 500) -> list[list]:
    return [items[i:i + size] for i in range(0, len(items), size)]


def _relation_type(conn: Connection, ws: str, key: str, cache: dict[str, str]) -> str:
    if key in cache:
        return cache[key]
    src_concept, dst_concept, via, name, rationale = RELATIONS[key]
    lid = ensure_link_type(conn, ws, type_id_for(ws, src_concept), type_id_for(ws, dst_concept),
                           via, name, rationale, status="approved")
    cache[key] = lid
    return lid


def sync(conn: Connection, ws: str, removed: set[str] | None = None) -> dict[str, Any]:
    """Bring the graph in line with the stored records and cases. ``removed`` names records just deleted."""
    r, x = T.cashflow_records, T.cashflow_exceptions
    return project_cashflow_ontology(
        conn, ws, [dict(row) for row in conn.execute(sa.select(r).where(r.c.workspace_id == ws)).mappings()],
        [dict(row) for row in conn.execute(sa.select(x).where(x.c.workspace_id == ws)).mappings()], removed)


def project_cashflow_ontology(conn: Connection, ws: str, records: list[dict[str, Any]],
                              exceptions: list[dict[str, Any]], removed: set[str] | None = None) -> dict[str, Any]:
    """Idempotently project CashFlow's current records and exceptions into DataGram Core.

    What a record in ``removed`` said no longer holds, and an object only it spoke of is retired.
    """
    if not records and not exceptions and not removed:
        return {"objects_created": 0, "stubs_enriched": 0, "links_created": 0,
                "links_updated": 0, "assertions_created": 0, "assertions_deactivated": 0,
                "objects_recomputed": 0, "node_types": 0, "link_types": 0}

    stats = {"objects_created": 0, "stubs_enriched": 0, "links_created": 0,
             "links_updated": 0, "assertions_created": 0, "assertions_deactivated": 0,
             "objects_recomputed": 0}
    affected: set[str] = set()
    for concept, definition in TYPE_DEFS.items():
        ensure_object_type(
            conn, ws, concept, key_property=definition["key"], title_property=definition["title"],
            properties=_property_definitions(concept), origin=ORIGIN, status="approved",
            description=definition["description"], name=_type_name(definition["name"]))

    nodes = _Nodes(conn, ws, affected, stats)
    link_cache: dict[str, str] = {}
    managed_link_types = {_relation_type(conn, ws, key, link_cache) for key in RELATIONS}
    for concept in TYPE_DEFS:
        if concept in {"source_record", "cashflow_exception"}:
            continue
        relation_key = "evidence_" + concept
        via = "evidences " + TYPE_DEFS[concept]["name"].lower()
        lid = ensure_link_type(
            conn, ws, type_id_for(ws, "source_record"), type_id_for(ws, concept), via,
            "Evidence for " + TYPE_DEFS[concept]["name"],
            "This imported source record asserts values on the linked semantic object.",
            status="approved")
        link_cache[relation_key] = lid
        managed_link_types.add(lid)
    expected_edges: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    desired_assertions: dict[str, dict[str, Any]] = {}
    current_projection_ids = {str(r["id"]) for r in records} | {str(e["id"]) for e in exceptions} | (removed or set())
    source_nodes: dict[tuple[str, str], str] = {}
    record_entities: dict[tuple[str, str], list[tuple[str, str]]] = defaultdict(list)
    customer_nodes: dict[str, str] = {}
    invoice_objects: dict[str, list[str]] = defaultdict(list)
    payment_context: list[tuple[dict[str, Any], str, str]] = []

    def add_assertion(oid: str, projection_id: str, property_name: str, value: Any, *,
                      source_file: str | None, source_record_id: str | None,
                      record_type: str | None, external_id: str | None,
                      source_location: dict[str, Any] | None, source_column: str | None,
                      derived: bool = False) -> None:
        if not _present(value):
            return
        location: dict[str, Any] = {
            "source": "cashflow-derived" if derived else "cashflow",
            "file": source_file or ("CashFlow exception analysis" if derived else "Unknown source"),
            "projection_source_id": projection_id,
        }
        if source_record_id:
            location["source_record_id"] = source_record_id
        if record_type:
            location["record_type"] = record_type
        if external_id:
            location["external_id"] = external_id
        if source_location:
            location.update({k: v for k, v in source_location.items() if v is not None})
            location["source"] = "cashflow"
            location["file"] = source_file or str(source_location.get("file") or "Unknown source")
            location["projection_source_id"] = projection_id
            if source_record_id:
                location["source_record_id"] = source_record_id
            if record_type:
                location["record_type"] = record_type
            if external_id:
                location["external_id"] = external_id
        canonical = jsonable(value)
        assertion_id = "as_cf_" + _hash(ws, projection_id, oid, property_name, source_column or "", _json_key(canonical))
        desired_assertions[assertion_id] = {
            "id": assertion_id, "workspace_id": ws, "object_id": oid, "original_object_id": oid,
            "property": property_name, "value": canonical, "record_id": None, "file_id": None,
            "source_column": source_column, "transform": PROJECTION_VERSION,
            "location": jsonable(location), "active": True, "job_id": None, "created_at": T.now(),
        }

    def add_link(relation: str, src: str, dst: str, evidence: dict[str, Any]) -> None:
        if not src or not dst or src == dst:
            return
        lid = _relation_type(conn, ws, relation, link_cache)
        key = (lid, src, dst)
        proof = {"projection": "cashflow", "source": "cashflow", **jsonable(evidence)}
        if proof not in expected_edges[key] and len(expected_edges[key]) < 50:
            expected_edges[key].append(proof)

    def add_entity(concept: str, key: str | None, title: str, props: dict[str, Any], *,
                   projection_id: str, source_file: str | None = None,
                   source_record_id: str | None = None, record_type: str | None = None,
                   external_id: str | None = None, source_location: dict[str, Any] | None = None,
                   source_columns: dict[str, str] | None = None, stub: bool = False,
                   derived: bool = False) -> str | None:
        normal = _key(key)
        if not normal:
            return None
        oid = nodes.ensure(concept, normal, title or normal, stub)
        for prop, value in props.items():
            column = _source_field(record_type, concept, prop, source_columns or {})
            add_assertion(oid, projection_id, prop, value, source_file=source_file,
                          source_record_id=source_record_id, record_type=record_type,
                          external_id=external_id, source_location=source_location,
                          source_column=column, derived=derived)
        if source_record_id:
            src_oid = source_nodes.get((record_type or "", external_id or ""))
            if src_oid:
                rel = "evidence_" + concept
                lid = link_cache[rel]
                add_link_custom(lid, src_oid, oid, {
                    "source_record_id": source_record_id, "source_file": source_file,
                    "record_type": record_type, "external_id": external_id,
                    "location": _location(source_file, source_location, record_type, external_id, source_record_id),
                })
        record_entities[(record_type or "", external_id or "")].append((concept, oid))
        return oid

    def add_link_custom(lid: str, src: str, dst: str, evidence: dict[str, Any]) -> None:
        key = (lid, src, dst)
        proof = {"projection": "cashflow", "source": "cashflow", **jsonable(evidence)}
        if proof not in expected_edges[key] and len(expected_edges[key]) < 50:
            expected_edges[key].append(proof)

    def _location(source_file: str | None, location: dict[str, Any] | None,
                  record_type: str | None, external_id: str | None,
                  source_record_id: str | None) -> dict[str, Any]:
        out = dict(location or {})
        out.update({"file": source_file or "Unknown source", "source": "cashflow"})
        if record_type:
            out["record_type"] = record_type
        if external_id:
            out["external_id"] = external_id
        if source_record_id:
            out["source_record_id"] = source_record_id
        return out

    # Precompute invoice-number multiplicity. Duplicate invoice numbers remain distinct invoices.
    for record in records:
        if record.get("record_type") == "invoice":
            attrs = record.get("attributes") or {}
            number = _key(attrs.get("invoice_number") or record.get("external_id"))
    for record in records:
        if record.get("record_type") == "invoice":
            attrs = record.get("attributes") or {}
            number = _key(attrs.get("invoice_number") or record.get("external_id"))
            if number:
                invoice_objects.setdefault(number, [])

    for record in records:
        record_type = str(record.get("record_type") or "")
        external_id = str(record.get("external_id") or "")
        record_id = str(record.get("id") or "")
        source_file = str(record.get("source_file") or "Unknown source")
        attrs = dict(record.get("attributes") or {})
        source_location = attrs.get("_source_location") if isinstance(attrs.get("_source_location"), dict) else {}
        source_columns = attrs.get("_source_columns") if isinstance(attrs.get("_source_columns"), dict) else {}
        location = _location(source_file, source_location, record_type, external_id, record_id)
        if not record_id or not external_id or record_type not in {"order", "delivery", "invoice", "payment"}:
            continue

        source_oid = nodes.ensure(
            "source_record", record_type + ":" + (_key(external_id) or external_id), external_id, False)
        source_nodes[(record_type, external_id)] = source_oid
        source_props = {
            "identity": record_type + ":" + (_key(external_id) or external_id),
            "record_type": record_type, "external_id": external_id, "source_file": source_file,
            "origin": record.get("origin") or "imported", "source_location": source_location,
            "source_columns": source_columns, "mapping_status": attrs.get("_mapping_status") or "imported",
        }
        for prop, value in source_props.items():
            add_assertion(source_oid, record_id, prop, value, source_file=source_file,
                          source_record_id=record_id, record_type=record_type, external_id=external_id,
                          source_location=source_location, source_column=None)

        evidence = {"source_record_id": record_id, "source_file": source_file,
                    "record_type": record_type, "external_id": external_id, "location": location}
        customer_name = _text(attrs.get("customer"))
        customer_identity = _text(attrs.get("customer_id")) or customer_name
        customer_oid = None
        if customer_identity:
            customer_key = ("id:" + _key(attrs.get("customer_id"))) if _text(attrs.get("customer_id")) else ("name:" + (_key(customer_name) or ""))
            customer_oid = add_entity("customer", customer_key, customer_name or customer_identity,
                                      {"identity": customer_key, "name": customer_name,
                                       "customer_id": _text(attrs.get("customer_id"))},
                                      projection_id=record_id, source_file=source_file, source_record_id=record_id,
                                      record_type=record_type, external_id=external_id, source_location=source_location,
                                      source_columns=source_columns)
            if customer_oid and customer_name:
                customer_nodes[_key(customer_name) or ""] = customer_oid
        business_oid: str | None = None

        if record_type == "order":
            reference = _text(attrs.get("order_ref")) or external_id
            business_oid = add_entity(
                "sales_order", reference, reference,
                {"reference": reference, "order_date": _date(attrs.get("order_date")),
                 "po_amount": _decimal(attrs.get("po_amount")), "po_reference": _text(attrs.get("po_ref"))},
                projection_id=record_id, source_file=source_file, source_record_id=record_id,
                record_type=record_type, external_id=external_id, source_location=source_location,
                source_columns=source_columns)
            po_ref = _text(attrs.get("po_ref"))
            if business_oid and po_ref:
                po_oid = add_entity("purchase_order", po_ref, po_ref,
                                    {"reference": po_ref, "amount": _decimal(attrs.get("po_amount")),
                                     "order_date": _date(attrs.get("order_date"))},
                                    projection_id=record_id, source_file=source_file, source_record_id=record_id,
                                    record_type=record_type, external_id=external_id, source_location=source_location,
                                    source_columns=source_columns)
                if po_oid:
                    add_link("order_po", business_oid, po_oid, evidence)
            if business_oid and customer_oid:
                add_link("has_customer", business_oid, customer_oid, evidence)

        elif record_type == "delivery":
            reference = _text(attrs.get("delivery_ref")) or external_id
            business_oid = add_entity(
                "delivery", reference, reference,
                {"reference": reference, "delivery_date": _date(attrs.get("delivery_date")),
                 "delivered_amount": _decimal(attrs.get("delivered_amount")),
                 "pod_reference": _text(attrs.get("pod_ref"))},
                projection_id=record_id, source_file=source_file, source_record_id=record_id,
                record_type=record_type, external_id=external_id, source_location=source_location,
                source_columns=source_columns)
            order_ref = _text(attrs.get("order_ref"))
            if order_ref and business_oid:
                order_oid = add_entity("sales_order", order_ref, order_ref, {"reference": order_ref},
                                       projection_id=record_id, source_file=source_file, source_record_id=record_id,
                                       record_type=record_type, external_id=external_id, source_location=source_location,
                                       source_columns=source_columns, stub=True)
                if order_oid:
                    add_link("delivery_order", business_oid, order_oid, evidence)
            pod_ref = _text(attrs.get("pod_ref"))
            if pod_ref and business_oid:
                pod_oid = add_entity("proof_of_delivery", pod_ref, pod_ref, {"reference": pod_ref},
                                     projection_id=record_id, source_file=source_file, source_record_id=record_id,
                                     record_type=record_type, external_id=external_id, source_location=source_location,
                                     source_columns=source_columns, stub=True)
                if pod_oid:
                    add_link("delivery_pod", business_oid, pod_oid, evidence)
            if business_oid and customer_oid:
                add_link("delivery_customer", business_oid, customer_oid, evidence)

        elif record_type == "invoice":
            invoice_number = _text(attrs.get("invoice_number")) or external_id
            business_oid = add_entity(
                "sales_invoice", external_id, invoice_number,
                {"source_identity": external_id, "invoice_number": invoice_number,
                 "amount": _decimal(attrs.get("invoice_amount")), "paid_amount": _decimal(attrs.get("paid_amount")),
                 "invoice_date": _date(attrs.get("invoice_date")), "due_date": _date(attrs.get("due_date")),
                 "order_reference": _text(attrs.get("order_ref")), "po_reference": _text(attrs.get("po_ref")),
                 "currency": _text(attrs.get("currency"))},
                projection_id=record_id, source_file=source_file, source_record_id=record_id,
                record_type=record_type, external_id=external_id, source_location=source_location,
                source_columns=source_columns)
            number_key = _key(invoice_number)
            if business_oid and number_key:
                invoice_objects[number_key].append(business_oid)
                number_oid = add_entity("invoice_number", number_key, invoice_number,
                                        {"number": invoice_number}, projection_id=record_id,
                                        source_file=source_file, source_record_id=record_id,
                                        record_type=record_type, external_id=external_id,
                                        source_location=source_location, source_columns=source_columns)
                if number_oid:
                    add_link("invoice_number", business_oid, number_oid, evidence)
            order_ref = _text(attrs.get("order_ref"))
            if order_ref and business_oid:
                order_oid = add_entity("sales_order", order_ref, order_ref, {"reference": order_ref},
                                       projection_id=record_id, source_file=source_file, source_record_id=record_id,
                                       record_type=record_type, external_id=external_id, source_location=source_location,
                                       source_columns=source_columns, stub=True)
                if order_oid:
                    add_link("invoice_order", business_oid, order_oid, evidence)
            po_ref = _text(attrs.get("po_ref"))
            if po_ref and business_oid:
                po_oid = add_entity("purchase_order", po_ref, po_ref, {"reference": po_ref},
                                    projection_id=record_id, source_file=source_file, source_record_id=record_id,
                                    record_type=record_type, external_id=external_id, source_location=source_location,
                                    source_columns=source_columns, stub=True)
                if po_oid:
                    add_link("invoice_po", business_oid, po_oid, evidence)
            if business_oid and customer_oid:
                add_link("invoice_customer", business_oid, customer_oid, evidence)

        elif record_type == "payment":
            reference = _text(attrs.get("payment_ref")) or external_id
            business_oid = add_entity(
                "payment_receipt", external_id, reference,
                {"source_identity": external_id, "payment_reference": reference,
                 "invoice_reference": _text(attrs.get("invoice_ref")),
                 "order_reference": _text(attrs.get("order_ref")),
                 "amount": _decimal(attrs.get("payment_amount")), "payment_date": _date(attrs.get("payment_date")),
                 "bank_reference": _text(attrs.get("bank_ref")), "currency": _text(attrs.get("currency"))},
                projection_id=record_id, source_file=source_file, source_record_id=record_id,
                record_type=record_type, external_id=external_id, source_location=source_location,
                source_columns=source_columns)
            invoice_ref = _text(attrs.get("invoice_ref"))
            if invoice_ref:
                number_key = _key(invoice_ref) or invoice_ref
                number_oid = add_entity("invoice_number", number_key, invoice_ref, {"number": invoice_ref},
                                        projection_id=record_id, source_file=source_file, source_record_id=record_id,
                                        record_type=record_type, external_id=external_id,
                                        source_location=source_location, source_columns=source_columns,
                                        stub=not bool(invoice_objects.get(number_key)))
                if business_oid and number_oid:
                    add_link("receipt_invoice_number", business_oid, number_oid, evidence)
            bank_ref = _text(attrs.get("bank_ref"))
            if bank_ref:
                bank_oid = add_entity("bank_reference", bank_ref, bank_ref, {"reference": bank_ref},
                                      projection_id=record_id, source_file=source_file, source_record_id=record_id,
                                      record_type=record_type, external_id=external_id,
                                      source_location=source_location, source_columns=source_columns, stub=True)
                if business_oid and bank_oid:
                    add_link("receipt_bank", business_oid, bank_oid, evidence)
            if business_oid and customer_oid:
                add_link("receipt_customer", business_oid, customer_oid, evidence)
            payment_context.append((record, business_oid or "", record_id))

        if business_oid:
            record_entities[(record_type, external_id)].append((record_type, business_oid))

    # A direct receipt -> invoice edge is only asserted when the invoice number resolves uniquely.
    # Duplicate invoice numbers remain a review case; no receipt is arbitrarily attached to either copy.
    for record, payment_oid, record_id in payment_context:
        attrs = record.get("attributes") or {}
        number_key = _key(attrs.get("invoice_ref"))
        matches = invoice_objects.get(number_key or "", [])
        if payment_oid and len(matches) == 1:
            evidence = {"source_record_id": record_id, "source_file": record.get("source_file"),
                        "record_type": "payment", "external_id": record.get("external_id"),
                        "location": _location(record.get("source_file"),
                                              attrs.get("_source_location") if isinstance(attrs.get("_source_location"), dict) else {},
                                              "payment", str(record.get("external_id") or ""), record_id)}
            add_link("receipt_allocated_invoice", payment_oid, matches[0], evidence)

    record_ids = {(str(r.get("record_type") or ""), str(r.get("external_id"))): str(r.get("id")) for r in records}
    # Exceptions are first-class graph objects and link back to their exact input evidence.
    for exception in exceptions:
        exception_id = str(exception.get("id") or "")
        fingerprint = str(exception.get("fingerprint") or exception_id)
        if not exception_id or not fingerprint:
            continue
        exc_oid = nodes.ensure("cashflow_exception", fingerprint,
                               str(exception.get("title") or exception.get("kind") or "CashFlow exception"), False)
        exc_props = {
            "fingerprint": fingerprint, "kind": exception.get("kind"), "title": exception.get("title"),
            "customer": exception.get("customer"), "reference": exception.get("reference"),
            "order_reference": exception.get("order_ref"), "exposure": _decimal(exception.get("exposure")),
            "age_days": exception.get("age_days"), "priority_score": exception.get("priority_score"),
            "priority": exception.get("priority"), "score_factors": exception.get("score_factors"),
            "explanation": exception.get("explanation"), "recommendation": exception.get("recommendation"),
            "status": exception.get("status"),
        }
        for prop, value in exc_props.items():
            add_assertion(exc_oid, exception_id, prop, value, source_file=None, source_record_id=None,
                          record_type="cashflow_exception", external_id=fingerprint, source_location={"derived": True},
                          source_column=None, derived=True)

        evidence_items = exception.get("evidence") or []
        for item in evidence_items:
            record_type = str(item.get("record_type") or "")
            external_id = str(item.get("record_id") or "")
            evidence_oid = source_nodes.get((record_type, external_id))
            if evidence_oid:
                add_link("exception_source", exc_oid, evidence_oid, {
                    "source_record_id": record_ids.get((record_type, external_id)),
                    "source_file": item.get("source_file"), "record_type": record_type,
                    "external_id": external_id, "location": item.get("source_location") or {},
                    "fields": item.get("fields") or {},
                })
            for concept, object_id in record_entities.get((record_type, external_id), []):
                relation = {
                    "sales_invoice": "exception_invoice", "sales_order": "exception_order",
                    "delivery": "exception_delivery", "payment": "exception_payment",
                }.get(concept)
                if relation:
                    add_link(relation, exc_oid, object_id, {
                        "record_type": record_type, "external_id": external_id,
                        "source_file": item.get("source_file"),
                        "location": item.get("source_location") or {},
                    })

        customer = _text(exception.get("customer"))
        if customer and _key(customer):
            customer_oid = customer_nodes.get(_key(customer) or "")
            if customer_oid:
                add_link("exception_customer", exc_oid, customer_oid, {"derived_from": exception_id})
        ref = _key(exception.get("reference"))
        if ref:
            number_oid = nodes.id_for("invoice_number", ref)
            if nodes.exists(number_oid):
                add_link("exception_invoice_number", exc_oid, number_oid, {"derived_from": exception_id})

    # Persist assertions as an append-only history. Repeated projections reuse the same IDs; changed or
    # removed source values are deactivated instead of being deleted.
    # What is stored is read a part at a time and only the differences are kept, so that a daily check of a large
    # workspace fits in a small server's memory.
    q = T.assertions.c
    withdrawn: set[str] = set()
    stale: list[str] = []
    changed: list[str] = []
    stored: set[str] = set()
    for row in conn.execute(sa.select(q.id, q.object_id, q.active, q.value, q.location).where(
            q.workspace_id == ws, q.id.like("as_cf_%")), execution_options=STREAM):
        want = desired_assertions.get(row.id)
        if want is not None:
            stored.add(row.id)
            if not row.active or row.value != want["value"] or row.location != want["location"]:
                changed.append(row.id)
        elif row.active and str((row.location or {}).get("projection_source_id") or "") in current_projection_ids:
            stale.append(row.id)
            withdrawn.add(str(row.object_id))
    for part in _parts(stale):
        knowledge.stop(conn, ws, q.id.in_(part))
    affected |= withdrawn
    stats["assertions_deactivated"] = len(stale)

    nodes.write()
    fresh = [assertion_id for assertion_id in desired_assertions if assertion_id not in stored]
    for part in _parts(fresh):
        conn.execute(T.assertions.insert(), [desired_assertions[i] for i in part])
    stats["assertions_created"] = len(fresh)
    knowledge.overwritten(conn, ws, changed)
    for part in _parts(changed):
        conn.execute(T.assertions.update().where(q.id == sa.bindparam("b_id")), [
            {"b_id": i, "active": True, **{k: desired_assertions[i][k] for k in ("value", "location", "source_column", "transform")}}
            for i in part])
    affected |= {str(desired_assertions[i]["object_id"]) for i in (*fresh, *changed)}
    desired_assertions.clear()

    # Reconcile only this domain pack's edges. Other graph evidence and manually-created links survive.
    keys = {"lnk_" + _hash(*key): key for key in expected_edges}
    k = T.links.c
    have: set[str] = set()
    updates: list[dict[str, Any]] = []
    for old in conn.execute(sa.select(k.id, k.status, k.evidence).where(
            k.workspace_id == ws, k.link_type_id.in_(managed_link_types)), execution_options=STREAM):
        unrelated = [item for item in (old.evidence or []) if item.get("projection") != "cashflow"]
        status = "active"
        if old.id in keys:
            have.add(old.id)
            proof = unrelated + [item for item in expected_edges[keys[old.id]] if item not in unrelated]
        elif unrelated:
            proof = unrelated
        elif old.status == "active":
            proof, status = old.evidence, "superseded"
        else:
            continue
        if old.status != status or old.evidence != proof:
            updates.append({"b_id": old.id, "status": status, "evidence": jsonable(proof[:100]), "updated_at": T.now()})
    link_history.changing_ids(conn, [u["b_id"] for u in updates])
    for part in _parts(updates):
        conn.execute(T.links.update().where(k.id == sa.bindparam("b_id")), part)
    stats["links_updated"] = len(updates)
    inserts = [link_id for link_id in keys if link_id not in have]
    for part in _parts(inserts):
        conn.execute(T.links.insert(), [{
            "id": i, "workspace_id": ws, "link_type_id": keys[i][0], "source_id": keys[i][1], "target_id": keys[i][2],
            "status": "active", "evidence": expected_edges[keys[i]], "job_id": None, "created_at": T.now(),
            "updated_at": T.now()} for i in part])
    stats["links_created"] = len(inserts)
    expected_edges.clear()

    if affected:
        recomputed = recompute_objects(conn, ws, affected, None, "CashFlow ontology projection", withdrawn)
        stats["objects_recomputed"] = recomputed["objects_updated"]
    stats["node_types"] = len(TYPE_DEFS)
    stats["link_types"] = len(RELATIONS) + len({key for key in link_cache if key.startswith("evidence_")})
    stats["objects_total"] = int(conn.execute(sa.select(sa.func.count()).select_from(T.objects).where(
        T.objects.c.workspace_id == ws, T.objects.c.status == "active")).scalar() or 0)
    stats["links_total"] = int(conn.execute(sa.select(sa.func.count()).select_from(T.links).where(
        T.links.c.workspace_id == ws, T.links.c.status == "active")).scalar() or 0)
    return stats

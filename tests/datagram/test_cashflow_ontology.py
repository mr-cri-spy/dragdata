from __future__ import annotations

from typing import Any

H = {"x-datagram-client": "web"}


def _import(dg: Any, ws: str, records: list[dict[str, Any]]):
    return dg.client.post(
        f"/api/dg/workspaces/{ws}/cashflow/records/import",
        json={"records": records},
        headers=H,
    )


def _graph(dg: Any, ws: str) -> dict[str, Any]:
    response = dg.client.get(f"/api/dg/workspaces/{ws}/graph?limit=600", headers=H)
    assert response.status_code == 200, response.text
    return response.json()


def _stats(dg: Any, ws: str) -> dict[str, Any]:
    response = dg.client.get(f"/api/dg/workspaces/{ws}/graph/stats", headers=H)
    assert response.status_code == 200, response.text
    return response.json()


def test_cashflow_import_projects_connected_graph_and_source_lineage(dg):
    ws = dg.workspace("CashFlow ontology projection")
    records = [
        {
            "record_type": "order", "external_id": "SO-GRAPH-1", "source_file": "orders.csv",
            "origin": "imported",
            "attributes": {
                "order_ref": "SO-GRAPH-1", "customer": "Meridian Components",
                "po_ref": "PO-GRAPH-1", "po_amount": 125000, "order_date": "2026-11-01",
                "_source_location": {"sheet": "Orders", "row": 2},
                "_source_columns": {"order_ref": "Sales Order No", "po_amount": "PO Total"},
                "_mapping_status": "user_confirmed",
            },
        },
        {
            "record_type": "invoice", "external_id": "TALLY-VOUCHER-INV-1", "source_file": "daybook.xml",
            "origin": "imported",
            "attributes": {
                "invoice_number": "INV-GRAPH-1", "order_ref": "SO-GRAPH-1", "po_ref": "PO-GRAPH-1",
                "customer": "Meridian Components", "invoice_amount": "120000.50", "paid_amount": "0",
                "invoice_date": "2026-11-02", "due_date": "2026-11-30",
                "_source_location": {"sheet": "Tally Vouchers", "row": 7},
                "_source_columns": {"invoice_amount": "Voucher Amount"},
                "_mapping_status": "user_confirmed",
            },
        },
        {
            "record_type": "payment", "external_id": "TALLY-RECEIPT-1", "source_file": "receipts.xml",
            "origin": "imported",
            "attributes": {
                "payment_ref": "RCPT-1", "invoice_ref": "INV-GRAPH-1", "customer": "Meridian Components",
                "payment_amount": "40000.00", "payment_date": "2026-11-10", "bank_ref": "UTR-GRAPH-1",
                "_source_location": {"sheet": "Tally Vouchers", "row": 11},
                "_source_columns": {"payment_amount": "Receipt Amount"},
                "_mapping_status": "user_confirmed",
            },
        },
    ]

    imported = _import(dg, ws, records)
    assert imported.status_code == 200, imported.text
    projection = imported.json()["ontology_projection"]
    assert projection["objects_created"] > 0
    assert projection["links_created"] > 0
    assert projection["assertions_created"] > 0

    graph = _graph(dg, ws)
    types = {node["type"] for node in graph["nodes"]}
    assert {"Customer", "SalesOrder", "PurchaseOrder", "SalesInvoice", "InvoiceNumber",
            "PaymentReceipt", "BankReference", "SourceRecord", "CashFlowException"} <= types

    invoice = next(node for node in graph["nodes"]
                   if node["type"] == "SalesInvoice" and node["key"] == "tally-voucher-inv-1")
    edges = graph["edges"]
    assert any(edge["name"] == "Allocated to invoice" for edge in edges)
    assert any(edge["name"] == "Bills order" for edge in edges)
    assert any(edge["name"] == "Supported by source record" for edge in edges)

    detail = dg.client.get(
        f"/api/dg/workspaces/{ws}/objects/{invoice['id']}", headers=H
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["object"]["properties"]["amount"] == "120000.50"

    lineage = dg.client.get(
        f"/api/dg/workspaces/{ws}/objects/{invoice['id']}/lineage?property=amount", headers=H
    )
    assert lineage.status_code == 200, lineage.text
    chain = next(item for item in lineage.json()["chains"] if item["property"] == "amount")
    assert chain["file"] is None
    assert chain["location"]["file"] == "daybook.xml"
    assert chain["location"]["row"] == 7
    assert chain["mapping"]["column"] == "Voucher Amount"
    assert chain["location"]["external_id"] == "TALLY-VOUCHER-INV-1"

    # Every projected property names the customer's own column, or the imported field when unmapped.
    for obj_type, prop, column in [("PaymentReceipt", "amount", "Receipt Amount"), ("SalesOrder", "reference", "Sales Order No"),
                                   ("PurchaseOrder", "amount", "PO Total"), ("PaymentReceipt", "bank_reference", "bank_ref"),
                                   ("Customer", "identity", "customer")]:
        node = next(n for n in graph["nodes"] if n["type"] == obj_type)
        chains = dg.client.get(f"/api/dg/workspaces/{ws}/objects/{node['id']}/lineage?property={prop}", headers=H).json()["chains"]
        assert column in {c["mapping"]["column"] for c in chains}, (obj_type, prop)

    before = _stats(dg, ws)
    repeated = _import(dg, ws, records)
    assert repeated.status_code == 200, repeated.text
    after = _stats(dg, ws)
    assert before["objects"] == after["objects"]
    assert before["links"] == after["links"]

    repeated_lineage = dg.client.get(
        f"/api/dg/workspaces/{ws}/objects/{invoice['id']}/lineage?property=amount", headers=H
    ).json()
    active = [item for item in repeated_lineage["chains"] if item["active"]]
    assert len(active) == 1


def test_duplicate_invoice_number_stays_ambiguous_in_graph(dg):
    ws = dg.workspace("CashFlow duplicate invoice ontology")
    records = [
        {
            "record_type": "invoice", "external_id": "INV-SOURCE-A", "source_file": "invoices.csv",
            "origin": "imported",
            "attributes": {"invoice_number": "DUP-900", "customer": "Apex Motion", "invoice_amount": 74000,
                           "_source_location": {"row": 2}},
        },
        {
            "record_type": "invoice", "external_id": "INV-SOURCE-B", "source_file": "invoice-archive.csv",
            "origin": "imported",
            "attributes": {"invoice_number": "DUP-900", "customer": "Apex Motion", "invoice_amount": 74000,
                           "_source_location": {"row": 9}},
        },
        {
            "record_type": "payment", "external_id": "RECEIPT-DUP-1", "source_file": "bank.csv",
            "origin": "imported",
            "attributes": {"payment_ref": "RCPT-DUP", "invoice_ref": "DUP-900", "customer": "Apex Motion",
                           "payment_amount": 10000, "_source_location": {"row": 4}},
        },
    ]
    response = _import(dg, ws, records)
    assert response.status_code == 200, response.text
    graph = _graph(dg, ws)
    invoices = [node for node in graph["nodes"] if node["type"] == "SalesInvoice"]
    numbers = [node for node in graph["nodes"] if node["type"] == "InvoiceNumber"]
    assert len(invoices) == 2
    assert len(numbers) == 1
    assert not any(edge["name"] == "Allocated to invoice" for edge in graph["edges"])
    affected = [edge for edge in graph["edges"] if edge["name"] == "Affects invoice"]
    assert len(affected) == 2


def test_cashflow_ontology_rebuild_is_workspace_scoped_and_editor_only(dg):
    ws = dg.workspace("CashFlow projection rebuild")
    loaded = dg.client.post(f"/api/dg/workspaces/{ws}/cashflow/demo/load", headers=H)
    assert loaded.status_code == 200, loaded.text
    projection = loaded.json()["ontology_projection"]
    assert projection["objects_total"] > 0
    rebuild = dg.client.post(f"/api/dg/workspaces/{ws}/cashflow/ontology/rebuild", headers=H)
    assert rebuild.status_code == 200, rebuild.text
    assert rebuild.json()["ok"] is True
    assert rebuild.json()["ontology_projection"]["objects_total"] == projection["objects_total"]

    stranger = dg.new_user("ontology-rebuild-stranger@example.com")
    denied = stranger.post(f"/api/dg/workspaces/{ws}/cashflow/ontology/rebuild", headers=H)
    assert denied.status_code == 404


def test_projection_repairs_derived_type_names_but_keeps_editor_names(dg):
    """Workspaces projected before the naming fix hold "Sales_invoice"; a rebuild repairs it."""
    import sqlalchemy as sa

    from dragdata.datagram import db as T

    ws = dg.workspace("CashFlow type names")
    assert dg.client.post(f"/api/dg/workspaces/{ws}/cashflow/demo/load", headers=H).status_code == 200

    def rename(concept, name):
        with dg.rt.engine.begin() as conn:
            conn.execute(T.object_types.update().where(
                T.object_types.c.workspace_id == ws, T.object_types.c.concept == concept).values(name=name))

    rename("sales_invoice", "Sales_invoice")
    rename("delivery", "Dispatch")
    assert dg.client.post(f"/api/dg/workspaces/{ws}/cashflow/ontology/rebuild", headers=H).status_code == 200
    with dg.rt.engine.connect() as conn:
        names = dict(conn.execute(sa.select(T.object_types.c.concept, T.object_types.c.name).where(
            T.object_types.c.workspace_id == ws)).all())
    assert names["sales_invoice"] == "SalesInvoice"
    assert names["proof_of_delivery"] == "ProofOfDelivery"
    assert names["delivery"] == "Dispatch"

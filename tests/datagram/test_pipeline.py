"""End-to-end ingestion, ontology discovery, entity resolution, incremental updates and recovery."""
from __future__ import annotations

import hashlib
from datetime import timedelta

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T

H = {"x-datagram-client": "web"}


def objects(dg, ws, type_name=None):
    onto = dg.client.get(f"/api/dg/workspaces/{ws}/ontology").json()
    types = {t["name"]: t["id"] for t in onto["object_types"]}
    params = {"size": 200}
    if type_name:
        params["type_id"] = types[type_name]
    return dg.client.get(f"/api/dg/workspaces/{ws}/objects", params=params).json()["items"]


def by_key(items, key):
    return next(o for o in items if o["key"] == key)


def test_brief_example_cross_file_entity_resolution(dg):
    """Account 1001 -> Transaction 500 -> Product ABC across three files, with no duplicates."""
    ws = dg.workspace()
    files = dg.examples("banking")
    dg.upload(ws, [f for f in files if f[0] == "accounts.csv"])
    dg.upload(ws, [f for f in files if f[0] == "transactions.csv"])
    dg.upload(ws, [f for f in files if f[0] == "transaction_items.json"])
    accounts = objects(dg, ws, "Account")
    assert sorted(o["key"] for o in accounts) == ["1001", "1002", "1003"]  # reused, not duplicated
    acct = by_key(accounts, "1001")
    detail = dg.client.get(f"/api/dg/workspaces/{ws}/objects/{acct['id']}").json()
    assert detail["object"]["properties"]["accountName"] == "John Smith"
    assert "name" not in detail["object"]["properties"], "the account name of the transactions is the same one"
    assert {f["filename"] for f in detail["source_files"]} == {"accounts.csv", "transactions.csv"}
    tx = by_key(objects(dg, ws, "Transaction"), "500")
    tx_detail = dg.client.get(f"/api/dg/workspaces/{ws}/objects/{tx['id']}").json()
    linked = {(lk["other"]["type"], lk["other"]["key"]) for lk in tx_detail["links"]}
    assert ("Account", "1001") in linked and ("Product", "abc") in linked
    assert tx_detail["object"]["properties"]["amount"] == 2500
    product = by_key(objects(dg, ws, "Product"), "abc")
    assert product["title"] == "Fixed Deposit ABC" and product["stub"] is True  # known only by reference
    path = dg.client.get(f"/api/dg/workspaces/{ws}/graph/path", params={"source": acct["id"], "target": product["id"]}).json()
    assert path["found"] and [n["type"] for n in path["nodes"]] == ["Account", "Transaction", "Product"]
    # every hop is explained from stored evidence: which file, which row, which column
    assert len(path["steps"]) == 2
    first = path["steps"][0]["proofs"][0]
    assert first["file"] == "transactions.csv" and first["column"] and first["where"].startswith("line ")
    assert "transactions.csv" in first["text"] and "points to" in first["text"]


def test_demo_batches_ontology_links_conflicts_and_duplicates(dg):
    ws = dg.workspace()
    dg.upload(ws, dg.examples("batch1"))
    onto = dg.client.get(f"/api/dg/workspaces/{ws}/ontology").json()
    names = {t["name"] for t in onto["object_types"]}
    assert {"Customer", "Order", "Product", "OrderLine", "Return", "Document"} <= names
    links = {lk["name"] for lk in onto["link_types"]}
    assert {"Order → Customer", "OrderLine → Order", "OrderLine → Product", "Return → Order"} <= links
    key_map = next(m for m in onto["mappings"] if m["source_column"] == "Customer_ID" and m["kind"] == "key")
    assert "unique identifier" in key_map["rationale"]
    before = dg.client.get(f"/api/dg/workspaces/{ws}/overview").json()
    stub = by_key(objects(dg, ws, "Customer"), "c021")
    assert stub["stub"]  # referenced by an order before its customer record arrived

    dg.upload(ws, dg.examples("batch2"))
    after = dg.client.get(f"/api/dg/workspaces/{ws}/overview").json()
    customers = objects(dg, ws, "Customer")
    assert len(customers) == 22  # 20 + C021 (enriched stub) + C022 (new)
    vertex = by_key(customers, "c021")
    assert not vertex["stub"] and vertex["title"] == "Vertex Robotics"
    assert after["objects"] > before["objects"]
    reviews = dg.client.get(f"/api/dg/workspaces/{ws}/reviews").json()["items"]
    kinds = {(r["kind"], r["title"]) for r in reviews}
    assert ("duplicate", "Possible duplicate: Acme Corporation / Acme Corp.") in kinds or \
           ("duplicate", "Possible duplicate: Acme Corp. / Acme Corporation") in kinds
    assert any(k == "conflict" and "city" in t for k, t in kinds)
    assert all(r["kind"] != "duplicate" or "PAY" not in r["title"] for r in reviews)
    # The PDF and DOCX mention objects by identifier and name.
    docs = objects(dg, ws, "Document")
    agreement = next(d for d in docs if d["key"] == "service_agreement.pdf")
    d = dg.client.get(f"/api/dg/workspaces/{ws}/objects/{agreement['id']}").json()
    mentioned = {lk["other"]["key"] for lk in d["links"]}
    assert {"c004", "c002", "p-200", "so-5003"} <= mentioned


def test_lineage_from_object_back_to_file_row(dg):
    ws = dg.workspace()
    dg.upload(ws, dg.examples("batch1"))
    acme = by_key(objects(dg, ws, "Customer"), "c004")
    lin = dg.client.get(f"/api/dg/workspaces/{ws}/objects/{acme['id']}/lineage", params={"property": "city"}).json()
    chain = lin["chains"][0]
    assert chain["file"]["filename"] == "customers.csv"
    assert chain["location"] == {"file": "customers.csv", "line": 5}
    assert chain["record"]["raw"]["Customer_ID"] == "C004"
    assert chain["mapping"]["column"] == "City" and chain["mapping"]["transform"] == "trim"


def test_reprocess_and_duplicate_upload_are_idempotent(dg):
    ws = dg.workspace()
    items = dg.upload(ws, dg.examples("batch1"))
    counts = (dg.count(T.objects), dg.count(T.links), dg.count(T.records), dg.count(T.assertions))
    fid = next(i["file_id"] for i in items if i["filename"] == "orders.xlsx")
    assert dg.client.post(f"/api/dg/workspaces/{ws}/files/{fid}/reprocess", headers=H).status_code == 200
    dg.drain()
    assert (dg.count(T.objects), dg.count(T.links), dg.count(T.records), dg.count(T.assertions)) == counts
    again = dg.upload(ws, [f for f in dg.examples("batch1") if f[0] == "customers.csv"])
    assert again[0]["status"] == "DUPLICATE"
    assert dg.count(T.objects) == counts[0]


def test_updated_file_with_same_name_supersedes_without_conflict(dg):
    ws = dg.workspace()
    dg.upload(ws, [("people.csv", b"Person_ID,Name,City\nP1,Ann,Pune\nP2,Bob,Goa\n")])
    dg.upload(ws, [("people.csv", b"Person_ID,Name,City\nP1,Ann,Delhi\nP3,Cy,Agra\n")])
    people = objects(dg, ws, "Person")
    assert by_key(people, "p1")["properties"]["city"] == "Delhi"
    assert by_key(people, "p1")["conflicts"] == 0
    assert {p["key"] for p in people} == {"p1", "p3"}  # no source holds p2 any more
    detail = dg.client.get(f"/api/dg/workspaces/{ws}/objects/{by_key(people, 'p1')['id']}").json()
    assert detail["versions"][0]["changed"]["city"] == {"from": "Pune", "to": "Delhi"}


def test_missing_values_stay_missing(dg):
    ws = dg.workspace()
    dg.upload(ws, [("items.csv", b"Item_ID,Price\nI1,\nI2,10\n")])
    items = objects(dg, ws, "Item")
    assert by_key(items, "i1")["properties"]["price"] is None
    assert by_key(items, "i2")["properties"]["price"] == 10


def test_merge_and_undo_are_reversible(dg):
    ws = dg.workspace()
    dg.upload(ws, dg.examples("batch1"))
    dg.upload(ws, dg.examples("batch2"))
    task = next(r for r in dg.client.get(f"/api/dg/workspaces/{ws}/reviews").json()["items"] if r["kind"] == "duplicate")
    a, b = task["payload"]["object_ids"]
    survivor = next(o["id"] for o in task["objects"] if o["title"] == "Acme Corporation")
    other = b if survivor == a else a
    links_before = len(dg.client.get(f"/api/dg/workspaces/{ws}/objects/{survivor}").json()["links"])
    r = dg.client.post(f"/api/dg/workspaces/{ws}/reviews/{task['id']}/resolve",
                       json={"decision": "approve", "survivor_id": survivor}, headers=H)
    assert r.status_code == 200, r.text
    merged = dg.client.get(f"/api/dg/workspaces/{ws}/objects/{survivor}").json()
    assert merged["merged_from"][0]["id"] == other
    assert {f["filename"] for f in merged["source_files"]} >= {"customers.csv", "customers_update.csv"}
    # The person chose the survivor: it keeps its own name and key, and the merged identity's
    # name and key are kept as history rather than raised as new conflicts.
    assert merged["object"]["title"] == "Acme Corporation"
    assert merged["object"]["properties"]["customerId"] == "C004"
    open_tasks = dg.client.get(f"/api/dg/workspaces/{ws}/reviews").json()["items"]
    assert not [t for t in open_tasks if t["kind"] == "conflict" and t["payload"].get("object_id") == survivor
                and t["payload"]["property"] in ("customerId", "name")]
    # New evidence for the merged identity lands on the survivor.
    dg.upload(ws, [("acme_extra.csv", b"Customer_ID,Name,Tier\nC022,Acme Corp.,Gold\n")])
    assert dg.client.get(f"/api/dg/workspaces/{ws}/objects/{survivor}").json()["object"]["properties"]["tier"] == "Gold"
    mid = merged["merges"][0]["id"]
    assert dg.client.post(f"/api/dg/workspaces/{ws}/merges/{mid}/undo", headers=H).status_code == 200
    restored = dg.client.get(f"/api/dg/workspaces/{ws}/objects/{other}").json()
    assert restored["object"]["status"] == "active"
    reopened = dg.client.get(f"/api/dg/workspaces/{ws}/reviews").json()["items"]
    assert any(t["id"] == task["id"] for t in reopened)  # the duplicate question is back in the queue
    assert len(dg.client.get(f"/api/dg/workspaces/{ws}/objects/{survivor}").json()["links"]) == links_before


def test_conflict_resolution_keeps_history(dg):
    ws = dg.workspace()
    dg.upload(ws, [("a.csv", b"Site_ID,City\nS1,Pune\n")])
    dg.upload(ws, [("b.csv", b"Site_ID,City\nS1,Mumbai\n")])
    task = next(r for r in dg.client.get(f"/api/dg/workspaces/{ws}/reviews").json()["items"] if r["kind"] == "conflict")
    idx = next(i for i, v in enumerate(task["payload"]["values"]) if v["value"] == "Pune")
    assert dg.client.post(f"/api/dg/workspaces/{ws}/reviews/{task['id']}/resolve",
                          json={"decision": "approve", "value_index": idx}, headers=H).status_code == 200
    site = by_key(objects(dg, ws, "Site"), "s1")
    assert site["properties"]["city"] == "Pune" and site["conflicts"] == 0
    lin = dg.client.get(f"/api/dg/workspaces/{ws}/objects/{site['id']}/lineage", params={"property": "city"}).json()
    assert {c["value"] for c in lin["chains"]} == {"Pune", "Mumbai"}  # nothing discarded


def test_persistence_across_restart_and_job_recovery(dg):
    ws = dg.workspace()
    dg.upload(ws, [f for f in dg.examples("batch1") if f[0] == "customers.csv"])
    # Upload a second file but "crash" before the worker finishes: the job is mid-flight
    # with an expired lease.
    items = dg.upload(ws, [f for f in dg.examples("batch1") if f[0] == "orders.xlsx"], drain=False)
    with dg.rt.engine.begin() as conn:
        conn.execute(T.jobs.update().where(T.jobs.c.file_id == items[0]["file_id"]).values(
            state="GRAPH_UPDATING", attempts=1, lease_owner="dead-host",
            lease_expires_at=T.now() - timedelta(seconds=5)))
    restarted = dg.restart()
    restarted.login()
    restarted.drain()
    jobs = restarted.client.get(f"/api/dg/workspaces/{ws}/jobs").json()["items"]
    assert {j["filename"]: j["state"] for j in jobs} == {"customers.csv": "COMPLETED", "orders.xlsx": "COMPLETED"}
    events = restarted.client.get(f"/api/dg/workspaces/{ws}/events").json()["items"]
    assert any("Recovered unfinished job" in e["message"] for e in events)
    assert len(objects(restarted, ws, "Order")) == 41
    # A completed job is never claimed again.
    assert restarted.rt.worker.claim() is None


def test_cancel_before_processing_and_retry(dg):
    ws = dg.workspace()
    items = dg.upload(ws, [("x.csv", b"X_ID,V\n1,a\n")], drain=False)
    fid = items[0]["file_id"]
    assert dg.client.post(f"/api/dg/workspaces/{ws}/files/{fid}/cancel", headers=H).json()["cancelled"]
    dg.drain()
    assert dg.client.get(f"/api/dg/workspaces/{ws}/files/{fid}").json()["file"]["status"] == "CANCELLED"
    assert dg.client.post(f"/api/dg/workspaces/{ws}/files/{fid}/retry", headers=H).status_code == 200
    dg.drain()
    assert dg.client.get(f"/api/dg/workspaces/{ws}/files/{fid}").json()["file"]["status"] == "COMPLETED"


def test_corrupt_file_fails_explicitly_and_others_continue(dg):
    ws = dg.workspace()
    dg.upload(ws, [("broken.xlsx", b"PK\x03\x04nonsense"), ("ok.csv", b"K_ID,V\n1,a\n")])
    files = {f["filename"]: f for f in dg.client.get(f"/api/dg/workspaces/{ws}/files").json()["items"]}
    assert files["broken.xlsx"]["status"] == "FAILED" and "CORRUPT_FILE" in files["broken.xlsx"]["error"]
    assert files["ok.csv"]["status"] == "COMPLETED"


def test_upload_validation(dg):
    ws = dg.workspace()
    big = dg.settings.max_file_bytes + 1
    r = dg.client.post(f"/api/dg/workspaces/{ws}/uploads", headers=H, json={"files": [
        {"filename": "a.exe", "size": 10, "sha256": "0" * 64},
        {"filename": "b.csv", "size": big, "sha256": "0" * 64},
        {"filename": "c.csv", "size": 0, "sha256": "0" * 64}]})
    assert [i["status"] for i in r.json()["items"]] == ["REJECTED"] * 3
    # Checksum mismatch: the stored object is discarded and nothing is queued.
    data = b"K_ID\n1\n"
    item = dg.client.post(f"/api/dg/workspaces/{ws}/uploads", headers=H, json={"files": [
        {"filename": "d.csv", "size": len(data), "sha256": hashlib.sha256(b"other").hexdigest()}]}).json()["items"][0]
    dg.client.put(item["upload"]["url"], content=data)
    assert dg.client.post(f"/api/dg/workspaces/{ws}/files/{item['file_id']}/finalize", headers=H).status_code == 422
    assert dg.count(T.jobs) == 0


def test_finalize_without_upload_is_refused(dg):
    ws = dg.workspace()
    item = dg.client.post(f"/api/dg/workspaces/{ws}/uploads", headers=H, json={"files": [
        {"filename": "e.csv", "size": 3, "sha256": "a" * 64}]}).json()["items"][0]
    assert dg.client.post(f"/api/dg/workspaces/{ws}/files/{item['file_id']}/finalize", headers=H).status_code == 409


def test_search_ask_and_export(dg):
    ws = dg.workspace()
    dg.upload(ws, dg.examples("batch1"))
    s = dg.client.get(f"/api/dg/workspaces/{ws}/search", params={"q": "bluefin"}).json()
    assert any(o["title"] == "Bluefin Logistics" for o in s["objects"])
    assert any("Bluefin" in d["text"] for d in s["documents"])
    ans = dg.client.post(f"/api/dg/workspaces/{ws}/ask", json={"question": "how many orders"}, headers=H).json()
    assert ans["answer"].startswith("41 Order")
    ans = dg.client.post(f"/api/dg/workspaces/{ws}/ask", json={"question": "zzzz nothing"}, headers=H).json()
    assert ans["nodes"] == [] and "No stored object" in ans["answer"]
    g = dg.client.get(f"/api/dg/workspaces/{ws}/graph/export", params={"format": "graphml"})
    assert g.status_code == 200 and "<graphml" in g.text
    ds = dg.client.get(f"/api/dg/workspaces/{ws}/datasets").json()["items"][0]
    assert dg.client.get(f"/api/dg/workspaces/{ws}/datasets/{ds['id']}/export.csv").status_code == 200


def test_tax_domain_pack_import(dg):
    ws = dg.workspace("Tax pack")
    r = dg.client.post(f"/api/dg/workspaces/{ws}/domain-packs/irs-tax/import", headers=H).json()
    assert r["objects_created"] == r["nodes_in_snapshot"] > 100
    again = dg.client.post(f"/api/dg/workspaces/{ws}/domain-packs/irs-tax/import", headers=H).json()
    assert again["objects_created"] == 0 and again["links_created"] == 0


def test_csv_export_neutralises_formulas(dg):
    ws = dg.workspace()
    dg.upload(ws, [("f.csv", b"Note_ID,Text\nN1,=HYPERLINK(\"x\")\n")])
    ds = dg.client.get(f"/api/dg/workspaces/{ws}/datasets").json()["items"][0]
    body = dg.client.get(f"/api/dg/workspaces/{ws}/datasets/{ds['id']}/export.csv").text
    assert "'=HYPERLINK" in body


def test_dataset_rows_paging_sort_filter(dg):
    ws = dg.workspace()
    dg.upload(ws, [f for f in dg.examples("batch1") if f[0] == "customers.csv"])
    ds = dg.client.get(f"/api/dg/workspaces/{ws}/datasets").json()["items"][0]
    r = dg.client.get(f"/api/dg/workspaces/{ws}/datasets/{ds['id']}/rows",
                      params={"size": 5, "sort": "Name", "direction": "desc"}).json()
    assert r["total"] == 20 and len(r["items"]) == 5
    names = [i["data"]["Name"] for i in r["items"]]
    assert names == sorted(names, reverse=True)
    assert all(i["object_id"] for i in r["items"])
    _ = sa


def test_the_same_link_column_spelled_differently_in_a_later_file(dg):
    """Customer_ID, customer_id and Customer No all say which customer an order belongs to."""
    ws = dg.workspace()
    for name, column, order in (("a.csv", "Customer_ID", "O1"), ("b.csv", "customer_id", "O2"),
                                ("c.csv", "Customer No", "O3")):
        dg.upload(ws, [(name, f"order_id,{column},amount\n{order},C1,10\n".encode())])
    files = dg.client.get(f"/api/dg/workspaces/{ws}/files").json()["items"]
    assert {f["status"] for f in files} == {"COMPLETED"}
    onto = dg.client.get(f"/api/dg/workspaces/{ws}/ontology").json()
    assert [lt["name"] for lt in onto["link_types"]] == ["Order → Customer"]
    customer = by_key(objects(dg, ws, "Customer"), "c1")
    detail = dg.client.get(f"/api/dg/workspaces/{ws}/objects/{customer['id']}").json()
    assert sorted(lk["other"]["key"] for lk in detail["links"]) == ["o1", "o2", "o3"]


def test_the_database_is_told_of_a_large_load_at_once(dg, monkeypatch):
    """Otherwise PostgreSQL takes the tables for empty for a minute or two, and the graph page can take that long and more."""
    from dragdata.datagram import bulk
    told = []
    really = bulk.counted
    monkeypatch.setattr(bulk, "counted", lambda engine, tables: (told.append({t.name for t in tables}), really(engine, tables)))
    ws = dg.workspace()
    dg.upload(ws, [("small.csv", b"invoice_id,amount\nI1,10\n")])
    assert told == []
    monkeypatch.setattr(bulk, "ENOUGH", 3)
    dg.upload(ws, [("large.csv", b"order_id,amount\nO1,10\nO2,20\nO3,30\n")])
    assert len(told) == 1 and {"graph_objects", "graph_links", "source_assertions"} <= told[0]
    if dg.rt.engine.dialect.name == "postgresql":
        with dg.rt.engine.connect() as conn:
            assert conn.execute(sa.text("SELECT reltuples FROM pg_class WHERE oid = 'graph_objects'::regclass")).scalar() == 4


def test_a_load_is_done_when_only_the_statistics_failed(dg, monkeypatch):
    from dragdata.datagram import bulk
    if dg.rt.engine.dialect.name != "postgresql":
        pytest.skip("only PostgreSQL has them")
    really = bulk.counted
    monkeypatch.setattr(bulk, "ENOUGH", 1)
    monkeypatch.setattr(bulk, "counted", lambda engine, tables: really(engine, [sa.table("no_such_table")]))
    ws = dg.workspace()
    dg.upload(ws, [("large.csv", b"order_id,amount\nO1,10\n")])
    r = dg.client.get(f"/api/dg/workspaces/{ws}/files").json()["items"][0]
    assert r["status"] == "COMPLETED", r

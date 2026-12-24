from __future__ import annotations

from datetime import date
from io import BytesIO

from openpyxl import Workbook

from dragdata.datagram.cashflow import analyse_records, sample_records

H = {"x-datagram-client": "web"}


def test_sample_scenario_detects_all_six_exception_classes():
    cases = analyse_records(sample_records(date(2026, 12, 20)), date(2026, 12, 20))
    kinds = {case["kind"] for case in cases}
    assert kinds == {
        "delivered_not_invoiced",
        "overdue_invoice",
        "short_payment",
        "po_mismatch",
        "duplicate_invoice",
        "unmatched_payment",
    }
    assert all(0 <= case["priority_score"] <= 100 for case in cases)
    assert any(case["priority"] == "high" for case in cases)
    assert all(case["evidence"] for case in cases)
    assert all(set(case["score_factors"]) == {"value", "age", "exception_risk", "evidence"} for case in cases)


def test_duplicate_invoice_exposure_is_counted_once():
    cases = analyse_records(sample_records(date(2026, 12, 20)), date(2026, 12, 20))
    duplicate = next(case for case in cases if case["kind"] == "duplicate_invoice")
    assert duplicate["exposure"] == 74000
    assert len(duplicate["evidence"]) == 2


def test_cashflow_workspace_demo_and_human_review_transitions(dg):
    ws = dg.workspace("CashFlow demo")
    load = dg.client.post(f"/api/dg/workspaces/{ws}/cashflow/demo/load", headers=H)
    assert load.status_code == 200, load.text
    assert load.json()["synthetic"] is True
    assert load.json()["records_added"] == 12
    assert load.json()["total_cases"] == 6

    active_cases = dg.client.get("/api/dg/workspaces/" + ws + "/cashflow/exceptions?status=active", headers=H).json()["items"]
    assert len(active_cases) == 6

    summary = dg.client.get(f"/api/dg/workspaces/{ws}/cashflow/summary", headers=H)
    assert summary.status_code == 200, summary.text
    assert summary.json()["open_cases"] == 6
    assert summary.json()["synthetic_demo"] is True
    assert summary.json()["open_exposure"] > 0

    cases = dg.client.get(f"/api/dg/workspaces/{ws}/cashflow/exceptions", headers=H).json()["items"]
    case = cases[0]
    start = dg.client.post(
        f"/api/dg/workspaces/{ws}/cashflow/exceptions/{case['id']}/transition",
        json={"action": "start_review", "note": "Assigned to finance"},
        headers=H,
    )
    assert start.status_code == 200, start.text
    assert start.json()["status"] == "in_review"

    resolve = dg.client.post(
        f"/api/dg/workspaces/{ws}/cashflow/exceptions/{case['id']}/transition",
        json={"action": "resolve", "note": "Reconciled against ledger"},
        headers=H,
    )
    assert resolve.status_code == 200, resolve.text
    assert resolve.json()["status"] == "resolved"

    refreshed = dg.client.get(f"/api/dg/workspaces/{ws}/cashflow/summary", headers=H).json()
    assert refreshed["resolved_cases"] == 1
    assert refreshed["in_review"] == 0
    remaining_active = dg.client.get("/api/dg/workspaces/" + ws + "/cashflow/exceptions?status=active", headers=H).json()["items"]
    assert len(remaining_active) == 5


def test_cashflow_routes_enforce_workspace_membership(dg):
    ws = dg.workspace("Private finance workspace")
    stranger = dg.new_user("stranger@example.com")
    response = stranger.get(f"/api/dg/workspaces/{ws}/cashflow/summary", headers=H)
    assert response.status_code == 404


def test_cashflow_transition_rejects_invalid_state_change(dg):
    ws = dg.workspace("Transition guard")
    dg.client.post(f"/api/dg/workspaces/{ws}/cashflow/demo/load", headers=H)
    cases = dg.client.get(f"/api/dg/workspaces/{ws}/cashflow/exceptions", headers=H).json()["items"]
    case = cases[0]
    invalid = dg.client.post(
        f"/api/dg/workspaces/{ws}/cashflow/exceptions/{case['id']}/transition",
        json={"action": "resolve", "note": ""},
        headers=H,
    )
    assert invalid.status_code == 200
    again = dg.client.post(
        f"/api/dg/workspaces/{ws}/cashflow/exceptions/{case['id']}/transition",
        json={"action": "resolve", "note": ""},
        headers=H,
    )
    assert again.status_code == 409


def test_delivery_without_proof_of_delivery_is_not_flagged_as_billable():
    records = sample_records(date(2026, 12, 20))
    delivery = next(row for row in records if row["record_type"] == "delivery")
    delivery["attributes"].pop("pod_ref")
    cases = analyse_records(records, date(2026, 12, 20))
    assert not any(case["kind"] == "delivered_not_invoiced" for case in cases)



def test_cashflow_canonical_json_import_is_idempotent_and_reanalyses(dg):
    ws = dg.workspace("CashFlow imported records")
    payload = {
        "records": [
            {key: item[key] for key in ("record_type", "external_id", "source_file", "attributes")}
            for item in sample_records(date(2026, 12, 20))
        ]
    }
    first = dg.client.post(
        f"/api/dg/workspaces/{ws}/cashflow/records/import", json=payload, headers=H
    )
    assert first.status_code == 200, first.text
    assert first.json()["records_inserted"] == 12
    assert first.json()["records_updated"] == 0
    assert first.json()["cases_created"] == 6

    second = dg.client.post(
        f"/api/dg/workspaces/{ws}/cashflow/records/import", json=payload, headers=H
    )
    assert second.status_code == 200, second.text
    assert second.json()["records_inserted"] == 0
    assert second.json()["records_updated"] == 12
    assert second.json()["cases_created"] == 0

    summary = dg.client.get(f"/api/dg/workspaces/{ws}/cashflow/summary", headers=H).json()
    assert summary["records"] == 12
    assert summary["open_cases"] == 6
    assert summary["synthetic_demo"] is False


def test_cashflow_example_json_is_available_to_workspace_members(dg):
    ws = dg.workspace("CashFlow example")
    response = dg.client.get("/api/dg/workspaces/" + ws + "/cashflow/records/example", headers=H)
    assert response.status_code == 200
    assert "cashflow-records-example.json" in response.headers["content-disposition"]
    body = response.json()
    assert len(body["records"]) == 12
    assert all(record["origin"] == "synthetic" for record in body["records"])
    imported = dg.client.post(
        "/api/dg/workspaces/" + ws + "/cashflow/records/import", json=body, headers=H
    )
    assert imported.status_code == 200, imported.text
    assert imported.json()["synthetic"] is True
    summary = dg.client.get("/api/dg/workspaces/" + ws + "/cashflow/summary", headers=H).json()
    assert summary["synthetic_demo"] is True



def test_cashflow_tabular_preview_parses_csv_and_retains_row_locations(dg):
    ws = dg.workspace("CSV preview")
    csv_data = (
        "Invoice Number,Customer,Invoice Amount,Due Date\n"
        "INV-7001,Meridian Components,125000,2026-11-30\n"
        "INV-7002,Northstar Pumps,84000,2026-12-15\n"
    ).encode("utf-8")
    response = dg.client.post(
        f"/api/dg/workspaces/{ws}/cashflow/files/preview?filename=invoices.csv",
        content=csv_data,
        headers={**H, "content-type": "text/csv"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["format"] == "csv"
    assert body["tables"][0]["columns"] == ["Invoice Number", "Customer", "Invoice Amount", "Due Date"]
    assert body["tables"][0]["row_count"] == 2
    assert body["tables"][0]["rows"][0]["Invoice Number"] == "INV-7001"
    assert body["tables"][0]["locations"][0]["line"] == 2


def test_cashflow_tabular_preview_supports_multiple_excel_sheets(dg):
    ws = dg.workspace("Excel preview")
    workbook = Workbook()
    invoices = workbook.active
    invoices.title = "Invoices"
    invoices.append(["Invoice Number", "Customer", "Invoice Amount"])
    invoices.append(["INV-7101", "Veda Industrial", 95000])
    payments = workbook.create_sheet("Payments")
    payments.append(["Payment ID", "Invoice Number", "Amount"])
    payments.append(["PAY-7101", "INV-7101", 95000])
    buffer = BytesIO()
    workbook.save(buffer)
    response = dg.client.post(
        f"/api/dg/workspaces/{ws}/cashflow/files/preview?filename=finance.xlsx",
        content=buffer.getvalue(),
        headers={**H, "content-type": "application/octet-stream"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["format"] == "xlsx"
    assert [table["part"] for table in body["tables"]] == ["Invoices", "Payments"]
    assert body["tables"][0]["locations"][0] == {"sheet": "Invoices", "row": 2}
    assert body["tables"][1]["rows"][0]["Payment ID"] == "PAY-7101"


def test_cashflow_tabular_preview_rejects_unsupported_files_and_non_members(dg):
    ws = dg.workspace("File preview access")
    unsupported = dg.client.post(
        f"/api/dg/workspaces/{ws}/cashflow/files/preview?filename=contracts.docx",
        content=b"not a spreadsheet",
        headers=H,
    )
    assert unsupported.status_code == 415
    stranger = dg.new_user("preview-stranger@example.com")
    denied = stranger.post(
        f"/api/dg/workspaces/{ws}/cashflow/files/preview?filename=data.csv",
        content=b"id\n1",
        headers=H,
    )
    assert denied.status_code == 404


def test_amounts_in_an_explanation_are_grouped_as_on_the_page():
    from dragdata.datagram.cashflow import rupees

    assert [rupees(n) for n in (0, 999, 1000, 100000, 1234567, 123456789, -250000, -0.2)] == [
        "₹0", "₹999", "₹1,000", "₹1,00,000", "₹12,34,567", "₹12,34,56,789", "-₹2,50,000", "₹0"]
    assert rupees(1234567.5, 2) == "₹12,34,567.50"

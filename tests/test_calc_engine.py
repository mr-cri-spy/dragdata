import networkx as nx
import pytest

from dragdata.calc_engine import run_case, synthetic_case
from dragdata.tax_catalog import build_catalog


def _out(res, key):
    return res["outputs"][key]


def test_2024_synthetic_case_reconciles():
    r = run_case(synthetic_case(2024))
    assert _out(r, "out:1040:wages")["value"] == "200000" and _out(r, "out:1040:wages")["printed_line"] == "1a"
    assert _out(r, "out:1040:agi")["value"] == "208200" and _out(r, "out:1040:agi")["printed_line"] == "11"
    assert _out(r, "out:scha:salt")["value"] == "10000"
    assert _out(r, "out:1040:taxable-income")["value"] == "174815"


def test_2025_salt_cap_change_is_the_only_driver_of_difference():
    r = run_case(synthetic_case(2025))
    assert _out(r, "out:scha:salt")["value"] == "23000"
    assert _out(r, "out:1040:deduction")["value"] == "46385"
    assert _out(r, "out:1040:deduction")["printed_line"] == "12e"
    assert _out(r, "out:1040:taxable-income")["value"] == "161815"


def test_missing_evidence_blocks_downstream_with_root_cause_not_zero():
    r = run_case(synthetic_case(2025, drop=("src:evidence:state-local-taxes",)))
    assert [m["node"] for m in r["missing_evidence"]] == ["src:evidence:state-local-taxes"]
    blocked = {x["calc_id"]: x for x in r["runs"] if x["status"] == "BLOCKED"}
    assert {"salt", "itemized-total", "deduction", "taxable-income"} <= set(blocked)
    assert all(x["blocked_by"] == ["src:evidence:state-local-taxes"] for x in blocked.values())
    assert _out(r, "out:1040:taxable-income")["value"] is None
    assert _out(r, "out:1040:wages")["value"] == "200000"  # unrelated branch still computes


@pytest.mark.parametrize("tax_year", [2024, 2025])
def test_form1040_withholding_and_total_payments_vertical_slice(tax_year):
    case = synthetic_case(tax_year)
    case["sources"].update({
        "src:evidence:1040-line-25b": [1200],
        "src:evidence:1040-line-25c": [300],
        "src:evidence:1040-line-26": [4000],
        # Line 32 is built from lines 27(a)-31; each comes from its own form or schedule.
        "src:evidence:eic": [1000],
        "src:evidence:schedule-8812-line-27": [1500],
        # Line 27 must fit the form's line 17 limit: two qualifying children, and Credit Limit
        # Worksheet A ($2,000) below line 12, so line 16a = line 12 - line 14 leaves room for $1,500.
        "src:evidence:schedule-8812-line-4": [2],
        "src:evidence:schedule-8812-line-13": [2000],
        "src:evidence:form-8863-line-8": [1000],
        "src:evidence:schedule-3-line-15": [1500],
    })
    result = run_case(case)
    assert _out(result, "out:1040:w2-withholding")["value"] == "27000"
    assert _out(result, "out:1040:1099-withholding") == {
        "printed_line": "25b", "value": "1200", "status": "COMPUTED"
    }
    assert _out(result, "out:1040:other-withholding")["value"] == "300"
    assert _out(result, "out:1040:withholding-total") == {
        "printed_line": "25d", "value": "28500", "status": "COMPUTED"
    }
    assert _out(result, "out:1040:estimated-payments")["value"] == "4000"
    assert _out(result, "out:1040:other-payments")["value"] == "5000"
    assert _out(result, "out:1040:total-payments") == {
        "printed_line": "33", "value": "37500", "status": "COMPUTED"
    }


def test_missing_1099_withholding_blocks_total_payments_without_zero_fallback():
    case = synthetic_case(2025)
    case["sources"].pop("src:evidence:1040-line-25b")
    result = run_case(case)
    assert any(item["node"] == "src:evidence:1040-line-25b"
               for item in result["missing_evidence"])
    assert _out(result, "out:1040:w2-withholding")["value"] == "27000"
    assert _out(result, "out:1040:withholding-total")["status"] == "BLOCKED"
    assert _out(result, "out:1040:total-payments")["status"] == "BLOCKED"


def test_runs_carry_formula_rule_and_irs_provenance():
    r = run_case(synthetic_case(2025))
    for run in r["runs"]:
        assert run["rule_version"] and run["source_reference"].startswith("https://www.irs.gov/")
        assert run["formula"]


def test_reproducible_hash_is_stable():
    a = run_case(synthetic_case(2025))["reproducibility_hash"]
    b = run_case(synthetic_case(2025))["reproducibility_hash"]
    assert a == b


def test_empty_evidence_list_is_missing_not_zero():
    case = synthetic_case(2025)
    case["sources"]["src:evidence:state-local-taxes"] = []
    res = run_case(case)
    reg = {e["node"]: e for e in res["evidence_register"]}
    assert reg["src:evidence:state-local-taxes"]["status"] == "MISSING_EVIDENCE"
    assert reg["src:evidence:state-local-taxes"]["document_count"] == 0
    assert res["outputs"]["out:scha:salt"]["status"] == "BLOCKED"


@pytest.mark.parametrize("tax_year", [2024, 2025])
def test_w2_wages_and_federal_withholding_vertical_slice(tax_year):
    result = run_case(synthetic_case(tax_year))

    wages = _out(result, "out:1040:wages")
    withholding = _out(result, "out:1040:w2-withholding")

    # Two synthetic W-2s are summed independently for the two Form 1040 paths.
    assert wages == {"printed_line": "1a", "value": "200000", "status": "COMPUTED"}
    assert withholding == {"printed_line": "25a", "value": "27000", "status": "COMPUTED"}

    runs = {run["calc_id"]: run for run in result["runs"]}
    assert runs["wages"]["inputs"] == {"src:w2:box1": "200000"}
    assert runs["w2-withholding"]["inputs"] == {"src:w2:box2": "27000"}
    assert runs["wages"]["rule_version"] == f"wages@{tax_year}"
    assert runs["w2-withholding"]["rule_version"] == f"w2-withholding@{tax_year}"
    assert runs["wages"]["source_reference"].startswith("https://www.irs.gov/")
    assert runs["w2-withholding"]["source_reference"].startswith("https://www.irs.gov/")

    kg, _ = build_catalog()
    graph = kg.snapshot(tax_year)
    assert nx.has_path(graph, "src:w2:box1", "out:1040:wages")
    assert nx.has_path(graph, "src:w2:box2", "out:1040:w2-withholding")
    assert not nx.has_path(graph, "src:w2:box1", "out:1040:w2-withholding")
    assert not nx.has_path(graph, "src:w2:box2", "out:1040:wages")


@pytest.mark.parametrize(
    ("missing_source", "blocked_calc", "unaffected_output"),
    [
        ("src:w2:box1", "wages", "out:1040:w2-withholding"),
        ("src:w2:box2", "w2-withholding", "out:1040:wages"),
    ],
)
def test_missing_one_w2_box_blocks_only_its_dependent_path(
    missing_source, blocked_calc, unaffected_output
):
    result = run_case(synthetic_case(2025, drop=(missing_source,)))

    runs = {run["calc_id"]: run for run in result["runs"]}
    assert runs[blocked_calc]["status"] == "BLOCKED"
    assert runs[blocked_calc]["blocked_by"] == [missing_source]
    assert _out(result, runs[blocked_calc]["output_field"])["value"] is None
    assert _out(result, unaffected_output)["status"] == "COMPUTED"



@pytest.mark.parametrize(("tax_year", "expected"), [(2024, "28145"), (2025, "25007")])
def test_form1040_line16_qualified_dividends_capital_gain_worksheet(tax_year, expected):
    result = run_case(synthetic_case(tax_year))
    assert _out(result, "out:1040:income-tax") == {
        "printed_line": "16", "value": expected, "status": "COMPUTED"
    }
    run = next(item for item in result["runs"] if item["calc_id"] == "line16-tax")
    assert run["rule_version"] == f"line16-tax@{tax_year}"
    assert run["source_reference"].startswith("https://www.irs.gov/")
    assert run["inputs"]["src:evidence:schedule-d-line15"] == "4000"


@pytest.mark.parametrize("tax_year", [2024, 2025])
def test_form1040_lines17_through24_bridge_uses_schedule_evidence_and_exact_totals(tax_year):
    case = synthetic_case(tax_year)
    case["sources"].update({
        "src:evidence:schedule-2-line-3": [100],
        # Schedule 8812: two other dependents (line 7 = $1,000); line 13 does not limit it.
        "src:evidence:schedule-8812-line-6": [1, 1],
        "src:evidence:schedule-8812-line-13": [50000],
        "src:evidence:schedule-3-line-8": [500],
        "src:evidence:schedule-2-line-21": [2000],
    })
    result = run_case(case)
    assert _out(result, "out:1040:additional-tax")["value"] == "100"
    line16 = "28145" if tax_year == 2024 else "25007"
    line18 = str(int(line16) + 100)
    line22 = str(int(line18) - 1500)
    line24 = str(int(line22) + 2000)
    assert _out(result, "out:1040:tax-before-credits")["value"] == line18
    assert _out(result, "out:1040:child-dependent-credit")["value"] == "1000"
    assert _out(result, "out:1040:other-nonrefundable-credits")["value"] == "500"
    assert _out(result, "out:1040:total-credits")["value"] == "1500"
    assert _out(result, "out:1040:tax-after-credits")["value"] == line22
    assert _out(result, "out:1040:other-taxes")["value"] == "2000"
    assert _out(result, "out:1040:total-tax") == {
        "printed_line": "24", "value": line24, "status": "COMPUTED"
    }


@pytest.mark.parametrize("tax_year", [2024, 2025])
def test_missing_schedule_evidence_blocks_only_affected_form1040_tax_paths(tax_year):
    case = synthetic_case(tax_year)
    case["sources"].pop("src:evidence:schedule-3-line-8")
    result = run_case(case)
    assert _out(result, "out:1040:other-nonrefundable-credits")["status"] == "BLOCKED"
    assert _out(result, "out:1040:total-credits")["status"] == "BLOCKED"
    assert _out(result, "out:1040:tax-after-credits")["status"] == "BLOCKED"
    assert _out(result, "out:1040:other-taxes")["status"] == "COMPUTED"
    assert _out(result, "out:1040:total-tax")["status"] == "BLOCKED"
    run = next(item for item in result["runs"] if item["calc_id"] == "line20-schedule3")
    assert run["blocked_by"] == ["src:evidence:schedule-3-line-8"]


@pytest.mark.parametrize("tax_year", [2024, 2025])
def test_form1040_line22_floors_excess_credits_at_zero(tax_year):
    case = synthetic_case(tax_year)
    case["sources"]["src:evidence:schedule-8812-line-4"] = [2]
    case["sources"]["src:evidence:schedule-8812-line-13"] = [50000]
    case["sources"]["src:evidence:schedule-3-line-8"] = [50000]
    result = run_case(case)
    assert _out(result, "out:1040:tax-after-credits")["value"] == "0"
    assert _out(result, "out:1040:total-tax")["value"] == "0"


@pytest.mark.parametrize("tax_year", [2024, 2025])
def test_line16_blocks_when_alternate_tax_method_evidence_is_missing(tax_year):
    case = synthetic_case(tax_year)
    case["sources"].pop("src:evidence:line16-alternate-methods")
    result = run_case(case)
    assert _out(result, "out:1040:income-tax")["status"] == "BLOCKED"
    assert _out(result, "out:1040:income-tax")["value"] is None
    assert any(item["node"] == "src:evidence:line16-alternate-methods"
               for item in result["missing_evidence"])


@pytest.mark.parametrize("tax_year", [2024, 2025])
def test_line16_blocks_when_an_alternate_tax_method_applies(tax_year):
    case = synthetic_case(tax_year)
    case["sources"]["src:evidence:line16-alternate-methods"] = [1]
    result = run_case(case)
    assert _out(result, "out:1040:income-tax")["status"] == "BLOCKED"
    run = next(item for item in result["runs"] if item["calc_id"] == "line16-tax")
    assert run["status"] == "BLOCKED"


@pytest.mark.parametrize("tax_year, expected", [(2024, "6895"), (2025, "5322")])
def test_line16_uses_the_irs_tax_table_when_ordinary_income_is_below_100000(tax_year, expected):
    # Worked by hand in tests/test_irs_tax_table.py; this used to block before the Tax Table existed.
    case = synthetic_case(tax_year)
    case["sources"]["src:w2:box1"] = [60000, 40000]
    result = run_case(case)
    assert _out(result, "out:1040:income-tax") == {"printed_line": "16", "value": expected, "status": "COMPUTED"}



@pytest.mark.parametrize("tax_year, expected", [(2024, "27479"), (2025, "24341")])
def test_line16_worksheet_line3_is_zero_when_schedule_d_lines_are_not_positive(tax_year, expected):
    # Qualified dividends ($2,000) still call for the QDCG worksheet; its line 3 is 0 because
    # "either line 15 or line 16 is blank or a loss". This used to block. Worked by hand in
    # tests/test_line16_method_selection.py.
    case = synthetic_case(tax_year)
    case["sources"]["src:evidence:schedule-d-line15"] = [0]
    case["sources"]["src:evidence:capital-gain"] = [0]
    result = run_case(case)
    assert _out(result, "out:1040:income-tax") == {"printed_line": "16", "value": expected, "status": "COMPUTED"}

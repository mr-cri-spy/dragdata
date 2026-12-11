from dragdata.calc_engine import run_case, synthetic_case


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

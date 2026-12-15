from datetime import UTC, datetime

import pytest

from dragdata.tax_catalog import FLOW_RELATIONSHIPS, build_catalog, resolve_printed_line
from dragdata.temporal_kg import (NodeVersion, Provenance, Temporal, TemporalKnowledgeGraph,
                                  compare_years, lineage)


@pytest.fixture(scope="module")
def kg():
    return build_catalog()[0]


def test_valid_time_selects_year_specific_rule_versions(kg):
    salt = {y: kg.snapshot(y).nodes["param:salt-limit"]["parameter_value"] for y in (2024, 2025)}
    assert salt == {2024: 10000, 2025: 40000}
    std = {y: kg.snapshot(y).nodes["param:std-deduction-mfj"]["parameter_value"] for y in (2024, 2025)}
    assert std == {2024: 29200, 2025: 31500}


def test_versions_are_appended_never_overwritten(kg):
    hist = kg.node_history("param:salt-limit")
    assert len(hist) == 2 and {h["tax_year"] for h in hist} == {2024, 2025}
    with pytest.raises(ValueError):
        kg.add_node(next(n for n in kg.nodes if n.node_id == "param:salt-limit"))


def test_system_time_as_of_hides_facts_recorded_later():
    t0, t1 = datetime(2025, 1, 1, tzinfo=UTC), datetime(2026, 1, 1, tzinfo=UTC)
    g = TemporalKnowledgeGraph()
    prov = Provenance("https://www.irs.gov/x", "x", None, "US-FED", 1.0, "illustrative")
    g.add_node(NodeVersion("a", "a@1", "OutputField", "A", 2025, Temporal(datetime(2025, 1, 1).date(), None, t0), prov,
                           {"printed_line": "1"}))
    new = NodeVersion("a", "a@2", "OutputField", "A", 2025, Temporal(datetime(2025, 1, 1).date(), None, t1), prov,
                      {"printed_line": "1a"})
    g.supersede("a@1", t1, new)
    assert g.snapshot(2025, datetime(2025, 6, 1, tzinfo=UTC)).nodes["a"]["printed_line"] == "1"
    assert g.snapshot(2025, datetime(2026, 6, 1, tzinfo=UTC)).nodes["a"]["printed_line"] == "1a"
    old = next(n for n in g.nodes if n.version_id == "a@1")
    assert old.temporal.superseded_at == t1 and len(g.nodes) == 2  # closed, not deleted


def test_snapshot_rejects_ambiguous_versions():
    g = TemporalKnowledgeGraph()
    prov = Provenance("u", "t", None, "US-FED", 1.0, "illustrative")
    for v in ("x@1", "x@2"):
        g.add_node(NodeVersion("x", v, "OutputField", "X", 2025,
                               Temporal(datetime(2025, 1, 1).date(), None, datetime(2025, 1, 1, tzinfo=UTC)), prov, {}))
    with pytest.raises(ValueError):
        g.snapshot(2025)


def test_w2_box1_reaches_1040_line_1a_and_line16_with_rules(kg):
    for year, agi_line in ((2024, "11"), (2025, "11b")):
        res = lineage(kg.snapshot(year), "src:w2:box1", "downstream", relationships=FLOW_RELATIONSHIPS)
        assert "out:1040:wages" in {n["id"] for n in res["nodes"]}
        assert res["terminals"] == ["out:1040:amount-owed", "out:1040:refund"]
        first = res["paths"][0]["arcs"][0]
        assert first["rule_version"] == f"wages@{year}" and first["source_reference"].startswith("https://www.irs.gov/")


def test_upstream_trace_of_taxable_income_reaches_evidence(kg):
    res = lineage(kg.snapshot(2025), "out:1040:taxable-income", "upstream", relationships=FLOW_RELATIONSHIPS)
    assert {"src:w2:box1", "src:evidence:state-local-taxes", "param:salt-limit"} <= {n["id"] for n in res["nodes"]}


def test_year_compare_reports_real_change_and_explicit_unchanged(kg):
    diff = compare_years(kg, "src:w2:box1", [2024, 2025], relationships=FLOW_RELATIONSHIPS)
    types = {c["type"] for c in diff["changes"]}
    assert "unchanged" in types and "arc_added" in types
    wages = [c for c in diff["changes"] if c.get("arc") == "calc:wages->out:1040:wages"]
    assert wages and wages[0]["type"] == "unchanged"
    salt = compare_years(kg, "src:evidence:state-local-taxes", [2024, 2025], relationships=FLOW_RELATIONSHIPS)
    kinds = {(c["type"], c.get("node")) for c in salt["changes"]}
    assert ("node_property_changed", "param:salt-limit") in kinds or any(
        c["type"] == "rule_changed" for c in salt["changes"])


def test_printed_line_identity_changes_by_year(kg):
    assert resolve_printed_line(kg, "1040", "13a", 2025) == ["out:1040:qbi-deduction"]
    assert resolve_printed_line(kg, "1040", "13a", 2026) == ["out:1040:schedule-1a-deductions"]
    assert resolve_printed_line(kg, "1040", "11", 2024) == ["out:1040:agi"]


def test_every_flow_arc_cites_irs_source_and_status(kg):
    allowed = {"verified_irs_form", "verified_irs_instructions", "private_reconciled", "candidate", "conditional",
               "illustrative"}
    for e in kg.edges:
        assert e.provenance.source_reference.startswith("https://www.irs.gov/")
        assert e.provenance.verification_status in allowed
        if e.relationship in {"INPUT_TO", "PRODUCES"}:
            assert e.rule_version


def test_line_renumbering_is_layout_not_rule_change(kg):
    d = compare_years(kg, "src:evidence:state-local-taxes", [2024, 2025], relationships=FLOW_RELATIONSHIPS)
    by_arc = {c["arc"]: c["type"] for c in d["changes"] if "arc" in c}
    assert by_arc["calc:salt->out:scha:salt"] == "rule_changed"
    assert by_arc["calc:taxable-income->out:1040:taxable-income"] == "layout_changed"
    assert by_arc["calc:total-deductions->out:1040:total-deductions"] == "rule_changed"  # 2025 adds line 13b


def _mini():
    t0 = datetime(2025, 1, 1, tzinfo=UTC)
    g = TemporalKnowledgeGraph()
    prov = Provenance("https://www.irs.gov/x", "x", None, "US-FED", 1.0, "illustrative")
    props = {"printed_line": "1", "form": "Form 1040", "nested": {"k": [1, 2]}}
    g.add_node(NodeVersion("a", "a@1", "OutputField", "A", 2025, Temporal(t0.date(), None, t0), prov, props))
    return g, t0, prov, props


def test_version_properties_are_deeply_immutable():
    g, t0, _, props = _mini()
    props["printed_line"] = "1a"  # caller mutates its own dict afterwards
    assert g.snapshot(2025, t0).nodes["a"]["printed_line"] == "1"
    with pytest.raises(TypeError):
        g.nodes[0].properties["printed_line"] = "1a"
    with pytest.raises(TypeError):
        g.nodes[0].properties["nested"]["k"] = 0
    assert isinstance(g.nodes[0].properties["nested"]["k"], tuple)


def test_supersede_is_atomic_and_rejects_stale_targets():
    g, t0, prov, _ = _mini()
    t1, t2 = datetime(2025, 6, 1, tzinfo=UTC), datetime(2025, 9, 1, tzinfo=UTC)
    dup = NodeVersion("a", "a@1", "OutputField", "A", 2025, Temporal(t0.date(), None, t1), prov, {"printed_line": "1b"})
    with pytest.raises(ValueError):
        g.supersede("a@1", t1, dup)  # duplicate replacement id
    assert g.nodes[0].temporal.superseded_at is None  # original untouched
    # replacement recorded "too early" is pinned to the correction time: no ambiguous interval
    early = NodeVersion("a", "a@2", "OutputField", "A", 2025, Temporal(t0.date(), None, t0), prov, {"printed_line": "1a"})
    g.supersede("a@1", t1, early)
    assert g.snapshot(2025, datetime(2025, 3, 1, tzinfo=UTC)).nodes["a"]["printed_line"] == "1"
    assert g.snapshot(2025, t1).nodes["a"]["printed_line"] == "1a"
    again = NodeVersion("a", "a@3", "OutputField", "A", 2025, Temporal(t0.date(), None, t2), prov, {"printed_line": "1c"})
    with pytest.raises(ValueError):
        g.supersede("a@1", t2, again)  # must correct the active version a@2
    g.supersede("a@2", t2, again)
    assert g.snapshot(2025, datetime(2025, 7, 1, tzinfo=UTC)).nodes["a"]["printed_line"] == "1a"


def test_resolve_printed_line_ignores_superseded_versions():
    g, t0, prov, _ = _mini()
    t1 = datetime(2025, 6, 1, tzinfo=UTC)
    g.supersede("a@1", t1, NodeVersion("a", "a@2", "OutputField", "A", 2025, Temporal(t0.date(), None, t1), prov,
                                       {"printed_line": "1a", "form": "Form 1040"}))
    assert resolve_printed_line(g, "1040", "1", 2025) == []
    assert resolve_printed_line(g, "1040", "1a", 2025) == ["a"]
    assert resolve_printed_line(g, "1040", "1", 2025, as_of=datetime(2025, 3, 1, tzinfo=UTC)) == ["a"]


def test_compare_keeps_parallel_arcs_with_different_relationships(kg):
    d = compare_years(kg, "src:w2:box1", [2024, 2025], relationships=FLOW_RELATIONSHIPS)
    assert all("relationship" in c for c in d["changes"] if "arc" in c)

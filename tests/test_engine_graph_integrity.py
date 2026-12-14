"""The engine must refuse to calculate from a graph it cannot fully trust."""
from __future__ import annotations

from dataclasses import replace

import pytest

from dragdata.calc_engine import run_case, synthetic_case
from dragdata.tax_catalog import build_catalog


def _edge(kg, source, target, relationship, year=2025):
    return next(e for e in kg.edges if e.source == source and e.target == target
                and e.relationship == relationship and e.tax_year == year)


def test_catalogue_passes_integrity_for_both_years():
    for year in (2024, 2025):
        assert run_case(synthetic_case(year))["outputs"]["out:1040:taxable-income"]["status"] == "COMPUTED"


def test_dependency_cycle_is_refused_with_its_path():
    kg = build_catalog()[0]
    template = _edge(kg, "out:1040:total-income", "calc:agi", "INPUT_TO")
    kg.add_edge(replace(template, edge_id="cycle", version_id="cycle@2025",
                        source="out:1040:taxable-income", target="calc:total-income"))
    with pytest.raises(ValueError, match="Dependency cycle in tax year 2025"):
        run_case(synthetic_case(2025), kg=kg)


def test_missing_calculation_is_refused_not_silently_dropped():
    # On main d12a92f, removing line 13a's calculation made total deductions (line 14) and
    # taxable income report COMPUTED from 2 of line 14's 3 required inputs.
    kg = build_catalog()[0]
    gone = {"out:1040:qbi-deduction@2025", "calc:qbi-deduction@2025"}
    kg.nodes[:] = [n for n in kg.nodes if n.version_id not in gone]
    with pytest.raises(ValueError, match="calc:total-deductions: unresolved references.*qbi-deduction"):
        run_case(synthetic_case(2025), kg=kg)


def test_missing_output_node_is_refused_cleanly():
    # On main this crashed with a bare StopIteration (HTTP 500 through the API).
    kg = build_catalog()[0]
    kg.nodes[:] = [n for n in kg.nodes if n.version_id != "out:1040:qbi-deduction@2025"]
    with pytest.raises(ValueError, match="unresolved references.*out:1040:qbi-deduction"):
        run_case(synthetic_case(2025), kg=kg)


def test_graph_arc_not_in_executable_definition_is_refused():
    kg = build_catalog()[0]
    template = _edge(kg, "src:w2:box1", "calc:wages", "INPUT_TO")
    kg.add_edge(replace(template, edge_id="extra", version_id="extra@2025", source="src:w2:box2"))
    with pytest.raises(ValueError, match="calc:wages: graph dependencies disagree"):
        run_case(synthetic_case(2025), kg=kg)


def test_calculation_without_executable_definition_is_refused():
    kg = build_catalog()[0]
    template = next(n for n in kg.nodes if n.version_id == "calc:wages@2025")
    kg.add_node(replace(template, node_id="calc:mystery", version_id="calc:mystery@2025"))
    with pytest.raises(ValueError, match="calc:mystery has no executable definition"):
        run_case(synthetic_case(2025), kg=kg)


"""Replay of a real rule change through the system-time axis.

Rev. Proc. 2024-40 published a 2025 MFJ standard deduction of $30,000. A later law change
raised it, and the 2025 Form 1040 prints $31,500. The two *values* and their sources are
public IRS documents. The two *record times* are SIMULATED (DragData did not exist in this
form when the first value was published) and are labelled so in every response.

The scenario is built on a private copy of the catalogue; the published graph is untouched.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from typing import Any

from .calc_engine import run_case, synthetic_case
from .tax_catalog import RECORDED, build_catalog
from .temporal_kg import Provenance, TemporalKnowledgeGraph, VerificationStatus

NODE_ID = "param:std-deduction-mfj"
CORRECTED_AT = RECORDED + timedelta(hours=1)
PRIOR_SOURCE = "https://www.irs.gov/pub/irs-drop/rp-24-40.pdf"


def correction_graph() -> TemporalKnowledgeGraph:
    """Catalogue in which the 2025 deduction was first recorded as $30,000, then superseded."""
    kg, _ = build_catalog()
    index = next(i for i, n in enumerate(kg.nodes) if n.version_id == f"{NODE_ID}@2025")
    current = kg.nodes[index]
    prior = replace(
        current,
        version_id=f"{NODE_ID}@2025#as-first-published",
        provenance=Provenance(
            PRIOR_SOURCE, "Rev. Proc. 2024-40, section .15", None,
            verification_status=VerificationStatus.CANDIDATE,
            note="Replay scenario: value as first published; record time is simulated"),
        properties={**current.properties, "parameter_value": 30000},
    )
    kg.nodes[index] = prior  # scenario setup on a private copy, before any correction
    kg.supersede(prior.version_id, CORRECTED_AT, current)
    return kg


def standard_deduction_case() -> dict[str, Any]:
    """Synthetic case whose itemized total is small, so the standard deduction decides."""
    case = synthetic_case(2025)
    case["case_id"] = "SYNTHETIC-MFJ-2025-STANDARD-DEDUCTION"
    case["sources"].update({
        "src:1098:box1": "not_applicable",
        "src:evidence:state-local-taxes": [5000],
        "src:evidence:medical": "not_applicable",
        "src:evidence:charity": "not_applicable",
    })
    return case


def correction_replay() -> dict[str, Any]:
    kg, case = correction_graph(), standard_deduction_case()
    before = run_case(case, as_of=RECORDED, kg=kg)
    after = run_case(case, as_of=CORRECTED_AT, kg=kg)
    changed = {
        field: {"before": value["value"], "after": after["outputs"][field]["value"]}
        for field, value in before["outputs"].items()
        if value["value"] != after["outputs"][field]["value"]
    }
    return {
        "scenario": "2025 MFJ standard deduction correction",
        "record_times": "SIMULATED",
        "tax_year": 2025,
        "versions": [v for v in kg.node_history(NODE_ID) if v["tax_year"] == 2025],
        "before": before,
        "after": after,
        "changed_outputs": changed,
    }

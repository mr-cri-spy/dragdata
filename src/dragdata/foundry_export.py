"""Export the synthetic temporal tax graph in Palantir Foundry's shape.

This produces the artifacts a Foundry tenant needs. It does **not** deploy
anything: no tenant is available to this project yet (see
docs/FOUNDRY_ARCHITECTURE.md). Only synthetic and IRS-public data is exported.

    python -m dragdata.foundry_export --out foundry/datasets

Outputs one CSV per backing dataset plus ontology.json. Primary keys are
deterministic, so re-running the export is idempotent and versions append
rather than overwrite (bitemporal: valid_* and system_* columns).
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any

from .calc_engine import run_case, synthetic_case
from .tax_catalog import build_catalog

# Graph `kind` -> Foundry object type api name
OBJECT_TYPES: dict[str, str] = {
    "TaxYear": "TaxYear",
    "SourceField": "TaxField",
    "EvidenceItem": "Evidence",
    "Parameter": "RuleParameter",
    "OutputField": "OutputField",
    "Calculation": "Calculation",
    "TaxRule": "TaxRule",
}
# Graph relationship -> Foundry link type api name
LINK_TYPES: dict[str, str] = {
    "INPUT_TO": "DEPENDS_ON",
    "PRODUCES": "CALCULATED_BY",
    "MAPS_TO": "MAPS_TO",
    "GOVERNED_BY": "GOVERNED_BY",
    "VALID_FOR": "VALID_FOR",
}

COMMON = ["version_id", "logical_id", "label", "tax_year", "valid_from", "valid_to", "system_recorded_at",
          "superseded_at", "jurisdiction", "source_reference", "source_title", "source_publication_date",
          "confidence", "verification_status"]


def _iso(v: Any) -> str:
    return "" if v is None else (v.isoformat() if hasattr(v, "isoformat") else str(v))


def node_rows(kg) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for n in kg.nodes:
        row = {
            "version_id": n.version_id, "logical_id": n.node_id, "label": n.label, "tax_year": n.tax_year or "",
            "valid_from": _iso(n.temporal.valid_from), "valid_to": _iso(n.temporal.valid_to),
            "system_recorded_at": _iso(n.temporal.system_recorded_at),
            "superseded_at": _iso(n.temporal.superseded_at),
            "jurisdiction": n.provenance.jurisdiction, "source_reference": n.provenance.source_reference,
            "source_title": n.provenance.source_title,
            "source_publication_date": _iso(n.provenance.source_publication_date),
            "confidence": n.provenance.confidence, "verification_status": n.provenance.verification_status,
            "properties_json": json.dumps(n.properties, sort_keys=True, default=str),
        }
        out.setdefault(OBJECT_TYPES.get(n.kind, n.kind), []).append(row)
    return out


def edge_rows(kg) -> list[dict[str, Any]]:
    rows = []
    for e in kg.edges:
        rows.append({
            "link_version_id": e.version_id, "link_logical_id": e.edge_id,
            "link_type": LINK_TYPES.get(e.relationship, e.relationship),
            "source_logical_id": e.source, "target_logical_id": e.target, "tax_year": e.tax_year or "",
            "rule_version": e.rule_version or "", "conditional": e.conditional, "condition": e.condition,
            "valid_from": _iso(e.temporal.valid_from), "valid_to": _iso(e.temporal.valid_to),
            "system_recorded_at": _iso(e.temporal.system_recorded_at),
            "superseded_at": _iso(e.temporal.superseded_at),
            "source_reference": e.provenance.source_reference,
            "verification_status": e.provenance.verification_status,
            "properties_json": json.dumps(e.properties, sort_keys=True, default=str),
        })
    return rows


def calculation_run_rows() -> list[dict[str, Any]]:
    rows = []
    for year in (2024, 2025):
        res = run_case(synthetic_case(year))
        for r in res["runs"]:
            rows.append({"case_id": f"SYNTHETIC-MFJ-{year}", "reproducibility_hash": res["reproducibility_hash"],
                         **{k: json.dumps(v) if isinstance(v, (dict, list)) else v for k, v in r.items()}})
    return rows


def ontology_spec() -> dict[str, Any]:
    return json.loads((Path(__file__).parent / "foundry" / "ontology.json").read_text(encoding="utf-8"))


def _write(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = sorted({k for r in rows for k in r}, key=lambda k: (k not in COMMON, COMMON.index(k) if k in COMMON else 0, k))
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def export(out_dir: Path) -> dict[str, int]:
    kg, _ = build_catalog()
    counts: dict[str, int] = {}
    for obj, rows in node_rows(kg).items():
        _write(out_dir / f"objects_{obj}.csv", rows)
        counts[f"objects_{obj}"] = len(rows)
    links = edge_rows(kg)
    _write(out_dir / "links.csv", links)
    counts["links"] = len(links)
    runs = calculation_run_rows()
    _write(out_dir / "calculation_runs_synthetic.csv", runs)
    counts["calculation_runs_synthetic"] = len(runs)
    (out_dir / "ontology.json").write_text(json.dumps(ontology_spec(), indent=2), encoding="utf-8")
    return counts


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("foundry/datasets"))
    print(json.dumps(export(ap.parse_args().out), indent=2))


if __name__ == "__main__":
    main()

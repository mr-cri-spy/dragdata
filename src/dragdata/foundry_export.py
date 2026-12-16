"""Export the synthetic temporal tax graph in Palantir Foundry's shape.

This produces the artifacts a Foundry tenant needs. It does **not** deploy
anything: no tenant is available to this project yet (see
docs/FOUNDRY_ARCHITECTURE.md). Only synthetic and IRS-public data is exported.

    python -m dragdata.foundry_export --out foundry/datasets

Each run is a full **rebuild**: every CSV is rewritten from the in-memory catalog,
so it holds exactly the version history the catalog has at export time (valid_*
and system_* columns). It does not merge history from earlier exports; a version
missing from the current catalog disappears from the rerun output. Primary keys
are deterministic, and the calculation runs are evaluated at the catalog's own
knowledge instant (the latest system-recorded or superseded time of any version),
not the wall clock. Rebuilding an unchanged catalog therefore gives byte-identical
files. Pass ``--as-of`` to evaluate the runs at another knowledge time.

Datasets produced: one ``objects_<Type>.csv`` per object type that has catalog
rows, ``objects_Dependency.csv`` (reified arcs), ``objects_DependencyBinding.csv``
(intermediary relationship objects with typed endpoint FKs), ``links.csv``
(endpoints resolved to object version keys), 34 pair-specific projection CSVs,
``native_ontology_plan.json``, ``objects_CalculationRun.csv`` and the raw
``calculation_runs_synthetic.csv``, plus ``ontology.json``.
"""
from __future__ import annotations

import argparse
import csv
import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

from .calc_engine import run_case, synthetic_case
from .tax_catalog import build_catalog
from .foundry_native import dependency_binding_rows, write_native_artifacts

# Graph `kind` -> Foundry object type api name
OBJECT_TYPES: dict[str, str] = {
    "TaxYear": "TaxYear",
    "TaxField": "TaxField",
    "Evidence": "Evidence",
    "OutputField": "OutputField",
    "Calculation": "Calculation",
    "TaxRule": "TaxRule",
    "RuleVersion": "RuleVersion",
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


def object_type(n) -> str:
    """Foundry object type for a node version; parameter-bearing rules are RuleParameter."""
    if n.kind == "TaxRule" and n.properties.get("parameter_value") is not None:
        return "RuleParameter"
    return OBJECT_TYPES.get(n.kind, n.kind)


def _scalar_props(props: dict[str, Any]) -> dict[str, Any]:
    """Typed property columns (printed_line, form, formula, parameter_value, ...)."""
    return {k: v for k, v in props.items()
            if k not in COMMON and isinstance(v, (str, int, float, bool)) and not k.endswith("_json")}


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
            **_scalar_props(n.properties),
            "properties_json": json.dumps(n.properties, sort_keys=True, default=str),
        }
        out.setdefault(object_type(n), []).append(row)
    return out


def _overlaps(a, b) -> bool:
    a_end, b_end = a.valid_to or date.max, b.valid_to or date.max
    return a.valid_from <= b_end and b.valid_from <= a_end


def _endpoint_versions(kg, logical_id: str, edge) -> list:
    """Node versions an arc version joins to: same logical id, overlapping valid time,
    and known when the arc was recorded (or recorded later and never superseded)."""
    found = [n for n in kg.nodes if n.node_id == logical_id and _overlaps(n.temporal, edge.temporal)
             and (n.temporal.superseded_at is None or n.temporal.superseded_at > edge.temporal.system_recorded_at)]
    if not found:
        raise ValueError(f"Arc {edge.version_id}: no version of {logical_id} covers its valid time")
    return found


def edge_rows(kg) -> list[dict[str, Any]]:
    """One join-table row per (arc version, source version, target version) whose valid times overlap."""
    rows = []
    for e in kg.edges:
        for sv in _endpoint_versions(kg, e.source, e):
            for tv in _endpoint_versions(kg, e.target, e):
                if not _overlaps(sv.temporal, tv.temporal):
                    continue
                rows.append({
                    "link_row_id": f"{e.version_id}|{sv.version_id}|{tv.version_id}",
                    "link_version_id": e.version_id, "link_logical_id": e.edge_id,
                    "link_type": LINK_TYPES.get(e.relationship, e.relationship),
                    "relationship": e.relationship,
                    "source_object_type": object_type(sv), "target_object_type": object_type(tv),
                    "source_version_id": sv.version_id, "target_version_id": tv.version_id,
                    "source_logical_id": e.source, "target_logical_id": e.target, "tax_year": e.tax_year or "",
                    "rule_version": e.rule_version or "", "conditional": e.conditional, "condition": e.condition,
                    "valid_from": _iso(e.temporal.valid_from), "valid_to": _iso(e.temporal.valid_to),
                    "system_recorded_at": _iso(e.temporal.system_recorded_at),
                    "superseded_at": _iso(e.temporal.superseded_at),
                    "source_reference": e.provenance.source_reference,
                    "source_publication_date": _iso(e.provenance.source_publication_date),
                    "jurisdiction": e.provenance.jurisdiction, "confidence": e.provenance.confidence,
                    "verification_status": e.provenance.verification_status,
                    "properties_json": json.dumps(e.properties, sort_keys=True, default=str),
                })
    return rows


def dependency_rows(kg) -> list[dict[str, Any]]:
    """Backing dataset for the reified ``Dependency`` object type (one row per arc version)."""
    return [{
        "version_id": e.version_id, "logical_id": e.edge_id,
        "label": f"{e.source} {e.relationship} {e.target}", "tax_year": e.tax_year or "",
        "valid_from": _iso(e.temporal.valid_from), "valid_to": _iso(e.temporal.valid_to),
        "system_recorded_at": _iso(e.temporal.system_recorded_at), "superseded_at": _iso(e.temporal.superseded_at),
        "jurisdiction": e.provenance.jurisdiction, "source_reference": e.provenance.source_reference,
        "source_title": e.provenance.source_title,
        "source_publication_date": _iso(e.provenance.source_publication_date),
        "confidence": e.provenance.confidence, "verification_status": e.provenance.verification_status,
        "properties_json": json.dumps(e.properties, sort_keys=True, default=str),
        "relationship": e.relationship, "source_logical_id": e.source, "target_logical_id": e.target,
        "rule_version": e.rule_version or "", "conditional": e.conditional, "condition": e.condition,
    } for e in kg.edges]


def knowledge_instant(kg: Any | None = None) -> datetime:
    """The latest system time recorded in the catalog: when its current state became known.

    Using this instead of the wall clock makes the run datasets reproducible: the same
    catalog always yields the same ``as_of``, the same runs and the same files.
    """
    if kg is None:
        kg, _ = build_catalog()
    instants = [t for v in [*kg.nodes, *kg.edges]
                for t in (v.temporal.system_recorded_at, v.temporal.superseded_at) if t is not None]
    if not instants:
        raise RuntimeError("The catalog records no system time; refusing to export")
    return max(instants)


def calculation_run_rows(as_of: datetime | None = None) -> list[dict[str, Any]]:
    """Raw execution records. One instant is used for every year, so all runs come from
    the same catalog state. It defaults to the catalog's knowledge instant."""
    if as_of is not None and as_of.tzinfo is None:
        raise ValueError("as_of must include a timezone, e.g. 2026-12-15T12:00:00Z")
    instant = as_of or knowledge_instant()
    rows = []
    for year in (2024, 2025):
        res = run_case(synthetic_case(year), as_of=instant)
        if not res["runs"]:
            raise RuntimeError(f"No calculation runs for {year} at {instant.isoformat()}; refusing to export")
        for r in res["runs"]:
            rows.append({"case_id": f"SYNTHETIC-MFJ-{year}", "as_of": instant.isoformat(),
                         "reproducibility_hash": res["reproducibility_hash"],
                         **{k: json.dumps(v) if isinstance(v, (dict, list)) else v for k, v in r.items()},
                         "verification_status": "illustrative_synthetic"})
    return rows


RUN_COMMON_FIELDS = frozenset({"tax_year", "case_id", "as_of", "reproducibility_hash", "verification_status"})


def calculation_run_objects(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Ontology-compatible ``CalculationRun`` projection (primary key ``version_id``, title ``label``)."""
    out = []
    for r in runs:
        out.append({
            "version_id": f"{r['case_id']}|{r['calc_id']}|{r['reproducibility_hash'][:16]}",
            "logical_id": f"{r['case_id']}|{r['calc_id']}",
            "label": f"{r['calc_id']} ({r['case_id']})", "tax_year": r.get("tax_year", ""),
            "valid_from": f"{int(r['tax_year'])}-01-01",
            "valid_to": f"{int(r['tax_year'])}-12-31",
            "system_recorded_at": r["as_of"], "superseded_at": "",
            "jurisdiction": "US-federal", "source_reference": "",
            "source_title": "", "source_publication_date": "", "confidence": 1.0,
            "verification_status": "illustrative_synthetic",
            **{k: v for k, v in r.items() if k not in ("tax_year",)},
            # The ontology declares properties_json on every object type: the run's own fields.
            "properties_json": json.dumps({k: v for k, v in r.items() if k not in RUN_COMMON_FIELDS},
                                          sort_keys=True, default=str),
        })
    return out


def supplemental_object_rows() -> dict[str, list[dict[str, Any]]]:
    """Synthetic/public seed rows for ontology types not emitted by the base catalog.

    These rows deliberately contain no private tax-package values. They provide
    stable ontology backing keys and examples for Foundry schema validation.
    """
    recorded = "2026-12-12T00:00:00+00:00"
    base = {
        "valid_to": "", "superseded_at": "", "system_recorded_at": recorded,
        "jurisdiction": "US-federal", "source_publication_date": "",
        "confidence": 1.0, "verification_status": "illustrative_synthetic",
    }

    def make(kind: str, logical: str, label: str, year: int | None,
             url: str, title: str, **extra: Any) -> dict[str, Any]:
        return {
            **base, "version_id": f"{kind}:{logical}@{year or 'all'}",
            "logical_id": f"{kind}:{logical}", "label": label,
            "tax_year": year or "", "valid_from": f"{year or 2024}-01-01",
            "source_reference": url, "source_title": title,
            "properties_json": json.dumps(extra, sort_keys=True),
            **extra,
        }

    irs_forms_url = "https://www.irs.gov/forms-instructions"
    form1040 = "https://www.irs.gov/forms-pubs/about-form-1040"
    instructions = "https://www.irs.gov/instructions/i1040gi"
    return {
        "TaxCase": [
            make("case", f"synthetic-mfj-{year}", f"Synthetic MFJ case — {year}",
                 year, form1040, "About Form 1040",
                 filing_status="MFJ", data_classification="SYNTHETIC_ONLY")
            for year in (2024, 2025)
        ],
        "SourceDocument": [
            make("doc", ident, label, year, url, label,
                 document_type=document_type,
                 external_public_source=True, contains_taxpayer_data=False)
            for ident, label, year, url, document_type in [
                ("w2", "About Form W-2", None, "https://www.irs.gov/forms-pubs/about-form-w-2", "W-2"),
                ("1099-int", "About Form 1099-INT", None, "https://www.irs.gov/forms-pubs/about-form-1099-int", "1099-INT"),
                ("1099-div", "About Form 1099-DIV", None, "https://www.irs.gov/forms-pubs/about-form-1099-div", "1099-DIV"),
                ("1098", "About Form 1098", None, "https://www.irs.gov/forms-pubs/about-form-1098", "1098"),
                ("f1040-2024", "Form 1040 (2024)", 2024, "https://www.irs.gov/pub/irs-prior/f1040--2024.pdf", "1040"),
                ("f1040-2025", "Form 1040 (2025)", 2025, "https://www.irs.gov/pub/irs-prior/f1040--2025.pdf", "1040"),
                ("i1040-2024", "Instructions for Form 1040 (2024)", 2024, "https://www.irs.gov/pub/irs-prior/i1040gi--2024.pdf", "1040-INSTRUCTIONS"),
                ("i1040-2025", "Instructions for Form 1040 (2025)", 2025, instructions, "1040-INSTRUCTIONS"),
                ("isca-2024", "Instructions for Schedule A (2024)", 2024, "https://www.irs.gov/pub/irs-prior/i1040sca--2024.pdf", "SCHEDULE-A-INSTRUCTIONS"),
                ("isca-2025", "Instructions for Schedule A (2025)", 2025, "https://www.irs.gov/instructions/i1040sca", "SCHEDULE-A-INSTRUCTIONS"),
                ("isd-2025", "Instructions for Schedule D (2025)", 2025, "https://www.irs.gov/instructions/i1040sd", "SCHEDULE-D-INSTRUCTIONS"),
                ("i8995-2025", "Instructions for Form 8995 (2025)", 2025, "https://www.irs.gov/instructions/i8995", "8995-INSTRUCTIONS"),
            ]
        ],
        "TaxDocumentType": [
            make("doctype", ident, label, None, irs_forms_url, "IRS Forms and Instructions",
                 document_type=ident)
            for ident, label in [
                ("W-2", "Wage and Tax Statement"),
                ("1099-INT", "Interest Income Statement"),
                ("1099-DIV", "Dividends and Distributions"),
                ("1098", "Mortgage Interest Statement"),
                ("IRS_FORM", "IRS tax form or instructions"),
            ]
        ],
        "TaxForm": [
            make("form", ident, f"{label} ({year})", year, irs_forms_url,
                 "IRS Forms and Instructions", form=ident)
            for ident, label in [
                ("1040", "Form 1040"), ("ScheduleA", "Schedule A"),
                ("ScheduleB", "Schedule B"), ("ScheduleD", "Schedule D"),
            ]
            for year in (2024, 2025)
        ],
        "TaxConcept": [
            make("concept", ident, label, None, irs_forms_url,
                 "IRS forms and instructions — candidate concept mapping",
                 mapping_status="candidate")
            for ident, label in [
                ("wages", "Wages"),
                ("federal-withholding", "Federal income tax withheld"),
                ("taxable-interest", "Taxable interest"),
                ("ordinary-dividends", "Ordinary dividends"),
                ("adjusted-gross-income", "Adjusted gross income"),
                ("itemized-deductions", "Itemized deductions"),
                ("taxable-income", "Taxable income"),
            ]
        ],
        "TaxRule": [
            make("rule", ident, label, year, url, label,
                 rule_version=f"{ident}@{year}", definition_location="RuleVersion")
            for ident, label, year, url in [
                ("standard-deduction-mfj", "Standard deduction — Married Filing Jointly",
                 2024, "https://www.irs.gov/pub/irs-prior/i1040gi--2024.pdf"),
                ("standard-deduction-mfj", "Standard deduction — Married Filing Jointly",
                 2025, instructions),
                ("salt-limit", "State and local tax deduction limitation",
                 2025, "https://www.irs.gov/instructions/i1040sca"),
            ]
        ],
        "ReconciliationResult": [
            make("recon", ident, label, 2025, instructions,
                 "Instructions for Form 1040 (2025)", check_id=ident,
                 status="NOT_RUN", verification_status="not_evaluated",
                 scope="synthetic demonstration; no private package results")
            for ident, label in [
                ("synthetic-w2-wages", "W-2 box 1 to Form 1040 line 1a"),
                ("synthetic-w2-withholding", "W-2 box 2 to Form 1040 line 25a"),
            ]
        ],
    }


def ontology_spec() -> dict[str, Any]:
    return json.loads((Path(__file__).parent / "foundry" / "ontology.json").read_text(encoding="utf-8"))


def _write(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = sorted({k for r in rows for k in r}, key=lambda k: (k not in COMMON, COMMON.index(k) if k in COMMON else 0, k))
    with path.open("w", newline="", encoding="utf-8") as fh:
        # RFC 4180 line endings, stated explicitly; .gitattributes keeps git from rewriting them.
        w = csv.DictWriter(fh, fieldnames=fields, lineterminator="\r\n")
        w.writeheader()
        w.writerows(rows)


def export(out_dir: Path, as_of: datetime | None = None) -> dict[str, int]:
    kg, _ = build_catalog()
    # Evaluate the runs first: a rejected as_of must leave an existing export untouched.
    runs = calculation_run_rows(as_of or knowledge_instant(kg))
    counts: dict[str, int] = {}
    for stale in out_dir.glob("objects_*.csv") if out_dir.exists() else []:
        stale.unlink()  # full rebuild: no dataset from an earlier export survives
    for obj, rows in node_rows(kg).items():
        _write(out_dir / f"objects_{obj}.csv", rows)
        counts[f"objects_{obj}"] = len(rows)
    for obj, rows in supplemental_object_rows().items():
        _write(out_dir / f"objects_{obj}.csv", rows)
        counts[f"objects_{obj}"] = len(rows)
    links = edge_rows(kg)
    _write(out_dir / "links.csv", links)
    counts["links"] = len(links)
    deps = dependency_rows(kg)
    _write(out_dir / "objects_Dependency.csv", deps)
    counts["objects_Dependency"] = len(deps)
    bindings = dependency_binding_rows(links, ontology_spec())
    _write(out_dir / "objects_DependencyBinding.csv", bindings)
    counts["objects_DependencyBinding"] = len(bindings)
    pair_counts = write_native_artifacts(out_dir, ontology_spec(), links)
    counts["native_link_projection_datasets"] = len(pair_counts)
    _write(out_dir / "calculation_runs_synthetic.csv", runs)
    counts["calculation_runs_synthetic"] = len(runs)
    run_objs = calculation_run_objects(runs)
    _write(out_dir / "objects_CalculationRun.csv", run_objs)
    counts["objects_CalculationRun"] = len(run_objs)
    (out_dir / "ontology.json").write_text(json.dumps(ontology_spec(), indent=2), encoding="utf-8")
    return counts


def _aware_instant(text: str) -> datetime:
    value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if value.tzinfo is None:
        raise argparse.ArgumentTypeError("--as-of must include a timezone, e.g. 2026-12-15T12:00:00Z")
    return value


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("foundry/datasets"))
    ap.add_argument("--as-of", type=_aware_instant, default=None,
                    help="knowledge time for the calculation runs (default: the catalog's knowledge instant)")
    args = ap.parse_args()
    print(json.dumps(export(args.out, args.as_of), indent=2))


if __name__ == "__main__":
    main()

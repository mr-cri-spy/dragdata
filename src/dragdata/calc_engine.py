"""Deterministic, traceable calculation engine over the temporal catalogue.

Rules:
* the rule version is chosen by (tax_year, as_of) from the bitemporal graph;
* every execution records inputs, output, formula, rule version, IRS source,
  verification status and a validation result;
* unknown is not zero: an input with no evidence yields MISSING_EVIDENCE, and
  every calculation that depends on it is BLOCKED with the reason chain;
* evidence explicitly marked ``not_applicable`` counts as zero, because the
  taxpayer has affirmed that the item does not exist (e.g. no QBI activity).
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Callable

import networkx as nx

from .tax_catalog import Calc, build_catalog
from .temporal_kg import TemporalKnowledgeGraph

D = Decimal


def _whole(x: Decimal) -> Decimal:
    return x.quantize(D("1"), rounding=ROUND_HALF_UP)


def _sum(*vals: Decimal) -> Decimal:
    return sum(vals, D("0"))


# Implementations keyed by (calc_id, year). The formula *text* lives in the graph;
# these functions are its executable twin and are tested against it.

def _mfj_tax_computation_worksheet(amount: Decimal, year: int) -> Decimal:
    """IRS MFJ Tax Computation Worksheet for 2024/2025; input must be >= $100,000."""
    if amount < D("100000"):
        raise ValueError("IRS Tax Table is required below $100,000")
    if year == 2024:
        bands = (
            (D("201050"), D("0.22"), D("9894.00")),
            (D("383900"), D("0.24"), D("13915.00")),
            (D("487450"), D("0.32"), D("44627.00")),
            (D("731200"), D("0.35"), D("59250.50")),
        )
        final_rate, final_subtraction = D("0.37"), D("73874.50")
    elif year == 2025:
        bands = (
            (D("206700"), D("0.22"), D("10172.00")),
            (D("394600"), D("0.24"), D("14306.00")),
            (D("501050"), D("0.32"), D("45874.00")),
            (D("751600"), D("0.35"), D("60905.50")),
        )
        final_rate, final_subtraction = D("0.37"), D("75937.50")
    else:
        raise ValueError(f"Unsupported tax year: {year}")
    for ceiling, rate, subtraction in bands:
        if amount <= ceiling:
            return _whole(amount * rate - subtraction)
    return _whole(amount * final_rate - final_subtraction)


def _line16_tax(v: dict[str, Decimal], year: int) -> Decimal:
    """IRS Qualified Dividends and Capital Gain Tax Worksheet, supported MFJ path.

    Requires Schedule D lines 15 and 16 evidence, and an explicit not-applicable
    declaration for alternative worksheet triggers. Tax Table cases below
    $100,000 ordinary taxable income are blocked rather than approximated.
    """
    taxable = v["out:1040:taxable-income"]
    qualified_dividends = v["out:1040:qualified-dividends"]
    schedule_d_15 = v["src:evidence:schedule-d-line15"]
    schedule_d_16 = v["src:evidence:capital-gain"]
    if schedule_d_15 <= 0 or schedule_d_16 <= 0:
        raise ValueError("Supported line 16 path requires positive Schedule D lines 15 and 16")
    schedule_d_net_gain = min(schedule_d_15, schedule_d_16)
    preferential_income = qualified_dividends + schedule_d_net_gain
    ordinary_taxable_income = max(D("0"), taxable - preferential_income)
    if ordinary_taxable_income < D("100000") or taxable < D("100000"):
        raise ValueError("IRS Tax Table is required below $100,000; line 16 is unsupported for this case")

    zero_rate_ceiling = D("94050") if year == 2024 else D("96700")
    twenty_rate_ceiling = D("583750") if year == 2024 else D("600050")

    line_7 = min(taxable, zero_rate_ceiling)
    line_8 = min(ordinary_taxable_income, line_7)
    line_9 = line_7 - line_8
    line_10 = min(taxable, preferential_income)
    line_12 = max(D("0"), line_10 - line_9)
    line_14 = min(taxable, twenty_rate_ceiling)
    line_15 = ordinary_taxable_income + line_9
    line_16 = max(D("0"), line_14 - line_15)
    line_17 = min(line_12, line_16)
    line_18 = line_17 * D("0.15")
    line_19 = line_9 + line_17
    line_20 = max(D("0"), line_10 - line_19)
    line_21 = line_20 * D("0.20")
    line_22 = _mfj_tax_computation_worksheet(ordinary_taxable_income, year)
    line_23 = line_18 + line_21 + line_22
    line_24 = _mfj_tax_computation_worksheet(taxable, year)
    return min(_whole(line_23), line_24)


def _impls(year: int) -> dict[str, Callable[[dict[str, Decimal]], Decimal]]:
    agi_key = "out:1040:agi-repeated" if year == 2025 else "out:1040:agi"

    def salt(v: dict[str, Decimal]) -> Decimal:
        line5d = v["src:evidence:state-local-taxes"]
        if year == 2024:
            return min(line5d, v["param:salt-limit"])
        if line5d <= D("10000"):
            return line5d
        excess = max(D("0"), v[agi_key] - D("500000"))
        limit = max(D("10000"), v["param:salt-limit"] - _whole(excess * D("0.30")))
        return min(line5d, limit)

    return {
        "wages": lambda v: v["src:w2:box1"],
        "w2-withholding": lambda v: v["src:w2:box2"],
        "1099-withholding": lambda v: v["src:evidence:1040-line-25b"],
        "other-withholding": lambda v: v["src:evidence:1040-line-25c"],
        "withholding-total": lambda v: _sum(v["out:1040:w2-withholding"], v["out:1040:1099-withholding"],
                                            v["out:1040:other-withholding"]),
        "estimated-payments": lambda v: v["src:evidence:1040-line-26"],
        "other-payments": lambda v: v["src:evidence:1040-line-32"],
        "total-payments": lambda v: _sum(v["out:1040:withholding-total"], v["out:1040:estimated-payments"],
                                         v["out:1040:other-payments"]),
        "schb-interest": lambda v: v["src:1099int:box1"],
        "schb-dividends": lambda v: v["src:1099div:box1a"],
        "qualified-dividends": lambda v: v["src:1099div:box1b"],
        "capital-gain": lambda v: v["src:evidence:capital-gain"],
        "wages-1z": lambda v: _sum(v["out:1040:wages"], v["src:evidence:1040-lines-1b-1h"]),
        "additional-income": lambda v: v["src:evidence:schedule-1-line-10"],
        "adjustments": lambda v: v["src:evidence:schedule-1-line-26"],
        "total-income": lambda v: _sum(v["out:1040:wages-total"], v["out:1040:taxable-interest"],
                                       v["out:1040:ordinary-dividends"], v["src:evidence:1040-line-4b"],
                                       v["src:evidence:1040-line-5b"], v["src:evidence:1040-line-6b"],
                                       v["out:1040:capital-gain"], v["out:1040:additional-income"]),
        # Form 1040 line 11 / 11a: line 9 minus line 10. No floor at zero on the form.
        "agi": lambda v: v["out:1040:total-income"] - v["out:1040:adjustments"],
        "agi-repeated": lambda v: v["out:1040:agi"],
        "medical-floor": lambda v: _whole(v[agi_key] * v["param:medical-floor-rate"]),
        "medical-deduction": lambda v: max(D("0"), v["src:evidence:medical"] - v["out:scha:medical-floor"]),
        "salt": salt,
        "mortgage-interest": lambda v: v["src:1098:box1"],
        "itemized-total": lambda v: _sum(v["out:scha:medical-deduction"], v["out:scha:salt"],
                                         v["out:scha:mortgage-interest"], v["src:evidence:charity"]),
        "deduction": lambda v: max(v["param:std-deduction-mfj"], v["out:scha:total-itemized"]),
        "qbi-deduction": lambda v: v["src:evidence:qbi"],
        "schedule-1a": lambda v: v["src:evidence:schedule-1a"],
        "total-deductions": lambda v: _sum(*(v[k] for k in v)),
        "taxable-income": lambda v: max(D("0"), v[agi_key] - v["out:1040:total-deductions"]),
        "line16-tax": lambda v: _line16_tax(v, year),
        "line17-schedule2": lambda v: v["src:evidence:schedule-2-line-3"],
        "line18-tax-before-credits": lambda v: _sum(v["out:1040:income-tax"], v["out:1040:additional-tax"]),
        "line19-child-credit": lambda v: v["src:evidence:schedule-8812-line-14"],
        "line20-schedule3": lambda v: v["src:evidence:schedule-3-line-8"],
        "line21-total-credits": lambda v: _sum(v["out:1040:child-dependent-credit"],
                                               v["out:1040:other-nonrefundable-credits"]),
        "line22-tax-after-credits": lambda v: max(D("0"), v["out:1040:tax-before-credits"] -
                                                  v["out:1040:total-credits"]),
        "line23-schedule2": lambda v: v["src:evidence:schedule-2-line-21"],
        "line24-total-tax": lambda v: _sum(v["out:1040:tax-after-credits"], v["out:1040:other-taxes"]),
    }


@dataclass
class CalculationRun:
    calc_id: str
    rule_version: str
    tax_year: int
    formula: str
    inputs: dict[str, str | None]
    output_field: str
    printed_line: str | None
    value: str | None
    status: str                       # COMPUTED | BLOCKED
    source_reference: str
    verification_status: str
    conditional: bool
    condition: str
    blocked_by: list[str] = field(default_factory=list)
    validation: str = "not_validated"


class KnowledgeUnavailable(LookupError):
    """No calculation rules were recorded for the tax year at the requested instant."""


def _amount(node_id: str, raw: Any) -> Decimal:
    try:
        value = D(str(raw))
    except InvalidOperation:
        raise ValueError(f"{node_id}: amount is not a number") from None
    if not value.is_finite():
        raise ValueError(f"{node_id}: amount must be finite")
    return value


def run_case(case: dict[str, Any], as_of: datetime | None = None,
             expected: dict[str, Any] | None = None,
             kg: TemporalKnowledgeGraph | None = None) -> dict[str, Any]:
    """Execute every calculation valid for ``case['tax_year']`` in dependency order.

    ``kg`` lets a caller evaluate a corrected (superseded) knowledge state; by default the
    published catalogue is used.
    """
    year = int(case["tax_year"])
    if case.get("filing_status", "MFJ") != "MFJ":
        raise ValueError("The synthetic engine encodes MFJ parameters only")
    instant = as_of or datetime.now(UTC)
    catalog_kg, calcs = build_catalog()
    kg = kg or catalog_kg
    g = kg.snapshot(year, instant)
    if not any(d["kind"] == "Calculation" for _, d in g.nodes(data=True)):
        raise KnowledgeUnavailable(
            f"No calculation rules for tax year {year} were recorded as of {instant.isoformat()}")
    unknown = sorted(n for n in case.get("sources", {})
                     if n not in g or g.nodes[n]["kind"] not in ("TaxField", "Evidence"))
    if unknown:
        raise ValueError(f"Unknown evidence ids for tax year {year}: {', '.join(unknown)}")
    impls = _impls(year)

    values: dict[str, Decimal | None] = {}
    evidence_register: list[dict[str, Any]] = []
    for nid, data in g.nodes(data=True):
        if data["kind"] == "TaxRule" and data.get("parameter_value") is not None:
            values[nid] = D(str(data["parameter_value"]))
    for nid, data in g.nodes(data=True):
        if data["kind"] not in ("TaxField", "Evidence"):
            continue
        supplied = case.get("sources", {}).get(nid)
        if supplied == "not_applicable":
            values[nid] = D("0")
            state = "NOT_APPLICABLE"
        elif supplied is None or supplied == []:
            # An empty document list is absence of evidence, not a provided zero.
            values[nid] = None
            state = "MISSING_EVIDENCE"
        else:
            amounts = supplied if isinstance(supplied, list) else [supplied]
            values[nid] = _sum(*(_amount(nid, a) for a in amounts))
            state = "PROVIDED"
        evidence_register.append({"node": nid, "label": data["label"], "status": state,
                                  "document_count": len(supplied) if isinstance(supplied, list) else int(state == "PROVIDED"),
                                  "document_ids": list(case.get("documents", {}).get(nid, []))})

    # Dependency order over the flow graph: calc nodes after all their inputs.
    dag = _calc_dag(g)
    try:
        order = list(nx.topological_sort(dag))
    except nx.NetworkXUnfeasible:
        cycle = " -> ".join(s for s, _ in nx.find_cycle(dag))
        raise ValueError(f"Dependency cycle in tax year {year}: {cycle}") from None
    _check_integrity(g, calcs, year)
    runs: list[CalculationRun] = []
    for calc_node in order:
        maps = [(s, d) for s, _, d in g.in_edges(calc_node, data=True) if d["relationship"] == "MAPS_TO"]
        if maps:
            src_node, d = maps[0]
            v = values.get(src_node)
            values[calc_node] = v
            runs.append(CalculationRun(
                calc_id=f"map:{src_node}->{calc_node}", rule_version=d["rule_version"], tax_year=year,
                formula=f"copy({src_node})", inputs={src_node: str(v) if v is not None else None},
                output_field=calc_node, printed_line=g.nodes[calc_node].get("printed_line"),
                value=str(v) if v is not None else None, status="COMPUTED" if v is not None else "BLOCKED",
                source_reference=d["source_reference"], verification_status=d["verification_status"],
                conditional=bool(d.get("conditional")), condition=d.get("condition", ""),
                blocked_by=_root_causes([src_node] if v is None else [], runs)))
            continue
        if not calc_node.startswith("calc:"):
            continue
        cid = calc_node.removeprefix("calc:")
        spec: Calc = calcs[(cid, year)]
        node = g.nodes[calc_node]
        out_edge = next(d for _, t, d in g.out_edges(calc_node, data=True) if d["relationship"] == "PRODUCES")
        in_vals = {i: values.get(i) for i in spec.inputs}
        missing = [i for i, v in in_vals.items() if v is None]
        # Keep unsupported worksheet paths explicit; never infer missing Schedule D rows as zero.
        line16_taxable = in_vals.get("out:1040:taxable-income")
        line16_qualified = in_vals.get("out:1040:qualified-dividends")
        line16_schedule_d_15 = in_vals.get("src:evidence:schedule-d-line15")
        line16_schedule_d_16 = in_vals.get("src:evidence:capital-gain")
        line16_alternate_methods = in_vals.get("src:evidence:line16-alternate-methods")
        line16_unsupported = (cid == "line16-tax" and (
            (line16_alternate_methods is not None and line16_alternate_methods != D("0")) or
            (line16_taxable is not None and line16_qualified is not None and
             line16_schedule_d_15 is not None and line16_schedule_d_16 is not None and (
                 line16_taxable < D("100000") or
                 line16_schedule_d_15 <= D("0") or line16_schedule_d_16 <= D("0") or
                 line16_taxable - line16_qualified -
                 min(line16_schedule_d_15, line16_schedule_d_16) < D("100000")
             ))
        ))
        if missing or line16_unsupported:
            values[spec.output] = None
            status, value = "BLOCKED", None
        else:
            value = impls[cid](in_vals)  # type: ignore[arg-type]
            values[spec.output] = value
            status = "COMPUTED"
        runs.append(CalculationRun(
            calc_id=cid, rule_version=node["rule_version"], tax_year=year, formula=node["formula"],
            inputs={k: (str(v) if v is not None else None) for k, v in in_vals.items()},
            output_field=spec.output, printed_line=g.nodes[spec.output].get("printed_line"),
            value=str(value) if value is not None else None, status=status,
            source_reference=node["source_reference"], verification_status=node["verification_status"],
            conditional=bool(out_edge.get("conditional")), condition=out_edge.get("condition", ""),
            blocked_by=(_root_causes(missing, runs) if missing else
                        (["unsupported:line16-case-outside-supported-worksheet"] if line16_unsupported else []))))

    for name, val in (case.get("direct_outputs") or {}).items():
        values.setdefault(name, D(str(val)))

    reconciliation = []
    for field_id, exp in (expected or {}).items():
        actual = values.get(field_id)
        ok = actual is not None and abs(actual - D(str(exp))) <= D("1")
        reconciliation.append({"field": field_id, "status": "PASS" if ok else "REVIEW_REQUIRED",
                               "expected": str(exp), "actual": str(actual) if actual is not None else None})
        for r in runs:
            if r.output_field == field_id:
                r.validation = "reconciled" if ok else "mismatch"

    payload = {
        "case_id": case.get("case_id", "synthetic"), "tax_year": year, "as_of": instant.isoformat(),
        "privacy": "synthetic", "runs": [r.__dict__ for r in runs],
        "outputs": {r.output_field: {"printed_line": r.printed_line, "value": r.value, "status": r.status}
                    for r in runs},
        "evidence_register": evidence_register,
        "missing_evidence": [e for e in evidence_register if e["status"] == "MISSING_EVIDENCE"],
        "reconciliation": reconciliation,
    }
    # Fingerprint the *knowledge state* (which rule/field versions were in force and known),
    # not the wall clock: two runs over the same knowledge produce the same hash.
    # Hash each version's full content (values, formula, provenance, record time), not just its
    # id, so an in-place edit of a catalogue entry cannot go unnoticed. ``superseded_at`` is
    # excluded: closing a version later must not change what was known at this instant.
    knowledge = sorted(
        json.dumps({k: v for k, v in d.items() if k != "superseded_at"}, sort_keys=True, default=str)
        for d in [d for _, d in g.nodes(data=True)] + [d for _, _, d in g.edges(data=True)])
    payload["knowledge_fingerprint"] = hashlib.sha256("\n".join(knowledge).encode()).hexdigest()
    payload["reproducibility_hash"] = hashlib.sha256(
        json.dumps({"case": case, "knowledge": payload["knowledge_fingerprint"], "runs": payload["runs"]},
                   sort_keys=True, default=str).encode()).hexdigest()
    return payload


def _check_integrity(g: nx.MultiDiGraph, calcs: dict[tuple[str, int], Calc], year: int) -> None:
    """Refuse to calculate unless the graph and the executable definitions agree exactly.

    The snapshot silently drops arcs whose endpoints are absent for the year, so a missing
    node would otherwise make a calculation run with fewer inputs than its rule needs.
    """
    for node, data in g.nodes(data=True):
        if data.get("kind") != "Calculation":
            continue
        spec = calcs.get((node.removeprefix("calc:"), year))
        if spec is None:
            raise ValueError(f"{node} has no executable definition for tax year {year}")
        unresolved = [i for i in (*spec.inputs, spec.output) if i not in g]
        if unresolved:
            raise ValueError(f"{node}: unresolved references for tax year {year}: {', '.join(unresolved)}")
        inputs = {s for s, _, d in g.in_edges(node, data=True) if d["relationship"] == "INPUT_TO"}
        outputs = {t for _, t, d in g.out_edges(node, data=True) if d["relationship"] == "PRODUCES"}
        if inputs != set(spec.inputs) or outputs != {spec.output}:
            raise ValueError(f"{node}: graph dependencies disagree with its executable definition "
                             f"for tax year {year}")


def _calc_dag(g: nx.MultiDiGraph) -> nx.DiGraph:
    dag = nx.DiGraph()
    dag.add_nodes_from(g.nodes)
    dag.add_edges_from((s, t) for s, t, d in g.edges(data=True)
                       if d["relationship"] in ("INPUT_TO", "PRODUCES", "MAPS_TO"))
    return dag


def _root_causes(missing: list[str], prior: list[CalculationRun]) -> list[str]:
    roots: list[str] = []
    by_output = {r.output_field: r for r in prior}
    for m in missing:
        upstream = by_output.get(m)
        if upstream and upstream.blocked_by:
            roots.extend(x for x in upstream.blocked_by if x not in roots)
        elif m not in roots:
            roots.append(m)
    return roots


def synthetic_case(tax_year: int, drop: tuple[str, ...] = ()) -> dict[str, Any]:
    """Identical synthetic facts for 2024 and 2025 so only the rules differ."""
    sources: dict[str, Any] = {
        "src:w2:box1": [120000, 80000],
        "src:w2:box2": [18000, 9000],
        "src:1099int:box1": [1200],
        "src:1099div:box1a": [3000],
        "src:1099div:box1b": [2000],
        "src:1098:box1": [14000],
        "src:evidence:state-local-taxes": [9000, 14000],
        "src:evidence:medical": [20000],
        "src:evidence:charity": [5000],
        "src:evidence:capital-gain": [4000],
        "src:evidence:schedule-d-line15": [4000],
        "src:evidence:line16-alternate-methods": "not_applicable",
        "src:evidence:qbi": "not_applicable",
        # Declared absent, not defaulted: without these the run blocks at total income / AGI.
        "src:evidence:1040-lines-1b-1h": "not_applicable",
        "src:evidence:1040-line-4b": "not_applicable",
        "src:evidence:1040-line-5b": "not_applicable",
        "src:evidence:1040-line-6b": "not_applicable",
        "src:evidence:schedule-1-line-10": "not_applicable",
        "src:evidence:schedule-1-line-26": "not_applicable",
        "src:evidence:1040-line-25b": "not_applicable",
        "src:evidence:1040-line-25c": "not_applicable",
        "src:evidence:1040-line-26": "not_applicable",
        "src:evidence:1040-line-32": "not_applicable",
        "src:evidence:schedule-2-line-3": "not_applicable",
        "src:evidence:schedule-8812-line-14": "not_applicable",
        "src:evidence:schedule-3-line-8": "not_applicable",
        "src:evidence:schedule-2-line-21": "not_applicable",
    }
    if tax_year == 2025:
        sources["src:evidence:schedule-1a"] = "not_applicable"
    unknown = sorted(set(drop) - set(sources))
    if unknown:
        raise ValueError(f"Cannot drop unknown evidence for tax year {tax_year}: {', '.join(unknown)}")
    for d in drop:
        sources.pop(d, None)
    return {"case_id": f"SYNTHETIC-MFJ-{tax_year}", "tax_year": tax_year, "filing_status": "MFJ",
            "sources": sources}

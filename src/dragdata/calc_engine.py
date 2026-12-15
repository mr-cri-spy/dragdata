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

import csv
import hashlib
import io
import json
from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path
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

class UnsupportedCase(ValueError):
    """Every input is known, but the case is outside the supported rule path.

    The run is BLOCKED with ``unsupported:<reason>`` instead of producing an
    approximate value.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


LINE16_UNSUPPORTED = "line16-case-outside-supported-worksheet"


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


# IRS Tax Tables (taxable income below $100,000), extracted from each year's Form 1040 instructions
# by scripts/extract_irs_tax_table.py; provenance in irs_tables/SOURCES.json. The checksums pin the
# exact data: a changed file refuses to load instead of producing different tax.
TAX_TABLES = {
    2024: ("tax_table_2024.csv", "bda93cb1437c4537b363757300d2e7fb6a7b82bb9f46143176ee9504d1ba1023"),
    2025: ("tax_table_2025.csv", "ca9211cb059aa80dd021452c7844223ff373b46494eb57d278471fb70e31b263"),
}
TAX_TABLE_DIR = Path(__file__).resolve().parent / "irs_tables"


@lru_cache(maxsize=None)
def tax_table(year: int) -> tuple[tuple[Decimal, Decimal, Decimal], ...]:
    """(at least, less than, married-filing-jointly tax) rows of the year's IRS Tax Table."""
    if year not in TAX_TABLES:
        raise ValueError(f"No IRS Tax Table for tax year {year}")
    name, checksum = TAX_TABLES[year]
    raw = (TAX_TABLE_DIR / name).read_bytes()
    if hashlib.sha256(raw).hexdigest() != checksum:
        raise ValueError(f"{name} does not match its recorded SHA-256 checksum")
    rows = tuple((D(r["at_least"]), D(r["less_than"]), D(r["married_filing_jointly"]))
                 for r in csv.DictReader(io.StringIO(raw.decode("utf-8"))))
    if rows[0][0] != 0 or rows[-1][1] != D("100000") or any(a[1] != b[0] for a, b in zip(rows, rows[1:])):
        raise ValueError(f"{name} does not cover $0 to $100,000 without gaps")
    return rows


def _tax_table_mfj(amount: Decimal, year: int) -> Decimal:
    """IRS Tax Table, married filing jointly: the row with at least <= amount < less than."""
    rows = tax_table(year)
    if amount < 0 or amount >= rows[-1][1]:
        raise ValueError("The IRS Tax Table covers taxable income from $0 to below $100,000")
    low, high, tax = rows[bisect_right([r[0] for r in rows], amount) - 1]
    assert low <= amount < high
    return tax


def _mfj_tax(amount: Decimal, year: int) -> Decimal:
    """Tax on an amount as the QDCG worksheet lines 22 and 24 instruct: the Tax Table below
    $100,000, the Tax Computation Worksheet at $100,000 or more."""
    return _tax_table_mfj(amount, year) if amount < D("100000") else _mfj_tax_computation_worksheet(amount, year)


def _line16_tax(v: dict[str, Decimal], year: int) -> Decimal:
    """Form 1040 line 16, tax on taxable income, MFJ, choosing the method as the line 16
    instructions do (2024 and 2025 Instructions for Form 1040).

    An explicit not-applicable declaration must say that no Schedule D Tax Worksheet trigger,
    Form 2555, Schedule J election or other special method applies; otherwise the case blocks.
    Then the Qualified Dividends and Capital Gain Tax Worksheet is used if line 3a is more than
    zero or Schedule D lines 15 and 16 are both more than zero. If neither, the Tax Table (below
    $100,000) or the Tax Computation Worksheet applies to line 15 directly. Inside the worksheet,
    lines 22 and 24 use the same two methods.
    """
    taxable = v["out:1040:taxable-income"]
    qualified_dividends = v["out:1040:qualified-dividends"]
    schedule_d_15 = v["src:evidence:schedule-d-line15"]
    schedule_d_16 = v["src:evidence:capital-gain"]
    # A non-zero declaration means a Schedule D Tax Worksheet trigger or another special method applies.
    if v["src:evidence:line16-alternate-methods"] != 0:
        raise UnsupportedCase(LINE16_UNSUPPORTED)
    schedule_d_gains = schedule_d_15 > 0 and schedule_d_16 > 0
    if qualified_dividends <= 0 and not schedule_d_gains:
        return _mfj_tax(taxable, year)
    # Worksheet line 3: "If either line 15 or line 16 is blank or a loss, enter -0-."
    schedule_d_net_gain = min(schedule_d_15, schedule_d_16) if schedule_d_gains else D("0")
    preferential_income = qualified_dividends + schedule_d_net_gain
    ordinary_taxable_income = max(D("0"), taxable - preferential_income)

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
    line_22 = _mfj_tax(ordinary_taxable_income, year)
    line_23 = line_18 + line_21 + line_22
    line_24 = _mfj_tax(taxable, year)
    return min(_whole(line_23), line_24)


def _schedule_b_line4(v: dict[str, Decimal]) -> Decimal:
    """Schedule B line 4: line 2 minus line 3 (Form 8815 exclusion).

    Line 2 is the line 1 subtotal (1099-INT boxes 1 and 3, plus other taxable interest) less the
    amounts the instructions subtract below it (nominee, accrued interest, OID and ABP adjustments).
    """
    subtotal = _sum(v["src:1099int:box1"], v["src:1099int:box3"], v["src:evidence:schedule-b-line1-other"])
    subtractions = v["src:evidence:schedule-b-line1-subtractions"]
    if subtractions > subtotal:
        raise UnsupportedCase("schedule-b-line1-subtractions-exceed-subtotal")
    line2, line3 = subtotal - subtractions, v["src:evidence:schedule-b-line-3"]
    if line3 > line2:
        raise UnsupportedCase("schedule-b-line3-exceeds-line2")
    return line2 - line3


def _capital_gain_line7(v: dict[str, Decimal]) -> Decimal:
    """Form 1040 line 7 (2025: 7a) from Schedule D line 16. A loss would need the Schedule D
    line 21 limit, which is not modelled, so it blocks instead of passing through unlimited."""
    gain = v["src:evidence:capital-gain"]
    if gain < 0:
        raise UnsupportedCase("capital-loss-schedule-d-line21-limit-not-modelled")
    return gain


def _line34_overpaid(v: dict[str, Decimal]) -> Decimal:
    """Form 1040 line 34: if line 33 is more than line 24, subtract line 24 from line 33."""
    return max(D("0"), v["out:1040:total-payments"] - v["out:1040:total-tax"])


def _line36_applied(v: dict[str, Decimal]) -> Decimal:
    """Form 1040 line 36 is the taxpayer's election and can only come out of line 34."""
    applied = v["src:evidence:1040-line-36"]
    if applied > v["out:1040:overpaid"]:
        raise UnsupportedCase("line36-exceeds-line34-overpayment")
    return applied


def _line35a_refund(v: dict[str, Decimal]) -> Decimal:
    """Form 1040 line 35a. With an overpayment, lines 35a, 36 and 38 must equal line 34
    (Form 1040 instructions, line 38)."""
    overpaid = v["out:1040:overpaid"]
    applied = v["out:1040:applied-to-estimated-tax"]
    penalty = v["out:1040:estimated-tax-penalty"]
    if overpaid == 0:
        return D("0")
    if applied + penalty > overpaid:
        raise UnsupportedCase("line36-plus-line38-exceed-line34-overpayment")
    return overpaid - applied - penalty


def _line37_amount_owed(v: dict[str, Decimal]) -> Decimal:
    """Form 1040 line 37: line 24 minus line 33, plus any line 38 penalty (instructions, line 38).

    The instructions have a separate rule for a penalty larger than the overpayment; that
    case is blocked rather than modelled.
    """
    total_tax, payments = v["out:1040:total-tax"], v["out:1040:total-payments"]
    penalty = v["out:1040:estimated-tax-penalty"]
    if total_tax > payments:
        return total_tax - payments + penalty
    if penalty > payments - total_tax:
        raise UnsupportedCase("line38-penalty-exceeds-line34-overpayment")
    return D("0")


def _whole_count(v: dict[str, Decimal], key: str, line: str) -> Decimal:
    """Schedule 8812 lines 4 and 6 count people; a fraction or a negative count blocks."""
    count = v[key]
    if count < 0 or count != count.to_integral_value():
        raise UnsupportedCase(f"schedule-8812-line{line}-not-a-whole-count")
    return count


def _s8812_line10(v: dict[str, Decimal]) -> Decimal:
    """Schedule 8812 line 10: line 3 minus line 9. If zero or less, 0; otherwise, if not a multiple
    of $1,000, the next multiple of $1,000 ($425 -> $1,000; $1,025 -> $2,000)."""
    excess = v["out:s8812:modified-agi"] - v["param:ctc-threshold-mfj"]
    if excess <= 0:
        return D("0")
    return (excess / D("1000")).to_integral_value(rounding=ROUND_CEILING) * D("1000")


def _s8812_line12(v: dict[str, Decimal]) -> Decimal:
    """Schedule 8812 line 12: line 8 minus line 11 when line 8 is more; otherwise the form stops
    ("No") and no child tax credit, credit for other dependents or ACTC can be taken."""
    line8, line11 = v["out:s8812:credit-before-limit"], v["out:s8812:phaseout-reduction"]
    return line8 - line11 if line8 > line11 else D("0")


def _s8812_line14(v: dict[str, Decimal]) -> Decimal:
    """Schedule 8812 line 14: the smaller of line 12 or line 13 (Credit Limit Worksheet A)."""
    line13 = v["src:evidence:schedule-8812-line-13"]
    if line13 < 0:
        raise UnsupportedCase("schedule-8812-line13-negative")
    return min(v["out:s8812:credit-after-phaseout"], line13)


def _line28_actc(v: dict[str, Decimal]) -> Decimal:
    """Form 1040 line 28 is Schedule 8812 line 27 (evidence). On every route through Parts II-A and
    II-B, line 27 is at most line 17: the smaller of line 16a (line 12 minus line 14) and line 16b
    (line 4 times $1,700). Evidence above that limit contradicts Part I, so it blocks."""
    line27 = v["src:evidence:schedule-8812-line-27"]
    line16a = v["out:s8812:credit-after-phaseout"] - v["out:s8812:ctc-odc"]
    line16b = _whole_count(v, "src:evidence:schedule-8812-line-4", "4") * v["param:actc-per-child"]
    if line27 < 0 or line27 > min(line16a, line16b):
        raise UnsupportedCase("schedule-8812-line27-exceeds-line17-limit")
    return line27


def _impls(year: int) -> dict[str, Callable[[dict[str, Decimal]], Decimal]]:
    agi_key = "out:1040:agi-repeated" if year == 2025 else "out:1040:agi"

    def salt(v: dict[str, Decimal]) -> Decimal:
        line5d = v["src:evidence:state-local-taxes"]
        if year == 2024:
            return min(line5d, v["param:salt-limit"])
        if line5d <= D("10000"):
            return line5d
        # 2025 worksheet: line 4 = Form 1040 line 11b + line 3e (excluded income), less $500,000.
        excess = max(D("0"), v[agi_key] + v["src:evidence:salt-worksheet-line-3e"] - D("500000"))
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
        "line27-eic": lambda v: v["src:evidence:eic"],
        "line28-actc": _line28_actc,
        "line29-aotc": lambda v: v["src:evidence:form-8863-line-8"],
        "line30-adoption": lambda v: v["src:evidence:form-8839-line-13"],
        "line31-schedule3": lambda v: v["src:evidence:schedule-3-line-15"],
        # Line 32: 2024 adds lines 27, 28, 29 and 31; 2025 adds lines 27a, 28, 29, 30 and 31.
        "other-payments": lambda v: _sum(*(v[k] for k in v)),
        "total-payments": lambda v: _sum(v["out:1040:withholding-total"], v["out:1040:estimated-payments"],
                                         v["out:1040:other-payments"]),
        "line34-overpaid": _line34_overpaid,
        "line36-applied": _line36_applied,
        "line38-penalty": lambda v: v["src:evidence:estimated-tax-penalty"],
        "line35a-refund": _line35a_refund,
        "line37-amount-owed": _line37_amount_owed,
        "schb-interest": _schedule_b_line4,
        "schb-dividends": lambda v: v["src:1099div:box1a"],
        "qualified-dividends": lambda v: v["src:1099div:box1b"],
        "capital-gain": _capital_gain_line7,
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
        "s8812-line3": lambda v: v["out:1040:agi"] + v["src:evidence:schedule-8812-line-2d"],
        "s8812-line5": lambda v: _whole_count(v, "src:evidence:schedule-8812-line-4", "4") * v["param:ctc-per-child"],
        "s8812-line7": lambda v: _whole_count(v, "src:evidence:schedule-8812-line-6", "6") * v["param:odc-per-dependent"],
        "s8812-line8": lambda v: _sum(v["out:s8812:child-credit-amount"], v["out:s8812:other-dependent-credit-amount"]),
        "s8812-line10": _s8812_line10,
        # Line 10 is a multiple of $1,000, so 5% of it is a whole multiple of $50.
        "s8812-line11": lambda v: _whole(v["out:s8812:excess-over-threshold"] * D("0.05")),
        "s8812-line12": _s8812_line12,
        "s8812-line14": _s8812_line14,
        "line19-child-credit": lambda v: v["out:s8812:ctc-odc"],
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
            f"No calculation rules for tax year {year} were recorded as of {instant.isoformat()}."
            + kg.retention_note(instant))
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
        value: Decimal | None = None
        status, blocked = "BLOCKED", _root_causes(missing, runs)
        if not missing:
            # Never approximate: a case outside the supported rule path blocks with its reason.
            try:
                value = impls[cid](in_vals)  # type: ignore[arg-type]
                status, blocked = "COMPUTED", []
            except UnsupportedCase as exc:
                blocked = [f"unsupported:{exc.reason}"]
        values[spec.output] = value
        runs.append(CalculationRun(
            calc_id=cid, rule_version=node["rule_version"], tax_year=year, formula=node["formula"],
            inputs={k: (str(v) if v is not None else None) for k, v in in_vals.items()},
            output_field=spec.output, printed_line=g.nodes[spec.output].get("printed_line"),
            value=str(value) if value is not None else None, status=status,
            source_reference=node["source_reference"], verification_status=node["verification_status"],
            conditional=bool(out_edge.get("conditional")), condition=out_edge.get("condition", ""),
            blocked_by=blocked))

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
        # Declared absent: no savings bond or Treasury interest, no other line 1 interest, nothing to subtract.
        "src:1099int:box3": "not_applicable",
        "src:evidence:schedule-b-line1-other": "not_applicable",
        "src:evidence:schedule-b-line1-subtractions": "not_applicable",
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
        "src:evidence:eic": "not_applicable",
        "src:evidence:schedule-8812-line-27": "not_applicable",
        "src:evidence:form-8863-line-8": "not_applicable",
        "src:evidence:schedule-3-line-15": "not_applicable",
        "src:evidence:1040-line-36": "not_applicable",
        "src:evidence:estimated-tax-penalty": "not_applicable",
        "src:evidence:schedule-b-line-3": "not_applicable",
        "src:evidence:schedule-2-line-3": "not_applicable",
        # No children or other dependents: Schedule 8812 Part I computes zero credits.
        "src:evidence:schedule-8812-line-2d": "not_applicable",
        "src:evidence:schedule-8812-line-4": "not_applicable",
        "src:evidence:schedule-8812-line-6": "not_applicable",
        "src:evidence:schedule-8812-line-13": "not_applicable",
        "src:evidence:schedule-3-line-8": "not_applicable",
        "src:evidence:schedule-2-line-21": "not_applicable",
    }
    if tax_year == 2025:
        sources["src:evidence:schedule-1a"] = "not_applicable"
        sources["src:evidence:form-8839-line-13"] = "not_applicable"
        sources["src:evidence:salt-worksheet-line-3e"] = "not_applicable"
    unknown = sorted(set(drop) - set(sources))
    if unknown:
        raise ValueError(f"Cannot drop unknown evidence for tax year {tax_year}: {', '.join(unknown)}")
    for d in drop:
        sources.pop(d, None)
    return {"case_id": f"SYNTHETIC-MFJ-{tax_year}", "tax_year": tax_year, "filing_status": "MFJ",
            "sources": sources}

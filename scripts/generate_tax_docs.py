"""Regenerate the tax documentation that is derived from the temporal catalogue.

    python scripts/generate_tax_docs.py          # write the files
    python scripts/generate_tax_docs.py --check  # exit 1 if any file is stale

Writes docs/IRS_SOURCE_REGISTER.md, docs/TAX_YEAR_COMPARISON.md and
docs/CALCULATION_BOUNDARIES.md. docs/CALCULATION_CATALOGUE.md has its own generator.
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import defaultdict
from pathlib import Path

from dragdata.tax_catalog import FLOW_RELATIONSHIPS, SRC, build_catalog
from dragdata.temporal_kg import compare_years

ROOT = Path(__file__).resolve().parents[1]

# Line 16 is limited to the supported MFJ qualified-dividend/capital-gain worksheet
# path. Lines 17, 19, 20 and 23 are schedule evidence totals; lines 18, 21, 22
# and 24 are deterministic Form 1040 aggregations. Schedule calculations remain out of scope.
DOCS = ROOT / "docs"

FACTS = """## Facts used, with source

| Fact | 2024 | 2025 | 2026 | Source | Status |
|---|---|---|---|---|---|
| Standard deduction, MFJ | $29,200 | $31,500 | — | i1040gi 2024 / 2025 | verified_irs_instructions |
| Standard deduction, single/MFS; HOH (2025) | — | $15,750; $23,625 | — | i1040gi 2025 | verified_irs_instructions |
| SALT limit | $10,000 ($5,000 MFS) | $40,000 ($20,000 MFS), reduced by 30% of (line 11b + certain exclusions − $500,000), not below $10,000; worksheet only if line 5d > $10,000 | — | i1040sca 2024 / 2025; 26 U.S.C. 164(b)(7) | verified_irs_instructions |
| Medical expense floor | 7.5% of line 11 | 7.5% of line 11b | — | i1040sca 2024 / 2025 | verified_irs_instructions |
| Child tax credit per qualifying child (Schedule 8812 line 5) | $2,000 | $2,200 | — | f1040s8 2024 / 2025 | verified_irs_form |
| Schedule 8812: $500 per other dependent (line 7), $400,000 MFJ threshold (line 9), excess rounded up to $1,000 and times 5% (lines 10–11), $1,700 per child ACTC limit (line 16b) | same | same | — | f1040s8 2024 / 2025 | verified_irs_form |
| Tax Table, taxable income below $100,000 (line 16; QDCG worksheet lines 22 and 24) | 2024 table, i1040gi pages 64–75 | 2025 table, i1040gi pages 68–79 | — | i1040gi 2024 / 2025; checked against the 2024 rate schedules and Rev. Proc. 2024-40 | verified_irs_instructions |
| Capital gain line | 7 | 7a | — | f1040 2024 / 2025 | verified_irs_form |
| AGI line | 11 | 11a, repeated on 11b | — | f1040 2024 / 2025 | verified_irs_form |
| Deduction line | 12 | 12e | — | f1040 2024 / 2025 | verified_irs_form |
| QBI deduction line | 13 | 13a | 13b | f1040 2024 / 2025 / 2026 | verified_irs_form |
| Schedule 1-A deductions line | — | 13b | 13a | f1040 2025 / 2026 | verified_irs_form |
| Total deductions | 14 = 12 + 13 | 14 = 12e + 13a + 13b | — | f1040 2024 / 2025 | verified_irs_form |
| New Schedule 1-A (tips up to $25,000; overtime up to $12,500 / $25,000 MFJ; car-loan interest up to $10,000; seniors $6,000 / $12,000) | — | new | — | i1040gi 2025 What's New | verified_irs_instructions |

Schedule A and B printed lines were read on each year's own form (2024 and 2025) on 2026-12-15; see `docs/SOURCE_VERIFICATION_2026-12-15.md` for the files, their SHA-256 and the lines checked. Publication dates are the PDF files' own dates where a file was read; otherwise the revision year.

Not verified / out of scope: Schedule D Tax Worksheet and other alternate line 16 methods, Schedule 2 and Schedule 3 calculations, Schedule 8812 eligibility, Credit Limit Worksheets A and B, Schedule 8812 Parts II-A to II-C, self-employment tax, passive-activity limits and K-1 allocations. Lines 17, 19, 20 and 23 are evidence totals only; lines 18, 21, 22 and 24 are deterministic aggregations. No calculation has had qualified tax-professional review.
"""

READING = """## Reading the W-2 box 1 example

`src:w2:box1 → calc:wages → out:1040:wages` is **unchanged**: the wages rule is the same in both years and prints on line 1a both years. Further down, 2025 adds the `agi-repeated` (line 11b) step and renumbers lines 7 → 7a, 11 → 11a, 12 → 12e, 13 → 13a. Those are `layout_changed`. The real rule change on this path is **total deductions**: in 2025 line 14 also adds line 13b (new Schedule 1-A deductions).

From state and local taxes, the **SALT limit** is a genuine `rule_changed`: $10,000 in 2024; $40,000 in 2025 with a 30% phase-down above $500,000 of modified AGI and a $10,000 floor (Instructions for Schedule A, 2025; 26 U.S.C. 164(b)(7)).
"""

# Reviewer notes on what each executable calculation does not do. They describe the
# implementation; they are not tax rules and do not replace qualified review.
LIMITS = {
    "wages": "Sums W-2 box 1 per document; does not examine other wage boxes or special wage rules.",
    "w2-withholding": "Sums W-2 box 2 for line 25a; it is one component of total withholding.",
    "1099-withholding": "Evidence total for federal withholding from Forms 1099; source documents are not parsed.",
    "other-withholding": "Evidence total for other federal withholding on line 25c; source documents are not parsed.",
    "withholding-total": "Adds lines 25a, 25b and 25c to Form 1040 line 25d.",
    "estimated-payments": "Evidence total for estimated tax payments and prior-year overpayment applied; vouchers and payment transcripts are not verified.",
    "other-payments": "Adds 2024 lines 27, 28, 29 and 31, or 2025 lines 27a, 28, 29, 30 and 31, as printed on each year's Form 1040. The credits behind those lines are evidence totals; their eligibility and forms are not computed.",
    "total-payments": "Adds Form 1040 lines 25d, 26 and 32.",
    "schb-interest": "Line 2 = 1099-INT box 1 + box 3 + other line 1 interest (evidence) - subtractions below the line 1 subtotal (evidence: nominee, accrued interest, OID and ABP adjustments); line 4 = line 2 - line 3 (Form 8815, an evidence gate). Box 3 is included in full: Form 1099-INT says it 'may or may not all be taxable' and refers to Pub. 550, which is not encoded. Subtractions larger than the subtotal, or line 3 larger than line 2, block.",
    "schb-dividends": "Sums 1099-DIV box 1a; nominee adjustments are not modelled.",
    "qualified-dividends": "Takes 1099-DIV box 1b as reported; holding-period requirements are not checked.",
    "capital-gain": "Evidence of the Schedule D line 16 result; Form 8949 and Schedule D are not executed. A loss blocks because the Schedule D line 21 limit is not modelled, and the evidence API accepts only non-negative amounts.",
    "wages-1z": "Lines 1b–1h arrive as one evidence total.",
    "additional-income": "Schedule 1 line 10 arrives as one evidence total and may be negative; Schedule 1 Part I is not executed.",
    "adjustments": "Schedule 1 line 26 arrives as one evidence total; Schedule 1 Part II is not executed.",
    "total-income": "Lines 4b, 5b and 6b arrive as evidence totals; their taxable-amount worksheets are not executed.",
    "agi": "Line 9 minus line 10, with no floor.",
    "agi-repeated": "Line 11b repeats line 11a.",
    "medical-floor": "7.5% of AGI, rounded to whole dollars (half up).",
    "medical-deduction": "Evidence is the qualified, unreimbursed total; the eligibility of each expense is not checked.",
    "salt": "Married filing jointly only. 2025: the line 5e worksheet adds line 3e (excluded Puerto Rico income, Form 2555 lines 45 and 50, Form 4563 line 15, an evidence gate) to Form 1040 line 11b before the $500,000 threshold; the married-filing-separately amounts are not modelled.",
    "mortgage-interest": "Sums Form 1098 box 1; acquisition-debt limits and points are not applied.",
    "itemized-total": "Adds the Schedule A lines DragData models; charitable evidence is taken as the deductible amount (AGI-percentage limits are not applied).",
    "deduction": "Larger of the MFJ standard deduction (no age or blindness additions) and itemized deductions; an election to itemize a smaller amount is not modelled.",
    "qbi-deduction": "Evidence of Form 8995 line 15, conditional on K-1 QBI statements and eligibility facts; Form 8995 and 8995-A are not executed.",
    "schedule-1a": "Evidence of Schedule 1-A line 38; the four deductions and their phase-outs are not executed.",
    "total-deductions": "Adds the deduction lines.",
    "taxable-income": "AGI minus total deductions, not below zero.",
    "line16-tax": "2024/2025 MFJ. Chooses the method as the line 16 instructions do: the Qualified Dividends and Capital Gain Tax Worksheet if line 3a is more than zero or Schedule D lines 15 and 16 are both more than zero (worksheet line 3 is 0 when either is zero or a loss); otherwise tax on line 15 directly. Tax on an amount uses the IRS Tax Table (MFJ column, extracted from each year's instructions and checked row by row against the rate schedules) below $100,000 and the Tax Computation Worksheet at $100,000 or more. Requires explicit not_applicable evidence that no Schedule D Tax Worksheet trigger or other special method applies (Form 2555, Schedule J, Forms 8814/4972, Form 4952 line 4g, Schedule D line 18/19 cases). Capital gain distributions reported without Schedule D are not modelled. Non-MFJ filing statuses are refused. No tax-professional validation.",
    "line17-schedule2": "Evidence total from Schedule 2 line 3; Schedule 2 Part I and Form 6251 are not executed.",
    "line18-tax-before-credits": "Adds Form 1040 lines 16 and 17.",
    "s8812-line3": "Form 1040 line 11 (2025: 11a) plus line 2d. Line 2d (excluded Puerto Rico income, Form 2555 lines 45 and 50, Form 4563 line 15) is one evidence total.",
    "s8812-line5": "Line 4 times $2,000 (2024) or $2,200 (2025). Line 4 is a count from evidence and must be a whole number; who is a qualifying child, and the SSN requirement, are not checked.",
    "s8812-line7": "Line 6 times $500. Line 6 is a count from evidence and must be a whole number; dependent status and the TIN requirement are not checked.",
    "s8812-line8": "Adds lines 5 and 7.",
    "s8812-line10": "Married filing jointly only: line 3 minus $400,000; zero or less is 0, otherwise rounded up to the next multiple of $1,000.",
    "s8812-line11": "5% of line 10.",
    "s8812-line12": "Line 8 minus line 11 when line 8 is more; otherwise 0, because the form stops and no child tax credit, credit for other dependents or additional child tax credit can be taken.",
    "s8812-line14": "Smaller of line 12 and line 13. Line 13 is evidence from Credit Limit Worksheet A, which is not executed (nor Worksheet B); a negative amount blocks.",
    "line19-child-credit": "Schedule 8812 line 14, calculated from Part I.",
    "line20-schedule3": "Evidence total from Schedule 3 line 8; credit eligibility and the schedule calculation are not executed.",
    "line21-total-credits": "Adds Form 1040 lines 19 and 20.",
    "line22-tax-after-credits": "Subtracts line 21 from line 18, floored at zero as instructed on Form 1040.",
    "line23-schedule2": "Evidence total from Schedule 2 line 21; Schedule 2 Part II is not executed.",
    "line24-total-tax": "Adds Form 1040 lines 22 and 23; schedule evidence is not independently validated.",
    "line27-eic": "Evidence total for the earned income credit (2025 line 27a). Schedule EIC, the EIC worksheets and eligibility are not executed.",
    "line28-actc": "Evidence total from Schedule 8812 line 27; Parts II-A to II-C are not executed. Blocks when line 27 exceeds the form's line 17 limit, min(line 12 - line 14, line 4 x $1,700), which every route to line 27 respects. The Form 2555 bar on the credit is not checked.",
    "line29-aotc": "Evidence total from Form 8863 line 8; Form 8863 is not executed.",
    "line30-adoption": "2025 only: evidence total from Form 8839 line 13. 2024 line 30 is reserved and has no calculation.",
    "line31-schedule3": "Evidence total from Schedule 3 line 15; Schedule 3 Part II is not executed.",
    "line34-overpaid": "Line 33 minus line 24 when line 33 is larger; otherwise 0 (the form leaves the line blank).",
    "line36-applied": "The taxpayer's election, from evidence. Blocks when it exceeds line 34.",
    "line38-penalty": "Evidence total for the estimated tax penalty; Form 2210 is not executed.",
    "line35a-refund": "0 when there is no overpayment (line 34 is 0). Then a penalty goes to line 37 when tax is due, and blocks line 37 when payments exactly equal the tax (not modelled). With an overpayment: line 34 minus lines 36 and 38, so that lines 35a, 36 and 38 equal line 34 as the line 38 instructions require; blocks when lines 36 and 38 exceed line 34. Form 8888 allocation is not modelled.",
    "line37-amount-owed": "Line 24 minus line 33 plus the line 38 penalty when tax is due. A penalty larger than the overpayment, including any penalty when payments exactly equal the tax, is blocked: the instructions' rule for that case is not modelled.",
}

BOUNDARIES_HEADER = """# Calculation boundaries (generated)

Generated by `scripts/generate_tax_docs.py` from `src/dragdata/tax_catalog.py`. One row per executable calculation and tax year. Formulas, inputs, IRS sources and statuses come from the catalogue; the limitation notes are reviewer notes on the implementation.

**Applies to every row:**

- **Missing evidence:** an input with no document and no explicit `not_applicable` declaration is `MISSING_EVIDENCE`; the calculation and everything downstream are `BLOCKED`, naming the root-cause inputs. Unknown is never treated as zero. `not_applicable` is an explicit zero.
- **Conflicting evidence:** several documents for one field are summed. A field cannot be both documented and declared `not_applicable` (the evidence API answers 422). The engine has no model for two documents that disagree; the private reconciliation tool reports conflicting source values as review exceptions.
- **Human review:** no row has had qualified tax-professional review. `candidate` and `conditional` rows also need their evidence and rule confirmed. Nothing here is a filing-ready calculation.
- **Tests:** the last column lists test files that mention the calculation or its output by id (a static text search, not a coverage measurement). Engine-wide behaviour (blocking, rounding, reproducibility) is tested in `test_calc_engine.py`, `test_form1040_income_agi.py` and `test_engine_graph_integrity.py`.

| Calc | Year | Output (printed line) | Formula | Evidence inputs | Computed inputs | IRS source | Status | Limitations | Test files |
|---|---|---|---|---|---|---|---|---|---|
"""


def _tests_mentioning(*needles: str) -> list[str]:
    hits = []
    for path in sorted((ROOT / "tests").glob("test_*.py")):
        text = path.read_text(encoding="utf-8")
        if any(re.search(rf"(?<![\w:-]){re.escape(n)}(?![\w-])", text) for n in needles):
            hits.append(path.name)
    return hits


def boundaries() -> str:
    kg, calcs = build_catalog()
    nodes = {(n.node_id, n.tax_year): n for n in kg.nodes}
    rows = []
    for (cid, year), calc in sorted(calcs.items()):
        node = nodes[(f"calc:{cid}", year)]
        out = nodes[(calc.output, year)]
        line = f"{out.properties.get('form')} {out.properties.get('printed_line')}"
        evidence = [i for i in calc.inputs if i.startswith(("src:", "param:"))]
        computed = [i for i in calc.inputs if i not in evidence]
        tests = _tests_mentioning(f"calc:{cid}", calc.output)
        rows.append(f"| {cid} | {year} | {calc.output} ({line}) | `{calc.formula}` | {', '.join(evidence) or '—'} | "
                    f"{', '.join(computed) or '—'} | {node.provenance.source_reference} | "
                    f"{node.provenance.verification_status} | {LIMITS.get(cid, 'No note recorded.')} | "
                    f"{', '.join(tests) or 'none'} |")
    return BOUNDARIES_HEADER + "\n".join(rows) + "\n"


def register() -> str:
    kg, _ = build_catalog()
    years: dict[str, set[int]] = defaultdict(set)
    counts: dict[str, int] = defaultdict(int)
    for version in [*kg.nodes, *kg.edges]:
        url = version.provenance.source_reference
        if not url:
            continue
        counts[url] += 1
        start = version.temporal.valid_from.year
        end = version.temporal.valid_to.year if version.temporal.valid_to else start
        years[url].update(range(start, end + 1))
    lines = ["# IRS Source Register (generated)", "",
             "Generated by `scripts/generate_tax_docs.py` from `SRC` in `src/dragdata/tax_catalog.py`. Every IRS "
             "document the graph cites. Dated rules cite the `irs-prior` copy for their own tax year, which does not "
             "change when the IRS publishes a later year. `verified` = the value or line identity was read from the "
             "document itself. The URLs were rechecked on 2026-12-15.", "",
             "| Key | URL | Title | Publication date | Valid years of the citing versions | Citing versions |",
             "|---|---|---|---|---|---|"]
    for key, (url, title, published) in SRC.items():
        used = ", ".join(str(y) for y in sorted(years[url])) or "not cited"
        lines.append(f"| {key} | {url} | {title} | {published or '—'} | {used} | {counts[url]} |")
    return "\n".join(lines) + "\n\n" + FACTS


def _detail(change: dict) -> tuple[str, str, str]:
    kind = change["type"]
    if kind == "node_property_changed":
        return kind, change["node"], f"{change['property']}: `{change['from']}` → `{change['to']}`"
    if kind == "rules_not_modelled":
        return kind, f"tax year {change['year']}", change["note"]
    label = f"**{kind}**" if kind == "rule_changed" else kind
    if kind in {"layout_changed", "rule_changed"}:
        return label, change["arc"], f"{change['from']} → {change['to']} ({change['source']})"
    return label, change["arc"], change.get("rule_version") or ""


def comparison() -> str:
    kg, _ = build_catalog()
    parts = ["# Tax Year Comparison — 2024 vs 2025 (generated)", "",
             "Generated by `scripts/generate_tax_docs.py` with `compare_years()`, the function behind "
             "`GET /v2/compare/{field}`, over the calculation-flow relationships. Every arc on the path is listed, "
             "including **unchanged** ones: no change is a result in its own right. Change types:", "",
             "- `unchanged`: same computation, same meaning.",
             "- `layout_changed`: same computation; only printed line references were renumbered (e.g. 11 → 11b). "
             "**Not** a rule change.",
             "- `rule_changed`: the computation or parameter differs, per the cited IRS document.",
             "- `arc_added` / `arc_removed`: the dependency exists in one year only.",
             "- `node_property_changed`: printed line, formula text or parameter value differs on a node.", ""]
    for start in ("src:w2:box1", "src:evidence:state-local-taxes", "src:evidence:medical"):
        result = compare_years(kg, start, [2024, 2025], "downstream", relationships=FLOW_RELATIONSHIPS)
        terminals = {y: result["years"][y].get("terminals") for y in (2024, 2025)}
        parts += [f"## Starting at `{start}`", "",
                  f"Terminals: 2024 → {terminals[2024]}; 2025 → {terminals[2025]}", "",
                  "| Change | Arc / node | Detail |", "|---|---|---|"]
        parts += ["| {} | {} | {} |".format(*_detail(c)) for c in result["changes"]]
        parts.append("")
    return "\n".join(parts) + "\n" + READING


OUTPUTS = {
    DOCS / "IRS_SOURCE_REGISTER.md": register,
    DOCS / "TAX_YEAR_COMPARISON.md": comparison,
    DOCS / "CALCULATION_BOUNDARIES.md": boundaries,
}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="report stale files instead of writing them")
    args = ap.parse_args()
    stale = []
    for path, render in OUTPUTS.items():
        text = render()
        current = path.read_text(encoding="utf-8") if path.exists() else None
        if current != text:
            stale.append(path.name)
            if not args.check:
                path.write_text(text, encoding="utf-8")
    if args.check and stale:
        print("stale:", ", ".join(stale))
        return 1
    print("wrote" if stale and not args.check else "current:", ", ".join(stale) or "all files")
    return 0


if __name__ == "__main__":
    sys.exit(main())

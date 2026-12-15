"""Multi-year (2024, 2025, 2026-layout) temporal tax knowledge catalogue.

Every fact below cites an official IRS document. Facts are tagged with how they
were verified. Year-to-year differences are only recorded where an IRS form or
instruction for each year was read; otherwise the arc is shown as unchanged.

Verified changes encoded here (see docs/IRS_SOURCE_REGISTER.md):

* Standard deduction, MFJ: $29,200 (2024) -> $31,500 (2025).
* SALT limit (Schedule A line 5e): $10,000 (2024) -> $40,000 reduced by 30% of
  line-11b AGI over $500,000, floor $10,000 (2025).
* Child tax credit per qualifying child (Schedule 8812 line 5): $2,000 (2024) ->
  $2,200 (2025).
* Form 1040 line identities: AGI line 11 -> 11a/11b; deduction line 12 -> 12e;
  capital gain line 7 -> 7a; QBI deduction line 13 -> 13a (2025) -> 13b (2026);
  Schedule 1-A deductions: none (2024) -> line 13b (2025) -> line 13a (2026).

Verified as unchanged: W-2 box 1 -> line 1a, W-2 box 2 -> line 25a, taxable
interest line 2b, dividends lines 3a/3b, line 8, line 9, line 10, line 23,
the 7.5% medical-expense AGI floor, and on Schedule 8812: $500 per other dependent,
the $400,000 MFJ threshold, rounding the excess up to $1,000 and taking 5% of it, and
the $1,700 per-child limit on the additional child tax credit (line 16b).
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime

from .temporal_kg import (
    EdgeVersion,
    NodeVersion,
    Provenance,
    Temporal,
    TemporalKnowledgeGraph,
    VerificationStatus as VS,
)

# System time of every version this module builds: when DragData recorded the catalogue content
# below. It is the merge of #107 (commit c6f5346) into main, which produced this content. Earlier
# catalogue states (from 2026-12-11) are not retained, so an "as known on" question about an
# earlier instant is refused instead of being answered with knowledge recorded later.
# Changing the catalogue content means recording the change: set RECORDED to the instant of the
# change (UTC) and CATALOGUE_CONTENT_SHA256 to catalogue_content_digest(); a test checks both.
RECORDED = datetime(2026, 12, 15, 11, 27, 28, tzinfo=UTC)
CATALOGUE_CONTENT_SHA256 = "13a5518bfddcb57cc8618d54936c98f1cf2e53c4f9d88678786e8a2125168e3b"
FOREVER = None

SRC = {
    "f1040_2024": ("https://www.irs.gov/pub/irs-prior/f1040--2024.pdf", "Form 1040 (2024)", "2024"),
    "f1040_2025": ("https://www.irs.gov/pub/irs-prior/f1040--2025.pdf", "Form 1040 (2025)", "2025"),
    "f1040_2026": ("https://www.irs.gov/pub/irs-pdf/f1040.pdf", "Form 1040 (2026)", "2026"),
    "i1040_2024": ("https://www.irs.gov/pub/irs-prior/i1040gi--2024.pdf", "Instructions for Form 1040 (2024)", "2025-01-03"),
    "i1040_2025": ("https://www.irs.gov/pub/irs-prior/i1040gi--2025.pdf", "Instructions for Form 1040 (2025)", "2026-02-26"),
    "isca_2024": ("https://www.irs.gov/pub/irs-prior/i1040sca--2024.pdf", "Instructions for Schedule A (2024)", "2024-12-16"),
    "isca_2025": ("https://www.irs.gov/pub/irs-prior/i1040sca--2025.pdf", "Instructions for Schedule A (2025)", "2025"),
    "isb_2024": ("https://www.irs.gov/pub/irs-prior/f1040sb--2024.pdf", "Schedule B (2024)", "2024-10-24"),
    "isb_2025": ("https://www.irs.gov/pub/irs-prior/f1040sb--2025.pdf", "Schedule B (2025)", "2025-11-03"),
    "fsa_2024": ("https://www.irs.gov/pub/irs-prior/f1040sa--2024.pdf", "Schedule A (2024)", "2024-12-06"),
    "fsa_2025": ("https://www.irs.gov/pub/irs-prior/f1040sa--2025.pdf", "Schedule A (2025)", "2025-12-18"),
    "isbi_2024": ("https://www.irs.gov/pub/irs-prior/i1040sb--2024.pdf", "Instructions for Schedule B (2024)", "2024"),
    "isbi_2025": ("https://www.irs.gov/pub/irs-prior/i1040sb--2025.pdf", "Instructions for Schedule B (2025)", "2025"),
    "f1099int_2024": ("https://www.irs.gov/pub/irs-prior/f1099int--2024.pdf", "Form 1099-INT (Rev. January 2024)",
                      "2024-01-16"),
    "isd_2024": ("https://www.irs.gov/pub/irs-prior/i1040sd--2024.pdf", "Instructions for Schedule D (2024)", "2024"),
    "isd_2025": ("https://www.irs.gov/pub/irs-prior/i1040sd--2025.pdf", "Instructions for Schedule D (2025)", "2025"),
    "i8995_2024": ("https://www.irs.gov/pub/irs-prior/i8995--2024.pdf", "Instructions for Form 8995 (2024)", "2024"),
    "i8995_2025": ("https://www.irs.gov/pub/irs-prior/i8995--2025.pdf", "Instructions for Form 8995 (2025)", "2025"),
    "is2_2024": ("https://www.irs.gov/pub/irs-prior/f1040s2--2024.pdf", "Schedule 2 (2024)", "2024-12-27"),
    "is2_2025": ("https://www.irs.gov/pub/irs-prior/f1040s2--2025.pdf", "Schedule 2 (2025)", "2026-01-02"),
    "is3_2024": ("https://www.irs.gov/pub/irs-prior/f1040s3--2024.pdf", "Schedule 3 (2024)", "2024-12-06"),
    "is3_2025": ("https://www.irs.gov/pub/irs-prior/f1040s3--2025.pdf", "Schedule 3 (2025)", "2026-01-02"),
    "i8812_2024": ("https://www.irs.gov/pub/irs-prior/f1040s8--2024.pdf", "Schedule 8812 (2024)", "2024-10-31"),
    "i8812_2025": ("https://www.irs.gov/pub/irs-prior/f1040s8--2025.pdf", "Schedule 8812 (2025)", "2025-12-19"),
    "w2": ("https://www.irs.gov/forms-pubs/about-form-w-2", "About Form W-2", None),
    "1099int": ("https://www.irs.gov/forms-pubs/about-form-1099-int", "About Form 1099-INT", None),
    "1099div": ("https://www.irs.gov/forms-pubs/about-form-1099-div", "About Form 1099-DIV", None),
    "1098": ("https://www.irs.gov/forms-pubs/about-form-1098", "About Form 1098", None),
}


def _prov(key: str, status: str, confidence: float = 1.0, note: str = "") -> Provenance:
    uri, title, pub = SRC[key]
    return Provenance(uri, title, pub, "US-federal", confidence, status, note)


def _t(start_year: int, end_year: int | None) -> Temporal:
    return Temporal(date(start_year, 1, 1), date(end_year, 12, 31) if end_year else FOREVER, RECORDED)


@dataclass(frozen=True)
class Calc:
    """Executable formula definition referenced by a Calculation node version."""
    calc_id: str
    formula: str
    inputs: tuple[str, ...]
    output: str


class _Builder:
    def __init__(self) -> None:
        self.kg = TemporalKnowledgeGraph()
        self.calcs: dict[tuple[str, int], Calc] = {}

    def node(self, node_id: str, kind: str, label: str, years: tuple[int, int | None],
             src: str, status: str, year_tag: int | None = None, **props) -> None:
        start, end = years
        vid = f"{node_id}@{start}" + (f"-{end}" if end != start else "")
        self.kg.add_node(NodeVersion(node_id, vid, kind, label, year_tag if year_tag else (start if end == start else None),
                                     _t(start, end), _prov(src, status), props))

    def per_year(self, node_id: str, kind: str, label: str, year: int, src: str, status: str, **props) -> None:
        self.kg.add_node(NodeVersion(node_id, f"{node_id}@{year}", kind, label, year,
                                     _t(year, year), _prov(src, status), props))

    def arc(self, s: str, t: str, rel: str, years: tuple[int, int | None], rule_version: str | None,
            src: str, status: str, conditional: bool = False, condition: str = "", **props) -> None:
        start, end = years
        eid = f"{s}|{rel}|{t}"
        vid = f"{eid}@{start}" + (f"-{end}" if end != start else "")
        self.kg.add_edge(EdgeVersion(eid, vid, s, t, rel, start if end == start else None, rule_version,
                                     _t(start, end), _prov(src, status), conditional, condition, props))


def build_catalog() -> tuple[TemporalKnowledgeGraph, dict[tuple[str, int], Calc]]:
    b = _Builder()
    Y24, Y25, Y26 = 2024, 2025, 2026
    BOTH = (Y24, Y25)

    # ---- Tax years ----------------------------------------------------------
    for y, key in ((Y24, "i1040_2024"), (Y25, "i1040_2025")):
        b.per_year(f"year:{y}", "TaxYear", f"Tax year {y}", y, key, VS.VERIFIED_IRS_INSTRUCTIONS)

    # ---- Source (FROM_Account) fields: stable box semantics ---------------
    src_fields = [
        ("src:w2:box1", "W-2 box 1 — Wages, tips, other compensation", "w2"),
        ("src:w2:box2", "W-2 box 2 — Federal income tax withheld", "w2"),
        ("src:1099int:box1", "1099-INT box 1 — Interest income", "1099int"),
        ("src:1099div:box1a", "1099-DIV box 1a — Total ordinary dividends", "1099div"),
        ("src:1099div:box1b", "1099-DIV box 1b — Qualified dividends", "1099div"),
        ("src:1098:box1", "1098 box 1 — Mortgage interest received", "1098"),
    ]
    for nid, label, src in src_fields:
        b.node(nid, "TaxField", label, BOTH, src, VS.VERIFIED_IRS_FORM, role="FROM_Account")
    # Form 1099-INT recipient instructions: box 3 "is not included in box 1".
    b.node("src:1099int:box3", "TaxField",
           "1099-INT box 3 — Interest on U.S. savings bonds and Treasury obligations (not included in box 1)",
           BOTH, "f1099int_2024", VS.VERIFIED_IRS_FORM, role="FROM_Account")
    evidence = [
        ("src:evidence:state-local-taxes", "State and local tax payment evidence (property tax statement, state withholding)"),
        ("src:evidence:medical", "Qualified, unreimbursed medical and dental expense evidence"),
        ("src:evidence:charity", "Charitable contribution acknowledgements"),
        ("src:evidence:qbi", "Form 8995 QBI deduction (requires K-1 QBI statements and eligibility facts)"),
    ]
    for nid, label in evidence:
        b.node(nid, "Evidence", label, BOTH, "i1040_2025", VS.VERIFIED_IRS_INSTRUCTIONS, role="FROM_Account")

    # Other Form 1040 income and adjustment inputs. Each is an evidence gate: with no
    # evidence and no explicit not_applicable declaration, total income and AGI block.
    form1040_inputs = [
        ("src:evidence:1040-lines-1b-1h", "Form 1040 lines 1b-1h — other wage-type income (household, tips, Medicaid waiver, "
                                          "dependent-care and adoption benefits, Form 8919, other earned income)"),
        ("src:evidence:1040-line-4b", "Form 1040 line 4b — taxable IRA distributions"),
        ("src:evidence:1040-line-5b", "Form 1040 line 5b — taxable pensions and annuities"),
        ("src:evidence:1040-line-6b", "Form 1040 line 6b — taxable social security benefits"),
        ("src:evidence:schedule-1-line-10", "Schedule 1 line 10 — additional income (to Form 1040 line 8)"),
        ("src:evidence:schedule-1-line-26", "Schedule 1 line 26 — adjustments to income (to Form 1040 line 10)"),
        ("src:evidence:1040-line-25b", "Form 1040 line 25b — federal income tax withheld from Forms 1099"),
        ("src:evidence:1040-line-25c", "Form 1040 line 25c — other federal income tax withholding"),
        ("src:evidence:1040-line-26", "Form 1040 line 26 — 2024/2025 estimated tax payments and prior-year overpayment applied"),
        ("src:evidence:eic", "Form 1040 line 27 (2025: line 27a) — earned income credit (evidence total; Schedule EIC "
                             "and the EIC worksheets are not calculated)"),
        ("src:evidence:form-8863-line-8", "Form 8863 line 8 — refundable American opportunity credit (to Form 1040 line 29)"),
        ("src:evidence:schedule-3-line-15", "Schedule 3 line 15 — other payments and refundable credits "
                                            "(to Form 1040 line 31)"),
        ("src:evidence:1040-line-36", "Form 1040 line 36 — part of the overpayment applied to next year's estimated "
                                      "tax (the taxpayer's election)"),
        ("src:evidence:schedule-2-line-3", "Schedule 2 line 3 — additional tax and alternative minimum tax (evidence total to Form 1040 line 17)"),
        ("src:evidence:schedule-3-line-8", "Schedule 3 line 8 — nonrefundable credits (evidence total to Form 1040 line 20)"),
        ("src:evidence:schedule-2-line-21", "Schedule 2 line 21 — total other taxes (evidence total to Form 1040 line 23)"),
    ]
    for nid, label in form1040_inputs:
        for y in BOTH:
            b.per_year(nid, "Evidence", label, y, "f1040_2024" if y == Y24 else "f1040_2025",
                       VS.VERIFIED_IRS_FORM, role="FROM_Account")
    # Line 16 evidence is cited to each tax year's own Schedule D/Form 1040 instructions.
    for y in BOTH:
        b.per_year("src:evidence:capital-gain", "Evidence",
                   "Schedule D line 16 — net capital gain or loss reported on Form 1040 line 7/7a",
                   y, f"isd_{y}", VS.VERIFIED_IRS_INSTRUCTIONS, role="FROM_Account")
        b.per_year("src:evidence:schedule-d-line15", "Evidence",
                   "Schedule D line 15 — net long-term capital gain or loss",
                   y, f"isd_{y}", VS.VERIFIED_IRS_INSTRUCTIONS, role="FROM_Account")
        b.per_year("src:evidence:line16-alternate-methods", "Evidence",
                   "Evidence that Schedule D Tax Worksheet triggers and other special line 16 methods do not apply",
                   y, f"i1040_{y}", VS.VERIFIED_IRS_INSTRUCTIONS, role="FROM_Account")
        # Schedule 8812 line 27 is the line its own form sends to Form 1040 line 28.
        b.per_year("src:evidence:schedule-8812-line-27", "Evidence",
                   "Schedule 8812 line 27 — additional child tax credit (evidence total to Form 1040 line 28)",
                   y, f"i8812_{y}", VS.VERIFIED_IRS_FORM, role="FROM_Account")
        # Schedule 8812 Part I inputs, read from each year's form. Lines 4 and 6 are counts of
        # people, not dollars. Line 13 comes from Credit Limit Worksheet A, which is not calculated.
        for nid, label in (
            ("src:evidence:schedule-8812-line-2d", "Schedule 8812 line 2d — excluded Puerto Rico income, Form 2555 "
                                                   "lines 45 and 50, and Form 4563 line 15 (evidence total)"),
            ("src:evidence:schedule-8812-line-4", "Schedule 8812 line 4 — number of qualifying children under age 17 "
                                                  "with the required social security number (a count, not dollars)"),
            ("src:evidence:schedule-8812-line-6", "Schedule 8812 line 6 — number of other dependents (a count, not "
                                                  "dollars; nobody counted on line 4)"),
            ("src:evidence:schedule-8812-line-13", "Schedule 8812 line 13 — amount from Credit Limit Worksheet A "
                                                   "(evidence; the worksheet is not calculated)"),
        ):
            b.per_year(nid, "Evidence", label, y, f"i8812_{y}", VS.VERIFIED_IRS_FORM, role="FROM_Account")
        # Line 38 and its effect on lines 34-37 are defined in the Form 1040 instructions.
        b.per_year("src:evidence:estimated-tax-penalty", "Evidence",
                   "Form 1040 line 38 — estimated tax penalty figured on Form 2210 or 2210-F",
                   y, f"i1040_{y}", VS.VERIFIED_IRS_INSTRUCTIONS, role="FROM_Account")
        # Schedule B line 1 beyond 1099-INT boxes 1 and 3, and the amounts the instructions have
        # subtracted below the line 1 subtotal (Instructions for Schedule B, line 1).
        b.per_year("src:evidence:schedule-b-line1-other", "Evidence",
                   "Schedule B line 1 — other taxable interest not in 1099-INT box 1 or 3 (Form 1099-OID, "
                   "seller-financed mortgage interest, includible accrued market discount; evidence total)",
                   y, f"isbi_{y}", VS.VERIFIED_IRS_INSTRUCTIONS, role="FROM_Account")
        b.per_year("src:evidence:schedule-b-line1-subtractions", "Evidence",
                   "Schedule B line 1 — amounts subtracted below the line 1 subtotal (Nominee Distribution, "
                   "Accrued Interest, OID Adjustment, ABP Adjustment; evidence total)",
                   y, f"isbi_{y}", VS.VERIFIED_IRS_INSTRUCTIONS, role="FROM_Account")
        # Schedule B line 3 (Form 8815), read on each year's form.
        b.per_year("src:evidence:schedule-b-line-3", "Evidence",
                   "Schedule B line 3 — excludable interest on series EE and I U.S. savings bonds (Form 8815)",
                   y, f"isb_{y}", VS.VERIFIED_IRS_FORM, role="FROM_Account")
    # 2025-only inputs: the refundable adoption credit line and the SALT worksheet's
    # additions to Form 1040 line 11b (2025 Instructions for Schedule A, line 5e worksheet lines 3a-3e).
    b.per_year("src:evidence:form-8839-line-13", "Evidence",
               "Form 8839 line 13 — refundable adoption credit (to Form 1040 line 30)",
               Y25, "f1040_2025", VS.VERIFIED_IRS_FORM, role="FROM_Account")
    b.per_year("src:evidence:salt-worksheet-line-3e", "Evidence",
               "SALT worksheet line 3e — excluded Puerto Rico income, Form 2555 lines 45 and 50, Form 4563 line 15",
               Y25, "isca_2025", VS.VERIFIED_IRS_INSTRUCTIONS, role="FROM_Account")

    # ---- Parameters: values that change by year ----------------------------
    b.per_year("param:std-deduction-mfj", "TaxRule", "Standard deduction — MFJ", Y24, "i1040_2024",
               VS.VERIFIED_IRS_INSTRUCTIONS, parameter_value=29200)
    b.per_year("param:std-deduction-mfj", "TaxRule", "Standard deduction — MFJ", Y25, "i1040_2025",
               VS.VERIFIED_IRS_INSTRUCTIONS, parameter_value=31500)
    b.per_year("param:salt-limit", "TaxRule", "SALT deduction limit (Schedule A line 5e)", Y24, "isca_2024",
               VS.VERIFIED_IRS_INSTRUCTIONS, parameter_value=10000,
               formula="min(line_5d, 10000)")
    b.per_year("param:salt-limit", "TaxRule", "SALT deduction limit (Schedule A line 5e)", Y25, "isca_2025",
               VS.VERIFIED_IRS_INSTRUCTIONS, parameter_value=40000,
               formula="min(line_5d, max(10000, 40000 - 0.30*max(0, agi_11b - 500000))) if line_5d > 10000")
    for y in BOTH:  # Schedule 8812 amounts, from each year's form (lines 5, 7, 9 and 16b)
        src8812 = f"i8812_{y}"
        b.per_year("param:ctc-per-child", "TaxRule", "Child tax credit per qualifying child (Schedule 8812 line 5)",
                   y, src8812, VS.VERIFIED_IRS_FORM, parameter_value=2000 if y == Y24 else 2200,
                   formula=f"line4 * {2000 if y == Y24 else 2200}")
        b.per_year("param:odc-per-dependent", "TaxRule", "Credit per other dependent (Schedule 8812 line 7)",
                   y, src8812, VS.VERIFIED_IRS_FORM, parameter_value=500, formula="line6 * 500")
        b.per_year("param:ctc-threshold-mfj", "TaxRule",
                   "Schedule 8812 line 9 — modified AGI threshold, married filing jointly",
                   y, src8812, VS.VERIFIED_IRS_FORM, parameter_value=400000)
        b.per_year("param:actc-per-child", "TaxRule",
                   "Additional child tax credit limit per qualifying child (Schedule 8812 line 16b)",
                   y, src8812, VS.VERIFIED_IRS_FORM, parameter_value=1700, formula="line4 * 1700")
    for y, key in ((Y24, "isca_2024"), (Y25, "isca_2025")):  # each year cites its own instructions
        b.per_year("param:medical-floor-rate", "TaxRule", "Medical expense floor (% of AGI)", y, key,
                   VS.VERIFIED_IRS_INSTRUCTIONS, parameter_value=0.075, formula="0.075 * AGI")

    # ---- Output (TO_Account) fields: logical identity + printed line by year
    out = [
        # id, label, {year: printed line}, form source keys
        ("out:1040:wages", "Form 1040 — Total W-2 wages", {Y24: "1a", Y25: "1a"}),
        ("out:1040:taxable-interest", "Form 1040 — Taxable interest", {Y24: "2b", Y25: "2b"}),
        ("out:1040:qualified-dividends", "Form 1040 — Qualified dividends", {Y24: "3a", Y25: "3a"}),
        ("out:1040:ordinary-dividends", "Form 1040 — Ordinary dividends", {Y24: "3b", Y25: "3b"}),
        ("out:1040:capital-gain", "Form 1040 — Capital gain or (loss)", {Y24: "7", Y25: "7a"}),
        ("out:1040:wages-total", "Form 1040 — Total of lines 1a through 1h", {Y24: "1z", Y25: "1z"}),
        ("out:1040:additional-income", "Form 1040 — Additional income from Schedule 1", {Y24: "8", Y25: "8"}),
        ("out:1040:total-income", "Form 1040 — Total income", {Y24: "9", Y25: "9"}),
        ("out:1040:adjustments", "Form 1040 — Adjustments to income from Schedule 1", {Y24: "10", Y25: "10"}),
        ("out:1040:agi", "Form 1040 — Adjusted gross income", {Y24: "11", Y25: "11a"}),
        ("out:1040:agi-repeated", "Form 1040 — Amount from line 11a (AGI)", {Y25: "11b"}),
        ("out:1040:deduction", "Form 1040 — Standard or itemized deduction", {Y24: "12", Y25: "12e"}),
        ("out:1040:qbi-deduction", "Form 1040 — Qualified business income deduction", {Y24: "13", Y25: "13a"}),
        ("out:1040:schedule-1a-deductions", "Form 1040 — Additional deductions from Schedule 1-A", {Y25: "13b"}),
        ("out:1040:total-deductions", "Form 1040 — Total deductions", {Y24: "14", Y25: "14"}),
        ("out:1040:taxable-income", "Form 1040 — Taxable income", {Y24: "15", Y25: "15"}),
        ("out:1040:income-tax", "Form 1040 — Income tax", {Y24: "16", Y25: "16"}),
        ("out:1040:additional-tax", "Form 1040 — Additional tax from Schedule 2 line 3", {Y24: "17", Y25: "17"}),
        ("out:1040:tax-before-credits", "Form 1040 — Tax before credits", {Y24: "18", Y25: "18"}),
        ("out:1040:child-dependent-credit", "Form 1040 — Child tax credit and credit for other dependents", {Y24: "19", Y25: "19"}),
        ("out:1040:other-nonrefundable-credits", "Form 1040 — Nonrefundable credits from Schedule 3", {Y24: "20", Y25: "20"}),
        ("out:1040:total-credits", "Form 1040 — Total credits", {Y24: "21", Y25: "21"}),
        ("out:1040:tax-after-credits", "Form 1040 — Tax after credits", {Y24: "22", Y25: "22"}),
        ("out:1040:other-taxes", "Form 1040 — Other taxes from Schedule 2 line 21", {Y24: "23", Y25: "23"}),
        ("out:1040:total-tax", "Form 1040 — Total tax", {Y24: "24", Y25: "24"}),
        ("out:1040:w2-withholding", "Form 1040 — Federal income tax withheld from W-2", {Y24: "25a", Y25: "25a"}),
        ("out:1040:1099-withholding", "Form 1040 — Federal income tax withheld from Forms 1099", {Y24: "25b", Y25: "25b"}),
        ("out:1040:other-withholding", "Form 1040 — Other federal income tax withholding", {Y24: "25c", Y25: "25c"}),
        ("out:1040:withholding-total", "Form 1040 — Total federal income tax withheld", {Y24: "25d", Y25: "25d"}),
        ("out:1040:estimated-payments", "Form 1040 — Estimated tax payments", {Y24: "26", Y25: "26"}),
        ("out:1040:eic", "Form 1040 — Earned income credit", {Y24: "27", Y25: "27a"}),
        ("out:1040:actc", "Form 1040 — Additional child tax credit from Schedule 8812", {Y24: "28", Y25: "28"}),
        ("out:1040:aotc", "Form 1040 — American opportunity credit from Form 8863", {Y24: "29", Y25: "29"}),
        ("out:1040:refundable-adoption-credit", "Form 1040 — Refundable adoption credit from Form 8839", {Y25: "30"}),
        ("out:1040:schedule-3-payments", "Form 1040 — Amount from Schedule 3 line 15", {Y24: "31", Y25: "31"}),
        ("out:1040:other-payments", "Form 1040 — Other payments and refundable credits", {Y24: "32", Y25: "32"}),
        ("out:1040:total-payments", "Form 1040 — Total payments", {Y24: "33", Y25: "33"}),
        ("out:1040:overpaid", "Form 1040 — Amount overpaid", {Y24: "34", Y25: "34"}),
        ("out:1040:refund", "Form 1040 — Amount refunded", {Y24: "35a", Y25: "35a"}),
        ("out:1040:applied-to-estimated-tax", "Form 1040 — Overpayment applied to next year's estimated tax",
         {Y24: "36", Y25: "36"}),
        ("out:1040:amount-owed", "Form 1040 — Amount you owe", {Y24: "37", Y25: "37"}),
        ("out:1040:estimated-tax-penalty", "Form 1040 — Estimated tax penalty", {Y24: "38", Y25: "38"}),
        ("out:scha:salt", "Schedule A — State and local taxes (limited)", {Y24: "5e", Y25: "5e"}),
        ("out:scha:medical-floor", "Schedule A — 7.5% of AGI", {Y24: "3", Y25: "3"}),
        ("out:scha:medical-deduction", "Schedule A — Medical and dental deduction", {Y24: "4", Y25: "4"}),
        ("out:scha:mortgage-interest", "Schedule A — Home mortgage interest (Form 1098)", {Y24: "8a", Y25: "8a"}),
        ("out:scha:total-itemized", "Schedule A — Total itemized deductions", {Y24: "17", Y25: "17"}),
        ("out:schb:total-interest", "Schedule B — Taxable interest", {Y24: "4", Y25: "4"}),
        ("out:schb:total-dividends", "Schedule B — Ordinary dividends", {Y24: "6", Y25: "6"}),
        ("out:s8812:modified-agi", "Schedule 8812 — Modified AGI (line 1 plus line 2d)", {Y24: "3", Y25: "3"}),
        ("out:s8812:child-credit-amount", "Schedule 8812 — Qualifying children times the per-child amount",
         {Y24: "5", Y25: "5"}),
        ("out:s8812:other-dependent-credit-amount", "Schedule 8812 — Other dependents times $500", {Y24: "7", Y25: "7"}),
        ("out:s8812:credit-before-limit", "Schedule 8812 — Add lines 5 and 7", {Y24: "8", Y25: "8"}),
        ("out:s8812:excess-over-threshold", "Schedule 8812 — Modified AGI over the threshold, rounded up to $1,000",
         {Y24: "10", Y25: "10"}),
        ("out:s8812:phaseout-reduction", "Schedule 8812 — 5% of line 10", {Y24: "11", Y25: "11"}),
        ("out:s8812:credit-after-phaseout", "Schedule 8812 — Line 8 minus line 11, if more than zero",
         {Y24: "12", Y25: "12"}),
        ("out:s8812:ctc-odc", "Schedule 8812 — Child tax credit and credit for other dependents", {Y24: "14", Y25: "14"}),
    ]
    forms = {":scha:": "Schedule A", ":schb:": "Schedule B", ":s8812:": "Schedule 8812"}
    for nid, label, lines in out:
        form = next((f for k, f in forms.items() if k in nid), "Form 1040")
        for y, line in lines.items():
            key = "f1040_2024" if y == Y24 else "f1040_2025"
            if form != "Form 1040":
                # Printed lines read on each year's own schedule (2026-12-15 source verification).
                key = {"Schedule A": f"fsa_{y}", "Schedule B": f"isb_{y}", "Schedule 8812": f"i8812_{y}"}[form]
            b.per_year(nid, "OutputField", label, y, key, VS.VERIFIED_IRS_FORM, form=form, printed_line=line,
                       role="TO_Account")
    # 2026 layout: printed-line identity only, to demonstrate "same label, different meaning".
    b.per_year("out:1040:qbi-deduction", "OutputField", "Form 1040 — Qualified business income deduction", Y26,
               "f1040_2026", VS.VERIFIED_IRS_FORM, form="Form 1040", printed_line="13b", role="TO_Account",
               layout_only=True)
    b.per_year("out:1040:schedule-1a-deductions", "OutputField", "Form 1040 — Additional deductions from Schedule 1-A",
               Y26, "f1040_2026", VS.VERIFIED_IRS_FORM, form="Form 1040", printed_line="13a", role="TO_Account",
               layout_only=True)

    # ---- Calculations (versioned per year) ----------------------------------
    def calc(cid: str, label: str, year: int, formula: str, inputs: tuple[str, ...], output: str,
             src: str, status: str, conditional: bool = False, condition: str = "") -> None:
        rv = f"{cid}@{year}"
        b.per_year(f"calc:{cid}", "Calculation", label, year, src, status, formula=formula, rule_version=rv)
        b.per_year(f"rule:{cid}", "RuleVersion", f"{label} — IRS rule", year, src, status, rule_version=rv,
                   formula=formula)
        b.arc(f"calc:{cid}", f"rule:{cid}", "GOVERNED_BY", (year, year), rv, src, status)
        for i in inputs:
            b.arc(i, f"calc:{cid}", "INPUT_TO", (year, year), rv, src, status, conditional, condition, formula=formula)
        b.arc(f"calc:{cid}", output, "PRODUCES", (year, year), rv, src, status, conditional, condition, formula=formula)
        b.calcs[(cid, year)] = Calc(cid, formula, inputs, output)

    for y in BOTH:
        i1040 = "i1040_2024" if y == Y24 else "i1040_2025"
        isca = "isca_2024" if y == Y24 else "isca_2025"
        # Each year cites its own year's form or instructions (stable irs-prior URLs).
        isb, isd, i8995 = (f"{k}_{y}" for k in ("isb", "isd", "i8995"))
        def L(a, b_, y=y):  # noqa: N802 - pick the 2024 or 2025 printed line
            return a if y == Y24 else b_
        f1040 = "f1040_2024" if y == Y24 else "f1040_2025"
        calc("wages", "Sum W-2 box 1 to Form 1040 line 1a", y, "sum(W2.box1)",
             ("src:w2:box1",), "out:1040:wages", i1040, VS.VERIFIED_IRS_FORM if y == Y24 else VS.VERIFIED_IRS_INSTRUCTIONS)
        calc("w2-withholding", "Sum W-2 box 2 to Form 1040 line 25a", y, "sum(W2.box2)",
             ("src:w2:box2",), "out:1040:w2-withholding", i1040,
             VS.VERIFIED_IRS_FORM if y == Y24 else VS.VERIFIED_IRS_INSTRUCTIONS)
        calc("1099-withholding", "Form 1040 line 25b — federal withholding from Forms 1099", y,
             "sum(1099.federal_withholding)", ("src:evidence:1040-line-25b",),
             "out:1040:1099-withholding", f1040, VS.VERIFIED_IRS_FORM)
        calc("other-withholding", "Form 1040 line 25c — other federal withholding", y,
             "sum(other.federal_withholding)", ("src:evidence:1040-line-25c",),
             "out:1040:other-withholding", f1040, VS.VERIFIED_IRS_FORM)
        calc("withholding-total", "Form 1040 line 25d — total federal withholding", y,
             "line25a + line25b + line25c",
             ("out:1040:w2-withholding", "out:1040:1099-withholding", "out:1040:other-withholding"),
             "out:1040:withholding-total", f1040, VS.VERIFIED_IRS_FORM)
        calc("estimated-payments", "Form 1040 line 26 — estimated tax payments", y,
             "evidence total: estimated tax payments and the amount applied from the prior-year return",
             ("src:evidence:1040-line-26",), "out:1040:estimated-payments", f1040, VS.VERIFIED_IRS_FORM)
        # Lines 27-31 carry amounts from their own forms and schedules, which are not calculated here.
        calc("line27-eic", f"Form 1040 line {L('27', '27a')} — earned income credit (evidence total)", y,
             "EIC evidence total", ("src:evidence:eic",), "out:1040:eic", f1040, VS.VERIFIED_IRS_FORM)
        # Line 27 is evidence (Parts II-A to II-C are not calculated). Every route to line 27 on the
        # form is limited by line 17, the smaller of line 16a (line 12 - line 14) and 16b (line 4 * 1700).
        calc("line28-actc", "Form 1040 line 28 — additional child tax credit from Schedule 8812 line 27", y,
             "Schedule8812.line27; blocks if it exceeds line17 = min(line12 - line14, line4 * 1700)",
             ("src:evidence:schedule-8812-line-27", "out:s8812:credit-after-phaseout", "out:s8812:ctc-odc",
              "src:evidence:schedule-8812-line-4", "param:actc-per-child"), "out:1040:actc",
             f"i8812_{y}", VS.VERIFIED_IRS_FORM)
        calc("line29-aotc", "Form 1040 line 29 — American opportunity credit from Form 8863 line 8", y,
             "Form8863.line8", ("src:evidence:form-8863-line-8",), "out:1040:aotc", f1040, VS.VERIFIED_IRS_FORM)
        if y == Y25:
            calc("line30-adoption", "Form 1040 line 30 — refundable adoption credit from Form 8839 line 13", y,
                 "Form8839.line13", ("src:evidence:form-8839-line-13",), "out:1040:refundable-adoption-credit",
                 f1040, VS.VERIFIED_IRS_FORM)
        calc("line31-schedule3", "Form 1040 line 31 — amount from Schedule 3 line 15", y,
             "Schedule3.line15", ("src:evidence:schedule-3-line-15",), "out:1040:schedule-3-payments",
             f1040, VS.VERIFIED_IRS_FORM)
        # 2024 line 30 is "Reserved for future use"; 2025 line 30 is the refundable adoption credit.
        calc("other-payments", "Form 1040 line 32 — total other payments and refundable credits", y,
             L("line27 + line28 + line29 + line31", "line27a + line28 + line29 + line30 + line31"),
             ("out:1040:eic", "out:1040:actc", "out:1040:aotc")
             + (("out:1040:refundable-adoption-credit",) if y == Y25 else ())
             + ("out:1040:schedule-3-payments",),
             "out:1040:other-payments", f1040, VS.VERIFIED_IRS_FORM)
        calc("total-payments", "Form 1040 line 33 — total payments", y,
             "line25d + line26 + line32",
             ("out:1040:withholding-total", "out:1040:estimated-payments", "out:1040:other-payments"),
             "out:1040:total-payments", f1040, VS.VERIFIED_IRS_FORM)
        # Lines 34-38. The form gives lines 34 and 37; the line 38 instructions add the penalty
        # to tax due, or take it out of the overpayment so that lines 35a, 36 and 38 equal line 34.
        calc("line34-overpaid", "Form 1040 line 34 — amount overpaid", y,
             "line33 - line24 if line33 > line24 else 0",
             ("out:1040:total-payments", "out:1040:total-tax"), "out:1040:overpaid", f1040, VS.VERIFIED_IRS_FORM)
        calc("line36-applied", f"Form 1040 line 36 — overpayment applied to {y + 1} estimated tax", y,
             "taxpayer election (evidence); may not exceed line34",
             ("src:evidence:1040-line-36", "out:1040:overpaid"), "out:1040:applied-to-estimated-tax",
             f1040, VS.VERIFIED_IRS_FORM)
        calc("line38-penalty", "Form 1040 line 38 — estimated tax penalty", y,
             "Form 2210 penalty (evidence)", ("src:evidence:estimated-tax-penalty",),
             "out:1040:estimated-tax-penalty", i1040, VS.VERIFIED_IRS_INSTRUCTIONS)
        calc("line35a-refund", "Form 1040 line 35a — amount refunded", y,
             "0 if line34 is 0; otherwise line34 - line36 - line38 (lines 35a, 36 and 38 must equal line 34)",
             ("out:1040:overpaid", "out:1040:applied-to-estimated-tax", "out:1040:estimated-tax-penalty"),
             "out:1040:refund", i1040, VS.VERIFIED_IRS_INSTRUCTIONS)
        calc("line37-amount-owed", "Form 1040 line 37 — amount you owe", y,
             "line24 - line33 + line38 if line24 > line33 else 0",
             ("out:1040:total-tax", "out:1040:total-payments", "out:1040:estimated-tax-penalty"),
             "out:1040:amount-owed", i1040, VS.VERIFIED_IRS_INSTRUCTIONS)
        # Line 1 is "all of your taxable interest", savings bond interest included (Instructions for
        # Schedule B, line 1); 1099-INT box 3 is not included in box 1 (Form 1099-INT).
        calc("schb-interest", "Schedule B line 4 — taxable interest", y,
             "line4 = line2 - line3; line2 = sum(1099INT.box1) + sum(1099INT.box3) + other line 1 interest "
             "- subtractions below the line 1 subtotal",
             ("src:1099int:box1", "src:1099int:box3", "src:evidence:schedule-b-line1-other",
              "src:evidence:schedule-b-line1-subtractions", "src:evidence:schedule-b-line-3"),
             "out:schb:total-interest", f"isbi_{y}", VS.VERIFIED_IRS_INSTRUCTIONS)
        # Line 6 adds line 5; the form's Part II note says to enter the ordinary dividends shown on
        # Form 1099-DIV (box 1a).
        calc("schb-dividends", "Schedule B total ordinary dividends", y, "sum(1099DIV.box1a)",
             ("src:1099div:box1a",), "out:schb:total-dividends", isb, VS.VERIFIED_IRS_FORM)
        calc("qualified-dividends", "Qualified dividends to Form 1040 line 3a", y, "sum(1099DIV.box1b)",
             ("src:1099div:box1b",), "out:1040:qualified-dividends", i1040, VS.CANDIDATE)
        calc("capital-gain", f"Schedule D net gain to Form 1040 line {L('7', '7a')}", y, "ScheduleD.line16 (a loss blocks: the Schedule D line 21 limit is not modelled)",
             ("src:evidence:capital-gain",), "out:1040:capital-gain", isd, VS.CANDIDATE)
        b.arc("out:schb:total-interest", "out:1040:taxable-interest", "MAPS_TO", (y, y), f"schb-to-1040-2b@{y}",
              i1040, VS.VERIFIED_IRS_FORM)
        b.arc("out:schb:total-dividends", "out:1040:ordinary-dividends", "MAPS_TO", (y, y), f"schb-to-1040-3b@{y}",
              i1040, VS.VERIFIED_IRS_FORM)
        f1040 = "f1040_2024" if y == Y24 else "f1040_2025"
        calc("wages-1z", "Form 1040 line 1z — add lines 1a through 1h", y, "line1a + lines1b_1h",
             ("out:1040:wages", "src:evidence:1040-lines-1b-1h"), "out:1040:wages-total", f1040,
             VS.VERIFIED_IRS_FORM)
        calc("additional-income", "Form 1040 line 8 — additional income from Schedule 1 line 10", y,
             "Schedule1.line10", ("src:evidence:schedule-1-line-10",), "out:1040:additional-income", f1040,
             VS.VERIFIED_IRS_FORM)
        calc("adjustments", "Form 1040 line 10 — adjustments to income from Schedule 1 line 26", y,
             "Schedule1.line26", ("src:evidence:schedule-1-line-26",), "out:1040:adjustments", f1040,
             VS.VERIFIED_IRS_FORM)
        calc("total-income", "Form 1040 total income (line 9)", y,
             f"line1z + line2b + line3b + line4b + line5b + line6b + line{L('7', '7a')} + line8",
             ("out:1040:wages-total", "out:1040:taxable-interest", "out:1040:ordinary-dividends",
              "src:evidence:1040-line-4b", "src:evidence:1040-line-5b", "src:evidence:1040-line-6b",
              "out:1040:capital-gain", "out:1040:additional-income"),
             "out:1040:total-income", f1040, VS.VERIFIED_IRS_FORM)
        calc("agi", f"Adjusted gross income (line {L('11', '11a')})", y, "line9 - line10",
             ("out:1040:total-income", "out:1040:adjustments"), "out:1040:agi", f1040,
             VS.VERIFIED_IRS_FORM)
        agi_ref = "out:1040:agi"
        if y == Y25:
            calc("agi-repeated", "AGI repeated on line 11b", y, "line11a", ("out:1040:agi",),
                 "out:1040:agi-repeated", "f1040_2025", VS.VERIFIED_IRS_FORM)
            agi_ref = "out:1040:agi-repeated"
        calc("medical-floor", "Schedule A line 3 — 7.5% of AGI", y,
             f"0.075 * Form1040.line{L('11', '11b')}", (agi_ref, "param:medical-floor-rate"),
             "out:scha:medical-floor", isca, VS.VERIFIED_IRS_INSTRUCTIONS)
        calc("medical-deduction", "Schedule A line 4 — medical deduction", y, "max(0, line1 - line3)",
             ("src:evidence:medical", "out:scha:medical-floor"), "out:scha:medical-deduction", isca,
             VS.VERIFIED_IRS_INSTRUCTIONS, True, "Only qualified, unreimbursed expenses; exclude HSA-paid amounts")
        calc("salt", "Schedule A line 5e — SALT limited", y,
             "min(line5d, 10000)" if y == Y24 else
             "min(line5d, max(10000, 40000 - 0.30*max(0, Form1040.line11b + worksheet.line3e - 500000)))",
             ("src:evidence:state-local-taxes", "param:salt-limit")
             + ((agi_ref, "src:evidence:salt-worksheet-line-3e") if y == Y25 else ()),
             "out:scha:salt", isca, VS.VERIFIED_IRS_INSTRUCTIONS)
        calc("mortgage-interest", "Schedule A line 8a — mortgage interest from Form 1098", y, "sum(1098.box1)",
             ("src:1098:box1",), "out:scha:mortgage-interest", isca, VS.CANDIDATE, True,
             "Acquisition-debt limits and qualified-residence rules must be checked")
        calc("itemized-total", "Schedule A line 17 — total itemized deductions", y,
             "line4 + line7 + line10 + line14 + line15 + line16",
             ("out:scha:medical-deduction", "out:scha:salt", "out:scha:mortgage-interest", "src:evidence:charity"),
             "out:scha:total-itemized", isca, VS.VERIFIED_IRS_INSTRUCTIONS)
        calc("deduction", f"Deduction (line {L('12', '12e')}) — larger of standard or itemized", y,
             "max(standard_deduction, ScheduleA.line17)",
             ("out:scha:total-itemized", "param:std-deduction-mfj"), "out:1040:deduction", i1040,
             VS.VERIFIED_IRS_INSTRUCTIONS, True, "Taxpayer may elect to itemize; larger amount is the default policy")
        calc("qbi-deduction", f"QBI deduction to line {L('13', '13a')}", y, "Form8995.line15",
             ("src:evidence:qbi",), "out:1040:qbi-deduction", i8995, VS.CONDITIONAL, True,
             "Requires K-1 QBI statements and taxpayer-level eligibility")
        tdi = ("out:1040:deduction", "out:1040:qbi-deduction") + (("out:1040:schedule-1a-deductions",) if y == Y25 else ())
        calc("total-deductions", "Total deductions (line 14)", y,
             "line12 + line13" if y == Y24 else "line12e + line13a + line13b", tdi, "out:1040:total-deductions",
             "f1040_2024" if y == Y24 else "f1040_2025", VS.VERIFIED_IRS_FORM)
        calc("taxable-income", "Taxable income (line 15)", y,
             f"max(0, line{L('11', '11b')} - line14)", (agi_ref, "out:1040:total-deductions"),
             "out:1040:taxable-income", "f1040_2024" if y == Y24 else "f1040_2025", VS.VERIFIED_IRS_FORM)
        calc("line16-tax", "Form 1040 line 16 — tax on taxable income (Tax Table, Tax Computation Worksheet or QDCG Worksheet; MFJ)", y,
             "Method per the line 16 instructions: the Qualified Dividends and Capital Gain Tax Worksheet (lines 1–25) "
             "if line 3a > 0 or Schedule D lines 15 and 16 are both > 0 (worksheet line 3 = 0 when either is zero or a "
             "loss); otherwise tax on line 15 directly. Tax on an amount uses the IRS Tax Table below $100,000 (MFJ column, "
             f"{L('i1040gi 2024 pages 64-75, data sha256 bda93cb1437c', 'i1040gi 2025 pages 68-79, data sha256 ca9211cb059a')}) "
             "and the Tax Computation Worksheet at $100,000 or more",
             ("out:1040:taxable-income", "out:1040:qualified-dividends", "src:evidence:schedule-d-line15", "src:evidence:capital-gain", "src:evidence:line16-alternate-methods"),
             "out:1040:income-tax", i1040, VS.VERIFIED_IRS_INSTRUCTIONS)

        # Lines 17, 19, 20 and 23 are evidence totals from their supporting IRS
        # schedules. The schedules themselves are deliberately not calculated here.
        s2, s3, s8812 = f"is2_{y}", f"is3_{y}", f"i8812_{y}"
        calc("line17-schedule2", "Form 1040 line 17 — Schedule 2 line 3 evidence total", y,
             "Schedule2.line3", ("src:evidence:schedule-2-line-3",), "out:1040:additional-tax",
             s2, VS.VERIFIED_IRS_FORM)
        calc("line18-tax-before-credits", "Form 1040 line 18 — add lines 16 and 17", y,
             "line16 + line17", ("out:1040:income-tax", "out:1040:additional-tax"),
             "out:1040:tax-before-credits", f1040, VS.VERIFIED_IRS_FORM)
        # Schedule 8812 Part I (lines 1-14), from each year's form. MFJ only (line 9: $400,000).
        calc("s8812-line3", "Schedule 8812 line 3 — Form 1040 line "
             f"{L('11', '11a')} plus line 2d", y, f"Form1040.line{L('11', '11a')} + line2d",
             ("out:1040:agi", "src:evidence:schedule-8812-line-2d"), "out:s8812:modified-agi",
             s8812, VS.VERIFIED_IRS_FORM)
        calc("s8812-line5", "Schedule 8812 line 5 — qualifying children times the per-child amount", y,
             f"line4 * {L('2000', '2200')} (line4 must be a whole number)",
             ("src:evidence:schedule-8812-line-4", "param:ctc-per-child"), "out:s8812:child-credit-amount",
             s8812, VS.VERIFIED_IRS_FORM)
        calc("s8812-line7", "Schedule 8812 line 7 — other dependents times $500", y,
             "line6 * 500 (line6 must be a whole number)",
             ("src:evidence:schedule-8812-line-6", "param:odc-per-dependent"),
             "out:s8812:other-dependent-credit-amount", s8812, VS.VERIFIED_IRS_FORM)
        calc("s8812-line8", "Schedule 8812 line 8 — add lines 5 and 7", y, "line5 + line7",
             ("out:s8812:child-credit-amount", "out:s8812:other-dependent-credit-amount"),
             "out:s8812:credit-before-limit", s8812, VS.VERIFIED_IRS_FORM)
        calc("s8812-line10", "Schedule 8812 line 10 — line 3 minus line 9, rounded up to a multiple of $1,000", y,
             "0 if line3 - line9 <= 0; otherwise line3 - line9 rounded up to the next multiple of 1000 "
             "(line9 = 400000, married filing jointly)",
             ("out:s8812:modified-agi", "param:ctc-threshold-mfj"), "out:s8812:excess-over-threshold",
             s8812, VS.VERIFIED_IRS_FORM)
        calc("s8812-line11", "Schedule 8812 line 11 — line 10 times 5%", y, "line10 * 0.05",
             ("out:s8812:excess-over-threshold",), "out:s8812:phaseout-reduction", s8812, VS.VERIFIED_IRS_FORM)
        calc("s8812-line12", "Schedule 8812 line 12 — line 8 minus line 11", y,
             "line8 - line11 if line8 > line11; otherwise 0 (no child tax credit, credit for other "
             "dependents or additional child tax credit)",
             ("out:s8812:credit-before-limit", "out:s8812:phaseout-reduction"), "out:s8812:credit-after-phaseout",
             s8812, VS.VERIFIED_IRS_FORM)
        calc("s8812-line14", "Schedule 8812 line 14 — smaller of line 12 or line 13", y, "min(line12, line13)",
             ("out:s8812:credit-after-phaseout", "src:evidence:schedule-8812-line-13"), "out:s8812:ctc-odc",
             s8812, VS.VERIFIED_IRS_FORM)
        calc("line19-child-credit", "Form 1040 line 19 — Schedule 8812 line 14", y,
             "Schedule8812.line14", ("out:s8812:ctc-odc",),
             "out:1040:child-dependent-credit", s8812, VS.VERIFIED_IRS_FORM)
        calc("line20-schedule3", "Form 1040 line 20 — Schedule 3 line 8 evidence total", y,
             "Schedule3.line8", ("src:evidence:schedule-3-line-8",),
             "out:1040:other-nonrefundable-credits", s3, VS.VERIFIED_IRS_FORM)
        calc("line21-total-credits", "Form 1040 line 21 — add lines 19 and 20", y,
             "line19 + line20", ("out:1040:child-dependent-credit", "out:1040:other-nonrefundable-credits"),
             "out:1040:total-credits", f1040, VS.VERIFIED_IRS_FORM)
        calc("line22-tax-after-credits", "Form 1040 line 22 — subtract credits from line 18, not below zero", y,
             "max(0, line18 - line21)", ("out:1040:tax-before-credits", "out:1040:total-credits"),
             "out:1040:tax-after-credits", f1040, VS.VERIFIED_IRS_FORM)
        calc("line23-schedule2", "Form 1040 line 23 — Schedule 2 line 21 evidence total", y,
             "Schedule2.line21", ("src:evidence:schedule-2-line-21",),
             "out:1040:other-taxes", s2, VS.VERIFIED_IRS_FORM)
        calc("line24-total-tax", "Form 1040 line 24 — add lines 22 and 23", y,
             "line22 + line23", ("out:1040:tax-after-credits", "out:1040:other-taxes"),
             "out:1040:total-tax", f1040, VS.VERIFIED_IRS_FORM)

    # ---- 2025-only: Schedule 1-A evidence -----------------------------------
    b.per_year("src:evidence:schedule-1a", "Evidence", "Schedule 1-A facts (tips, overtime, car-loan interest, seniors)",
               Y25, "i1040_2025", VS.VERIFIED_IRS_INSTRUCTIONS, role="FROM_Account")
    b.per_year("calc:schedule-1a", "Calculation", "Schedule 1-A total to line 13b", Y25, "i1040_2025",
               VS.VERIFIED_IRS_FORM, formula="Schedule1A.line38", rule_version="schedule-1a@2025")
    b.per_year("rule:schedule-1a", "RuleVersion", "Schedule 1-A — IRS rule (new for 2025)", Y25, "i1040_2025",
               VS.VERIFIED_IRS_INSTRUCTIONS, rule_version="schedule-1a@2025", formula="Schedule1A.line38")
    b.arc("calc:schedule-1a", "rule:schedule-1a", "GOVERNED_BY", (Y25, Y25), "schedule-1a@2025", "i1040_2025",
          VS.VERIFIED_IRS_INSTRUCTIONS)
    b.arc("src:evidence:schedule-1a", "calc:schedule-1a", "INPUT_TO", (Y25, Y25), "schedule-1a@2025", "i1040_2025",
          VS.VERIFIED_IRS_INSTRUCTIONS, True, "Only if the taxpayer qualifies for a Schedule 1-A deduction",
          formula="Schedule1A.line38")
    b.arc("calc:schedule-1a", "out:1040:schedule-1a-deductions", "PRODUCES", (Y25, Y25), "schedule-1a@2025",
          "f1040_2025", VS.VERIFIED_IRS_FORM, True, "Only if the taxpayer qualifies", formula="Schedule1A.line38")
    b.calcs[("schedule-1a", Y25)] = Calc("schedule-1a", "Schedule1A.line38", ("src:evidence:schedule-1a",),
                                         "out:1040:schedule-1a-deductions")

    # ---- VALID_FOR: every year-specific version belongs to its TaxYear -----
    for n in list(b.kg.nodes):
        if n.tax_year in (Y24, Y25) and n.kind != "TaxYear":
            b.kg.add_edge(EdgeVersion(f"{n.version_id}|VALID_FOR", f"{n.version_id}|VALID_FOR@{n.tax_year}",
                                      n.node_id, f"year:{n.tax_year}", "VALID_FOR", n.tax_year, None,
                                      _t(n.tax_year, n.tax_year), n.provenance))
    return b.kg, b.calcs


FLOW_RELATIONSHIPS = {"INPUT_TO", "PRODUCES", "MAPS_TO"}


def catalogue_content_digest(kg: TemporalKnowledgeGraph | None = None,
                             calcs: dict[tuple[str, int], Calc] | None = None) -> str:
    """SHA-256 of the catalogue content, without system time.

    Covers every node and arc version (identity, values, validity, provenance, conditions) and every
    executable definition. Recording the same content at another instant leaves the digest unchanged;
    any change of content changes it, which is how a change that was not given its own recording
    instant is caught.
    """
    if kg is None or calcs is None:
        built_kg, built_calcs = build_catalog()
        kg = built_kg if kg is None else kg
        calcs = built_calcs if calcs is None else calcs
    versions: list[NodeVersion | EdgeVersion] = [*kg.nodes, *kg.edges]
    rows = []
    for version in versions:
        record = asdict(version)
        record["temporal"] = {k: record["temporal"][k] for k in ("valid_from", "valid_to")}
        rows.append(json.dumps([type(version).__name__, record], sort_keys=True, default=_canonical))
    rows.extend(json.dumps(["Calc", list(key), asdict(spec)], sort_keys=True, default=_canonical)
                for key, spec in calcs.items())
    return hashlib.sha256("\n".join(sorted(rows)).encode()).hexdigest()


def _canonical(value: object) -> object:
    """JSON form of dates, decimals and sets that does not depend on hash order."""
    if isinstance(value, (set, frozenset)):
        return sorted(str(v) for v in value)
    return str(value)


def resolve_printed_line(kg: TemporalKnowledgeGraph, form: str, line: str, year: int,
                         as_of: datetime | None = None) -> list[str]:
    """Which logical field does printed line ``line`` on ``form`` mean in ``year``, as known at ``as_of``?

    Resolved against the bitemporal snapshot, so superseded (retracted) versions never answer.
    """
    form = f"Form {form}" if form[:1].isdigit() else form
    g = kg.snapshot(year, as_of)
    return sorted(nid for nid, d in g.nodes(data=True)
                  if d.get("kind") == "OutputField" and d.get("form") == form
                  and d.get("printed_line") == line)

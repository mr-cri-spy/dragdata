# Supported scope — Form 1040 (2024 and 2025)

Source of line identities: official 2025 Form 1040, both pages (https://www.irs.gov/pub/irs-prior/f1040--2025.pdf, read 14 December 2026), and page 1 of the 2024 Form 1040 (https://www.irs.gov/pub/irs-prior/f1040--2024.pdf). Filing status: married filing jointly only. Data: synthetic only.

**This is not a complete Form 1040 calculator.** Lines marked *Not implemented* have no node in the graph. No tax, credit, payment total, refund or amount owed is produced.

Status key:
- **Calculated:** a deterministic formula with IRS citation and tests.
- **Evidence total:** the line's amount is taken from supplied evidence. The schedule or worksheet that produces it is not calculated. If the evidence is missing and not declared not applicable, the line and everything downstream are `BLOCKED`.
- **Not implemented:** no node in the graph.

| 2025 line | 2024 line | Line | Status |
|---|---|---|---|
| 1a | 1a | W-2 box 1 total | Calculated (sum of W-2 box 1) |
| 1b–1h | 1b–1h | Other wage-type income | Evidence total (one combined input) |
| 1i | 1i | Nontaxable combat pay election | Not implemented (not part of 1z) |
| 1z | 1z | Add lines 1a–1h | Calculated |
| 2a | 2a | Tax-exempt interest | Not implemented |
| 2b | 2b | Taxable interest | Calculated via Schedule B line 4 (candidate; Form 8815 exclusion not modelled) |
| 3a | 3a | Qualified dividends | Calculated (1099-DIV box 1b; candidate) |
| 3b | 3b | Ordinary dividends | Calculated via Schedule B line 6 |
| 4a/5a/6a | 4a/5a/6a | Gross IRA, pension, social security | Not implemented |
| 4b, 5b, 6b | 4b, 5b, 6b | Taxable amounts | Evidence total; taxability worksheets not calculated |
| 7a | 7 | Capital gain or (loss) | Evidence total (Form 8949 and Schedule D not executed in the graph; see issue #5). The evidence API accepts only non-negative amounts here, so a net capital loss cannot yet be submitted through it |
| 8 | 8 | Additional income from Schedule 1 line 10 | Evidence total; may be negative (Schedule 1 combines income and losses), and the evidence API accepts a signed amount for this field only |
| 9 | 9 | Total income | Calculated: 1z + 2b + 3b + 4b + 5b + 6b + 7a (7) + 8 |
| 10 | 10 | Adjustments from Schedule 1 line 26 | Evidence total |
| 11a | 11 | Adjusted gross income | Calculated: line 9 − line 10 (may be negative) |
| 11b | — | Amount from line 11a | Calculated |
| 12a–12d | (page 1 checkboxes) | Dependent, age and blindness checkboxes | Not implemented: standard deduction assumes none apply |
| 12e | 12 | Standard or itemized deduction | Calculated: larger of MFJ standard ($31,500 / $29,200) or Schedule A line 17 |
| 13a | 13 | QBI deduction | Evidence total (conditional) |
| 13b | — | Schedule 1-A line 38 | Evidence total (2025 only) |
| 14 | 14 | Total deductions | Calculated |
| 15 | 15 | Taxable income | Calculated: max(0, 11b − 14) (2024: 11 − 14) |
| 16–24 | 16–24 | Tax, Schedule 2, credits, other taxes, total tax | **Not implemented** |
| 25a | 25a | Withholding from W-2 | Calculated (sum of W-2 box 2) |
| 25b–25d | 25b–25d | Other withholding and total | **Not implemented** |
| 26–33 | 26–33 | Estimated payments, refundable credits, total payments | **Not implemented** |
| 34–38 | 34–38 | Overpayment, refund, amount owed, penalty | **Not implemented** |


Schedule A lines 3, 4, 5e, 8a and 17 and Schedule B lines 4 and 6 are calculated. See [CALCULATION_CATALOGUE.md](CALCULATION_CATALOGUE.md) for formulas, rule versions and citations.

## Why lines 16–37 are not implemented

Line 16 needs the tax tables or the Qualified Dividends and Capital Gain Tax Worksheet for the year, which uses the year's bracket thresholds. Lines 17–24 need Schedules 2, 3 and 8812. Lines 25b–25d (withholding) and 26 (estimated payments) do not depend on line 24 and could be added from evidence on their own. Lines 27a–31 are credits with their own rules, and lines 32–33 are totals. Lines 34–37 (overpayment, refund, amount applied, amount owed) compare total payments with line 24, so they need lines 16–24 first. These should be added only from the year's official instructions and Revenue Procedure figures, with synthetic regression cases checked against IRS worked examples and reviewed by a qualified tax professional.

# Supported scope — Form 1040 (2024 and 2025)

Source of line identities: the official IRS Forms 1040, Schedules 2 and 3, and Schedule 8812 for each year. Filing status: married filing jointly only. Data: synthetic only.

**This is not a complete Form 1040 calculator.** A calculated line is limited to the documented deterministic path. Schedule-derived evidence totals are not independently computed by DragData. Missing evidence blocks downstream lines unless an explicit `not_applicable` declaration is supplied.

Status key:
- **Calculated:** deterministic formula with IRS citation and tests.
- **Evidence total:** amount is supplied from the supporting IRS schedule; DragData does not calculate that schedule.
- **Not implemented:** no executable node exists.

| 2025 line | 2024 line | Line | Status |
|---|---|---|---|
| 1a | 1a | W-2 box 1 total | Calculated (sum of W-2 box 1) |
| 1b–1h | 1b–1h | Other wage-type income | Evidence total (one combined input) |
| 1i | 1i | Nontaxable combat pay election | Not implemented (not part of 1z) |
| 1z | 1z | Add lines 1a–1h | Calculated |
| 2a | 2a | Tax-exempt interest | Not implemented |
| 2b | 2b | Taxable interest | Calculated via Schedule B line 4: line 2 = 1099-INT boxes 1 and 3 + other line 1 interest − line 1 subtractions (evidence totals); minus line 3 (Form 8815 exclusion, evidence). Which part of box 3 is taxable (Pub. 550) is not decided |
| 3a | 3a | Qualified dividends | Calculated (1099-DIV box 1b; holding-period rules not checked) |
| 3b | 3b | Ordinary dividends | Calculated via Schedule B line 6 |
| 4a/5a/6a | 4a/5a/6a | Gross IRA, pension, social security | Not implemented |
| 4b, 5b, 6b | 4b, 5b, 6b | Taxable amounts | Evidence total; taxability worksheets not calculated |
| 7a | 7 | Capital gain or (loss) | Evidence total; Form 8949 and Schedule D are not executed; net loss input is not supported |
| 8 | 8 | Additional income from Schedule 1 line 10 | Evidence total; may be negative |
| 9 | 9 | Total income | Calculated |
| 10 | 10 | Adjustments from Schedule 1 line 26 | Evidence total |
| 11a | 11 | Adjusted gross income | Calculated |
| 11b | — | Amount from line 11a | Calculated (2025) |
| 12a–12d | (page 1 checkboxes) | Dependent, age and blindness checkboxes | Not implemented; standard deduction assumes none apply |
| 12e | 12 | Standard or itemized deduction | Calculated for MFJ; simplified Schedule A inputs and limits |
| 13a | 13 | QBI deduction | Evidence total (conditional) |
| 13b | — | Schedule 1-A line 38 | Evidence total (2025 only) |
| 14 | 14 | Total deductions | Calculated |
| 15 | 15 | Taxable income | Calculated |
| 16 | 16 | Income tax | Calculated for 2024/2025 MFJ: the QDCG worksheet when line 3a > 0 or Schedule D lines 15 and 16 are both > 0, otherwise tax on line 15; the IRS Tax Table below $100,000 and the Tax Computation Worksheet above it. Special methods (Schedule D Tax Worksheet, Form 2555, Schedule J and others) are blocked |
| 17 | 17 | Additional tax from Schedule 2 line 3 | Evidence total; Schedule 2 Part I and Form 6251 are not calculated |
| 18 | 18 | Tax before credits | Calculated: line 16 + line 17 |
| 19 | 19 | Child tax credit / credit for other dependents | Calculated: Schedule 8812 line 14, from Part I lines 3–14 (MFJ). Line 13 (Credit Limit Worksheet A) is evidence |
| 20 | 20 | Nonrefundable credits | Evidence total from Schedule 3 line 8; Schedule 3 is not calculated |
| 21 | 21 | Total credits | Calculated: line 19 + line 20 |
| 22 | 22 | Tax after credits | Calculated: max(0, line 18 − line 21) |
| 23 | 23 | Other taxes | Evidence total from Schedule 2 line 21; Schedule 2 Part II is not calculated |
| 24 | 24 | Total tax | Calculated: line 22 + line 23 |
| 25a | 25a | Withholding from W-2 | Calculated (sum of W-2 box 2) |
| 25b–25c | 25b–25c | Other withholding | Evidence totals |
| 25d | 25d | Total withholding | Calculated |
| 26 | 26 | Estimated payments and prior-year overpayment | Evidence total |
| 27a | 27 | Earned income credit | Evidence total; Schedule EIC and eligibility are not calculated |
| 28 | 28 | Additional child tax credit | Evidence total from Schedule 8812 line 27; Parts II-A to II-C are not calculated. Blocks when line 27 exceeds the form's line 17 limit |
| 29 | 29 | American opportunity credit | Evidence total from Form 8863 line 8 |
| 30 | — | Refundable adoption credit (2025 only) | Evidence total from Form 8839 line 13; 2024 line 30 is reserved |
| 31 | 31 | Amount from Schedule 3 line 15 | Evidence total; Schedule 3 Part II is not calculated |
| 32 | 32 | Other payments and refundable credits | Calculated: 2024 lines 27 + 28 + 29 + 31; 2025 lines 27a + 28 + 29 + 30 + 31 |
| 33 | 33 | Total payments | Calculated |
| 34 | 34 | Amount overpaid | Calculated: line 33 − line 24 when line 33 is larger |
| 35a | 35a | Amount refunded | Calculated: 0 without an overpayment; otherwise line 34 − line 36 − line 38, blocking when lines 36 and 38 exceed line 34 |
| 36 | 36 | Applied to next year's estimated tax | Evidence (the taxpayer's election); blocks above line 34 |
| 37 | 37 | Amount you owe | Calculated: line 24 − line 33 + line 38 when tax is due; a penalty larger than the overpayment blocks |
| 38 | 38 | Estimated tax penalty | Evidence total; Form 2210 is not calculated |

## Important limits

- The line 16 calculation is not a general tax calculator. It refuses non-MFJ filing statuses and blocks the special methods (Schedule D Tax Worksheet, Foreign Earned Income Tax Worksheet, Schedule J and the others named in the line 16 instructions). Capital gain distributions reported without Schedule D are not modelled.
- Lines 17, 19, 20 and 23 are schedule evidence, not computed tax/credit determinations. Their eligibility and supporting schedules must be validated independently.
- Line 24 is therefore a calculated aggregation of evidence-backed line values, not an independently validated tax liability.
- Lines 34–37 follow the Form 1040 line 38 instructions for the penalty: it is added to tax due on line 37, or, with an overpayment, lines 35a, 36 and 38 must equal line 34. The instructions' separate rule for a penalty larger than the overpayment is not modelled, so that case blocks. Lines 35b–35d (direct deposit details) and Form 8888 are outside the scope.
- Two inputs that were silently zero are now evidence gates: Schedule B line 3 (Form 8815 exclusion) before taxable interest, and, for 2025, SALT worksheet line 3e (excluded Puerto Rico income, Form 2555 lines 45 and 50, Form 4563 line 15) before the $500,000 threshold. Without evidence or an explicit `not_applicable`, the affected lines block.
- Capital losses are outside the scope: the evidence API rejects a negative Schedule D amount, and a negative Schedule D line 16 given to the engine directly blocks Form 1040 line 7 because the Schedule D line 21 loss limit is not modelled.
- No tax-professional review has taken place. Do not use this demonstrator for filing or taxpayer reliance.
- The private Form 8949 discrepancy (issue #5) remains an owner-only review item. No private taxpayer values are in this repository.

See [CALCULATION_CATALOGUE.md](CALCULATION_CATALOGUE.md) and [CALCULATION_BOUNDARIES.md](CALCULATION_BOUNDARIES.md) for exact formulas, rule versions, evidence inputs, IRS citations and test references.

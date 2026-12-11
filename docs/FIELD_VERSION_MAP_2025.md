# 2025 field-version map

The 2025 package map now includes selected year-specific FieldVersion nodes in addition to whole-form nodes. A field identity includes its form version and printed line identifier; it is not identified by a label alone.

## Confirmed examples from official 2025 forms

| Form version | Field version | Printed meaning | Key upstream relationship |
|---|---|---|---|
| Form 1040 (2025) | 1a | Total amount from W-2 box 1 | W-2 wage facts |
| Form 1040 (2025) | 2b | Taxable interest | 1099-INT and Schedule B where required |
| Form 1040 (2025) | 3a / 3b | Qualified / ordinary dividends | 1099-DIV classification |
| Form 1040 (2025) | 7a | Capital gain or loss | Schedule D |
| Form 1040 (2025) | 8 | Additional income from Schedule 1 line 10 | Schedule 1 |
| Form 1040 (2025) | 10 | Adjustments from Schedule 1 line 26 | Schedule 1 |
| Form 1040 (2025) | 12e | Standard or itemized deductions | Schedule A line 17 when itemizing |
| Form 1040 (2025) | 13a | Qualified business income deduction | Form 8995 or 8995-A |
| Form 1040 (2025) | 23 | Other taxes from Schedule 2 line 21 | Schedule 2 |
| Form 1040 (2025) | 25a | Federal income tax withheld from W-2 | W-2 box 2 |
| Schedule 1 (2025) | 5 | Rents, royalties, partnerships, S corporations, trusts, etc. | Schedule E |
| Schedule 1 (2025) | 10 | Additional income | Schedule 1 Part I |
| Schedule 1 (2025) | 13 | HSA deduction | Form 8889 line 13 |
| Schedule 1 (2025) | 15 | Deductible part of self-employment tax | Schedule SE |
| Schedule 1 (2025) | 26 | Total adjustments to income | Schedule 1 Part II |
| Schedule 2 (2025) | 11 / 12 | Additional Medicare Tax / Net Investment Income Tax | Forms 8959 / 8960 |
| Schedule 2 (2025) | 17c | Additional tax on HSA distributions | Form 8889 line 17b |
| Schedule 2 (2025) | 21 | Total other taxes | Schedule 2 Part II |
| Schedule A (2025) | 1–4 | Medical expenses, AGI floor and allowable amount | Eligible unreimbursed medical evidence and Form 1040 AGI |
| Schedule A (2025) | 17 | Total itemized deductions | Eligible itemized categories |
| Schedule B (2025) | 4 / 6 | Total taxable interest / ordinary dividends | 1099-INT / 1099-DIV |
| Schedule D (2025) | 16 | Net capital gain or loss | Form 8949 and other applicable Schedule D lines |
| Form 8889 (2025) | 13 / 16 / 17b | HSA deduction / taxable distributions / additional 20% tax | Contributions, distributions and eligibility evidence |
| Form 8959 (2025) | 18 | Total Additional Medicare Tax | Medicare wages, self-employment income and applicable RRTA compensation |
| Form 8959 (2025) | 19–24 | Medicare withholding reconciliation and total Additional Medicare Tax withheld | W-2 box 6, regular Medicare withholding calculation and applicable RRTA withholding |
| Form 8995 (2025) | 15 | Qualified business income deduction | Eligible QBI inputs and taxpayer-level limits |

## Important calculation details

- Schedule A line 4 is not the sum of receipts. It subtracts 7.5% of Form 1040 AGI from qualified medical and dental expenses on line 1, with a floor of zero.
- Schedule A must exclude expenses reimbursed or paid by others. Amounts used for qualified HSA medical expenses cannot also be deducted on Schedule A.
- Form 8889 line 13 feeds Schedule 1 line 13. Form 8889 line 16 feeds Schedule 1 line 8f. Form 8889 line 17b feeds Schedule 2 line 17c.
- Form 8959 line 18 is the total Additional Medicare Tax and feeds Schedule 2 line 11. Form 8959 line 24 is the total Additional Medicare Tax withheld and feeds Form 1040 line 25c. Do not confuse the tax liability with the withholding reconciliation.
- Form 8960 tax feeds Schedule 2 line 12.
- Form 8995 line 15 feeds Form 1040 line 13a.
- Schedule 2 line 21 feeds Form 1040 line 23.
- Schedule A line 17 feeds Form 1040 line 12e.

## Source register

- Form 1040 (2025): https://www.irs.gov/pub/irs-pdf/f1040.pdf
- 2025 Instructions for Form 1040: https://www.irs.gov/instructions/i1040gi
- Schedule 1 (2025): https://www.irs.gov/pub/irs-pdf/f1040s1.pdf
- Schedule 2 (2025): https://www.irs.gov/pub/irs-pdf/f1040s2.pdf
- Schedule A (2025): https://www.irs.gov/pub/irs-pdf/f1040sa.pdf
- 2025 Instructions for Schedule A: https://www.irs.gov/instructions/i1040sca
- Form 8889 (2025): https://www.irs.gov/pub/irs-pdf/f8889.pdf
- 2025 Instructions for Form 8889: https://www.irs.gov/instructions/i8889
- 2025 Instructions for Form 8995: https://www.irs.gov/instructions/i8995

This is a field inventory and dependency research baseline. It is not a complete or tax-reviewed executable ruleset. Each edge still needs source section/page references and reconciliation against the private TO_Account.

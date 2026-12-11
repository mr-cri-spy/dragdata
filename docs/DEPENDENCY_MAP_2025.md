# 2025 tax dependency map — research baseline

This document turns the supplied package inventory into an initial map of candidate paths. It is deliberately conservative: a document type does not prove that a particular amount is taxable, deductible or eligible. Every path must be checked against the exact field, taxpayer facts, 2025 IRS instructions and expected output.

## Candidate source-to-output paths

| Source evidence | Intermediate concept / rule gate | Candidate output path | Evidence status |
|---|---|---|---|
| W-2 box 1 | Wage income; household aggregation | Form 1040 line 1a | IRS form/instructions path; exact sample reconciliation still pending |
| W-2 box 2 | Federal income tax withheld | Form 1040 withholding line | Candidate; reconcile each W-2 |
| 1099-INT | Taxable interest classification and adjustments | Form 1040 line 2b; Schedule B when required | IRS 2025 Form 1040 / Schedule B instructions |
| 1099-DIV | Ordinary dividends, qualified dividends, capital-gain distributions | Form 1040 lines 3a/3b and applicable capital-gain path | Must preserve distinct dividend concepts |
| 1099-B transactions | Holding period, basis reporting, adjustments, category | Form 8949 -> Schedule D -> Form 1040 line 7a | Explicitly supported by 2025 Form 8949 and Schedule D instructions |
| Partnership K-1 | Box/code-specific items; basis, at-risk and passive limitations; material participation | Schedule E and, when applicable, Form 8582; separate QBI path may feed Form 8995 | Conditional; do not treat every K-1 amount alike |
| Form 1098 | Mortgage interest and possible points | Schedule A, subject to qualified debt and itemization rules | Candidate; review 2025 Schedule A instructions |
| Property tax statement | State/local real property tax | Schedule A, subject to applicable limits and eligibility | Candidate; review 2025 Schedule A instructions |
| Medical/dental/pharmacy/vision receipts | Qualified unreimbursed expense classification; HSA reimbursement exclusion; AGI floor | Schedule A medical expenses | Conditional; only eligible unreimbursed amounts above 7.5% of AGI are potentially deductible |
| Form 5498-SA and W-2 box 12 code W | HSA contribution information and employer contributions | Form 8889 -> Schedule 1 deduction or other required reporting | Form 5498-SA alone is not enough to determine all HSA tax treatment |
| W-2 Medicare wages and withholding; relevant self-employment income | Filing-status threshold and additional Medicare tax calculation | Form 8959 -> Schedule 2 tax; withholding reconciliation to Form 1040 | Conditional; use Medicare wages, not just box 1 wages |
| Interest, dividends, relevant passive/rental income and capital gains | Net investment income and MAGI threshold | Form 8960 -> Form 1040 tax | Conditional; not every investment-related amount is included |
| K-1 qualified business income information | QBI eligibility and taxpayer-level adjustments | Form 8995 or 8995-A, as applicable | Conditional; K-1 QBI statements are not automatically deductible |
| Child/dependent-care facts | Qualifying person, work-related expense and provider eligibility | Form 2441 | Conditional; supporting evidence must be established |
| Dependent facts | Qualifying child/dependent tests and credit limits | Schedule 8812 | Conditional; package presence alone does not establish eligibility |
| Preparer due-diligence information | Applicable credit due-diligence requirements | Form 8867 | Compliance/review artefact, not a simple customer-input calculation |

## IRS-supported examples

### Capital transactions

The 2025 Instructions for Form 8949 state that Form 8949 is used to report sales and exchanges of capital assets and reconcile information reported on Forms 1099-B and other statements with the amounts reported on the return. They instruct taxpayers to complete Form 8949 before specified Schedule D lines, subject to exceptions. Schedule D then computes the overall gain or loss and receives applicable totals.

Source: https://www.irs.gov/instructions/i8949  
Source: https://www.irs.gov/instructions/i1040sd

### Partnership items

The 2025 Partner's Instructions for Schedule K-1 (Form 1065) explain that box 1 ordinary business income/loss reporting depends on material participation and passive-activity treatment, after basis and at-risk limitations. Passive losses may require Form 8582 before the allowable amount is reported on Schedule E. K-1 information must be mapped box-by-box and code-by-code.

Source: https://www.irs.gov/instructions/i1065sk1  
Source: https://www.irs.gov/instructions/i8582

### HSA items

Form 8889 is used to report HSA contributions, figure the HSA deduction, report distributions and determine amounts included in income or subject to additional tax. The 2025 instructions also warn that amounts used for qualified HSA medical expenses cannot also be deducted on Schedule A.

Source: https://www.irs.gov/instructions/i8889

### Medical and dental expenses

The 2025 Schedule A instructions limit the deduction to qualified medical and dental expenses exceeding 7.5% of Form 1040 AGI. Expenses reimbursed by insurance or paid from tax-free HSA distributions must not be double-counted.

Source: https://www.irs.gov/instructions/i1040sca

## Graph modelling rules

1. Keep each source document and extracted field as its own evidence node.
2. Normalize a field to a stable tax concept only after its meaning and year are confirmed.
3. Use a calculation node for every multi-input or conditional computation.
4. Link each calculation to the exact rule version, source section and reviewer status.
5. Preserve disallowed, suspended, carried-forward and reimbursed amounts as distinct states; do not silently drop them.
6. Use output field versions that include form identifier and tax year.
7. A path in this document is a research hypothesis until the relevant source fields and sample output are reconciled.

## Not yet reconciled

The exact 2025 input values, output values, line-by-line dependency map and any differences between the generated and supplied outputs remain private validation work. No taxpayer-specific values are included in this public repository.


## Implemented capital-gains calculation slice (review required)

The repository now includes `src/dragdata/capital_gains.py`, a deterministic calculation component that accepts normalized transaction evidence rather than reading private PDFs. It:
- derives short-term/long-term classification from acquisition and disposition dates;
- routes ordinary 1099-B transactions to Form 8949 categories A/B or D/E based on holding period and whether basis was reported;
- computes proceeds, basis, adjustment and gain totals by category;
- carries Form 8949 totals to Schedule D lines 1b/2/8b/9, calculates net short-term and long-term totals, includes explicitly supplied capital-gain distributions on line 13, and calculates line 16 / Form 1040 line 7a;
- rejects unsupported direct-to-Schedule-D routing instead of silently guessing.

The function intentionally does not handle wash-sale/basis corrections, loss carryovers, special-rate worksheets, QOF adjustments, partnership gain character or tax liability. Those require additional rules and explicit evidence.

### IRS basis for this path

The 2025 Form 8949 instructions require proceeds from Form 1099-B to be reported in column (d), and when basis is reported to the IRS, the reported basis to be used in column (e); corrections go in column (g). They also state that Form 8949 is completed before the relevant Schedule D lines. The 2025 Schedule D instructions explain that Schedule D aggregates Form 8949 transactions and carries the net gain/loss to the return.

Sources:
- https://www.irs.gov/instructions/i8949
- https://www.irs.gov/instructions/i1040sd

### Private sample validation result

A local-only calculation using the supplied source statements and return forms matched the arithmetic totals across Form 8949, Schedule D and Form 1040 line 7a. The public repository contains only independent synthetic test fixtures; no taxpayer amounts or identifiers are stored in the working source files.

A separate review exception remains: the long-term acquisition/disposition dates shown on the broker statement do not exactly match the dates transcribed on the completed Form 8949. The reported proceeds, basis and gain arithmetic reconcile, but the date discrepancy must be resolved against original evidence before this path can be marked fully reconciled. No date or financial value is copied into this public document.

### Evidence status

- Calculation implementation: committed.
- Synthetic tests: committed.
- Private arithmetic comparison: passed.
- Date/transaction identity review: open.
- CI on latest commits: pending verification.
- Tax-domain approval: not obtained.


## K-1 evidence review and conservative routing slice (2025)

The private package contains two distinct partnership activities: an operating/business partnership and a rental-real-estate partnership. The completed Schedule E separates the nonpassive partnership income path from the rental loss path; the supplied Form 8582 carries the rental loss through the passive-rental analysis. This is a structural reconciliation only; taxpayer-specific amounts and identifiers remain private.

The two supplied K-1 PDFs are single-page documents. Each references an attached statement, but no separate activity statement is present in the supplied archive. Consequently, activity-level allocation and partner-level limitation evidence cannot be assumed complete.

### Required gates before calculating an allowable loss

- Partner outside basis (do not substitute the K-1 tax-basis capital account for outside basis).
- At-risk amount and any Form 6198 requirement.
- Activity-level income, deductions, liabilities and allocations.
- Material participation for operating-business items; rental classification and active-participation facts for rental real estate.
- Prior-year suspended passive losses and any activity-specific carryovers.
- QBI statement and taxpayer-level Section 199A limitations.
- Separate treatment for guaranteed payments, self-employment earnings, distributions, Section 179, charitable contributions and other box/code items.

The K-1 box/code path must not collapse into a single income node. Guaranteed payments for services and the K-1 self-employment earnings item require separate lineage and reconciliation; QBI statements are not a standalone deduction.

### Implemented engineering slice

src/dragdata/k1.py adds typed K-1 item normalization and a conservative routing assessment. It preserves item kind and activity identity, proposes candidate reporting paths, and emits review gates when required facts are unknown. It does not calculate basis, at-risk, passive-loss, self-employment or QBI amounts and does not approve a tax treatment.

Synthetic tests cover rental-loss review gates, separate guaranteed-payment/self-employment routing, QBI evidence requirements and identity validation. No private tax amounts or identifiers are used in tests.

### Current sample review exceptions

- Referenced K-1 activity statements are absent from the supplied archive.
- The K-1 documents alone do not establish adjusted outside basis or complete at-risk amounts.
- The rental activity line on the supplied Form 8582 does not identify the activity in its activity table; retain this as a documentation/review exception.
- The K-1 QBI code requires its supporting statement and partner-level Section 199A analysis; do not derive a Form 8995 amount from the summary K-1 code alone.
- No K-1 calculation has been marked reconciled or tax-approved.

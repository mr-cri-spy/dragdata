# 2025 case coverage and reconciliation worklog

Last updated: 2026-12-11

## Scope and privacy boundary

This worklog describes the supplied 2025 MFJ case package using document categories and structural metadata only. It intentionally excludes taxpayer names, addresses, taxpayer identifiers, account numbers, source values, and raw PDF contents. Original PDFs remain private and must not be copied into this public repository, Palantir, public demos, or external AI services.

## Package inventory verified locally

The supplied archive contains 35 PDFs:

- 17 source documents in FROM_Account.
- 18 completed return documents in TO_Account.

### Source-document categories

| Category | Count | Current graph treatment |
|---|---:|---|
| W-2 | 2 | Wage, federal withholding, Medicare wages and Medicare withholding concepts; selected fields mapped and two wage/withholding reconciliations passed |
| 1099-B | 2 | Capital transaction evidence; Form 8949 and Schedule D path represented; transaction-level review still needed |
| 1099-INT | 1 | Taxable interest path represented; final value reconciliation pending |
| 1099-DIV | 1 | Ordinary/qualified dividend concepts represented; box-level reconciliation pending |
| Schedule K-1 (1065) | 2 | K-1 activity and QBI candidate paths represented; box/code, basis, at-risk, passive and self-employment gates require full review |
| Form 1098 | 1 | Mortgage-interest evidence candidate for Schedule A |
| Form 5498-SA | 1 | HSA contribution evidence; not sufficient alone to determine distributions |
| Property-tax evidence | 1 | Candidate Schedule A state/local real-estate-tax input |
| Charitable-contribution evidence | 2 | Candidate Schedule A contribution inputs; substantiation and category review required |
| Medical/dental/vision/pharmacy evidence | 4 | Candidate qualified medical expenses; qualification, reimbursement and HSA double-counting checks required |

### Output forms present

Form 1040, Form 1040-V, Form 2441, Form 8582, Form 8867, Form 8889, Form 8949, Form 8959, Form 8960, Form 8995, Schedule 1, Schedule 2, Schedule 8812, Schedule A, Schedule B, Schedule D, Schedule E and Schedule SE.

## PDF structure inspection

A local structural inspection found:

- Source side: 5 PDFs contain AcroForm fields; 12 do not.
- Output side: 17 PDFs contain AcroForm fields; Form 1040-V does not.
- A PDF without AcroForm fields may still contain printed text or scanned page images. It must not be treated as empty. OCR or page-level extraction with review is required.
- Field presence is not proof of correct extraction, populated values, or tax correctness.

This means a reliable end-to-end process needs at least two ingestion routes: fillable-form field extraction and scanned/flattened document OCR with source-page/region evidence.

## Reconciliation status

### Passed private checks

Two independent arithmetic checks were run against the private sample and passed:

1. Sum of W-2 Box 1 amounts to Form 1040 line 1a.
2. Sum of W-2 Box 2 federal income tax withholding to Form 1040 line 25a.

Only PASS/REVIEW_REQUIRED status is retained in public documentation. No values or identifiers are retained.

### Not yet reconciled end to end

The remaining source-to-output paths have not been independently reconciled line by line against the supplied TO_Account. In particular:

- 1099-B transactions → Form 8949 → Schedule D → Form 1040 line 7a.
- 1099-INT → Schedule B when required → Form 1040 taxable interest.
- 1099-DIV → dividend classifications and Form 1040 lines.
- K-1 box/code items → Schedule E, Form 8582, Schedule SE, Form 8995 and related outputs, subject to activity-level limits and eligibility.
- HSA contribution/distribution reporting → Form 8889 → Schedule 1 and Schedule 2 as applicable.
- Itemized deductions → Schedule A → Form 1040, including medical expense floor, mortgage interest, taxes and substantiated contributions.
- Additional Medicare Tax → Form 8959 → Schedule 2 and Form 1040 withholding reconciliation.
- Net Investment Income Tax → Form 8960 → Schedule 2.
- QBI deduction → Form 8995 → Form 1040.
- Care/dependent credit and due-diligence paths → Form 2441, Schedule 8812 and Form 8867, with eligibility and substantiation evidence.

The package inventory does not include a Form 1099-SA. The graph records this as missing evidence if HSA distributions occurred; it does not assume a distribution occurred. The package also needs fact-level evidence for qualifying care expenses/persons, dependent eligibility and paid-preparer due diligence where those forms are applicable.

Form 1040-V is a payment voucher, not an income calculation schedule. Its applicability depends on the completed return's balance-due and payment method conditions.

## Engineering work added in this milestone

The in-memory graph now has a `temporal_snapshot(valid_on, known_at)` operation. It independently filters nodes and relationships by valid-time and system-recording time. This allows a reviewer to reconstruct the graph as valid on a tax-domain date and as known to the software at a specified timezone-aware instant.

Tests were added for:
- relationships recorded after the requested system-time being hidden;
- relationships outside their valid-time interval being hidden;
- future-recorded nodes being hidden;
- timezone-aware system-time being required.

This remains an in-memory prototype. Durable bitemporal storage, parallel assertions between the same node pair, and historical correction workflows are still outstanding.

## Next execution sequence

1. Complete the field inventory for every supplied output form and all source documents.
2. Extract field-level evidence from fillable PDFs; OCR flattened PDFs locally and retain page/region locators.
3. Encode each source-to-field path with IRS authority, tax-year applicability, conditions, and review status.
4. Implement deterministic calculations only for paths with verified inputs and rule logic.
5. Reconcile every applicable output field against the private completed return; publish only aggregate pass/review counts.
6. Record exceptions, missing evidence and unresolved differences for human review.
7. Run the full CI suite and publish the sanitized graph demonstration.

## Completion standard

A path is not complete merely because a graph edge exists. It is complete only when the source field is identified, the tax concept and applicable IRS authority are verified, conditions are represented, the calculation is deterministic and tested, the output field is mapped, the private sample reconciles, and a qualified tax-domain reviewer has approved the rule. This worklog is an engineering record, not tax advice or authorization to file a return.


## K-1 / Schedule E / Form 8582 focused review

The two partnership documents were inspected locally and compared structurally with the supplied Schedule E and Form 8582. The package represents two different partnership activity types: operating/business income and rental real-estate loss. The completed Schedule E separates the nonpassive partnership-income route from the rental-loss route; Form 8582 includes the rental-loss limitation calculation. No taxpayer-specific values or identifiers are retained here.

Evidence gaps and review exceptions:
- Both K-1 PDFs reference attached activity statements, but no separate statements were included in the supplied archive.
- The K-1 summaries do not establish the partner's adjusted outside basis or complete activity-level at-risk amount.
- Activity-level allocations and material/active participation facts require supporting evidence.
- The Form 8582 activity table does not identify the rental activity by name.
- The K-1 QBI code requires supporting detail and a partner-level Section 199A analysis.
- Guaranteed payments, self-employment earnings, distributions, Section 179, charitable items and other codes must remain distinct and be reconciled separately.

The repository now contains a conservative K-1 normalization/routing model. It records candidate destinations and review gates only; it does not calculate an allowable loss or claim tax correctness. Synthetic tests were added. CI for the latest K-1 commit has not yet run or been verified.


## Partnership follow-on — Schedule SE, QBI and item-specific routing

The public implementation now includes limited deterministic Schedule SE Part I arithmetic for a single partner/spouse using the 2025 wage base, with the K-1 Box 14 code A amount treated as the controlling partnership SE-earnings input. Guaranteed payments remain a separately traceable K-1 item and must not be added a second time when already reflected in Box 14 code A. The helper explicitly excludes optional methods, church-employee income, and partner-status determinations; those require separate evidence and rule paths.

A separate QBI assessment helper computes only a candidate amount after caller-supplied allocable deductions. It does not determine whether K-1 items qualify, whether they are included in taxable income, whether they are suspended/disallowed, or whether an activity is an SSTB. Those are mandatory evidence gates before Section 199A rule evaluation. The QBI statement, W-2 wage and UBIA details must be complete at the activity level.

K-1 routing now keeps charitable contributions, Section 179 deductions, distributions, nondeductible expenses, tax-exempt income, guaranteed payments and Box 14 self-employment earnings as distinct item classes. It routes charitable items to Schedule A review, Section 179 to Form 4562/Schedule E review, and basis-affecting items to outside-basis review. No tax allowance is inferred.

The supplied sample's Schedule SE and Form 8995 were inspected privately. Arithmetic relationships were checked locally; only aggregate status is retained here. The supplied K-1 activity statements remain absent, so QBI eligibility and activity-specific supporting details remain review-required. These primitives are not a complete partnership tax engine and are not tax-reviewed.


## Independent private-package rerun — 2026-12-12

The original email ZIP was processed in a private local working directory. The 39 check definitions from the current main-branch `src/dragdata/mappings/2025/package_checks.json` and the corresponding locator/formula logic in `reconcile_package.py` and `pdf_locator.py` were independently reproduced against the original PDFs. This was an independent local reproduction of the published check set, not an invocation of the repository CLI.

**Result: 39/39 PASS**
- 8 source-to-output checks: 8 PASS.
- 16 cross-form checks: 16 PASS.
- 15 arithmetic checks: 15 PASS.
- 0 REVIEW_REQUIRED and 0 NOT_EVALUATED results.

Only aggregate status is retained here. No amounts, dates, taxpayer names, identifiers, source filenames or PDF content are published.

### Text and form-field extraction recheck

Using the same PDF text-extraction and AcroForm inventory approach as the repository's ingest module:

- 17/17 source PDFs had extractable text; 5 contained AcroForm fields and 12 did not.
- 18/18 output PDFs had extractable text; 17 contained AcroForm fields and Form 1040-V did not.
- No PDF in this supplied archive was flagged as OCR-required by text extraction.
- The absence of AcroForm fields is not the same as a scanned document. The remaining work is field-level mapping and source-page/region provenance, not OCR of this particular archive. OCR support remains relevant for future scanned/flattened inputs.

### Separate Form 8949 review exception

A private comparison of the two source 1099-B records with the completed Form 8949 found one-calendar-day date differences for both transaction records. This is not covered by the 39 arithmetic/consistency checks and remains unresolved pending source review. Public tracking issue: [#5 — Review source-to-Form 8949 transaction date discrepancies](https://github.com/mr-cri-spy/dragdata/issues/5).

The 39/39 PASS result therefore confirms the defined arithmetic and cross-form consistency checks only. It does not resolve the transaction-date exception, missing K-1 supporting statements, all tax eligibility conditions, or qualified tax review.

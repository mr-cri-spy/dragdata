# Demo guide

## What this demo proves

The current demo proves a narrow engineering slice: a tax-year-specific rule version can be selected; multiple synthetic source fields can feed one calculation node; the calculation node points to its selected rule version; the resulting tax concept maps to a year-specific output field; and a reviewer can traverse the graph backwards from that output.

It does not prove full tax preparation or full IRS rule coverage.

## Suggested walkthrough

1. Call GET /health to show the demo is running.
2. Call GET /rules/versions?tax_year=2025 and then use 2024 to show year-specific rule-version selection.
3. Call GET /graph/demo?tax_year=2025 to inspect nodes and edges.
4. Call POST /demo/wage-aggregation with synthetic values to see the result and lineage.
5. Explain why the calculation is a node: it has multiple inputs, an executed rule version, an output and a traceable run.

## Example request

POST /demo/wage-aggregation with tax_year 2025, amounts [120000, 80000], and document IDs SYNTHETIC-W2-A and SYNTHETIC-W2-B.

Expected demo total: 200000 USD. This is arithmetic over fictional values, not a tax liability calculation.

## What to say in the review

"The first implementation deliberately proves the graph model and lineage with synthetic data. I have not represented the entire IRS tax code as executable rules. The next milestone is to inventory the supplied forms and build a reviewed dependency map, beginning with a complete source-to-output path such as 1099-B to Form 8949 to Schedule D to Form 1040."

## Next demo milestones

- Add form and field versions from official year-specific PDFs.
- Add rule source citations at section/page granularity.
- Add multi-input conditional rules with test cases.
- Add bitemporal rule history and a year-to-year diff view.
- Add discrepancy and human-review screens.
- Reconcile every supported output field against the private expected output package.

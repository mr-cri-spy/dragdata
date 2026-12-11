# Demo guide

## What this demo proves

The current demo proves a narrow engineering slice: a tax-year-specific rule version can be selected; multiple synthetic source fields can feed one calculation run; the run points to its formula and selected rule version; the resulting tax concept maps to a year-specific output field; and a reviewer can traverse backwards from that output.

It does not prove full tax preparation or full IRS rule coverage.

## Run locally

Install the project using DEVELOPMENT.md and start Uvicorn. Open the root page in a browser for the interactive graph explorer. The API documentation is available at /docs.

## Suggested walkthrough

1. Select 2025 and load the graph.
2. Point out the two synthetic source fields, rule version, calculation definition, calculation run, tax concept and Form 1040 output field.
3. Click the output node or use Trace output to see the upstream lineage.
4. Select the rule node and explain its source, valid-time interval, system-recorded time and demo-only status.
5. Switch to 2024. The graph selects a different rule version identifier while preserving the same synthetic demonstration operation.
6. Open /rules/select with a historical as-of timestamp before the rule was recorded. The API should stop rather than silently use knowledge the system did not yet have.

## Synthetic example

Two fictional W-2 box 1 values, 120000 and 80000 USD, are aggregated to 200000 USD. This is arithmetic over fictional values, not a tax liability calculation.

## What to say in the review

"The first implementation deliberately proves the graph model, year-version selection and source-to-output lineage with synthetic data. I have not represented the entire IRS tax code as executable rules. The next milestone is to inventory the supplied forms and build a reviewed dependency map, beginning with 1099-B to Form 8949 to Schedule D to Form 1040."

## Next demo milestones

- Add form and field versions from official year-specific PDFs.
- Add rule source citations at section/page granularity.
- Add multi-input conditional rules with tests.
- Add full bitemporal persistence and historical correction workflow.
- Add discrepancy and human-review screens.
- Reconcile every supported output field against the private expected output package.

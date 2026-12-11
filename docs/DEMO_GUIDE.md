# Demo guide

## What this demo proves

The browser UI has two views:

1. **2025 package map:** a sanitised graph of the 17 input-document categories and 18 output forms, plus tax concepts, IRS source references and missing-evidence nodes. Edges are marked as candidate, conditional or source-reviewed. It is a research map, not a completed tax return.
2. **Calculation demo:** a small synthetic example showing year-specific rule selection and the lineage from two fictional W-2 fields through a rule and calculation run to a Form 1040 output field.

## Run locally

Install the project using DEVELOPMENT.md and start Uvicorn. Open the root page for the interactive graph explorer. The API documentation is available at /docs.

## Suggested walkthrough

1. Open the 2025 package map and point out that the sample inventory is represented without exposing taxpayer values.
2. Trace Form 1040 backwards and show the source forms, schedules, conditional branches and IRS references that may contribute.
3. Select the 1099-B / Form 8949 / Schedule D path and explain the IRS source basis.
4. Select a K-1 path and explain why box/code, basis, at-risk and passive-activity checks must happen before reporting.
5. Show the evidence-needed nodes for care expenses, dependents and preparer due diligence.
6. Switch to the calculation demo, select 2024 and 2025, and show that a different rule-version identifier is selected.
7. Inspect the rule's valid time and system-recorded time. Show that an as-of timestamp before the rule was recorded is rejected.

## What the package map does not claim

- It does not state that every input document contributes a deductible or taxable amount.
- It does not encode every IRS exception, limitation, carryforward or election.
- It does not claim that every candidate path has been reconciled to the sample's actual TO_Account.
- It does not replace a tax preparer's judgment or review.

## Synthetic calculation example

Two fictional W-2 box 1 values, 120000 and 80000 USD, are aggregated to 200000 USD. This is arithmetic over fictional values, not a tax liability calculation.

## Next demo milestones

- Add form and field versions from official year-specific PDFs.
- Add rule source citations at section/page granularity.
- Add multi-input conditional rules with tests.
- Add full bitemporal persistence and historical correction workflow.
- Add discrepancy and human-review screens.
- Reconcile every supported output field against the private expected output package.

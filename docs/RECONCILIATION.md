# First private reconciliation slice

## What we checked

The supplied 2025 fillable PDFs include two W-2 source documents and a completed Form 1040. We mapped the supplied IRS fillable-template fields and privately checked two independent paths:

1. The sum of W-2 box 1 amounts against Form 1040 line 1a.
2. The sum of W-2 box 2 federal income tax withholding against Form 1040 line 25a.

Both checks reconciled in the supplied sample. No taxpayer values, names, source filenames or identifiers are recorded here.

## Why this is a useful first test

It proves that the graph can be grounded in actual source and output fields, not just generic labels. It also demonstrates that the same W-2 source document has distinct concepts for wages and withholding, each mapped to a different output field.

## Template-specific mapping

The supplied W-2 PDF repeats the same fields for multiple recipient copies. The extractor reads all non-empty copies and requires exactly one unique value; it does not arbitrarily choose one if copies conflict.

The Form 1040 mapping uses the exact AcroForm field paths from the supplied 2025 fillable IRS PDF. These mappings are template-specific. A payroll-provider W-2, a scanned form or a revised IRS PDF may use different field names and requires a separate mapping.

Mapping files:
- src/dragdata/mappings/2025/w2.json
- src/dragdata/mappings/2025/form1040.json

## Run locally

    python -m dragdata.reconcile_wages --w2 /private/path/w2-one.pdf --w2 /private/path/w2-two.pdf --form1040 /private/path/completed-1040.pdf

The command prints only check names and PASS/REVIEW_REQUIRED. It does not print the values, taxpayer names, file names or identifiers.

## Limits

This validates only the two listed arithmetic reconciliations. It does not prove that the underlying W-2s are authentic, that every tax treatment is correct, or that the entire return is complete. The other source-to-output paths still require field-level mapping, IRS rule review and reconciliation.


## Provenance boundary

The private W-2 reconciliation described above is a separate local validation activity. Its outcome must not be used as the verification status of the general 2025 W-2 mapping or of synthetic calculation runs. Public IRS-source provenance and private sample reconciliation are distinct claims. Public synthetic exports use `illustrative_synthetic` for execution records and must not contain `private_reconciled`. No private values or identifiers are recorded here.

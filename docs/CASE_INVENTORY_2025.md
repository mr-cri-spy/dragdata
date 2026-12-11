# 2025 sample package inventory

This inventory records document categories from the supplied sample archive. It intentionally excludes taxpayer names, addresses, account identifiers, amounts and original PDFs.

## Package shape

- Tax context: Married Filing Jointly (MFJ), tax year 2025.
- FROM_Account: 17 input documents.
- TO_Account: 18 output documents.

## Input document categories

| Category | Count | Candidate concepts to map |
|---|---:|---|
| W-2 | 2 | Wage income, withholding and other employment facts |
| 1099-B | 2 | Capital asset transactions, proceeds, basis and holding period |
| 1099-DIV | 1 | Ordinary/qualified dividends and capital-gain distributions |
| 1099-INT | 1 | Interest income |
| Schedule K-1 (partnership) | 2 | Partnership income, loss, deductions and credits |
| Form 1098 | 1 | Mortgage interest and related information |
| Form 5498-SA | 1 | HSA contribution reporting information |
| Charitable contribution evidence | 2 | Potential itemized charitable deductions |
| Medical / dental / pharmacy / vision evidence | 4 | Potential medical and dental expenses, subject to eligibility and limitations |
| Property tax statement | 1 | Potential state and local tax deduction |

The category counts above sum to 17. The classification is a starting inventory, not a determination that every reported amount is deductible or reportable.

## Output document categories

- Form 1040 and Form 1040-V.
- Schedules 1, 2, A, B, D, E and SE.
- Forms 2441, 8582, 8867, 8889, 8949, 8959, 8960 and 8995.
- Schedule 8812.

## Dependency paths to research first

1. 1099-B transaction evidence -> Form 8949 -> Schedule D -> Form 1040.
2. Partnership K-1 items -> Schedule E and relevant limitation/QBI paths -> supporting schedules -> Form 1040.
3. W-2 wage and withholding facts -> Form 1040 fields.
4. Interest/dividend statements -> Schedule B and/or direct Form 1040 reporting, as applicable.
5. Expense evidence -> classification and eligibility review -> Schedule A, where applicable.

These are candidate paths to validate against the exact 2025 IRS instructions and the provided output package. The inventory does not assert that every document amount flows to the named output or that all conditions are met.

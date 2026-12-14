# W-2 to Form 1040 vertical-slice acceptance — 15 December 2026

## Objective

Prove the smallest complete synthetic source-to-output path recommended by the independent architecture assessment:

- W-2 box 1 → Form 1040 line 1a (wages).
- W-2 box 2 → Form 1040 line 25a (federal income tax withheld).

This is a narrow engineering acceptance slice. It is not a complete Form 1040 calculation, tax advice, a real taxpayer reconciliation, or tax-professional approval.

## Existing implementation reused

The current temporal catalogue already defines year-specific wages and w2-withholding calculations for 2024 and 2025. Both calculations sum the supplied W-2 box values and retain rule version and IRS source metadata. The deterministic engine already supports missing-evidence blocking.

This change adds regression coverage for those existing behaviors; it does not alter tax formulas, line mappings, source classifications or runtime behavior.

## Synthetic acceptance cases

For both 2024 and 2025, the deterministic fixture contains two synthetic W-2s:

| Input | Synthetic values | Expected output |
|---|---:|---|
| W-2 box 1 | 120,000 + 80,000 | Form 1040 line 1a = 200,000 |
| W-2 box 2 | 18,000 + 9,000 | Form 1040 line 25a = 27,000 |

The new tests assert:
1. Both outputs are computed for both supported tax years and use the expected printed lines.
2. The two W-2 source values are summed into their respective output values.
3. Each calculation records its year-specific rule version and IRS source reference.
4. If W-2 box 1 evidence is missing, the wage path is blocked and the independent withholding path remains computed.
5. If W-2 box 2 evidence is missing, the withholding path is blocked and the independent wage path remains computed.

## Explicit non-goals

- No live taxpayer PDFs, private package values, names, identifiers or source manifests.
- No OCR or document extraction changes.
- No tax calculation beyond the two direct W-2 mappings.
- No e-file generation or transmission.
- No claim that line 25a is a refund, total payment or final tax result.
- No production persistence, tenant isolation, authentication or deployment changes.

## Acceptance gate

This task is complete only after the pull request's required CI checks pass on the exact head commit and the change is merged to main. A green test result does not establish legal correctness or qualified tax review.

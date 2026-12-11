# IRS Source Register

Every IRS document the graph cites. Retrieved and read 2026-12-11. `verified` = the value or line identity was read from the document itself.

| Key | URL |
|---|---|
| f1040_2024 | ('https://www.irs.gov/pub/irs-prior/f1040--2024.pdf', 'Form 1040 (2024)', '2024') |
| f1040_2025 | ('https://www.irs.gov/pub/irs-prior/f1040--2025.pdf', 'Form 1040 (2025)', '2025') |
| f1040_2026 | ('https://www.irs.gov/pub/irs-pdf/f1040.pdf', 'Form 1040 (2026)', '2026') |
| i1040_2024 | ('https://www.irs.gov/pub/irs-prior/i1040gi--2024.pdf', 'Instructions for Form 1040 (2024)', '2024-12') |
| i1040_2025 | ('https://www.irs.gov/instructions/i1040gi', 'Instructions for Form 1040 (2025)', '2025') |
| isca_2024 | ('https://www.irs.gov/pub/irs-prior/i1040sca--2024.pdf', 'Instructions for Schedule A (2024)', '2024-12-16') |
| isca_2025 | ('https://www.irs.gov/instructions/i1040sca', 'Instructions for Schedule A (2025)', '2025') |
| isb_2025 | ('https://www.irs.gov/pub/irs-prior/f1040sb--2025.pdf', 'Schedule B (2025)', '2025') |
| isd_2025 | ('https://www.irs.gov/instructions/i1040sd', 'Instructions for Schedule D (2025)', '2025') |
| i8995_2025 | ('https://www.irs.gov/instructions/i8995', 'Instructions for Form 8995 (2025)', '2025') |
| w2 | ('https://www.irs.gov/forms-pubs/about-form-w-2', 'About Form W-2', None) |
| 1099int | ('https://www.irs.gov/forms-pubs/about-form-1099-int', 'About Form 1099-INT', None) |
| 1099div | ('https://www.irs.gov/forms-pubs/about-form-1099-div', 'About Form 1099-DIV', None) |
| 1098 | ('https://www.irs.gov/forms-pubs/about-form-1098', 'About Form 1098', None) |

## Facts used, with source

| Fact | 2024 | 2025 | 2026 | Source | Status |
|---|---|---|---|---|---|
| Standard deduction, MFJ | $29,200 | $31,500 | — | i1040gi 2024 / 2025 | verified_irs_instructions |
| Standard deduction, single/MFS; HOH (2025) | — | $15,750; $23,625 | — | i1040gi 2025 | verified_irs_instructions |
| SALT limit | $10,000 ($5,000 MFS) | $40,000 ($20,000 MFS), reduced by 30% of (line 11b + certain exclusions − $500,000), not below $10,000; worksheet only if line 5d > $10,000 | — | i1040sca 2024 / 2025 | verified_irs_instructions |
| Medical expense floor | 7.5% of line 11 | 7.5% of line 11b | — | i1040sca 2024 / 2025 | verified_irs_instructions |
| Capital gain line | 7 | 7a | — | f1040 2024 / 2025 | verified_irs_form |
| AGI line | 11 | 11a, repeated on 11b | — | f1040 2024 / 2025 | verified_irs_form |
| Deduction line | 12 | 12e | — | f1040 2024 / 2025 | verified_irs_form |
| QBI deduction line | 13 | 13a | 13b | f1040 2024 / 2025 / 2026 | verified_irs_form |
| Schedule 1-A deductions line | — | 13b | 13a | f1040 2025 / 2026 | verified_irs_form |
| Total deductions | 14 = 12 + 13 | 14 = 12e + 13a + 13b | — | f1040 2024 / 2025 | verified_irs_form |
| New Schedule 1-A (tips up to $25,000; overtime up to $12,500 / $25,000 MFJ; car-loan interest up to $10,000; seniors $6,000 / $12,000) | — | new | — | i1040gi 2025 What's New | verified_irs_instructions |

2024 Schedule A line identities used in the synthetic graph are marked `candidate` where they were inferred from the 2025 layout rather than read from the 2024 form.

Not verified / out of scope: tax-table and rate computations, credits, self-employment tax, passive-activity limits, K-1 allocations. These are reconciled for consistency on the private package but not computed.

# IRS source verification — 2026-12-15

Each IRS PDF below was fetched from irs.gov on 2026-12-15. The text was extracted locally with `pypdf` and the cited lines were read. No taxpayer data was involved.

- **SHA-256:** the hash of the file as received. Use it to check a copy you download yourself.
- **PDF date:** the file's own modification date, from its metadata. The source register now uses it as the publication date for each file read here.

## Files

| File | SHA-256 | PDF date | Used by |
|---|---|---|---|
| [f1040sa--2024.pdf](https://www.irs.gov/pub/irs-prior/f1040sa--2024.pdf) | `4bfff9a524c6db9421527f77dc375978a3204c583e60e60fbd8f9d37bd58492a` | 2024-12-06 | Schedule A output lines (2024) |
| [f1040sa--2025.pdf](https://www.irs.gov/pub/irs-prior/f1040sa--2025.pdf) | `c14acf3478f4c33f27ac6e8ecd9f94b6fb25b16745b341728bd27847d2ef56bb` | 2025-12-18 | Schedule A output lines (2025) |
| [f1040sb--2024.pdf](https://www.irs.gov/pub/irs-prior/f1040sb--2024.pdf) | `03b72c78d75082ddd51901ca8a39e0ca2e982fdec2567b2dfb2fe4180f6aa93a` | 2024-10-24 | Schedule B lines 2–6 (2024) |
| [f1040sb--2025.pdf](https://www.irs.gov/pub/irs-prior/f1040sb--2025.pdf) | `dd1ec3719954532bd219343d81385a2ada3c8e9573fc755a3893f1fbbecc63e2` | 2025-11-03 | Schedule B lines 2–6 (2025) |
| [f1040s2--2024.pdf](https://www.irs.gov/pub/irs-prior/f1040s2--2024.pdf) | `2efb90815ed0b92c0a30d23517258382c4087334c76fa07ac033ca70e883420e` | 2024-12-27 | Schedule 2 lines 3 and 21 (2024) |
| [f1040s2--2025.pdf](https://www.irs.gov/pub/irs-prior/f1040s2--2025.pdf) | `64d867b683334cfc533993e37ccb0d143449ec29428a78206be2e4de333941e8` | 2026-01-02 | Schedule 2 lines 3 and 21 (2025) |
| [f1040s3--2024.pdf](https://www.irs.gov/pub/irs-prior/f1040s3--2024.pdf) | `d9941e4ec1d581ac2e42cabebf8e0416dbc3c703e2142f62de17c838308ddcc8` | 2024-12-06 | Schedule 3 lines 8 and 15 (2024) |
| [f1040s3--2025.pdf](https://www.irs.gov/pub/irs-prior/f1040s3--2025.pdf) | `008cfd3fe3ebd0860452069b90fd0a3d53dda6dd8a5d870278370aa899a63f82` | 2026-01-02 | Schedule 3 lines 8 and 15 (2025) |
| [f1040s8--2024.pdf](https://www.irs.gov/pub/irs-prior/f1040s8--2024.pdf) | `8b5143ca127b754b2e65904f6be14712b5be612056989bdf06e096ecc500f977` | 2024-10-31 | Schedule 8812 Part I and Part II limits (2024) |
| [f1040s8--2025.pdf](https://www.irs.gov/pub/irs-prior/f1040s8--2025.pdf) | `6936462d67e2309d14a795aa0b88ef613cc6d79617431cfda3a2edf44aea52db` | 2025-12-19 | Schedule 8812 Part I and Part II limits (2025) |
| [i1040gi--2024.pdf](https://www.irs.gov/pub/irs-prior/i1040gi--2024.pdf) | `0ae53ed5020d69e6571d40cd7955b7735f44a28df483626d128628d2810e93d4` | 2025-01-03 | Line 16 method; Qualified Dividends and Capital Gain Tax Worksheet; Tax Table (pages 64–75); Tax Rate Schedules (page 109) |
| [i1040gi--2025.pdf](https://www.irs.gov/pub/irs-prior/i1040gi--2025.pdf) | `482e9c487c608f1bbeaceef35bc3c0933e8b35443cfff447e4279d590468364a` | 2026-02-26 | Line 16 method; Qualified Dividends and Capital Gain Tax Worksheet; Tax Table (pages 68–79) |
| [rp-24-40.pdf](https://www.irs.gov/pub/irs-drop/rp-24-40.pdf) | (read as text) | — | 2025 tax rate tables (Tables 1–4), used to check the 2025 Tax Table |

## What was checked

**Schedule A**

| Line | 2024 | 2025 | Catalogue use |
|---|---|---|---|
| 2 | Form 1040 line 11 | Form 1040 line 11b | Input to `medical-floor` |
| 3 | 7.5% of line 2 | 7.5% of line 2 | `medical-floor` |
| 4 | Line 1 minus line 3, not below 0 | same | `medical-deduction` |
| 5e | Smaller of 5d or $10,000 | Smaller of 5d or $40,000, reduced when line 11b is over $500,000 | `salt` |
| 8a | Mortgage interest and points reported on Form 1098 | same | `mortgage-interest` (box 1 only; stays a candidate) |
| 17 | Far-right column of lines 4 through 16, to Form 1040 line 12 | same, to line 12e | `itemized-total` |

**Schedule B**

| Line | Both years | Catalogue use |
|---|---|---|
| 2 | Add the amounts on line 1 | `schb-interest` |
| 3 | Excludable savings bond interest, from Form 8815 | Line 3 evidence gate |
| 4 | Line 2 minus line 3, to Form 1040 line 2b | `schb-interest` |
| 6 | Add line 5, to Form 1040 line 3b | `schb-dividends` |

- The Part II note says to enter the ordinary dividends shown on Form 1099-DIV, so `schb-dividends` is now `verified_irs_form`.
- `schb-interest` was left a candidate here because line 1 asks for all taxable interest and DragData used box 1 only (audit D-14). The Schedule B line 1 change (box 3, other interest and subtractions as evidence gates) makes it `verified_irs_instructions`.

**Schedules 2 and 3** (both years)

| Schedule and line | Text |
|---|---|
| Schedule 2, line 3 | "Add lines 1z and 2" |
| Schedule 2, line 21 | "Add lines 4, 7 through 16, 18, and 19. These are your total other taxes" |
| Schedule 3, line 8 | "Add lines 1 through 4, 5a, 5b, and 7" |
| Schedule 3, line 15 | "Add lines 9 through 12 and 14" |

The catalogue takes these totals as evidence.

**Date corrections and additions**

| Source key | Was | Now |
|---|---|---|
| `is2_2024` | 2024-12-31 | 2024-12-27 (the file's date) |
| `isb_2024`, `isb_2025`, `i8812_2024`, `i8812_2025`, `i1040_2024`, `i1040_2025` | year only | the file's date |
| `fsa_2024`, `fsa_2025` | — | new source keys (2024-12-06 and 2025-12-18) |

The IRS prior-year listing gives only a revision year, so no other "posted" date could be checked.

## Status changes in the catalogue

| What | Before | After |
|---|---|---|
| Schedule A and B output lines, 2024 | `candidate`, cited to Form 1040 | `verified_irs_form`, cited to the schedule |
| Schedule A and B output lines, 2025 | `verified_irs_instructions`, cited to Form 1040 | `verified_irs_form`, cited to the schedule |
| `src:evidence:schedule-b-line-3` | `candidate` | `verified_irs_form` |
| `schb-dividends` | `candidate` | `verified_irs_form` |

`verified_irs_form` means the line identity and arithmetic match the official form. It does not mean that a qualified tax professional has reviewed the formula.

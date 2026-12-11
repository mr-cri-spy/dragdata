# Tax Year Comparison — 2024 vs 2025 (generated)

Produced by `compare_years()` / `GET /v2/compare/{field}`. Every arc on the path is listed, including **unchanged** ones: no change is a result in its own right. Change types:

- `unchanged`: same computation, same meaning.
- `layout_changed`: same computation; only printed line references were renumbered (e.g. 11 → 11b). **Not** a rule change.
- `rule_changed`: the computation or parameter differs, per the cited IRS document.
- `arc_added` / `arc_removed`: the dependency exists in one year only.
- `node_property_changed`: printed line, formula text or parameter value differs on a node.

## Starting at `src:w2:box1`

Terminals: 2024 → ['out:1040:taxable-income']; 2025 → ['out:1040:taxable-income']

| Change | Arc / node | Detail |
|---|---|---|
| unchanged | calc:agi->out:1040:agi | agi@2025 |
| arc_added | calc:agi-repeated->out:1040:agi-repeated | agi-repeated@2025 |
| unchanged | calc:deduction->out:1040:deduction | deduction@2025 |
| unchanged | calc:itemized-total->out:scha:total-itemized | itemized-total@2025 |
| unchanged | calc:medical-deduction->out:scha:medical-deduction | medical-deduction@2025 |
| layout_changed | calc:medical-floor->out:scha:medical-floor | medical-floor@2024 → medical-floor@2025 (https://www.irs.gov/instructions/i1040sca) |
| arc_added | calc:salt->out:scha:salt | salt@2025 |
| layout_changed | calc:taxable-income->out:1040:taxable-income | taxable-income@2024 → taxable-income@2025 (https://www.irs.gov/pub/irs-prior/f1040--2025.pdf) |
| **rule_changed** | calc:total-deductions->out:1040:total-deductions | total-deductions@2024 → total-deductions@2025 (https://www.irs.gov/pub/irs-prior/f1040--2025.pdf) |
| layout_changed | calc:total-income->out:1040:total-income | total-income@2024 → total-income@2025 (https://www.irs.gov/pub/irs-prior/f1040--2025.pdf) |
| unchanged | calc:wages->out:1040:wages | wages@2025 |
| arc_added | out:1040:agi->calc:agi-repeated | agi-repeated@2025 |
| arc_removed | out:1040:agi->calc:medical-floor | medical-floor@2024 |
| arc_removed | out:1040:agi->calc:taxable-income | taxable-income@2024 |
| arc_added | out:1040:agi-repeated->calc:medical-floor | medical-floor@2025 |
| arc_added | out:1040:agi-repeated->calc:salt | salt@2025 |
| arc_added | out:1040:agi-repeated->calc:taxable-income | taxable-income@2025 |
| **rule_changed** | out:1040:deduction->calc:total-deductions | total-deductions@2024 → total-deductions@2025 (https://www.irs.gov/pub/irs-prior/f1040--2025.pdf) |
| layout_changed | out:1040:total-deductions->calc:taxable-income | taxable-income@2024 → taxable-income@2025 (https://www.irs.gov/pub/irs-prior/f1040--2025.pdf) |
| unchanged | out:1040:total-income->calc:agi | agi@2025 |
| layout_changed | out:1040:wages->calc:total-income | total-income@2024 → total-income@2025 (https://www.irs.gov/pub/irs-prior/f1040--2025.pdf) |
| unchanged | out:scha:medical-deduction->calc:itemized-total | itemized-total@2025 |
| unchanged | out:scha:medical-floor->calc:medical-deduction | medical-deduction@2025 |
| arc_added | out:scha:salt->calc:itemized-total | itemized-total@2025 |
| unchanged | out:scha:total-itemized->calc:deduction | deduction@2025 |
| unchanged | src:w2:box1->calc:wages | wages@2025 |
| node_property_changed | calc:medical-floor | formula: `0.075 * Form1040.line11` → `0.075 * Form1040.line11b` |
| node_property_changed | calc:taxable-income | formula: `max(0, line11 - line14)` → `max(0, line11b - line14)` |
| node_property_changed | calc:total-deductions | formula: `line12 + line13` → `line12e + line13a + line13b` |
| node_property_changed | calc:total-income | formula: `line1z + line2b + line3b + line4b + line5b + line6b + line7 + line8` → `line1z + line2b + line3b + line4b + line5b + line6b + line7a + line8` |
| node_property_changed | out:1040:agi | printed_line: `11` → `11a` |
| node_property_changed | out:1040:deduction | printed_line: `12` → `12e` |

## Starting at `src:evidence:state-local-taxes`

Terminals: 2024 → ['out:1040:taxable-income']; 2025 → ['out:1040:taxable-income']

| Change | Arc / node | Detail |
|---|---|---|
| unchanged | calc:deduction->out:1040:deduction | deduction@2025 |
| unchanged | calc:itemized-total->out:scha:total-itemized | itemized-total@2025 |
| **rule_changed** | calc:salt->out:scha:salt | salt@2024 → salt@2025 (https://www.irs.gov/instructions/i1040sca) |
| layout_changed | calc:taxable-income->out:1040:taxable-income | taxable-income@2024 → taxable-income@2025 (https://www.irs.gov/pub/irs-prior/f1040--2025.pdf) |
| **rule_changed** | calc:total-deductions->out:1040:total-deductions | total-deductions@2024 → total-deductions@2025 (https://www.irs.gov/pub/irs-prior/f1040--2025.pdf) |
| **rule_changed** | out:1040:deduction->calc:total-deductions | total-deductions@2024 → total-deductions@2025 (https://www.irs.gov/pub/irs-prior/f1040--2025.pdf) |
| layout_changed | out:1040:total-deductions->calc:taxable-income | taxable-income@2024 → taxable-income@2025 (https://www.irs.gov/pub/irs-prior/f1040--2025.pdf) |
| unchanged | out:scha:salt->calc:itemized-total | itemized-total@2025 |
| unchanged | out:scha:total-itemized->calc:deduction | deduction@2025 |
| **rule_changed** | src:evidence:state-local-taxes->calc:salt | salt@2024 → salt@2025 (https://www.irs.gov/instructions/i1040sca) |
| node_property_changed | calc:salt | formula: `min(line5d, 10000)` → `min(line5d, max(10000, 40000 - 0.30*max(0, Form1040.line11b - 500000)))` |
| node_property_changed | calc:taxable-income | formula: `max(0, line11 - line14)` → `max(0, line11b - line14)` |
| node_property_changed | calc:total-deductions | formula: `line12 + line13` → `line12e + line13a + line13b` |
| node_property_changed | out:1040:deduction | printed_line: `12` → `12e` |

## Starting at `src:evidence:medical`

Terminals: 2024 → ['out:1040:taxable-income']; 2025 → ['out:1040:taxable-income']

| Change | Arc / node | Detail |
|---|---|---|
| unchanged | calc:deduction->out:1040:deduction | deduction@2025 |
| unchanged | calc:itemized-total->out:scha:total-itemized | itemized-total@2025 |
| unchanged | calc:medical-deduction->out:scha:medical-deduction | medical-deduction@2025 |
| layout_changed | calc:taxable-income->out:1040:taxable-income | taxable-income@2024 → taxable-income@2025 (https://www.irs.gov/pub/irs-prior/f1040--2025.pdf) |
| **rule_changed** | calc:total-deductions->out:1040:total-deductions | total-deductions@2024 → total-deductions@2025 (https://www.irs.gov/pub/irs-prior/f1040--2025.pdf) |
| **rule_changed** | out:1040:deduction->calc:total-deductions | total-deductions@2024 → total-deductions@2025 (https://www.irs.gov/pub/irs-prior/f1040--2025.pdf) |
| layout_changed | out:1040:total-deductions->calc:taxable-income | taxable-income@2024 → taxable-income@2025 (https://www.irs.gov/pub/irs-prior/f1040--2025.pdf) |
| unchanged | out:scha:medical-deduction->calc:itemized-total | itemized-total@2025 |
| unchanged | out:scha:total-itemized->calc:deduction | deduction@2025 |
| unchanged | src:evidence:medical->calc:medical-deduction | medical-deduction@2025 |
| node_property_changed | calc:taxable-income | formula: `max(0, line11 - line14)` → `max(0, line11b - line14)` |
| node_property_changed | calc:total-deductions | formula: `line12 + line13` → `line12e + line13a + line13b` |
| node_property_changed | out:1040:deduction | printed_line: `12` → `12e` |

## Reading the W-2 box 1 example

`src:w2:box1 → calc:wages → out:1040:wages` is **unchanged**: the wages rule is the same in both years and prints on line 1a both years. Further down, 2025 adds the `agi-repeated` (line 11b) step and renumbers lines 7 → 7a, 11 → 11a, 12 → 12e, 13 → 13a. Those are `layout_changed`. The real rule change on this path is **total deductions**: in 2025 line 14 also adds line 13b (new Schedule 1-A deductions).

From state and local taxes, the **SALT limit** is a genuine `rule_changed`: $10,000 in 2024; $40,000 in 2025 with a 30% phase-down above $500,000 of modified AGI and a $10,000 floor (Instructions for Schedule A, 2025).

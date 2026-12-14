# Reviewer UI response — 14 December 2026

**Source:** AccuMax, *DragData review: partly matched*, 14 December 2026. This document records how the reviewer-first UI change responds to the UI findings. It does not claim that tax-engine gaps are solved.

## Main interaction

The landing page now starts with a searchable list of available Form 1040 calculation outputs. Selecting a line displays its upstream dependency path, calculation status, rule version, IRS source reference, and a plain-language explanation. Raw API payloads are kept under **Technical details**. The dense full package map is retained as a secondary, collapsible view.

## Eight UI requests mapped to implementation

| Reviewer request | UI response | Boundary |
|---|---|---|
| Start from return lines; draw only the selected path | Searchable line list and selected-line upstream lineage chain | Only lines currently emitted by the synthetic calculation engine are listed |
| Put the tax year on links; redraw for tax year and knowledge time | Tax-year and as-known-on controls; lineage displays tax year, valid dates and system-recorded dates | Historical results are limited to the API's recorded catalogue and supported calculation years |
| Move trace, compare and calculate into the main screen | Selected-line path is primary; year comparison is available beside the explanation | Calculation uses the built-in synthetic MFJ case |
| Replace raw JSON with plain language | Formula summary, status, rule version and IRS source are surfaced; raw payload is under Technical details | Formula summaries are descriptive UI copy, not tax advice or a substitute for rule review |
| Show the return and compare every line | The selected synthetic calculation amount and status are shown | The public demo does not load the private completed return; reference value and match status are explicitly unavailable |
| Make the trace action follow the selected line | All path and comparison actions use the selected output field | No hard-coded “line 7a” trace button |
| Make mobile usable | Responsive single-column layout and vertically stacked lineage chain | Verify in real mobile browsers before release |
| Keyboard access and non-colour cues | Semantic buttons/listbox, visible focus treatment, focusable graph nodes and Enter/Space activation | Full accessibility audit remains necessary |

## Important correctness guardrails

- Public UI values are fictional synthetic values, not the supplied taxpayer package.
- The UI does not display the private return values shown in the reviewer report.
- The calculation catalogue still omits Schedule 1 income and adjustments and does not compute the final amount owed.
- A missing calculation or evidence item is not rendered as zero.
- No claim is made that the graph now proves the private return's correctness.
- The full map remains useful for architecture inspection, but the reviewer-first line explorer is the default entry point.

## Next engineering work after UI acceptance

1. Ingest source-form amounts into a private, approved evidence workflow with document/page/date provenance.
2. Consolidate the two graph representations so all relationships are time-versioned.
3. Implement and independently test the missing schedule/form calculations listed in the reviewer report.
4. Compare graph-derived values with the private completed forms line by line, preserving discrepancies and reviewer decisions.
5. Decide whether to implement the cited OKF Markdown-with-YAML format or rename/document the current JSON bundle accurately.
6. Run browser-level desktop/mobile and accessibility tests; obtain reviewer acceptance before redeploying the public demo.

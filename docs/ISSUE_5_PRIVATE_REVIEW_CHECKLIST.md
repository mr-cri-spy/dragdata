# Issue #5 — private review checklist (Form 8949 transaction dates)

**Issue:** https://github.com/mr-cri-spy/dragdata/issues/5. Two transactions show a one-calendar-day difference between the source Form 1099-B and the completed Form 8949.

**State on 14 December 2026:** GitHub shows the issue closed ("completed") at 16:18 UTC, its fourth close/reopen that day. No comment, reviewer decision or evidence reference is attached. Until the record below exists, treat the exception as **unresolved**, whatever the issue state says.

**Privacy boundary:** every step below happens on the owner's machine. No broker statement, trade confirmation, date, amount, account number, CUSIP, name or file name goes to GitHub, Confluence, Render, Foundry, a public cloud or an AI service. Only the decision outcome (for example, "source correct; return corrected") and the check ID may be recorded publicly.

## Rule references (public)

- 2025 Instructions for Form 8949 (https://www.irs.gov/instructions/i8949). Column (b) is the date acquired and column (c) the date sold or disposed of. For stock and bonds traded on an exchange or over the counter, use the trade date. Form 1099-B boxes 1b and 1c may help determine the dates.
- 2025 Instructions for Schedule D (https://www.irs.gov/instructions/i1040sd). Holding period decides short-term (Part I) or long-term (Part II).

## Checklist (complete privately)

1. **Original records.** Obtain the broker's trade confirmations or the transaction history for both lots. Form 1099-B alone is not enough if it conflicts with the return.
2. **Evidence location.** For each date, record the document, page and field where it appears: the 1099-B box 1b and 1c, the confirmation's trade date and settlement date, and Form 8949 columns (b) and (c).
3. **Trade or settlement date.** Determine whether the one-day difference is a trade date versus a settlement date. Settlement is commonly a business day after the trade for US equities; confirm it from the confirmation, not by assumption.
4. **Correct date per the rule.** Apply the Form 8949 instruction (trade date for exchange or OTC stock and bonds). Record which source supports it.
5. **Holding period.** Recompute the holding period with the correct dates. Check whether either lot crosses the more-than-one-year boundary, which would move it between short and long term. Record the box category (A/B/C or D/E/F) and whether Schedule D Part I or Part II changes.
6. **Amount effect.** Confirm proceeds, basis and gain are unchanged (the earlier private check found the arithmetic consistent). Record whether only the dates, or also the classification, change.
7. **Reviewer decision.** Record the reviewer's name or role, the date, the outcome (source correct / return correct / both correct, different conventions / unresolved), and the rationale citing the instruction and the record from step 2.
8. **Correction, not overwrite.** If a date changes, record it as a new version with `supersede()` (the original assertion keeps its `superseded_at`; nothing is deleted). Rerun the private reconciliation and keep both results.
9. **Return impact.** If the classification changes, note that an amended Form 8949 and Schedule D, and possibly Form 1040 line 7, may be needed. That decision belongs to the taxpayer's preparer.
10. **Public record.** Comment on issue #5 with the outcome category, the reviewer role, the date, and confirmation that steps 1–8 were done privately. Include no values. Only then close it.

## What DragData can and cannot do here

- It can hold the decision as a bitemporal correction and show the before and after (see `GET /v2/demo/correction-replay` for the synthetic pattern).
- It cannot decide which date is right: that needs the original broker records and a human reviewer.
- The Form 8949 date path is not executed in the temporal graph. Capital gain enters Form 1040 line 7a as an evidence total; see `docs/SUPPORTED_SCOPE_FORM1040.md` once PR #45 is merged.

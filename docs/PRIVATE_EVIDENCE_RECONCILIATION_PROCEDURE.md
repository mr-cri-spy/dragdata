# Private evidence reconciliation — issue #5 transaction dates

**Status: open.** Two transactions in the private 2025 package have a one-day difference between the date fields on the source Form 1099-B and the dates on the completed Form 8949. Issue #5 was closed as "completed" on 2026-12-14. Its own checklist still leaves every resolution step unticked, and no reviewer decision has been recorded. So the closed state does not mean the discrepancy is resolved.

This document defines how an authorised reviewer resolves the two discrepancies **on their own machine**. It contains no dates, amounts, names or identifiers, and none may be added to it.

## Boundaries

- The review runs locally. Private PDFs, extracted dates and the decision record stay in a private folder outside the repository: not synced, not uploaded and not pasted into GitHub, CI, Claude or any other AI service, Foundry, logs or screenshots.
- Only two things may become public: a check status (`PASS`, `REVIEW_REQUIRED`) and a resolution statement without values (template below).
- Nobody may guess which date is correct. The decision rests on the source documents and the IRS instructions for the tax year.
- A change in holding-period classification, or any amended-return question, goes to a qualified tax professional. The engineering reviewer records it but does not decide it.

## Who

| Role | Responsibility |
|---|---|
| Owner (Kiran) or a reviewer he names | Holds the private package, runs the steps and writes the decision record |
| Qualified tax professional | Decides if a date changes short-/long-term classification or reporting |
| Repository maintainer | Posts the public statement and updates the graph status, without values |

## Evidence required for each of the two transactions

1. **Form 1099-B, as issued by the broker:** the page and row for the transaction, showing box 1b (date acquired) and box 1c (date sold or disposed of). Include any **corrected** Form 1099-B, and any supplemental pages the broker labels as covered or noncovered.
2. **Trade confirmations** for the purchase and the sale, showing **trade date** and settlement date. The Instructions for Form 8949 (as summarised in issue #5) say that columns (b) and (c) take the acquisition and disposition dates, and the trade date for stocks and bonds traded on an exchange or over the counter. Use the instructions for the package's tax year.
3. **The completed Form 8949:** the page, the box checked, and the row's columns (b), (c) and any adjustment code in column (f).
4. **The holding-period basis used:** which date counts as the start, and whether the transaction is held more than one year under each candidate date. Cite the IRS page used.
5. **The downstream lines that would change:** which Schedule D line the row feeds under each classification, and whether Form 1040 line 7 or the line 16 worksheet would change.

## Procedure

1. **Prepare.** Record the repository commit used. Create the private folder. Confirm that nothing in it is inside the repository or a synced folder.
2. **Locate.** Run the local reconciliation on the private package (`python -I -m dragdata.reconcile_package --from-dir … --to-dir …`, from outside the data folder). It reports check IDs and statuses only. The 39 package checks do not cover date equivalence, so find the two rows from the private manifest. Refer to them only as D1 and D2.
3. **Extract.** For D1 and D2, copy each date from each source in item 1–3 above into a private worksheet: source, page, field, date. Do not paraphrase. Record exactly what each document prints.
4. **Classify the cause:**
   - (a) the Form 8949 entry differs from a correct Form 1099-B;
   - (b) the broker reported settlement date where trade date applies, or the reverse;
   - (c) a corrected Form 1099-B exists;
   - (d) other (describe it).
5. **Decide the reportable dates.** Use the tax year's Form 8949 instructions and the trade confirmations, and cite the page.
6. **Assess the impact.** Determine whether either corrected date changes:
   - the short-/long-term classification;
   - the Form 8949 box;
   - the Schedule D line;
   - any downstream Form 1040 line.

   If any of these changes, stop and refer the transaction to the tax professional.
7. **Write the private decision record.** Use the template below and keep it with the evidence.
8. **Publish the status only.** Post the public statement on issue #5. Record the reviewed result in the private graph as a new assertion version (`supersede()`), keeping the original assertion. If the synthetic demo needs a status, only `PASS` or `REVIEW_REQUIRED` may cross into the repository.
9. **Close only when both are done.** Close issue #5 only when both D1 and D2 have a signed decision record and the public statement is posted.

## Private decision record (template; keep it local)

```
Transaction: D1 | D2
Reviewer: <name>, <role>          Date: <YYYY-MM-DD>
Repository commit: <sha>
Evidence: <file name, page, row> for each of 1099-B, corrected 1099-B (if any), trade confirmations, Form 8949
Dates found (verbatim, per source): …
Cause: a | b | c | d (<details>)
Reportable dates and IRS citation: …
Classification change: none | short→long | long→short    Tax professional: <name, date> (if changed)
Action: none | correct Form 8949 entry | request broker correction | amended-return question to tax professional
```

## Public statement on issue #5 (template; no values)

> D1 and D2 reviewed locally on <date> by <role>. Cause: <a/b/c/d>. Classification change: <none / referred to a tax professional>. Evidence and decision are retained privately. No dates or amounts are recorded here.

## Proposed owner action now

Reopen issue #5 until both decision records exist, with a comment such as:

> Reopening: the checklist above is still open and no reviewer decision is recorded. The local procedure is in `docs/PRIVATE_EVIDENCE_RECONCILIATION_PROCEDURE.md`. Do not post dates or values here.

Command (owner): `gh issue reopen 5 --repo mr-cri-spy/dragdata --comment "<text above>"`.

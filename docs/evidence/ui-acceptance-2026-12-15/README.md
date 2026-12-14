# Reviewer UI acceptance — 2026-12-15

Local, automated browser run of `scripts/ui_acceptance.py` against `uvicorn dragdata.api:app` on this branch, headless Chromium 1243 via Playwright 1.66.0, synthetic data only. The D3 CDN was blocked, so the secondary full-graph view is not covered. Error, loading and missing-evidence states were produced by intercepting the calculation request in the browser; the server was not modified.

**This is not hosted acceptance.** The hosted Render demo runs an older branch and was not tested. See `docs/HOSTED_UI_ACCEPTANCE_PROCEDURE.md` for the manual procedure.

Viewports: desktop 1366×900, mobile 390×844 (touch). Result: **37 of 37 checks passed.**

| Group | Check | Result |
|---|---|---|
| desktop | lines in form order | PASS |
| desktop | default selection is agi | PASS |
| desktop | selected line path renders | PASS |
| desktop | path has several hops | PASS |
| desktop | technical details collapsed | PASS |
| desktop | status has text cue | PASS |
| desktop | irs source link shown | PASS |
| desktop | listbox uses aria selected | PASS |
| desktop | no horizontal overflow | PASS |
| desktop | year comparison renders | PASS |
| desktop | year switch relabels lines | PASS |
| desktop | early as of shows error not zero | PASS |
| mobile | lines in form order | PASS |
| mobile | default selection is agi | PASS |
| mobile | selected line path renders | PASS |
| mobile | path has several hops | PASS |
| mobile | technical details collapsed | PASS |
| mobile | status has text cue | PASS |
| mobile | irs source link shown | PASS |
| mobile | listbox uses aria selected | PASS |
| mobile | no horizontal overflow | PASS |
| mobile | year comparison renders | PASS |
| mobile | year switch relabels lines | PASS |
| mobile | early as of shows error not zero | PASS |
| keyboard | single tab stop in listbox | PASS |
| keyboard | focus outline visible | PASS |
| keyboard | arrow keys move focus | PASS |
| keyboard | end moves to last line | PASS |
| keyboard | enter selects and keeps focus | PASS |
| states | non json error is readable | PASS |
| states | error clears panel | PASS |
| states | error ends loading state | PASS |
| states | validation list error is readable | PASS |
| states | loading state is announced | PASS |
| states | loading state clears | PASS |
| states | missing evidence lines flagged | PASS |
| states | missing evidence not shown as zero | PASS |

## Defects fixed in the same change

| Before | After |
|---|---|
| A non-JSON error body (for example a proxy's HTML 502) produced a JSON parser message such as "Unexpected token". | The message names the HTTP status. |
| A FastAPI validation error (`detail` is a list) was shown as `[object Object]`. | The list items' `msg` texts are shown. |
| After a failed load the count stayed at "Loading…" and the explanation panel kept the previous line's amount and status. | The count reads "Unavailable" and the panel is cleared. |
| The line list (`role="listbox"`) had a tab stop per line and no arrow-key navigation; selecting a line with Enter lost keyboard focus when the list re-rendered. | One tab stop (roving `tabindex`); Up, Down, Home and End move focus; Enter selects and focus stays on the selected line. |
| No loading state was exposed to assistive technology. | `aria-busy` is set on the workspace while lines load and on the path while it loads. |

## Screenshots

- `desktop-line15.png`, `mobile-line15.png`: line 15 selected, path and explanation.
- `desktop-error-state.png`: calculation request answered with a plain-text HTTP 500.
- `desktop-missing-evidence.png`: synthetic case with `src:evidence:state-local-taxes` dropped; the blocked line shows "—" and "Missing evidence", not zero.

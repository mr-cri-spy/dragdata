# Hosted reviewer-UI acceptance procedure

**Status: not performed.** The automated checks in `scripts/ui_acceptance.py` run locally and in the CI `ui` job against a server started from the commit under test. `scripts/hosted_acceptance.py` runs in the CI `container` job against this commit's image. Neither is hosted acceptance. On 2026-12-15 the public Render demo still served an old build: `/health` had no build commit, there were no security headers, and `/review-workspace` returned 404. It cannot be used to accept `main` until the owner approves a deployment (see `DEPLOY_RENDER_FREE.md`; syncing the Blueprint is itself a deployment).

## 1. Preconditions (owner)

- [ ] The owner has approved deploying a named commit to the hosted demo. Redeploying Render or triggering the Cloud Run workflow is an owner action; it is not done by this procedure.
- [ ] `GET <host>/health` returns `"mode":"synthetic_demo"` and a `build.commit` equal to the approved commit (the `build` field is added by PR #74). If it reports `unknown`, another commit or no `build` field, stop: the build under test cannot be identified.
- [ ] The tester has read the footer: synthetic data only. Never type real taxpayer names, numbers, identifiers or documents into the hosted demo.

## 2. Automated HTTP checks (run first)

Run from any machine with Python 3.11 or later. No dependencies, no data uploaded:

```
python scripts/hosted_acceptance.py --base <host> --expect-commit <approved commit SHA>
```

It prints one JSON result per check and exits non-zero on any failure. Record the output. The checks:

| Check | Pass condition |
|---|---|
| `health_build_identity` | `/health` reports `status: ok`, `mode: synthetic_demo` and a `build.commit` equal to the approved commit |
| `json_security_headers` | `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, a `Permissions-Policy`, and `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'` on JSON |
| `page_policy:/` and `page_policy:/review-workspace` | each page is served as HTML with a `script-src` that allows neither `'unsafe-inline'` nor `'unsafe-eval'`, and `frame-ancestors 'none'` |
| `request_body_limit` | a 70 KiB POST is refused with 413 |
| `json_error_format` | an unknown node returns 404 with a JSON `detail` |
| `synthetic_case_computes` | every line of the 2025 synthetic case is `COMPUTED` |
| `missing_evidence_blocks_without_values` | dropping `src:evidence:state-local-taxes` blocks the dependent lines, each naming that evidence in `blocked_by`, with `value: null` |
| `synthetic_evidence_computes` | a synthetic W-2 posted to `/v2/calculate/evidence` produces Form 1040 wages |
| `only_synthetic_data_accepted` | a case not classified `SYNTHETIC` is refused with 422 |
| `as_of_before_knowledge_is_refused` | an `as_of` before any recorded knowledge is refused with 422 |
| `year_comparison` | `/v2/compare/out:1040:agi` covers 2024 and 2025 |
| `rate_limit` (only with `--rate-limit-burst N`) | a quick burst ends in 429 with `Retry-After` |

The rate-limit check is off by default so the public demo is not flooded. Behind Render's proxy every client may share one rate-limit bucket (audit D-13), so run it only when nobody else is using the demo.

## 3. Environments

Record the browser and operating-system versions for each run.

- Desktop: current Chrome, Firefox and Safari (or Edge) at 1366×900 or larger.
- Mobile: iOS Safari and Android Chrome on real devices where possible, otherwise device emulation at 390×844.
- One desktop run with a screen reader (VoiceOver or NVDA) and one at 200% browser zoom.

## 4. Browser steps and expected results

| # | Step | Expected |
|---|---|---|
| 1 | Open `<host>/` | The three panels load; the count shows "N available"; Adjusted gross income is selected by default. |
| 2 | Read the line list | Lines appear in form order (1z, 2b, 3a, …, 15) with amounts and "Form 1040 · synthetic calculation". |
| 3 | Select line 15 | The middle panel shows a multi-step path ending at the selected line; the right panel shows the amount, `COMPUTED`, the rule version and an "Open IRS source" link to irs.gov. |
| 4 | Open "Open IRS source" | The year-specific IRS document opens in a new tab. |
| 5 | Keyboard only: Tab into the list, use Up, Down, Home, End, then Enter | One tab stop for the list; arrows move a visible focus ring; Enter selects the focused line and focus stays on it. |
| 6 | Screen reader on the list and the panel | Lines are announced as options with their selected state; status text (not colour alone) conveys `COMPUTED` or `BLOCKED`. |
| 7 | Choose "Compare with 2024", then "Compare tax years" | "Graph differences · 2025 vs 2024" with a list of changes, or "No changes recorded for this path." |
| 8 | Set Tax year 2024, "Refresh view" | Line numbers change to the 2024 layout (for example 11 instead of 11a/11b). |
| 9 | Set "As known on" to 2026-12-01, "Refresh view" | An error naming the as-of date; amounts show "—", never 0; the count shows "Unavailable". |
| 10 | Clear the date, "Refresh view" | The view recovers. |
| 11 | Open "Full knowledge graph" | The D3 graph loads from the CDN, pans and zooms; focusing a node and pressing Enter shows its details. (Not covered by the automated check.) |
| 12 | Mobile: repeat 1–3 and 7 | No horizontal scrolling; controls wrap; text stays readable. |
| 13 | 200% zoom: repeat 1–3 | Content reflows without overlap or clipped controls. |
| 14 | Slow network (browser throttling "Slow 3G"): reload | "Loading…" is visible until lines arrive; no stale amounts are shown. |

Missing-evidence behaviour cannot be produced from the hosted page itself (the UI always loads the complete synthetic case). The `missing_evidence_blocks_without_values` check in section 2 covers it through the API on the same host.

## 5. Evidence to record

- Host URL, `build.commit` from `/health`, date and time, tester name.
- The JSON output of `scripts/hosted_acceptance.py`.
- Browser, operating system and device for each run.
- Pass or fail per step, with notes for any failure.
- Screenshots of steps 3, 7, 9 and 12, checked for personal information before sharing.

## 6. Out of scope

Load or penetration testing (the demo runs on a free tier with per-client rate limits), real taxpayer data, and any deployment or configuration change.

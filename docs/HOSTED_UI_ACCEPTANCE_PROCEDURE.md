# Hosted reviewer-UI acceptance procedure

**Current state (2026-12-15): deployed, public-host acceptance pending.** Render reports a successful deployment of release commit `6d68431b3182881d80ed85ea2881d99289635173` to https://dragdata-demo-5b2y.onrender.com. Render instance logs show successful `GET /health` and `GET /` requests. Those log entries do not expose response bodies or headers, so they do not complete this procedure.

CI run [#364](https://github.com/mr-cri-spy/dragdata/actions/runs/49534525710) passed the HTTP hosted-acceptance suite against a container built from the exact commit, and passed the Playwright UI suite against a local server. These are commit-level checks, not public-host acceptance.

## 1. Preconditions

- [x] Owner approved syncing the existing Render Blueprint to `main`; the sync deployed the named commit above.
- [x] The existing service remains on the Free plan in Singapore; automatic service deploys are off.
- [ ] The public `GET /health` response must show `status: ok`, `mode: synthetic_demo`, and `build.commit` equal to `6d68431b3182881d80ed85ea2881d99289635173`. Render logs alone are not sufficient evidence of the JSON body.
- [ ] Tester confirms the UI says synthetic data only. Never enter real taxpayer names, numbers, identifiers or documents in the hosted demo.

## 2. Automated public-host checks

A manual GitHub Actions workflow is available at **Actions → hosted-acceptance → Run workflow**. Use the deployed commit SHA as the `expected_commit` input. The workflow first checks the live `/health` build identity, then runs:

```bash
python scripts/hosted_acceptance.py \
  --base https://dragdata-demo-5b2y.onrender.com \
  --expect-commit 6d68431b3182881d80ed85ea2881d99289635173
```

The script verifies the exact deployed build, security headers, page CSP, body-size limit, JSON error shape, synthetic calculation, missing-evidence blocking, synthetic-only request rejection, as-of boundary and tax-year comparison. It does not send real data. Do not run a rate-limit burst against the public service.

The same workflow then runs the Chromium UI suite:

```bash
python scripts/ui_acceptance.py \
  --base https://dragdata-demo-5b2y.onrender.com \
  --shots /tmp/hosted-ui
```

It exercises desktop and mobile layouts, line selection, keyboard navigation, comparison, as-of errors, simulated API failures, loading and missing-evidence states, and the page Content-Security-Policy. Its D3 CDN request is deliberately blocked by the harness; the full graph is not covered.

## 3. Manual browser checks

Record browser, OS, device, tester, timestamp and the commit shown by `/health`.

- Desktop: current Chrome, Firefox and Safari (or Edge), 1366×900 or larger.
- Mobile: iOS Safari and Android Chrome on real devices where possible, otherwise 390×844 emulation.
- Screen reader: VoiceOver or NVDA; verify selected line and `COMPUTED`/`BLOCKED` status are announced.
- 200% browser zoom; content must reflow without overlap or clipped controls.
- Open **Full knowledge graph**; verify D3 loads, pans/zooms and node focus/keyboard activation opens metadata. This is not covered by the automated UI script.
- Compare 2024/2025 and verify line numbers update by tax year.
- Simulate a slow network and confirm no stale values are shown.

## 4. Evidence and completion

Save the manual workflow run URL and its JSON output, the expected/deployed SHA, sanitized browser screenshots and pass/fail notes for each manual step. Screenshots must be checked for personal data before sharing.

Public-host acceptance is complete only when all automated HTTP/UI checks and the manual steps above pass on the same deployed commit. A local CI container pass, Render's service-live message, or a `200` line in service logs is not enough.

## 5. Out of scope

Load or penetration testing, real taxpayer data, Foundry tenant deployment, and production security approval.

# Reviewer UI acceptance — 14 December 2026

Run locally against the `fix/ui-lineage-panel-a11y-2026-12-14` branch with headless Chromium 1243 (`scripts/ui_acceptance.py`), using synthetic data only. The D3 CDN was blocked, so the secondary full-graph view was not exercised.

| Check | Desktop 1366×900 | Mobile 390×844 | `main` d12a92f |
|---|---|---|---|
| Selected line renders its upstream path | pass | pass | **fail**: "Lineage unavailable: Cannot read properties of null (reading 'arcs')" |
| Lines listed in form order | pass | pass | **fail**: arbitrary order |
| Listbox options expose `aria-selected` | pass | pass | **fail**: `aria-pressed` on `role=option` |
| Technical JSON collapsed by default | pass | pass | pass |
| Status has a text cue, not only colour | pass | pass | pass |
| No horizontal overflow | pass | pass | pass |
| Tax-year switch relabels lines (2024: 7, 11, 12, 13) | pass | pass | pass |
| "As known on" before recorded knowledge shows an error, not zero | pass | pass | pass |
| Visible keyboard focus outline | pass | n/a | pass |

Files: `before-fix-desktop-line9.png` (main), `desktop-top.png`, `mobile-top.png`, `mobile-line15.png`.

**Hosted deployment not accepted.** https://dragdata-demo-5b2y.onrender.com serves branch `deploy/render-free-demo` (0b38fa9, 33 commits behind `main` on 14 December 2026). It still shows the old package-map-first UI. Updating it redeploys the owner's Render service, which needs the owner's approval. Not tested: screen readers, real mobile devices, and a full WCAG audit.

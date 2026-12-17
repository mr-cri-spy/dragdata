# DataGram web UI acceptance

How the web app was verified, what passed, and what was not verified.

## How to run it

```bash
# 1. Synthetic demo files (not in git)
python scripts/make_datagram_demo_data.py            # writes examples/datagram/{batch1,batch2,banking}

# 2. Build the app into src/dragdata/static/app
cd frontend && npm ci && npm run build && cd ..      # runs tsc --noEmit, then vite build

# 3. Start a local server (SQLite + local object store, development only)
DATAGRAM_ENABLED=true DATABASE_URL=sqlite:////tmp/dg-ui.db DATAGRAM_LOCAL_STORAGE_DIR=/tmp/dg-obj \
DATAGRAM_COOKIE_SECURE=false DATAGRAM_BOOTSTRAP_EMAIL=admin@example.com \
DATAGRAM_BOOTSTRAP_PASSWORD='<10+ chars>' DRAGDATA_RATE_LIMIT_PER_MINUTE=0 \
PYTHONPATH=src uvicorn dragdata.api:app --port 8765

# 4. Run the browser acceptance (Playwright, Chromium)
cd frontend
BASE_URL=http://127.0.0.1:8765 DG_EMAIL=admin@example.com DG_PASSWORD='<same>' \
SHOTS=../docs/evidence/datagram-ui node e2e/acceptance.mjs
```

`e2e/acceptance.mjs` exits non-zero if any check fails. Without `SHOTS` it takes no
screenshots. Each run creates a new workspace, so it can be pointed at a shared environment,
but it does upload the synthetic files there and saves then removes a placeholder Pip key.

## What the script does and asserts

It drives the real UI (no mocked API), using the CSP the server sends
(`script-src 'self'`, `connect-src 'self'`, `font-src 'self' data:`).

| # | Check | Result on 2026-12-17 |
|---|---|---|
| 1 | Wrong password shows an error; correct password signs in | pass |
| 2 | New workspace from the Workspaces screen opens on Uploads | pass |
| 3 | The 4 batch 1 files, picked together, upload (SHA-256 in browser, PUT to presigned URL, finalize) and all reach COMPLETED; live rail updates over SSE | pass |
| 4 | The 3 batch 2 files, added afterwards, all complete | pass |
| 5 | Re-uploading identical bytes is shown as DUPLICATE without reprocessing | pass |
| 6 | Objects created (151 objects, 192 links, 7 types; checked through the API from the page) | pass |
| 7 | A duplicate review ("Acme Corporation / Acme Corp.") and a conflict review ("Conflicting city for Bluefin Logistics") are open | pass |
| 8 | Each of 11 screens renders with no error box | pass |
| 9 | Overview object count equals the API and survives a reload | pass |
| 10 | Dataset explorer row search filters rows; profiles and mappings tabs open | pass |
| 11 | Entity page shows per-property source chips and lists links | pass |
| 12 | Lineage shows evidence chains | pass |
| 13 | Graph search focuses an object, inspector opens, Expand adds neighbours | pass |
| 14 | Ask "orders for Acme Corporation" returns the 4 orders with sources | pass |
| 15 | Conflict resolved from the review queue (radio + "Use this value"), no longer open | pass |
| 16 | Pip is present, opens, and answers in guide mode | pass |
| 17 | Sample-pack download links are offered on Uploads (3 packs) | pass |
| 18 | Pip key: placeholder `sk-ant-…` saved, field cleared, only "Saved, ends with …" shown; then removed | pass |
| 19 | At 390 px the nav collapses to a drawer and opens; no horizontal page overflow | pass |
| 20 | Sign out returns to the sign-in screen | pass |
| 21 | No CSP violations and no JavaScript errors in the console for the whole run | pass |

Final run: **38/38 checks passed** (`npx tsc --noEmit` clean, `npm run build` clean).

## Screenshots

`docs/evidence/datagram-ui/` (PNG, device scale 1), produced by the run above:

- Light, 1440×900: login, empty uploads, batch 1 in progress, uploads complete with an expanded
  timeline (full page), every screen (`10-*`), dataset explorer/profiles/mappings, entity,
  lineage, graph focused, search and ask, review queue, Pip panel, Pip key settings.
- Dark, 1440×900: overview, uploads, graph, reviews, ontology, entity.
- 390×844, light and dark: overview, uploads, graph, reviews, plus the open navigation drawer.

The screenshots were reviewed by eye and the design was iterated on what they showed (Pip's
tip bubble now steps aside after 14 s and only opens by itself for new tips, never by itself
on phones except the first greeting; toasts moved to bottom centre so they never cover Pip;
graph canvas height fixed so the legend is visible; lineage steps no longer stretch to the
tallest rationale; the live indicator collapses to a dot on phones).

## Not verified

- **S3/R2 presigned uploads.** Only the local development store (`/api/dg/local-store/…`,
  same origin) was exercised. The code sends the presigned headers and no cookies, which is
  what S3 needs, but a real bucket (and its CORS rule) was not tested.
- **Polling fallback.** The SSE stream worked throughout; the fallback to `/events?after=` after
  three stream errors was not forced in a test.
- **Upload cancel mid-transfer, retry after failure, reprocess, file delete, merge from the
  entity page, undo merge, create link, edit property, shortest path, as-of filter, graph
  export, CSV export, domain pack import, account creation, member add/remove, workspace
  deletion, Ontology approve/reject/rename/title property, mapping rename, legend type toggles,
  layout switcher, column picker, sort headers, pagination.** Wired to the real endpoints and
  type-checked, but not exercised by the script or checked by hand. (The theme toggle is
  exercised: the dark screenshots are taken after clicking it.)
- **Pip in Claude mode.** No real Anthropic key was used, so the Claude reply path, the share
  checkbox and the 429/502 messages were not seen live.
- **Other browsers.** Chromium only. No Safari/Firefox, no screen reader pass, no automated
  contrast audit.
- **Large data.** Tested with the synthetic packs (about 150 objects); the graph is capped by
  the API at 600 nodes per view.

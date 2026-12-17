# DataGram design system

The DataGram web app (`frontend/`, served at `/app/`) is a working tool for people who turn
files into a knowledge graph and need to trust it. The design serves one idea: **every value
can show where it came from.** Everything below follows from that.

## Direction

- **Subject:** a data-intelligence workspace. Files go in; profiled datasets, an ontology and a
  provenance-backed graph come out.
- **Signature elements:**
  1. The **pipeline rail**: an 11-segment track under every file (Upload, Stored, Queued,
     Extract, Profile, Schema, Map, Resolve, Graph, Validate, Done). Teal segments are done,
     the blue one is the live stage (a slow sweep), red is failed, amber is "needs review".
  2. The **source chip**: a small teal chip with a file glyph, `customers.csv, line 5`, attached
     to property values, conflict options, Ask results and document passages. Teal is reserved
     for provenance so it always means "this came from a file".
  3. The **graph canvas** on a quiet dot grid, with node colours shared with every type chip.
  4. **Pip**, the companion: a hand-drawn round slate bird with a teal wing and amber beak
     (inline SVG, CSS only). It breathes slowly, blinks, hops and flaps once when it has a new
     tip, tilts its head on hover. It is not a chat bubble icon.
- **Avoided on purpose:** gradients, glass cards, rows of identical stat cards (the overview
  metrics are one bordered band divided by hairlines), all-caps eyebrow labels, arrows on
  buttons, decorative animation, cream/serif "editorial" styling, pure black.

## Tokens

All tokens are CSS custom properties in `frontend/src/styles.css`. Light is the default unless
the OS prefers dark; the toggle is stored in `localStorage` (`datagram.theme`).

| Role | Light ("Survey") | Dark ("Graphite") | Use |
|---|---|---|---|
| `--bg` | `#eef1f5` | `#0f141b` | Page |
| `--surface` | `#ffffff` | `#151c25` | Panels |
| `--surface-2` | `#f6f8fb` | `#19212c` | Table heads, canvas |
| `--line` / `--line-strong` | `#d5dbe4` / `#b9c2cf` | `#263141` / `#344256` | Hairlines, control borders |
| `--text` / `-2` / `-3` | `#16202d` / `#4a5668` / `#6f7b8d` | `#e3e8ef` / `#a9b4c4` / `#7d8a9d` | Body, secondary, faint |
| `--accent` | `#2456d3` | `#6b98f2` | Actions, selection, live stage |
| `--prov` | `#0b7f75` | `#3fc1b4` | Provenance only (source chips, completed stages) |
| `--ok` / `--warn` / `--bad` | `#1f8a5b` / `#a66a00` / `#c2364b` | `#46b884` / `#e0a640` / `#ef6b7f` | Status |
| `--rail` | `#16202d` | `#0b1016` | Navigation rail (dark in both themes) |

Each status colour has a `-soft` background for badges. Object-type colours come from a fixed
10-hue palette hashed from the type name (`typeColor` in `format.ts`), so `Customer` is the same
colour in the legend, the graph, tables and chips.

**Type.** IBM Plex Sans (400/500/600) for the interface; IBM Plex Mono only for real
identifiers, hashes, column names, transforms and raw values, never for labels. Both are
self-hosted through `@fontsource` (CSP `font-src 'self'`). Scale: 12 / 13 / 14 / 16 / 20 / 26 px;
tabular numerals everywhere.

**Space and shape.** 4 px grid. Radius 4 px for controls, 8 px for panels, full for pills.
1 px borders; the only shadows are on popovers, the Pip panel, modals and toasts.

## Layout

- Left rail (232 px): brand, workspace switcher, three groups (workspace, knowledge, system),
  review and running-job counts, user and sign-out. Below 860 px it becomes an off-canvas
  drawer opened from the top bar's menu button.
- Top bar: global search (goes to Search), the live-updates indicator (stream, polling or
  offline), theme toggle.
- Content max width 1480 px. Dense tables with sticky heads and hairline rows; `main + side`
  grids collapse to one column below 1100 px.

## Components (in `src/components/ui.tsx`)

`StatusPill` (pipeline and review states, live dot for active ones), `Badge`, `TypeChip`,
`SourceChip` (+ `describeLocation` for sheet/row/page/line/paragraph), `PipelineRail`, `Tabs`
(ARIA tabs), `Modal` (focus moves in, Escape closes, focus returns), toasts, `Empty`, `Loading`
(skeleton), `ErrorBox` (with retry), `Async` wrapper, `useApi` and `useAction` hooks.

## Graph library choice

**Cytoscape.js 3.35 (MIT)**. Chosen over D3 and Sigma because it ships, in one dependency,
everything the graph screen needs: compound styling by data (`mapData` for degree-sized
nodes), selectors for highlighting a path and dimming the rest, several built-in layouts
(cose force, concentric, breadthfirst, circle, grid), incremental `add` for double-click
expansion, panning/zooming and event handling. D3 would mean writing the force layout
wiring, hit-testing, zoom and selection ourselves; Sigma (WebGL) scales further but needs
graphology and extra layout packages and is harder to style per element. At the API's
600-node cap Cytoscape's canvas renderer is fast enough. It is loaded as a separate chunk.
It needs no `eval` and works under `script-src 'self'`.

## Motion and accessibility

- Motion: the live rail sweep, the live-dot pulse, skeleton shimmer and Pip. All animation and
  transitions are switched off under `prefers-reduced-motion: reduce`, and graph focus
  animation runs with zero duration.
- Every icon-only button has an `aria-label`; tabs use `role="tablist"`/`aria-selected`;
  progress bars expose `role="progressbar"` values; the live indicator and toasts are
  `aria-live`; focus rings are a 2 px accent outline (`:focus-visible`).
- Contrast: text tokens meet WCAG AA on their surfaces in both themes (checked by eye
  against the token values, not with an automated contrast tool).
- Responsive to 390 px: rail becomes a drawer, toolbars wrap, tables scroll inside their
  panel, the page itself never scrolls sideways (asserted in the acceptance run).

## Security-relevant UI rules

- The session is an HttpOnly cookie; no token or key is ever readable by JavaScript.
- Every POST/PUT/PATCH/DELETE sends `X-DataGram-Client: web` with `credentials: same-origin`;
  any 401 returns to the sign-in screen.
- Uploads go straight to the presigned URL with `XMLHttpRequest` (no cookies sent cross-origin).
- Pip's Claude key is a password field that is cleared after saving; afterwards only
  "Saved, ends with …XXXX" is shown. "Share workspace summary with Claude" is off by default and
  appears only when Pip is in Claude mode. Ask labels AI as unconfigured, off for the workspace,
  or allowed with the provider named.
- Workspace deletion requires typing the workspace name.

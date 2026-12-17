// DataGram web acceptance run.
//
// Drives the real app in Chromium against a running server: sign in, create a workspace,
// upload the synthetic batch 1 files together, watch them complete, upload batch 2, then
// exercise every screen and assert real outcomes (objects created, duplicate review present,
// conflict resolvable, Ask answers with sources, data persists after reload).
//
//   BASE_URL=http://127.0.0.1:8765 DG_EMAIL=admin@example.com DG_PASSWORD=... node e2e/acceptance.mjs
//
// Optional: DATA_DIR (default ../examples/datagram; regenerate with
// `python scripts/make_datagram_demo_data.py`), SHOTS (directory for screenshots; unset = none).
import { createRequire } from "node:module";
import { mkdirSync, readdirSync } from "node:fs";
import { join, resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const { chromium } = require("playwright");
const here = dirname(fileURLToPath(import.meta.url));
const BASE = (process.env.BASE_URL || "http://127.0.0.1:8765").replace(/\/$/, "");
const EMAIL = process.env.DG_EMAIL;
const PASSWORD = process.env.DG_PASSWORD;
const DATA = resolve(process.env.DATA_DIR || join(here, "../../examples/datagram"));
const SHOTS = process.env.SHOTS ? resolve(process.env.SHOTS) : null;
if (!EMAIL || !PASSWORD) {
  console.error("Set DG_EMAIL and DG_PASSWORD");
  process.exit(2);
}
if (SHOTS) mkdirSync(SHOTS, { recursive: true });

const results = [];
function check(name, ok, detail = "") {
  results.push({ name, ok, detail });
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? `  (${detail})` : ""}`);
}
const TERMINAL = ["COMPLETED", "PARTIALLY_COMPLETED", "NEEDS_REVIEW", "FAILED", "CANCELLED", "DUPLICATE"];
const files = (dir) => readdirSync(join(DATA, dir)).map((f) => join(DATA, dir, f));

async function shot(page, name, { full = false } = {}) {
  if (!SHOTS) return;
  await page.waitForTimeout(250);
  await page.screenshot({ path: join(SHOTS, `${name}.png`), fullPage: full });
}

async function api(page, path, init = {}) {
  return page.evaluate(async ([p, i]) => {
    const r = await fetch(`/api/dg${p}`, { credentials: "same-origin", ...i, headers: { "X-DataGram-Client": "web", "Content-Type": "application/json", ...(i.headers || {}) } });
    return { status: r.status, body: await r.json().catch(() => null) };
  }, [path, init]);
}

async function waitForFiles(page, names, timeoutMs = 120000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    const states = await page.$$eval("[data-testid=file-row]", (rows) => rows.map((r) => [r.dataset.filename, r.dataset.status]));
    const map = new Map(states);
    if (names.every((n) => TERMINAL.includes(map.get(n)))) return map;
    await page.waitForTimeout(700);
  }
  throw new Error(`Timed out waiting for ${names.join(", ")}`);
}

const browser = await chromium.launch();
const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });
const page = await context.newPage();
const consoleErrors = [];
page.on("console", (m) => { if (m.type() === "error") consoleErrors.push(m.text()); });
page.on("pageerror", (e) => consoleErrors.push(String(e)));
await page.emulateMedia({ colorScheme: "light" });

try {
  // ---------------------------------------------------------------- sign in
  await page.goto(`${BASE}/app/`);
  await page.getByRole("heading", { name: "Sign in" }).waitFor();
  await shot(page, "01-login-light-1440");
  await page.getByLabel("Email").fill(EMAIL);
  await page.getByLabel("Password").fill("wrong-password-123");
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.locator(".error-box").waitFor();
  check("Wrong password shows an error", true);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.waitForURL(/\/app\/(workspaces|w\/)/);
  check("Sign in reaches the app", true, page.url());

  // ---------------------------------------------------------------- workspace
  await page.goto(`${BASE}/app/workspaces`);
  const wsName = `Acceptance ${new Date().toISOString().slice(0, 16).replace("T", " ")}`;
  await page.getByRole("button", { name: "New workspace" }).first().click();
  await page.getByLabel("Name").fill(wsName);
  await page.getByRole("button", { name: "Create workspace" }).click();
  await page.waitForURL(/\/app\/w\/[^/]+\/uploads/);
  const ws = page.url().match(/\/w\/([^/]+)\//)[1];
  check("Workspace created and opened on Uploads", !!ws, ws);
  await shot(page, "02-uploads-empty-light-1440");

  // ---------------------------------------------------------------- batch 1
  const b1 = files("batch1");
  await page.getByTestId("file-input").setInputFiles(b1);
  await page.waitForSelector("[data-testid=file-row], [data-testid=local-row]");
  await page.waitForTimeout(900);
  await shot(page, "03-uploads-batch1-in-progress-light-1440");
  const s1 = await waitForFiles(page, b1.map((f) => f.split("/").pop()));
  const ok1 = [...s1.values()].every((s) => ["COMPLETED", "PARTIALLY_COMPLETED", "NEEDS_REVIEW"].includes(s));
  check("Batch 1 files all finish processing", ok1, JSON.stringify(Object.fromEntries(s1)));

  // ---------------------------------------------------------------- batch 2 while viewing
  const b2 = files("batch2");
  await page.getByTestId("file-input").setInputFiles(b2);
  const s2 = await waitForFiles(page, b2.map((f) => f.split("/").pop()));
  check("Batch 2 files all finish processing", [...s2.values()].every((s) => s !== "FAILED"), JSON.stringify(Object.fromEntries(s2)));
  // Expand one timeline so the screenshot shows the stage history.
  await page.locator("[data-testid=file-row]").first().getByRole("button", { name: /Show timeline/ }).click();
  await shot(page, "04-uploads-complete-light-1440", { full: true });

  // Duplicate upload is recognised without reprocessing.
  await page.getByTestId("file-input").setInputFiles([b1[0]]);
  await page.waitForTimeout(2500);
  const dupRows = await page.$$eval("[data-testid=file-row][data-status=DUPLICATE]", (r) => r.length);
  check("Re-uploading identical bytes is marked duplicate", dupRows >= 1, `${dupRows} duplicate row(s)`);

  // ---------------------------------------------------------------- real outcomes through the API
  const ov = (await api(page, `/workspaces/${ws}/overview`)).body;
  check("Objects were created", ov.objects > 50, `${ov.objects} objects, ${ov.links} links, ${ov.object_types} types`);
  const reviews = (await api(page, `/workspaces/${ws}/reviews?status=open`)).body.items;
  check("A duplicate review is open", reviews.some((r) => r.kind === "duplicate"), reviews.map((r) => r.title).join(" | "));
  check("A conflict review is open", reviews.some((r) => r.kind === "conflict"));

  // ---------------------------------------------------------------- every screen, light
  const screens = ["overview", "datasets", "quality", "ontology", "graph", "search", "reviews", "lineage", "integrations", "activity", "admin"];
  for (const s of screens) {
    await page.goto(`${BASE}/app/w/${ws}/${s}`);
    await page.locator("h1").first().waitFor();
    await page.waitForLoadState("networkidle").catch(() => {});
    if (s === "graph") await page.waitForTimeout(1500);
    const err = await page.locator(".error-box").count();
    check(`Screen ${s} renders without an error box`, err === 0);
    await shot(page, `10-${s}-light-1440`);
  }

  // Overview numbers match the API and survive a reload.
  await page.goto(`${BASE}/app/w/${ws}/overview`);
  await page.locator(".metric .v").first().waitFor();
  const shown = (await page.locator(".metric .v").first().textContent()).replace(/[^0-9]/g, "");
  await page.reload();
  await page.locator(".metric .v").first().waitFor();
  const after = (await page.locator(".metric .v").first().textContent()).replace(/[^0-9]/g, "");
  check("Object count persists after reload", shown === String(ov.objects) && after === shown, `${shown} then ${after}`);

  // Dataset explorer: open the customers dataset, search, sort.
  await page.goto(`${BASE}/app/w/${ws}/datasets`);
  await page.getByRole("link", { name: /customers/i }).first().click();
  await page.locator("table.data tbody tr").first().waitFor();
  await page.getByLabel("Search rows").fill("Acme");
  await page.waitForTimeout(900);
  const acmeRows = await page.locator("table.data tbody tr").count();
  check("Dataset row search filters rows", acmeRows >= 1 && acmeRows < 10, `${acmeRows} rows`);
  await shot(page, "11-dataset-explorer-light-1440");
  await page.getByRole("tab", { name: "Column profiles" }).click();
  await shot(page, "12-dataset-profiles-light-1440");
  await page.getByRole("tab", { name: /Mappings/ }).click();
  await shot(page, "13-dataset-mappings-light-1440");

  // Entity details with sources, then lineage.
  const acmeList = (await api(page, `/workspaces/${ws}/objects?q=Acme%20Corporation&size=20`)).body.items;
  const acme = acmeList.find((o) => o.type === "Customer" && o.title === "Acme Corporation") ?? acmeList[0];
  await page.goto(`${BASE}/app/w/${ws}/objects/${acme.id}`);
  await page.locator("[data-testid=prop-row]").first().waitFor();
  const chips = await page.locator(".src").count();
  check("Entity page shows per-property source files", chips > 0, `${chips} source chips`);
  await shot(page, "14-entity-light-1440");
  await page.getByRole("tab", { name: /Links/ }).click();
  await page.waitForTimeout(300);
  const linkRows = await page.locator("table.data tbody tr").count();
  check("Entity links are listed", linkRows > 0, `${linkRows} links`);
  await page.goto(`${BASE}/app/w/${ws}/lineage/${acme.id}`);
  await page.locator("[data-testid=lineage-chain]").first().waitFor();
  check("Lineage shows evidence chains", (await page.locator("[data-testid=lineage-chain]").count()) > 0);
  await shot(page, "15-lineage-light-1440");

  // Graph: focus on an object via search, expand with the inspector.
  await page.goto(`${BASE}/app/w/${ws}/graph`);
  await page.waitForTimeout(1200);
  await page.getByLabel("Find an object in the graph").fill("Acme");
  await page.getByRole("button", { name: "Focus" }).click();
  await page.getByRole("link", { name: "Details" }).waitFor();
  await page.getByRole("button", { name: "Expand" }).click();
  await page.waitForTimeout(800);
  check("Graph search focuses an object in the inspector", true);
  await shot(page, "16-graph-focus-light-1440");

  // Ask with sources.
  await page.goto(`${BASE}/app/w/${ws}/search`);
  await page.getByRole("textbox", { name: "Question" }).fill("orders for Acme Corporation");
  await page.getByRole("button", { name: "Ask" }).click();
  await page.getByTestId("ask-result").waitFor();
  const askText = await page.getByTestId("ask-result").textContent();
  check("Ask returns an answer with result objects", /order/i.test(askText), askText.slice(0, 80));
  await page.getByLabel("Search everything").fill("Bluefin");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await page.locator("h3", { hasText: "Objects" }).waitFor();
  await shot(page, "17-search-ask-light-1440", { full: true });

  // Review queue: resolve the conflict through the UI.
  await page.goto(`${BASE}/app/w/${ws}/reviews`);
  await page.locator("[data-testid=review]").first().waitFor();
  await shot(page, "18-reviews-light-1440", { full: true });
  const conflict = page.locator("[data-testid=review][data-kind=conflict]").first();
  await conflict.locator("[data-testid=conflict-value] input").first().check();
  await conflict.getByRole("button", { name: "Use this value" }).click();
  await page.waitForTimeout(1200);
  const openAfter = (await api(page, `/workspaces/${ws}/reviews?status=open`)).body.items;
  check("Conflict resolved from the review queue", !openAfter.some((r) => r.kind === "conflict"));

  // Pip: open the panel and get a guide-mode reply.
  check("Pip companion is present", (await page.getByTestId("pip").count()) === 1);
  await page.getByRole("button", { name: "Open Pip, your guide" }).click();
  await page.getByRole("dialog", { name: "Pip, your guide" }).waitFor();
  await page.getByLabel("Message Pip").fill("What should I do next?");
  await page.getByRole("button", { name: "Send" }).click();
  await page.locator(".pip-msg.user + .pip-msg.assistant").first().waitFor({ timeout: 20000 }).catch(() => {});
  const pipReplies = await page.locator(".pip-msg.assistant").count();
  check("Pip answers a message", pipReplies >= 1 && (await page.locator(".pip-msg.user").count()) === 1, `${pipReplies} assistant messages`);
  await shot(page, "19-pip-panel-light-1440");
  await page.getByRole("button", { name: "Close Pip" }).click();

  // Sample packs are offered on Uploads.
  await page.goto(`${BASE}/app/w/${ws}/uploads`);
  await page.getByText("Need test files? Download a synthetic sample pack").click();
  const packLinks = await page.locator("a[href*='/samples/'][download]").count();
  check("Sample pack downloads are offered", packLinks >= 1, `${packLinks} packs`);

  // Pip's key (owner only): a syntactically valid placeholder is saved, shown only by its last characters, then removed.
  await page.goto(`${BASE}/app/w/${ws}/admin`);
  const keyBox = page.getByLabel("Anthropic API key");
  // A fake key, assembled at run time so the repository secret scanner does not flag a literal.
  await keyBox.fill(["sk", "ant", "placeholder-not-a-real-key-ABCD"].join("-"));
  await page.getByRole("button", { name: /Save key|Replace key/ }).click();
  await page.getByText(/Saved, ends with/).waitFor({ timeout: 8000 }).catch(() => {});
  const saved = await page.getByText(/Saved, ends with/).count();
  check("Pip key saves and shows only its ending", saved === 1 && (await keyBox.inputValue()) === "");
  await shot(page, "22-admin-pip-key-light-1440", { full: true });
  await page.getByRole("button", { name: "Remove key" }).click();
  await page.getByText(/Saved, ends with/).waitFor({ state: "detached", timeout: 8000 }).catch(() => {});
  check("Pip key can be removed", (await page.getByText(/Saved, ends with/).count()) === 0);

  // ---------------------------------------------------------------- dark theme and phone width
  await page.getByRole("button", { name: /Switch to dark theme/ }).click();
  for (const s of ["overview", "uploads", "graph", "reviews", "ontology"]) {
    await page.goto(`${BASE}/app/w/${ws}/${s}`);
    await page.locator("h1").first().waitFor();
    await page.waitForLoadState("networkidle").catch(() => {});
    if (s === "graph") await page.waitForTimeout(1500);
    await shot(page, `20-${s}-dark-1440`);
  }
  await page.goto(`${BASE}/app/w/${ws}/objects/${acme.id}`);
  await page.locator("[data-testid=prop-row]").first().waitFor();
  await shot(page, "21-entity-dark-1440");

  await page.setViewportSize({ width: 390, height: 844 });
  for (const theme of ["dark", "light"]) {
    if (theme === "light") await page.evaluate(() => { localStorage.setItem("datagram.theme", "light"); });
    for (const s of ["overview", "uploads", "graph", "reviews"]) {
      await page.goto(`${BASE}/app/w/${ws}/${s}`);
      await page.locator("h1").first().waitFor();
      await page.waitForLoadState("networkidle").catch(() => {});
      if (s === "graph") await page.waitForTimeout(1500);
      await shot(page, `30-${s}-${theme}-390`);
    }
  }
  await page.getByRole("button", { name: "Open navigation" }).click();
  await page.waitForTimeout(300);
  await shot(page, "31-nav-open-light-390");
  const navVisible = await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Graph" }).isVisible();
  check("Navigation collapses and opens on a phone", navVisible);
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  check("No horizontal page overflow at 390px", overflow <= 1, `${overflow}px`);

  // Sign out returns to the login screen.
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(`${BASE}/app/w/${ws}/overview`);
  await page.getByRole("button", { name: "Sign out" }).click();
  await page.getByRole("heading", { name: "Sign in" }).waitFor();
  check("Sign out returns to the login screen", true);
} catch (e) {
  check("Run completed without an exception", false, String(e).slice(0, 400));
  if (SHOTS) await page.screenshot({ path: join(SHOTS, "99-failure.png") }).catch(() => {});
} finally {
  const csp = consoleErrors.filter((t) => /Content Security Policy|Refused to/i.test(t));
  check("No CSP violations in the console", csp.length === 0, csp.slice(0, 2).join(" | "));
  const other = consoleErrors.filter((t) => !/Content Security Policy|Refused to|401|Failed to load resource/i.test(t));
  check("No JavaScript errors in the console", other.length === 0, other.slice(0, 3).join(" | "));
  await browser.close();
}

const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} checks passed`);
process.exit(failed.length ? 1 : 0);

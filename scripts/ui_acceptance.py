"""Browser acceptance check for the reviewer UI (desktop and mobile viewports).

Needs Playwright and a Chromium build. CI runs it in the `ui` job; locally:

    uvicorn dragdata.api:app --port 8790
    python scripts/ui_acceptance.py --base http://127.0.0.1:8790 --shots /tmp/ui

Exits non-zero if any check fails. The D3 CDN is blocked so the check covers the
offline line explorer, not the secondary full-graph view. Error, loading and
missing-evidence states are produced by intercepting the calculation request.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from playwright.sync_api import Page, sync_playwright

VIEWPORTS = {"desktop": {"width": 1366, "height": 900}, "mobile": {"width": 390, "height": 844}}
CALC = "**/v2/calculate/synthetic*"
WAIT = 15000


def _open(browser, base: str, name: str, route=None) -> Page:
    mobile = name == "mobile"
    # bypass_csp lets the harness's string waits run; _csp() checks the pages with the policy enforced.
    page = browser.new_context(viewport=VIEWPORTS[name], is_mobile=mobile, has_touch=mobile,
                               bypass_csp=True).new_page()
    page.route("**/cdn.jsdelivr.net/**", lambda r: r.abort())
    if route:
        page.route(CALC, route)
    page.goto(base)
    return page


def _settled(page: Page) -> None:
    """Wait until the line list and the selected line's path have finished loading."""
    page.wait_for_function("!document.getElementById('workspace').hasAttribute('aria-busy')", timeout=WAIT)
    page.wait_for_function("!document.getElementById('chain').hasAttribute('aria-busy')", timeout=WAIT)


def _select_line(page: Page, number: str) -> None:
    page.locator(".line-item", has=page.locator(".line-no", has_text=number)).first.click()
    _settled(page)


def _core(page: Page, name: str, shots: str | None) -> dict:
    r: dict = {}
    page.wait_for_selector(".line-item", timeout=WAIT)
    _settled(page)
    numbers = page.locator(".line-no").all_inner_texts()
    r["lines_in_form_order"] = numbers == sorted(
        numbers, key=lambda s: (int("".join(c for c in s if c.isdigit()) or 999), s))
    r["default_selection_is_agi"] = "Adjusted gross income" in page.locator("#line-title").inner_text()
    _select_line(page, "15")
    chain = page.locator("#chain").inner_text()
    r["selected_line_path_renders"] = "Lineage unavailable" not in chain and "Taxable income" in chain
    r["path_has_several_hops"] = page.locator("#chain .hop").count() > 3
    r["technical_details_collapsed"] = page.locator("details.details").get_attribute("open") is None
    r["status_has_text_cue"] = page.locator("#status").inner_text() in {"COMPUTED", "BLOCKED"}
    r["irs_source_link_shown"] = (page.locator("#source").is_visible()
                                  and (page.locator("#source").get_attribute("href") or "").startswith("https://www.irs.gov/"))
    r["listbox_uses_aria_selected"] = page.evaluate(
        "[...document.querySelectorAll('[role=option]')].every(e=>e.hasAttribute('aria-selected'))")
    r["no_horizontal_overflow"] = page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    if shots:
        page.screenshot(path=os.path.join(shots, f"{name}-line15.png"), full_page=True)
    page.select_option("#compare-year", "2024")
    page.click("#compare")
    page.wait_for_function("document.getElementById('compare-result').innerText.length > 0", timeout=WAIT)
    r["year_comparison_renders"] = "Graph differences · 2025 vs 2024" in page.locator("#compare-result").inner_text()
    page.select_option("#year", "2024")
    page.click("#refresh")
    page.wait_for_function("[...document.querySelectorAll('.line-no')].some(e=>e.innerText==='11')", timeout=WAIT)
    _settled(page)
    r["year_switch_relabels_lines"] = "11" in page.locator(".line-no").all_inner_texts()
    page.fill("#asof", "2026-12-01")
    page.click("#refresh")
    page.wait_for_function("document.getElementById('count').innerText==='Unavailable'", timeout=WAIT)
    body = page.locator("body").inner_text()
    r["early_as_of_shows_error_not_zero"] = "recorded as of" in body and page.locator("#amount").inner_text() == "—"
    return r


def _keyboard(page: Page) -> dict:
    r: dict = {}
    page.wait_for_selector(".line-item", timeout=WAIT)
    _settled(page)
    r["single_tab_stop_in_listbox"] = page.locator(".line-item[tabindex='0']").count() == 1
    page.keyboard.press("Tab")
    r["focus_outline_visible"] = page.evaluate("getComputedStyle(document.activeElement).outlineStyle !== 'none'")
    page.focus(".line-item[tabindex='0']")
    first = page.evaluate("document.activeElement.querySelector('.line-no').innerText")
    page.keyboard.press("Home")
    home = page.evaluate("document.activeElement.querySelector('.line-no').innerText")
    page.keyboard.press("ArrowDown")
    down = page.evaluate("document.activeElement.querySelector('.line-no').innerText")
    numbers = page.locator(".line-no").all_inner_texts()
    r["arrow_keys_move_focus"] = home == numbers[0] and down == numbers[1] and bool(first)
    page.keyboard.press("End")
    r["end_moves_to_last_line"] = page.evaluate("document.activeElement.querySelector('.line-no').innerText") == numbers[-1]
    page.keyboard.press("Enter")
    _settled(page)
    r["enter_selects_and_keeps_focus"] = page.evaluate(
        "document.activeElement.classList.contains('line-item') && document.activeElement.getAttribute('aria-selected')==='true'")
    return r


def _states(browser, base: str, shots: str | None) -> dict:
    r: dict = {}

    def html_500(route):
        route.fulfill(status=500, content_type="text/plain", body="Internal Server Error")

    page = _open(browser, base, "desktop", html_500)
    page.wait_for_function("document.getElementById('count').innerText==='Unavailable'", timeout=WAIT)
    lines = page.locator("#lines").inner_text()
    r["non_json_error_is_readable"] = "HTTP 500" in lines and "Unexpected token" not in lines
    r["error_clears_panel"] = (page.locator("#amount").inner_text() == "—"
                               and page.locator("#pill").text_content() == "Unavailable")
    r["error_ends_loading_state"] = page.evaluate("!document.getElementById('workspace').hasAttribute('aria-busy')")
    if shots:
        page.screenshot(path=os.path.join(shots, "desktop-error-state.png"), full_page=True)
    page.context.close()

    def validation_422(route):
        route.fulfill(status=422, content_type="application/json",
                      body=json.dumps({"detail": [{"type": "x", "loc": ["query", "tax_year"], "msg": "Input should be 2024 or 2025"}]}))

    page = _open(browser, base, "desktop", validation_422)
    page.wait_for_function("document.getElementById('count').innerText==='Unavailable'", timeout=WAIT)
    lines = page.locator("#lines").inner_text()
    r["validation_list_error_is_readable"] = "Input should be 2024 or 2025" in lines and "[object Object]" not in lines
    page.context.close()

    held: list = []
    page = _open(browser, base, "desktop", held.append)  # hold the request so the loading state can be read
    page.wait_for_function("document.getElementById('workspace').getAttribute('aria-busy')==='true'", timeout=WAIT)
    while not held:
        page.wait_for_timeout(50)
    r["loading_state_is_announced"] = page.locator("#count").inner_text() == "Loading…"
    held[0].continue_()
    page.wait_for_selector(".line-item", timeout=WAIT)
    _settled(page)
    r["loading_state_clears"] = page.evaluate("!document.getElementById('workspace').hasAttribute('aria-busy')")
    page.context.close()

    def drop_evidence(route):
        route.continue_(url=route.request.url + "&drop=src:evidence:state-local-taxes")

    page = _open(browser, base, "desktop", drop_evidence)
    page.wait_for_selector(".line-item", timeout=WAIT)
    _settled(page)
    blocked = page.locator(".line-item", has=page.locator(".line-meta", has_text="Evidence required"))
    r["missing_evidence_lines_flagged"] = blocked.count() > 0
    if blocked.count():
        blocked.first.click()
        _settled(page)
        r["missing_evidence_not_shown_as_zero"] = (page.locator("#amount").inner_text() == "—"
                                                    and page.locator("#status").inner_text() == "BLOCKED"
                                                    and page.locator("#pill").text_content() == "Missing evidence")
        if shots:
            page.screenshot(path=os.path.join(shots, "desktop-missing-evidence.png"), full_page=True)
    page.context.close()
    return r


def _csp(browser, base: str) -> dict:
    """Both pages under their real Content-Security-Policy: they render, report no policy
    violations, and an injected inline script does not run."""
    r: dict = {}
    for path, ready in (("", ".line-item"), ("review-workspace", "#register tbody tr")):
        context = browser.new_context(viewport=VIEWPORTS["desktop"])
        page = context.new_page()
        page.route("**/cdn.jsdelivr.net/**", lambda route: route.abort())
        messages: list[str] = []
        page.on("console", lambda m: messages.append(m.text))
        response = page.goto(base.rstrip("/") + "/" + path)
        name = path or "home"
        r[f"{name}_has_policy"] = bool(response and "script-src" in response.headers.get("content-security-policy", ""))
        page.locator(ready).first.wait_for(timeout=WAIT)
        r[f"{name}_renders_without_violations"] = not [m for m in messages if "Content Security Policy" in m]
        page.evaluate("""() => { const s = document.createElement('script');
            s.textContent = 'window.__injected = true'; document.body.appendChild(s); }""")
        r[f"{name}_blocks_injected_script"] = page.evaluate("() => window.__injected === undefined")
        context.close()
    return r


def check(base: str, shots: str | None, executable: str | None) -> dict:
    results: dict = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=executable) if executable else p.chromium.launch()
        for name in VIEWPORTS:
            page = _open(browser, base, name)
            results[name] = _core(page, name, shots)
            page.context.close()
        page = _open(browser, base, "desktop")
        results["keyboard"] = _keyboard(page)
        page.context.close()
        results["states"] = _states(browser, base, shots)
        results["csp"] = _csp(browser, base)
        browser.close()
    return results


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8790/")
    ap.add_argument("--shots")
    ap.add_argument("--chromium", help="path to a Chromium executable")
    args = ap.parse_args()
    if args.shots:
        os.makedirs(args.shots, exist_ok=True)
    results = check(args.base, args.shots, args.chromium)
    print(json.dumps(results, indent=1))
    failed = [f"{v}:{k}" for v, r in results.items() for k, ok in r.items() if ok is not True]
    if failed:
        print("FAILED:", ", ".join(failed))
        return 1
    print("ALL UI CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())

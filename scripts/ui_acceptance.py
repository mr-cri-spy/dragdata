"""Browser acceptance check for the reviewer UI (desktop and mobile viewports).

Needs Playwright and a Chromium build; not part of CI. Start the API first:

    uvicorn dragdata.api:app --port 8790
    python scripts/ui_acceptance.py --base http://127.0.0.1:8790 --shots /tmp/ui

Exits non-zero if any check fails. The D3 CDN is blocked so the check covers
the offline line explorer, not the secondary full-graph view.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from playwright.sync_api import sync_playwright

VIEWPORTS = {"desktop": {"width": 1366, "height": 900}, "mobile": {"width": 390, "height": 844}}


def check(base: str, shots: str | None, executable: str | None) -> dict:
    results: dict = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=executable) if executable else p.chromium.launch()
        for name, viewport in VIEWPORTS.items():
            mobile = name == "mobile"
            page = browser.new_context(viewport=viewport, is_mobile=mobile, has_touch=mobile).new_page()
            page.route("**/cdn.jsdelivr.net/**", lambda route: route.abort())
            page.goto(base)
            page.wait_for_selector(".line-item", timeout=15000)
            r: dict = {}
            numbers = page.locator(".line-no").all_inner_texts()
            r["lines_in_form_order"] = numbers == sorted(
                numbers, key=lambda s: (int("".join(c for c in s if c.isdigit()) or 999), s))
            page.locator(".line-item", has=page.locator(".line-no", has_text="15")).first.click()
            page.wait_for_timeout(1200)
            chain = page.locator("#chain").inner_text()
            r["selected_line_path_renders"] = "Lineage unavailable" not in chain and "Taxable income" in chain
            r["path_hops"] = page.locator("#chain .hop").count()
            r["technical_details_collapsed"] = page.locator("details.details").get_attribute("open") is None
            r["status_has_text_cue"] = page.locator("#status").inner_text() in {"COMPUTED", "BLOCKED"}
            r["listbox_uses_aria_selected"] = page.evaluate(
                "[...document.querySelectorAll('[role=option]')].every(e=>e.hasAttribute('aria-selected'))")
            r["no_horizontal_overflow"] = page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            if shots:
                page.screenshot(path=os.path.join(shots, f"{name}-line15.png"), full_page=True)
            page.select_option("#year", "2024")
            page.click("#refresh")
            page.wait_for_timeout(1200)
            r["year_switch_relabels_lines"] = "11" in page.locator(".line-no").all_inner_texts()
            page.fill("#asof", "2026-12-01")
            page.click("#refresh")
            page.wait_for_timeout(1200)
            r["early_as_of_shows_error_not_zero"] = "recorded as of" in page.locator("body").inner_text()
            if not mobile:
                page.goto(base)
                page.wait_for_selector(".line-item")
                page.keyboard.press("Tab")
                r["focus_outline_visible"] = page.evaluate(
                    "getComputedStyle(document.activeElement).outlineStyle !== 'none'")
            results[name] = r
        browser.close()
    return results


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8790/")
    ap.add_argument("--shots")
    ap.add_argument("--chromium", help="path to a Chromium executable")
    args = ap.parse_args()
    results = check(args.base, args.shots, args.chromium)
    print(json.dumps(results, indent=1))
    failed = [f"{v}:{k}" for v, r in results.items() for k, ok in r.items() if ok is False]
    if failed:
        print("FAILED:", ", ".join(failed))
        return 1
    print("ALL UI CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())

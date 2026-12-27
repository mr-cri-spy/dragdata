"""The free TDS check in a real browser: it gets ready, then checks a company with the internet off, and sends nothing.

    python scripts/tds_check_acceptance.py --base http://127.0.0.1:8791 --shots /tmp/shots
"""
from __future__ import annotations

import argparse
import os
from datetime import date
from pathlib import Path

from playwright.sync_api import sync_playwright

from dragdata.datagram import tds


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--shots", type=Path, required=True)
    args = parser.parse_args()
    args.shots.mkdir(parents=True, exist_ok=True)
    _, statement, ledger = tds.sample(date.today())
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH"))
        context = browser.new_context(viewport={"width": 1280, "height": 900})
        page = context.new_page()
        asked: list[str] = []
        faults: list[str] = []
        context.on("request", lambda r: asked.append(f"{r.method} {r.url}"))
        page.on("console", lambda m: faults.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: faults.append(str(e)))
        page.goto(f"{args.base}/app/tds-check")
        page.get_by_text("Ready, also without internet").wait_for(timeout=120_000)
        assert all(a.startswith(f"GET {args.base}/") for a in asked), asked
        before = len(asked)

        context.set_offline(True)
        for kind, name, data in (("statement", "26as.txt", statement), ("books", "ledger.csv", ledger)):
            page.get_by_test_id(f"check-{kind}").set_input_files({"name": name, "mimeType": "text/plain", "buffer": data})
            page.get_by_role("button", name="Use this file").click()
            page.get_by_role("dialog").wait_for(state="detached")
        assert "₹1,55,000" in page.get_by_test_id("tds-totals").inner_text()
        page.get_by_role("button", name="Same customer").first.click()
        page.get_by_text("₹85,000").first.wait_for()
        page.get_by_role("button", name="Write letter").first.click()
        assert "TD-103" in page.get_by_label("Message").input_value()
        page.keyboard.press("Escape")
        with page.expect_download() as paper:
            page.get_by_role("button", name="Working paper").click()
        assert Path(paper.value.path()).read_bytes()[:2] == b"PK"
        page.get_by_role("button", name="Show the layout of ledger.csv").click()
        assert "Kaveri" not in page.get_by_label("Layout", exact=True).input_value()
        page.keyboard.press("Escape")
        # An amount beyond all numbers is told, and Escape closes one dialog at a time.
        page.get_by_test_id("check-books").set_input_files({"name": "odd.csv", "mimeType": "text/csv", "buffer": b"Date,Customer,TDS Amount\n2025-05-02,Asha,1e400\n2025-05-02,Bina,100\n"})
        page.get_by_role("button", name="Show the layout of this file").click()
        page.get_by_label("Layout", exact=True).wait_for()
        for left in (1, 0):
            page.keyboard.press("Escape")
            page.wait_for_function("n => document.querySelectorAll('[role=dialog]').length === n", arg=left)
        page.get_by_test_id("check-books").set_input_files({"name": "large.csv", "mimeType": "text/csv", "buffer": b"x" * (26 * 1024 * 1024)})
        page.get_by_text("larger than 25 MB").first.wait_for()
        page.screenshot(path=args.shots / "tds-check.png", full_page=True)
        assert len(asked) == before, asked[before:]
        assert not faults, faults

        context.set_offline(False)
        assert page.evaluate("fetch('/health').then(() => 'sent', () => 'blocked')") == "blocked"
        assert page.workers[0].evaluate("typeof fetch") == "undefined"
        browser.close()
    print("The free TDS check works offline and sends nothing")


if __name__ == "__main__":
    main()

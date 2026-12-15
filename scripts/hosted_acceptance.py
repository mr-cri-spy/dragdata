"""Hosted acceptance checks for a running DragData deployment.

Runs read-only HTTP checks against a base URL and prints a JSON report:

- build identity: ``/health`` reports ``build.commit`` (and it equals ``--expect-commit``);
- the HTTP hardening: security headers, the deny-all JSON policy, each page's
  Content-Security-Policy, and the request-body limit (a 70 KiB POST must get 413);
- API behaviour on synthetic data: JSON errors, a fully computed synthetic case,
  missing evidence that blocks with its root cause and never shows a value, the
  as-of boundary and the year comparison;
- optionally, ``--rate-limit-burst N``: N+1 quick requests must end in 429 with
  Retry-After. Off by default so the public demo is not flooded.

It uses only the standard library, so it runs from any machine with Python 3.11+:

    python scripts/hosted_acceptance.py --base https://dragdata-demo-5b2y.onrender.com \
        --expect-commit <approved commit SHA>

The browser checks (desktop, mobile, keyboard, error and loading states) are in
scripts/ui_acceptance.py. Neither script sends or stores real taxpayer data.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable

TIMEOUT = 60  # a free-tier service can take about a minute to wake
HEX = re.compile(r"^[0-9a-f]{7,40}$")
JSON_HEADERS = {
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "no-referrer",
}


@dataclass
class Response:
    status: int
    headers: dict[str, str]
    body: bytes

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8"))


@dataclass
class Report:
    base: str
    checks: list[dict[str, Any]] = field(default_factory=list)

    def add(self, name: str, ok: bool, detail: str = "") -> None:
        self.checks.append({"check": name, "status": "PASS" if ok else "FAIL", "detail": detail})

    @property
    def passed(self) -> bool:
        return bool(self.checks) and all(c["status"] == "PASS" for c in self.checks)


def request(base: str, path: str, method: str = "GET", body: bytes | None = None,
            content_type: str | None = None) -> Response:
    req = urllib.request.Request(base.rstrip("/") + path, data=body, method=method)
    if content_type:
        req.add_header("content-type", content_type)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:  # noqa: S310 - operator-supplied URL
            return Response(resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read())
    except urllib.error.HTTPError as exc:
        return Response(exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read())


def _guard(report: Report, name: str, check: Callable[[], tuple[bool, str]]) -> None:
    try:
        ok, detail = check()
    except Exception as exc:  # a malformed answer is a failed check, not a crashed run
        ok, detail = False, f"{type(exc).__name__}: {exc}"
    report.add(name, ok, detail)


def run_checks(base: str, expect_commit: str | None = None, rate_limit_burst: int = 0) -> Report:
    report = Report(base)
    health = request(base, "/health")

    def build_identity() -> tuple[bool, str]:
        body = health.json()
        commit = str((body.get("build") or {}).get("commit", ""))
        if health.status != 200 or body.get("status") != "ok" or body.get("mode") != "synthetic_demo":
            return False, f"status {health.status}, mode {body.get('mode')!r}"
        if not HEX.match(commit):
            return False, "no build commit in /health"
        if expect_commit and not (commit.startswith(expect_commit) or expect_commit.startswith(commit)):
            return False, f"deployed {commit[:12]}, expected {expect_commit[:12]}"
        return True, f"commit {commit[:12]}"

    def json_headers() -> tuple[bool, str]:
        missing = [k for k, v in JSON_HEADERS.items() if health.headers.get(k) != v]
        if "permissions-policy" not in health.headers:
            missing.append("permissions-policy")
        if health.headers.get("content-security-policy", "") != "default-src 'none'; frame-ancestors 'none'":
            missing.append("content-security-policy")
        return not missing, ("missing or wrong: " + ", ".join(missing)) if missing else "present"

    _guard(report, "health_build_identity", build_identity)
    _guard(report, "json_security_headers", json_headers)

    for path in ("/", "/review-workspace"):
        def page(path: str = path) -> tuple[bool, str]:
            r = request(base, path)
            policy = r.headers.get("content-security-policy", "")
            directives = dict(d.strip().split(" ", 1) for d in policy.split(";") if " " in d.strip())
            script_src = directives.get("script-src", "")
            ok = (r.status == 200 and r.headers.get("content-type", "").startswith("text/html")
                  and r.headers.get("x-frame-options") == "DENY" and bool(script_src)
                  and "'unsafe-inline'" not in script_src and "'unsafe-eval'" not in script_src
                  and directives.get("frame-ancestors") == "'none'")
            return ok, f"status {r.status}, script-src {'set' if script_src else 'missing'}"
        _guard(report, f"page_policy:{path}", page)

    def body_limit() -> tuple[bool, str]:
        r = request(base, "/v2/calculate/evidence", "POST", b" " * (70 * 1024), "application/json")
        return r.status == 413, f"status {r.status} for a 70 KiB body"

    def json_error() -> tuple[bool, str]:
        r = request(base, "/v2/lineage/no-such-node?tax_year=2025")
        return r.status == 404 and "detail" in r.json(), f"status {r.status}"

    def synthetic_case() -> tuple[bool, str]:
        r = request(base, "/v2/calculate/synthetic?tax_year=2025")
        runs = r.json()["runs"]
        not_computed = [x["calc_id"] for x in runs if x["status"] != "COMPUTED"]
        return r.status == 200 and runs and not not_computed, f"{len(runs)} runs, not computed: {not_computed[:3]}"

    def missing_evidence() -> tuple[bool, str]:
        gate = "src:evidence:state-local-taxes"
        r = request(base, f"/v2/calculate/synthetic?tax_year=2025&drop={gate}")
        runs = r.json()["runs"]
        blocked = [x for x in runs if x["status"] == "BLOCKED"]
        ok = (r.status == 200 and bool(blocked) and all(x["value"] is None for x in blocked)
              and all(gate in x["blocked_by"] for x in blocked))
        return ok, f"{len(blocked)} blocked by the dropped evidence, none shown as a value"

    def evidence_post() -> tuple[bool, str]:
        case = {"data_classification": "SYNTHETIC", "tax_year": 2025,
                "documents": [{"document_id": "SYNTHETIC-W2-A", "field": "src:w2:box1", "amount": 120000}]}
        r = request(base, "/v2/calculate/evidence", "POST", json.dumps(case).encode(), "application/json")
        fields = {x.get("output_field") for x in r.json().get("runs", [])}
        return r.status == 200 and "out:1040:wages" in fields, f"status {r.status}"

    def non_synthetic_refused() -> tuple[bool, str]:
        case = {"data_classification": "PRIVATE", "tax_year": 2025,
                "documents": [{"document_id": "SYNTHETIC-W2-A", "field": "src:w2:box1", "amount": 1}]}
        r = request(base, "/v2/calculate/evidence", "POST", json.dumps(case).encode(), "application/json")
        return r.status == 422, f"status {r.status} for a non-synthetic classification"

    def as_of_boundary() -> tuple[bool, str]:
        r = request(base, "/v2/lineage/out:1040:agi?tax_year=2025&as_of=2020-01-01T00:00:00Z")
        return r.status == 422, f"status {r.status} before any recorded knowledge"

    def year_compare() -> tuple[bool, str]:
        r = request(base, "/v2/compare/out:1040:agi")
        years = set((r.json().get("years") or {}).keys())
        return r.status == 200 and {"2024", "2025"} <= years, f"years {sorted(years)}"

    _guard(report, "request_body_limit", body_limit)
    _guard(report, "json_error_format", json_error)
    _guard(report, "synthetic_case_computes", synthetic_case)
    _guard(report, "missing_evidence_blocks_without_values", missing_evidence)
    _guard(report, "synthetic_evidence_computes", evidence_post)
    _guard(report, "only_synthetic_data_accepted", non_synthetic_refused)
    _guard(report, "as_of_before_knowledge_is_refused", as_of_boundary)
    _guard(report, "year_comparison", year_compare)

    if rate_limit_burst > 0:
        def rate_limit() -> tuple[bool, str]:
            for i in range(rate_limit_burst + 1):
                r = request(base, "/v2/years")
                if r.status == 429:
                    return "retry-after" in r.headers, f"429 after {i + 1} requests"
            return False, f"no 429 within {rate_limit_burst + 1} requests"
        _guard(report, "rate_limit", rate_limit)
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--base", required=True, help="deployment base URL")
    ap.add_argument("--expect-commit", help="commit SHA that /health must report")
    ap.add_argument("--rate-limit-burst", type=int, default=0,
                    help="send this many requests plus one and expect 429 (off by default)")
    args = ap.parse_args(argv)
    report = run_checks(args.base, args.expect_commit, args.rate_limit_burst)
    print(json.dumps({"base": report.base, "passed": report.passed, "checks": report.checks}, indent=1))
    print("HOSTED ACCEPTANCE: " + ("ALL CHECKS PASSED" if report.passed else "FAILED"))
    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())

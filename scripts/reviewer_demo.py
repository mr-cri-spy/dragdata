#!/usr/bin/env python3
"""Reviewer walkthrough against a RUNNING DragData server. Synthetic data only.

    uvicorn dragdata.api:app --host 127.0.0.1 --port 8000
    python scripts/reviewer_demo.py                       # prints and checks every step
    python scripts/reviewer_demo.py --write docs/DEMO_TRANSCRIPT.md

Every response shown is what the server returned. A failed expectation exits non-zero.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

LOG: list[str] = []
FAILED: list[str] = []

EVIDENCE = {
    "data_classification": "SYNTHETIC",
    "tax_year": 2025,
    "documents": [
        {"document_id": "SYNTHETIC-W2-A", "field": "src:w2:box1", "amount": 120000},
        {"document_id": "SYNTHETIC-W2-B", "field": "src:w2:box1", "amount": 80000},
        {"document_id": "SYNTHETIC-W2-A", "field": "src:w2:box2", "amount": 18000},
    ],
}


def emit(line: str = "") -> None:
    print(line)
    LOG.append(line)


def call(base: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode() if body else None
    request = urllib.request.Request(base + path, data=data, headers={"content-type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)


def step(title: str, base: str, path: str, view, expect, body: dict | None = None) -> None:
    status, payload = call(base, path, body)
    emit(f"## {title}\n")
    emit("```")
    emit(f"{'POST' if body else 'GET'} {urllib.parse.unquote(path)}")
    if body:
        emit(json.dumps(body, separators=(",", ":")))
    emit(f"-> HTTP {status}")
    try:
        emit(json.dumps(view(payload), indent=2))
        ok = expect(status, payload)
    except (KeyError, IndexError, StopIteration) as exc:
        emit(json.dumps(payload, indent=2)[:600])
        ok = False
        emit(f"unexpected response shape: {exc!r}")
    emit("```")
    emit(f"Check: {'PASS' if ok else 'FAIL'}\n")
    if not ok:
        FAILED.append(title)


def hops(payload: dict) -> list[dict]:
    longest = max(payload["paths"], key=lambda p: len(p["arcs"]))
    return [{"from": a["from"], "to": a["to"], "rule_version": a["rule_version"],
             "source": a["source_reference"]} for a in longest["arcs"] if a["relationship"] != "GOVERNED_BY"]


def run(payload: dict, calc_id: str) -> dict:
    keys = ("calc_id", "rule_version", "formula", "inputs", "value", "source_reference")
    found = next(r for r in payload["runs"] if r["calc_id"] == calc_id)
    return {k: found[k] for k in keys}


def walkthrough(base: str) -> None:
    emit("# DragData reviewer transcript (synthetic data only)\n")
    step("1. Application is up", base, "/health", lambda p: p, lambda s, p: s == 200)
    step("2-3. Register synthetic W-2 evidence", base, "/v2/calculate/evidence",
         lambda p: {"registered_documents": p["registered_documents"],
                    "evidence": [e for e in p["evidence_register"] if e["status"] == "PROVIDED"],
                    "wages_output": p["outputs"]["out:1040:wages"]},
         lambda s, p: s == 200 and p["outputs"]["out:1040:wages"]["value"] == "200000", EVIDENCE)
    step("4. Inspect the source field and its versions", base, "/v2/history/src:w2:box1",
         lambda p: p["versions"][0], lambda s, p: s == 200 and p["versions"][0]["role"] == "FROM_Account")
    step("5-6. Follow the graph from W-2 box 1 to the outputs", base,
         "/v2/lineage/src:w2:box1?tax_year=2025", hops,
         lambda s, p: s == 200 and p["terminals"] == ["out:1040:amount-owed", "out:1040:refund"])
    step("7-8. Rule version and IRS source behind the wage line", base,
         "/v2/calculate/synthetic?tax_year=2025", lambda p: run(p, "wages"),
         lambda s, p: run(p, "wages")["rule_version"] == "wages@2025"
         and run(p, "wages")["source_reference"].startswith("https://www.irs.gov/"))
    step("9. Form 1040 outputs", base, "/v2/calculate/synthetic?tax_year=2025",
         lambda p: {k: v for k, v in p["outputs"].items() if k.startswith("out:1040:")},
         lambda s, p: p["outputs"]["out:1040:taxable-income"]["value"] == "161815")
    step("10. What changed between 2024 and 2025", base,
         "/v2/compare/src:evidence:state-local-taxes?years=2024&years=2025",
         lambda p: [c for c in p["changes"] if c["type"] != "unchanged"],
         lambda s, p: any(c["type"] == "rule_changed" for c in p["changes"]))
    step("11. Missing evidence blocks dependents, never becomes zero", base,
         "/v2/calculate/synthetic?tax_year=2025&drop=src:evidence:state-local-taxes",
         lambda p: {"missing": [e["node"] for e in p["missing_evidence"]],
                    "blocked": {r["output_field"]: r["blocked_by"] for r in p["runs"] if r["status"] == "BLOCKED"},
                    "still_computed": p["outputs"]["out:1040:wages"]},
         lambda s, p: p["outputs"]["out:1040:taxable-income"] == {"printed_line": "15", "value": None,
                                                                "status": "BLOCKED"})
    step("12. History is preserved across a correction (record times SIMULATED)", base,
         "/v2/demo/correction-replay",
         lambda p: {"record_times": p["record_times"],
                    "versions": [{k: v[k] for k in ("parameter_value", "system_recorded_at",
                                                    "superseded_at", "source_reference")}
                                 for v in p["versions"]],
                    "changed_outputs": p["changed_outputs"],
                    "hash_before": p["before"]["reproducibility_hash"],
                    "hash_after": p["after"]["reproducibility_hash"]},
         lambda s, p: p["changed_outputs"]["out:1040:taxable-income"] == {"before": "178200",
                                                                         "after": "176700"})
    step("13. Trace the wage output back to its synthetic documents", base,
         "/v2/trace/evidence?output_field=out:1040:wages",
         lambda p: {"value": p["value"], "support": p["support"], "documents": p["documents"],
                    "rule_version": p["trace"]["rule_version"], "irs_source": p["trace"]["irs_source"]},
         lambda s, p: s == 200 and p["support"] == "SUPPORTED" and p["value"] == "200000"
         and p["documents"] == ["SYNTHETIC-W2-A", "SYNTHETIC-W2-B"], EVIDENCE)
    step("14. An output whose evidence is missing traces as BLOCKED, never zero", base,
         "/v2/trace/evidence?output_field=out:1040:taxable-income",
         lambda p: {"value": p["value"], "support": p["support"], "blocked_by": p["blocked_by"]},
         lambda s, p: s == 200 and p["support"] == "BLOCKED" and p["value"] is None
         and "src:evidence:state-local-taxes" in p["blocked_by"], EVIDENCE)
    step("15. Foundry ontology is a specification, not a deployment", base, "/v2/foundry/ontology",
         lambda p: {"status": p["status"], "object_types": len(p["objectTypes"]),
                    "link_types": len(p["linkTypes"])},
         lambda s, p: s == 200 and p["status"].startswith("SPECIFICATION") and len(p["objectTypes"]) == 17)
    step("Negative: tracing an unknown output is refused", base,
         "/v2/trace/evidence?output_field=out:1040:not-a-field", lambda p: p, lambda s, p: s == 404, EVIDENCE)
    step("Negative: a mistyped evidence id is refused", base, "/v2/calculate/synthetic?drop=src:typo",
         lambda p: p, lambda s, p: s == 422)
    step("Negative: asking before anything was recorded is refused", base,
         "/v2/calculate/synthetic?as_of=2020-01-01T00:00:00Z", lambda p: p, lambda s, p: s == 422)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--write", type=Path)
    args = parser.parse_args()
    try:
        walkthrough(args.base.rstrip("/"))
    except urllib.error.URLError as exc:
        sys.exit(f"Cannot reach {args.base}: {exc.reason}. Start the server first.")
    emit(f"Result: {'ALL CHECKS PASSED' if not FAILED else 'FAILED: ' + ', '.join(FAILED)}")
    if args.write:
        args.write.write_text("\n".join(LOG) + "\n", encoding="utf-8")
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()

"""Scan the repository for credentials, taxpayer-identifier shapes and private-file types.

Two modes:

    python scripts/privacy_scan.py --tree        # files tracked at HEAD (CI gate)
    python scripts/privacy_scan.py --all-refs    # every blob reachable from any local ref

The report never contains a matched value. Each finding gives the rule, the path, the line
number, the blob id and a short SHA-256 fingerprint of the match, so findings can be compared
without copying the value. Known documentation examples (for example the SSA example number
and AWS's documented example key) are reported as ``known_example`` and do not fail the scan.

A pattern scan cannot recognise names, addresses or amounts copied from a private sample;
that needs an owner comparison against the private material, outside this repository.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Iterator
from dataclasses import asdict, dataclass

# Taxpayer identifier shapes (format checks only; they cannot tell real from synthetic).
_SSN = r"(?<![\d-])(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}(?![\d-])"
_ITIN = r"(?<![\d-])9\d{2}-(?:5\d|6[0-5]|7\d|8[0-8]|9[0-2]|9[4-9])-\d{4}(?![\d-])"
_EIN = r"(?<![\d-])\d{2}-\d{7}(?![\d-])"
_KEYWORD_9 = (r"(?i)\b(?:ssn|social security(?: number)?|taxpayer id(?:entification)?|tin|ein|itin|"
              r"routing(?: number)?|account (?:no|number|#))\b\D{0,24}(?<!\d)\d{9}(?!\d)")

RULES: dict[str, re.Pattern[str]] = {
    "ssn_shape": re.compile(_SSN),
    "itin_shape": re.compile(_ITIN),
    "ein_shape": re.compile(_EIN),
    "nine_digits_after_identifier_keyword": re.compile(_KEYWORD_9),
    "aws_access_key_id": re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    "private_key_block": re.compile(r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----"),
    "github_token": re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,}\b|\bgithub_pat_[A-Za-z0-9_]{50,}\b"),
    "google_api_key": re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    "slack_token": re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}\b"),
    "stripe_key": re.compile(r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}\b"),
    "llm_api_key": re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{32,}\b"),
    "jwt": re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    "url_with_password": re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s:/@'\"]+:[^\s@/'\"]{3,}@[^\s/'\"]+"),
    "secret_assignment": re.compile(
        r"(?i)\b(?:password|passwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token|client[_-]?secret)\b"
        r"[\"']?\s*[:=]\s*[\"'][^\"'\s]{8,}[\"']"),
    "payment_card": re.compile(r"(?<![\d.-])(?:4\d{3}|5[1-5]\d{2}|3[47]\d{2}|6011)(?:[ -]?\d{4}){2}[ -]?\d{1,4}(?![\d.-])"),
}

# Documentation examples that are not real identifiers or credentials.
KNOWN_EXAMPLES = {
    "ssn_shape": {"123-45-6789", "078-05-1120", "219-09-9999"},
    "aws_access_key_id": {"AKIAIOSFODNN7EXAMPLE"},
}
PLACEHOLDER = re.compile(r"(?i)(example|placeholder|changeme|dummy|redacted|\$\{|<[^>]+>|\*{3,}|x{4,})")

PRIVATE_PATH = re.compile(
    r"(?i)(?:\.(?:pdf|pem|key|p12|pfx|xlsx?|zip|7z|tar|tgz|gz|sqlite3?|db|docx?)$|(?:^|/)\.env(?:\.|$)|"
    r"(?:^|/)(?:FROM_Account|TO_Account|data/private)/|(?:^|/)[^/]*manifest[^/]*\.json$)")


def _luhn(digits: str) -> bool:
    total, odd = 0, True
    for ch in reversed(digits):
        d = int(ch)
        if not odd:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
        odd = not odd
    return total % 10 == 0


@dataclass(frozen=True)
class Finding:
    rule: str
    path: str
    line: int
    blob: str
    fingerprint: str
    known_example: bool


def scan_text(text: str, path: str, blob: str) -> Iterator[Finding]:
    for lineno, line in enumerate(text.splitlines(), start=1):
        for rule, pattern in RULES.items():
            for m in pattern.finditer(line):
                value = m.group(0)
                if rule == "payment_card" and not _luhn(re.sub(r"\D", "", value)):
                    continue
                if rule in {"secret_assignment", "url_with_password"} and PLACEHOLDER.search(value):
                    continue
                known = value in KNOWN_EXAMPLES.get(rule, set())
                yield Finding(rule, path, lineno, blob, hashlib.sha256(value.encode()).hexdigest()[:12], known)


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def _blobs(all_refs: bool) -> list[tuple[str, str]]:
    if all_refs:
        rows = _git("rev-list", "--all", "--objects").splitlines()
        objects = [r.split(" ", 1) for r in rows if " " in r]
        batch = subprocess.run(["git", "cat-file", "--batch-check=%(objectname) %(objecttype)"],
                               input="\n".join(o for o, _ in objects), capture_output=True, text=True, check=True)
        is_blob = {line.split()[0] for line in batch.stdout.splitlines() if line.endswith(" blob")}
        return [(o, p) for o, p in objects if o in is_blob]
    rows = _git("ls-files", "-s").splitlines()
    return [(r.split()[1], r.split("\t", 1)[1]) for r in rows]


def _contents(oids: list[str]) -> Iterator[bytes]:
    proc = subprocess.Popen(["git", "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    assert proc.stdin and proc.stdout
    for oid in oids:
        proc.stdin.write(oid.encode() + b"\n")
        proc.stdin.flush()
        header = proc.stdout.readline().split()
        size = int(header[2])
        data = proc.stdout.read(size)
        proc.stdout.read(1)
        yield data
    proc.stdin.close()
    proc.wait()


def scan(all_refs: bool) -> dict:
    blobs = _blobs(all_refs)
    findings: list[Finding] = []
    private_paths = sorted({p for _, p in blobs if PRIVATE_PATH.search(p)})
    binary = 0
    for (oid, path), data in zip(blobs, _contents([o for o, _ in blobs]), strict=True):
        if b"\0" in data[:8192]:
            binary += 1
            continue
        findings.extend(scan_text(data.decode("utf-8", errors="replace"), path, oid))
    failing = [f for f in findings if not f.known_example]
    return {
        "mode": "all-refs" if all_refs else "tree",
        "blobs_scanned": len(blobs),
        "binary_blobs_skipped": binary,
        "private_file_paths": private_paths,
        "counts": dict(Counter(f.rule for f in failing)),
        "known_examples": dict(Counter(f.rule for f in findings if f.known_example)),
        "findings": [asdict(f) for f in failing],
        "status": "FAIL" if failing or private_paths else "PASS",
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--tree", action="store_true", help="files tracked at HEAD")
    mode.add_argument("--all-refs", action="store_true", help="every blob reachable from any local ref")
    args = ap.parse_args()
    report = scan(all_refs=args.all_refs)
    print(json.dumps(report, indent=2))
    return 1 if report["status"] == "FAIL" else 0


if __name__ == "__main__":
    sys.exit(main())

"""Repository privacy scanner: detection, known examples, history coverage, no values in reports.

Every sample is assembled at run time from fragments, so this file contains no literal that the
scanner would flag when it scans the repository tree.
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "scripts" / "privacy_scan.py"
_spec = importlib.util.spec_from_file_location("privacy_scan", SCRIPT)
assert _spec and _spec.loader
privacy_scan = importlib.util.module_from_spec(_spec)
sys.modules["privacy_scan"] = privacy_scan  # dataclasses look the module up here
_spec.loader.exec_module(privacy_scan)


def j(*parts: str) -> str:
    return "".join(parts)


SAMPLES = {
    "ssn_shape": j("23", "4-56-", "78", "90"),
    "itin_shape": j("91", "2-70-", "12", "34"),
    "ein_shape": j("12", "-34", "56780"),
    "nine_digits_after_identifier_keyword": j("SS", "N: ", "2345", "67890"),
    "aws_access_key_id": j("AK", "IA", "QWERTYUIOPASDFGH"),
    "private_key_block": j("-----BEGIN ", "RSA PRIVATE", " KEY-----"),
    "github_token": j("gh", "p_", "a" * 36),
    "google_api_key": j("AI", "za", "b" * 35),
    "slack_token": j("xo", "xb-", "1234567890abc"),
    "stripe_key": j("sk", "_live_", "c" * 20),
    "llm_api_key": j("sk", "-ant-", "d" * 40),
    "jwt": j("ey", "J", "e" * 12, ".ey", "J", "f" * 12, ".", "g" * 12),
    "url_with_password": j("postgres", "://svc:", "s3cr3tpw", "@db.internal:5432/x"),
    "secret_assignment": j('pass', 'word = "', "hunter2", 'hunter2"'),
    "payment_card": j("4111 ", "1111 ", "1111 ", "1111"),
}


@pytest.mark.parametrize("rule", sorted(SAMPLES))
def test_each_rule_detects_its_synthetic_sample(rule):
    findings = list(privacy_scan.scan_text(f"x {SAMPLES[rule]} y", "f.txt", "blob"))
    assert rule in {f.rule for f in findings}
    assert all(SAMPLES[rule] not in json.dumps(f.__dict__) for f in findings)


def test_every_rule_has_a_sample():
    assert set(SAMPLES) == set(privacy_scan.RULES)


@pytest.mark.parametrize("text", [
    j('pass', 'word = "', '<your-password>"'),
    j('api', '_key: "', '${API_KEY}"'),
    j("4111 ", "1111 ", "1111 ", "1112"),           # fails the Luhn check
    j("000", "-12-", "3456"),                     # area 000 is never issued
    j("2026", "-12-", "15"),                      # a date, not an identifier
])
def test_placeholders_invalid_numbers_and_dates_are_not_findings(text):
    assert not list(privacy_scan.scan_text(text, "f.txt", "blob"))


def test_documentation_examples_are_reported_but_do_not_fail():
    findings = list(privacy_scan.scan_text(j("12", "3-45-", "6789"), "f.txt", "blob"))
    assert findings and all(f.known_example for f in findings)


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    return repo


def _commit(repo: Path, message: str) -> None:
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q",
                    "-m", message], cwd=repo, check=True)


def _scan(repo: Path, mode: str) -> tuple[int, dict, str]:
    result = subprocess.run([sys.executable, str(SCRIPT), mode], cwd=repo, capture_output=True, text=True)
    return result.returncode, json.loads(result.stdout), result.stdout


def test_a_value_removed_from_the_tree_is_still_found_in_history(tmp_path):
    repo = _repo(tmp_path)
    (repo / "notes.md").write_text(f"case id {SAMPLES['ssn_shape']}\n", encoding="utf-8")
    _commit(repo, "add")
    (repo / "notes.md").write_text("case id removed\n", encoding="utf-8")
    _commit(repo, "remove")

    code, report, raw = _scan(repo, "--tree")
    assert code == 0 and report["status"] == "PASS"

    code, report, raw = _scan(repo, "--all-refs")
    assert code == 1 and report["status"] == "FAIL"
    assert report["counts"] == {"ssn_shape": 1}
    assert report["findings"][0]["path"] == "notes.md" and report["findings"][0]["line"] == 1
    assert SAMPLES["ssn_shape"] not in raw


def test_private_file_types_fail_the_scan(tmp_path):
    repo = _repo(tmp_path)
    (repo / "docs").mkdir()
    (repo / "docs" / "return.pdf").write_bytes(b"%PDF-1.7\n")
    _commit(repo, "add a pdf")
    code, report, _ = _scan(repo, "--tree")
    assert code == 1
    assert report["private_file_paths"] == ["docs/return.pdf"]


def test_the_repository_tree_passes():
    result = subprocess.run([sys.executable, str(SCRIPT), "--tree"], cwd=ROOT, capture_output=True, text=True)
    report = json.loads(result.stdout)
    assert result.returncode == 0, (report["counts"], report["private_file_paths"])

"""The synthetic Foundry export is reproducible byte for byte.

Calculation runs are evaluated at the catalog's knowledge instant, not the wall clock, so the
same catalog always yields the same files and the checked-in folder can be compared exactly.
"""
from __future__ import annotations

import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from dragdata.foundry_export import calculation_run_rows, export, knowledge_instant
from dragdata.tax_catalog import build_catalog

ROOT = Path(__file__).parents[1]
COMMITTED = ROOT / "foundry" / "datasets"


def _files(folder: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted(folder.iterdir()) if p.is_file()}


def test_two_exports_are_byte_identical(tmp_path):
    export(tmp_path / "a")
    export(tmp_path / "b")
    assert _files(tmp_path / "a") == _files(tmp_path / "b")


def test_checked_in_datasets_match_a_fresh_export_byte_for_byte(tmp_path):
    export(tmp_path)
    fresh, committed = _files(tmp_path), _files(COMMITTED)
    assert sorted(fresh) == sorted(committed)
    stale = sorted(name for name in fresh if fresh[name] != committed[name])
    assert not stale, f"Run `python -m dragdata.foundry_export --out foundry/datasets`; stale: {stale}"


def test_runs_use_the_catalog_knowledge_instant_not_the_clock():
    kg, _ = build_catalog()
    instant = knowledge_instant(kg)
    assert instant == max(v.temporal.system_recorded_at for v in [*kg.nodes, *kg.edges])
    assert instant < datetime.now(UTC)
    rows = calculation_run_rows()
    assert rows
    assert {row["as_of"] for row in rows} == {instant.isoformat()}


def test_an_explicit_as_of_is_recorded_and_must_be_timezone_aware():
    later = datetime(2027, 1, 1, tzinfo=UTC)
    assert {row["as_of"] for row in calculation_run_rows(later)} == {later.isoformat()}
    with pytest.raises(ValueError, match="timezone"):
        calculation_run_rows(datetime(2027, 1, 1))


def test_cli_rejects_a_naive_as_of(tmp_path):
    result = subprocess.run(
        [sys.executable, "-m", "dragdata.foundry_export", "--out", str(tmp_path), "--as-of", "2027-01-01T00:00:00"],
        capture_output=True, text=True, check=False)
    assert result.returncode == 2
    assert "timezone" in result.stderr
    assert not any(tmp_path.iterdir())


def test_cli_as_of_changes_only_the_run_datasets(tmp_path):
    subprocess.run([sys.executable, "-m", "dragdata.foundry_export", "--out", str(tmp_path),
                    "--as-of", "2027-01-01T00:00:00Z"], capture_output=True, check=True)
    fresh, committed = _files(tmp_path), _files(COMMITTED)
    changed = sorted(name for name in fresh if fresh[name] != committed[name])
    assert changed == ["calculation_runs_synthetic.csv", "objects_CalculationRun.csv"]


def test_csv_line_endings_are_crlf_and_protected_from_git_normalisation():
    for path in COMMITTED.glob("*.csv"):
        data = path.read_bytes()
        assert data.endswith(b"\r\n"), path.name
        assert data.count(b"\n") == data.count(b"\r\n"), path.name
    assert "foundry/datasets/*.csv -text" in (ROOT / ".gitattributes").read_text(encoding="utf-8")


@pytest.mark.parametrize("bad_as_of", [datetime(2020, 1, 1, tzinfo=UTC), datetime(2027, 1, 1)])
def test_a_rejected_as_of_leaves_an_existing_export_untouched(tmp_path, bad_as_of):
    export(tmp_path)
    before = _files(tmp_path)
    with pytest.raises((LookupError, ValueError, RuntimeError)):
        export(tmp_path, bad_as_of)
    assert _files(tmp_path) == before

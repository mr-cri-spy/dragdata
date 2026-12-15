"""scripts/generate_calculation_catalogue.py writes only when asked and reports staleness (audit D-16)."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "generate_calculation_catalogue.py"
sys.path.insert(0, str(ROOT / "scripts"))
try:
    import generate_calculation_catalogue as gen
finally:
    sys.path.pop(0)


def test_help_does_not_write(tmp_path):
    before = (ROOT / "docs" / "CALCULATION_CATALOGUE.md").stat().st_mtime_ns
    result = subprocess.run([sys.executable, str(SCRIPT), "--help"], capture_output=True, text=True)
    assert result.returncode == 0 and "--check" in result.stdout
    assert (ROOT / "docs" / "CALCULATION_CATALOGUE.md").stat().st_mtime_ns == before


def test_unknown_arguments_are_refused():
    result = subprocess.run([sys.executable, str(SCRIPT), "--chek"], capture_output=True, text=True)
    assert result.returncode == 2 and "unrecognized arguments" in result.stderr


def test_check_reports_the_committed_catalogue_as_current():
    result = subprocess.run([sys.executable, str(SCRIPT), "--check"], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


def test_check_flags_a_stale_file_and_leaves_it_alone(tmp_path, capsys):
    target = tmp_path / "CALCULATION_CATALOGUE.md"
    target.write_text("old\n", encoding="utf-8")
    assert gen.main(["--check"], target=target) == 1
    assert target.read_text(encoding="utf-8") == "old\n"
    assert "stale" in capsys.readouterr().out


@pytest.mark.parametrize("existing", [None, "old\n"])
def test_without_check_a_stale_or_missing_file_is_written(tmp_path, existing):
    target = tmp_path / "CALCULATION_CATALOGUE.md"
    if existing is not None:
        target.write_text(existing, encoding="utf-8")
    assert gen.main([], target=target) == 0
    assert target.read_text(encoding="utf-8") == gen.render()
    assert gen.main(["--check"], target=target) == 0

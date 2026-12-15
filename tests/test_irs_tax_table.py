"""The IRS Tax Table data, its independent check, and its use on Form 1040 line 16.

The tables were extracted from the official 2024 and 2025 Instructions for Form 1040 by
scripts/extract_irs_tax_table.py (provenance: src/dragdata/irs_tables/SOURCES.json).
"""
from __future__ import annotations

import csv
import importlib.util
import json
import sys
from decimal import ROUND_HALF_UP, Decimal as D
from pathlib import Path

import pytest

import dragdata.calc_engine as engine
from dragdata.calc_engine import _mfj_tax, _mfj_tax_computation_worksheet, _tax_table_mfj, run_case, synthetic_case

ROOT = Path(__file__).resolve().parents[1]
TABLE_DIR = ROOT / "src" / "dragdata" / "irs_tables"
YEARS = pytest.mark.parametrize("year", [2024, 2025])

# Tax rate schedules up to $100,000: (over, base tax, rate). Sources: 2024 Tax Rate Schedules in the
# 2024 Instructions for Form 1040 (page 109); 2025 Rev. Proc. 2024-40, Tables 1-4.
SCHEDULES = {
    2024: {
        "single": [(0, "0", "0.10"), (11600, "1160", "0.12"), (47150, "5426", "0.22")],
        "married_filing_jointly": [(0, "0", "0.10"), (23200, "2320", "0.12"), (94300, "10852", "0.22")],
        "married_filing_separately": [(0, "0", "0.10"), (11600, "1160", "0.12"), (47150, "5426", "0.22")],
        "head_of_household": [(0, "0", "0.10"), (16550, "1655", "0.12"), (63100, "7241", "0.22")],
    },
    2025: {
        "single": [(0, "0", "0.10"), (11925, "1192.50", "0.12"), (48475, "5578.50", "0.22")],
        "married_filing_jointly": [(0, "0", "0.10"), (23850, "2385", "0.12"), (96950, "11157", "0.22")],
        "married_filing_separately": [(0, "0", "0.10"), (11925, "1192.50", "0.12"), (48475, "5578.50", "0.22")],
        "head_of_household": [(0, "0", "0.10"), (17000, "1700", "0.12"), (64850, "7442", "0.22")],
    },
}


def _rows(year):
    with open(TABLE_DIR / f"tax_table_{year}.csv", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _schedule_tax(segments, amount):
    for over, base, rate in reversed(segments):
        if amount > over:
            return D(base) + (amount - over) * D(rate)
    return D(0)


@YEARS
def test_every_row_of_every_column_matches_the_rate_schedules_at_its_midpoint(year):
    """An independent check of the extraction: the printed table equals the rate schedules
    applied at each row's midpoint, rounded to whole dollars (half up)."""
    differences = []
    for row in _rows(year):
        midpoint = (D(row["at_least"]) + D(row["less_than"])) / 2
        for column, segments in SCHEDULES[year].items():
            expected = _schedule_tax(segments, midpoint).quantize(D(1), rounding=ROUND_HALF_UP)
            if D(row[column]) != expected:
                differences.append((row["at_least"], column, row[column], str(expected)))
    assert differences == []


@YEARS
def test_rows_cover_zero_to_100000_with_the_irs_bracket_widths(year):
    spec = importlib.util.spec_from_file_location("extract_irs_tax_table", ROOT / "scripts" / "extract_irs_tax_table.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    brackets = module.expected_brackets()
    assert len(brackets) == 2062 and brackets[:4] == [(0, 5), (5, 15), (15, 25), (25, 50)]
    assert [(int(r["at_least"]), int(r["less_than"])) for r in _rows(year)] == brackets


@YEARS
def test_the_data_files_match_their_recorded_provenance(year):
    sources = json.loads((TABLE_DIR / "SOURCES.json").read_text(encoding="utf-8"))["tables"][str(year)]
    name, checksum = engine.TAX_TABLES[year]
    assert sources["file"] == name and sources["sha256"] == checksum and sources["rows"] == 2062
    assert sources["source_url"] == f"https://www.irs.gov/pub/irs-prior/i1040gi--{year}.pdf"
    assert len(engine.tax_table(year)) == 2062


@pytest.mark.parametrize("year, tax", [(2024, "2575"), (2025, "2562")])
def test_the_instructions_worked_example(year, tax):
    # "A married couple ... taxable income on Form 1040, line 15, is $25,300 ... $2,575" (2024) / "$2,562" (2025).
    assert _tax_table_mfj(D("25300"), year) == D(tax)


@YEARS
@pytest.mark.parametrize("amount, row_start", [("0", 0), ("4.99", 0), ("5", 5), ("3049.50", 3000),
                                               ("99999", 99950)])
def test_lookup_uses_at_least_and_less_than(year, amount, row_start):
    row = next(r for r in _rows(year) if int(r["at_least"]) == row_start)
    assert _tax_table_mfj(D(amount), year) == D(row["married_filing_jointly"])


@YEARS
@pytest.mark.parametrize("amount", ["-1", "100000", "250000"])
def test_lookup_outside_the_table_is_refused(year, amount):
    with pytest.raises(ValueError):
        _tax_table_mfj(D(amount), year)


@YEARS
def test_tax_switches_from_the_table_to_the_worksheet_at_100000(year):
    assert _mfj_tax(D("99999"), year) == _tax_table_mfj(D("99999"), year)
    assert _mfj_tax(D("100000"), year) == _mfj_tax_computation_worksheet(D("100000"), year)
    # The two methods join without a jump larger than the table's $50 brackets allow.
    assert 0 < _mfj_tax(D("100000"), year) - _mfj_tax(D("99999"), year) <= 11


def test_changed_table_data_refuses_to_load(tmp_path, monkeypatch):
    (tmp_path / "tax_table_2025.csv").write_bytes((TABLE_DIR / "tax_table_2025.csv").read_bytes().replace(b"2562", b"2563"))
    monkeypatch.setattr(engine, "TAX_TABLE_DIR", tmp_path)
    engine.tax_table.cache_clear()
    try:
        with pytest.raises(ValueError, match="checksum"):
            engine.tax_table(2025)
    finally:
        engine.tax_table.cache_clear()


@pytest.mark.parametrize("year, taxable, line5, line22, line24, line16", [
    # Wages $100,000 instead of $200,000; qualified dividends $2,000; Schedule D lines 15 and 16 $4,000.
    # Worksheet line 5 = taxable income - $6,000. All $6,000 falls under the 0% ceiling, so line 23 = line 22.
    (2024, "67315", "61315", "6895", "7615", "6895"),
    (2025, "54315", "48315", "5322", "6042", "5322"),
])
def test_line16_below_100000_uses_the_tax_table(year, taxable, line5, line22, line24, line16):
    case = synthetic_case(year)
    case["sources"]["src:w2:box1"] = [60000, 40000]
    result = run_case(case)
    assert result["outputs"]["out:1040:taxable-income"]["value"] == taxable
    assert _tax_table_mfj(D(line5), year) == D(line22)
    assert _tax_table_mfj(D(taxable), year) == D(line24)
    run = next(r for r in result["runs"] if r["calc_id"] == "line16-tax")
    assert (run["status"], run["value"], run["blocked_by"]) == ("COMPUTED", line16, [])
    assert "Tax Table" in run["formula"]

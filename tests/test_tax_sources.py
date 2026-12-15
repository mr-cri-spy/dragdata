"""Every dated rule cites a stable IRS document for its own tax year, and the derived docs are current."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from dragdata.tax_catalog import SRC, build_catalog

ROOT = Path(__file__).parents[1]
ABOUT_PAGES = "https://www.irs.gov/forms-pubs/about-form-"  # undated form landing pages for source boxes
CURRENT_2026 = "https://www.irs.gov/pub/irs-pdf/f1040.pdf"  # 2026 printed-line identity until a prior-year copy exists


def _versions():
    kg, _ = build_catalog()
    return [*kg.nodes, *kg.edges]


@pytest.mark.parametrize("year", [2024, 2025])
def test_single_year_versions_cite_that_years_document(year):
    wrong = sorted({
        (getattr(v, "node_id", None) or getattr(v, "edge_id", None), v.provenance.source_reference)
        for v in _versions()
        if v.temporal.valid_from.year == year and v.temporal.valid_to and v.temporal.valid_to.year == year
        and f"--{year}." not in (v.provenance.source_reference or "")
    })
    assert not wrong, wrong[:5]


def test_versions_spanning_both_years_cite_stable_documents():
    unstable = sorted({
        v.provenance.source_reference for v in _versions()
        if v.temporal.valid_from.year == 2024 and (v.temporal.valid_to is None or v.temporal.valid_to.year > 2024)
        and v.provenance.source_reference
        and not v.provenance.source_reference.startswith((ABOUT_PAGES, "https://www.irs.gov/pub/irs-prior/"))
    })
    assert not unstable


def test_no_source_points_at_a_page_that_changes_every_year():
    moving = {key: url for key, (url, _, _) in SRC.items()
              if url.startswith("https://www.irs.gov/instructions/") or (url.startswith("https://www.irs.gov/pub/irs-pdf/")
                                                                       and url != CURRENT_2026)}
    assert not moving


def test_every_registered_source_is_cited():
    cited = {v.provenance.source_reference for v in _versions()}
    assert {url for url, _, _ in SRC.values()} <= cited


def test_generated_tax_docs_are_current():
    result = subprocess.run([sys.executable, str(ROOT / "scripts" / "generate_tax_docs.py"), "--check"],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import generate_calculation_catalogue
    finally:
        sys.path.pop(0)
    expected = generate_calculation_catalogue.render()
    assert (ROOT / "docs" / "CALCULATION_CATALOGUE.md").read_text(encoding="utf-8") == expected

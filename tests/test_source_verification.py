"""Schedule A and B output lines cite their own forms, read for both years (docs/SOURCE_VERIFICATION_2026-12-15.md)."""
from __future__ import annotations

import pytest

from dragdata.tax_catalog import SRC, build_catalog

LINES = {
    "out:scha:medical-floor": "3", "out:scha:medical-deduction": "4", "out:scha:salt": "5e",
    "out:scha:mortgage-interest": "8a", "out:scha:total-itemized": "17",
    "out:schb:total-interest": "4", "out:schb:total-dividends": "6",
}


@pytest.mark.parametrize("year", [2024, 2025])
def test_schedule_a_and_b_output_lines_are_verified_on_their_own_forms(year):
    kg, _ = build_catalog()
    g = kg.snapshot(year)
    for nid, line in LINES.items():
        node = g.nodes[nid]
        schedule = "sa" if ":scha:" in nid else "sb"
        assert node["printed_line"] == line, nid
        assert node["verification_status"] == "verified_irs_form", nid
        assert node["source_reference"] == f"https://www.irs.gov/pub/irs-prior/f1040{schedule}--{year}.pdf", nid


def test_sources_read_on_2026_12_15_carry_the_files_own_dates():
    assert SRC["is2_2024"][2] == "2024-12-27"
    assert {k: SRC[k][2] for k in ("fsa_2024", "fsa_2025", "isb_2024", "isb_2025")} == {
        "fsa_2024": "2024-12-06", "fsa_2025": "2025-12-18", "isb_2024": "2024-10-24", "isb_2025": "2025-11-03"}


@pytest.mark.parametrize("year", [2024, 2025])
def test_schedule_b_statuses_after_line1_interest_is_modelled(year):
    kg, _ = build_catalog()
    g = kg.snapshot(year)
    assert g.nodes["calc:schb-interest"]["verification_status"] == "verified_irs_instructions"
    assert g.nodes["calc:schb-dividends"]["verification_status"] == "verified_irs_form"
    assert g.nodes["src:evidence:schedule-b-line-3"]["verification_status"] == "verified_irs_form"

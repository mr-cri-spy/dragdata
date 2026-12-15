"""The Foundry acceptance checklist quotes row counts; keep them equal to the committed export."""
from __future__ import annotations

import csv
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_acceptance_checklist_row_counts_match_the_committed_export():
    text = (ROOT / "docs" / "FOUNDRY_DEPLOYMENT_ACCEPTANCE.md").read_text(encoding="utf-8")
    quoted = {name: int(rows) for name, rows in re.findall(r"`(\w+)` \| (\d+)", text)}
    actual = {}
    for path in sorted((ROOT / "foundry" / "datasets").glob("*.csv")):
        with path.open(encoding="utf-8", newline="") as handle:
            actual[path.stem] = sum(1 for _ in csv.DictReader(handle))
    assert quoted == actual

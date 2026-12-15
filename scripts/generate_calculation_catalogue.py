"""Regenerate docs/CALCULATION_CATALOGUE.md from the temporal catalogue.

    python scripts/generate_calculation_catalogue.py           # rewrite the file if it is stale
    python scripts/generate_calculation_catalogue.py --check   # exit 1 if it is stale; write nothing
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from dragdata.tax_catalog import build_catalog

HEADER = """# Calculation Catalogue (generated)

Generated from `src/dragdata/tax_catalog.py`. Every formula cites the IRS document it was taken from. \
`conditional` = the arc only applies when the stated condition holds; DragData does not assume it.

| Calc | Year | Formula | Inputs | Output (printed line) | Rule version | Status | Conditional | IRS source |
|---|---|---|---|---|---|---|---|---|
"""


def render() -> str:
    kg, calcs = build_catalog()
    nodes = {(n.node_id, n.tax_year): n for n in kg.nodes}
    rows = []
    for (cid, year), calc in sorted(calcs.items()):
        node = nodes[(f"calc:{cid}", year)]
        out = nodes[(calc.output, year)]
        produces = next(e for e in kg.edges if e.source == f"calc:{cid}" and e.relationship == "PRODUCES"
                        and e.tax_year == year)
        line = f"{out.properties.get('form')} {out.properties.get('printed_line')}"
        rows.append(f"| {cid} | {year} | `{calc.formula}` | {', '.join(calc.inputs)} | {calc.output} ({line}) | "
                    f"{node.properties['rule_version']} | {node.provenance.verification_status} | "
                    f"{produces.condition} | {node.provenance.source_reference} |")
    return HEADER + "\n".join(rows) + "\n"


TARGET = Path(__file__).resolve().parents[1] / "docs" / "CALCULATION_CATALOGUE.md"


def main(argv: list[str] | None = None, target: Path = TARGET) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="report a stale file instead of writing it")
    args = ap.parse_args(argv)
    text = render()
    current = target.read_text(encoding="utf-8") if target.exists() else None
    if current == text:
        print(f"current: {target.name}")
        return 0
    if args.check:
        print(f"stale: {target.name}")
        return 1
    target.write_text(text, encoding="utf-8")
    print(f"wrote {target.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

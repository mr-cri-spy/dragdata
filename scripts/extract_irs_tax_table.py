"""Extract the IRS Tax Table (all four filing-status columns) from an official Form 1040 instructions PDF.

    python -I scripts/extract_irs_tax_table.py i1040gi--2025.pdf 2025 src/dragdata/irs_tables/tax_table_2025.csv

Download the PDF yourself from irs.gov (see src/dragdata/irs_tables/SOURCES.json). The script refuses to
write unless the rows are contiguous from $0 to $100,000 with the IRS bracket widths ($5, $10, $10, then
$25 to $3,000, then $50), every row appears exactly once, and no column decreases. tests/test_irs_tax_table.py
then checks every row against the year's tax rate schedules.
"""
from __future__ import annotations

import argparse
import csv
import logging
import re
import sys

ROW = re.compile(r"^" + r" ".join([r"(\d{1,3}(?:,\d{3})*)"] * 6) + r"$")
COLUMNS = ("single", "married_filing_jointly", "married_filing_separately", "head_of_household")


def expected_brackets() -> list[tuple[int, int]]:
    brackets, low = [], 0
    for until, width in ((5, 5), (25, 10), (3000, 25), (100000, 50)):
        while low < until:
            brackets.append((low, low + width))
            low += width
    return brackets


def extract(pdf_path: str, year: int) -> list[tuple[int, int, int, int, int, int]]:
    import pypdf

    logging.disable(logging.CRITICAL)  # pypdf font warnings
    rows: dict[int, tuple[int, int, int, int, int]] = {}
    for page in pypdf.PdfReader(pdf_path).pages:
        text = page.extract_text() or ""
        if not re.search(rf"{year}\s+Tax Table", text):
            continue
        for line in text.splitlines():
            match = ROW.match(line.strip())
            if not match:
                continue
            low, high, *taxes = (int(g.replace(",", "")) for g in match.groups())
            if high <= low or high > 100000:
                continue
            if rows.get(low, (high, *taxes)) != (high, *taxes):
                raise ValueError(f"conflicting rows for ${low:,}")
            rows[low] = (high, *taxes)
    brackets = expected_brackets()
    found = [(low, rows[low][0]) for low in sorted(rows)]
    if found != brackets:
        missing = sorted(set(brackets) - set(found))[:5]
        extra = sorted(set(found) - set(brackets))[:5]
        raise ValueError(f"rows are not the expected brackets; missing {missing}, unexpected {extra}")
    table = [(low, high, *rows[low][1:]) for low, high in brackets]
    for col in range(2, 6):
        values = [row[col] for row in table]
        if any(a > b for a, b in zip(values, values[1:])):
            raise ValueError(f"column {COLUMNS[col - 2]} decreases")
    return table


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("pdf")
    ap.add_argument("year", type=int)
    ap.add_argument("out")
    args = ap.parse_args(argv)
    table = extract(args.pdf, args.year)
    with open(args.out, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(("at_least", "less_than", *COLUMNS))
        writer.writerows(table)
    print(f"wrote {len(table)} rows to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

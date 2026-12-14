"""Private, local reconciliation of a whole FROM_Account -> TO_Account package.

Usage (never point this at a shared or public location):

    python -m dragdata.reconcile_package --from-dir /private/FROM --to-dir /private/TO

Output contains check ids, rule text, IRS source and PASS / REVIEW_REQUIRED /
NOT_EVALUATED only. No amounts, names, identifiers or filenames are printed.
"""
from __future__ import annotations

import argparse
import json
import re
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

from .ingest import inspect_pdf

CHECKS = Path(__file__).parent / "mappings" / "2025" / "package_checks.json"
OPERAND = re.compile(r"(1040|Schedule [A-Z0-9]+|[0-9]{4})\.([0-9]{1,2}[a-z]?)")
FORM_ALIASES = {"1040": "1040"}


class MissingOperand(Exception):
    pass


def salt_limit_2025(agi_11b: Decimal) -> Decimal:
    """2025 Schedule A line 5e worksheet, MFJ (instructions for Schedule A, 2025)."""
    excess = max(Decimal("0"), agi_11b - Decimal("500000"))
    reduction = (excess * Decimal("0.30")).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return max(Decimal("10000"), Decimal("40000") - reduction)


def _round(x: Decimal) -> Decimal:
    return x.quantize(Decimal("1"), rounding=ROUND_HALF_UP)


class Package:
    def __init__(self, from_dir: Path, to_dir: Path, blank_line_policy: str = "missing") -> None:
        # The locator needs the optional PyMuPDF extra; importing it here fails early with the
        # install hint, while the pure helpers in this module stay importable without it.
        from . import pdf_locator  # noqa: F401
        for label, d in (("--from-dir", from_dir), ("--to-dir", to_dir)):
            if not Path(d).is_dir():
                raise NotADirectoryError(f"{label} is not an existing directory")
        self.blank_line_policy = blank_line_policy
        self.sources: dict[str, list[Path]] = {}
        self.outputs: dict[str, Path] = {}
        for p in sorted(from_dir.glob("*.pdf")):
            self.sources.setdefault(inspect_pdf(p, "from_account")["form_type_candidate"], []).append(p)
        for p in sorted(to_dir.glob("*.pdf")):
            label = inspect_pdf(p, "to_account")["form_type_candidate"]
            if label in self.outputs:
                raise ValueError(f"Two completed documents classified as {label}; review required")
            self.outputs[label] = p
        self._lines: dict[str, dict[str, list[Decimal]]] = {}

    def line(self, form: str, line: str) -> Decimal:
        if form not in self.outputs:
            raise MissingOperand(f"form {form} not in TO_Account")
        if form not in self._lines:
            from .pdf_locator import line_values

            self._lines[form] = line_values(self.outputs[form])
        if not self._lines[form]:
            # Nothing located at all (e.g. flattened or scanned): never read that as zeros.
            raise MissingOperand(f"no line amounts could be located on {form}")
        vals = self._lines[form].get(line)
        if not vals:
            if self.blank_line_policy == "zero":
                return Decimal("0")  # policy in package_checks.json: IRS leaves zero lines blank
            raise MissingOperand(f"{form} line {line} not located")
        if len(set(vals)) > 1:
            raise MissingOperand(f"{form} line {line} has conflicting values")
        return vals[0]

    def source_sum(self, spec: dict[str, Any]) -> Decimal:
        from .pdf_locator import ConflictingSourceValues, acroform_value, box_value

        docs = self.sources.get(spec["src"], [])
        if not docs:
            raise MissingOperand(f"no {spec['src']} in FROM_Account")
        total = Decimal("0")
        for d in docs:
            try:
                v = acroform_value(d, spec["field_suffix"]) if "field_suffix" in spec else box_value(d, spec["box"])
            except ConflictingSourceValues as exc:
                raise MissingOperand(f"{spec['src']}: {exc}") from exc
            if v is None:
                raise MissingOperand(f"{spec['src']} value not located")
            total += v
        return total

    def operand(self, spec: dict[str, Any]) -> Decimal:
        if "sum" in spec:
            return sum((self.source_sum(s) for s in spec["sum"]), Decimal("0"))
        return self.line(spec["out"], spec["line"])

    def formula(self, expr: str) -> bool:
        env: dict[str, Any] = {"max": max, "min": min, "round": _round, "salt_limit_2025": salt_limit_2025,
                               "Decimal": Decimal}
        names: dict[str, str] = {}

        def sub(m: re.Match[str]) -> str:
            key = f"v{len(names)}"
            names[key] = m.group(0)
            env[key] = self.line(m.group(1), m.group(2))
            return key

        py = OPERAND.sub(sub, expr).replace("0.075", "Decimal('0.075')")
        if "==" in py:
            left, right = py.split("==")
            return abs(eval(left, {"__builtins__": {}}, env) - eval(right, {"__builtins__": {}}, env)) <= 1  # noqa: S307
        return bool(eval(py, {"__builtins__": {}}, env))  # noqa: S307


def reconcile(from_dir: Path, to_dir: Path) -> dict[str, Any]:
    spec = json.loads(CHECKS.read_text(encoding="utf-8"))
    pkg = Package(from_dir, to_dir, spec.get("blank_line_policy", "missing"))
    results = []
    for c in spec["checks"]:
        row = {"id": c["id"], "kind": c["kind"], "rule": c["rule"], "irs_source": c["irs"],
               "conditional": c.get("conditional")}
        try:
            if c["kind"] == "arithmetic":
                ok = pkg.formula(c["formula"])
            else:
                ok = abs(pkg.operand(c["left"]) - pkg.operand(c["right"])) <= Decimal(spec["tolerance_dollars"])
            row["status"] = "PASS" if ok else "REVIEW_REQUIRED"
        except MissingOperand as exc:
            row["status"] = "NOT_EVALUATED"
            row["reason"] = str(exc)
        results.append(row)
    summary: dict[str, int] = {}
    for r in results:
        summary[r["status"]] = summary.get(r["status"], 0) + 1
    return {
        "check_set_id": spec["check_set_id"], "tax_year": spec["tax_year"],
        "inventory": {"from_account": {k: len(v) for k, v in sorted(pkg.sources.items())},
                      "to_account": sorted(pkg.outputs)},
        "summary": summary, "checks": results,
        "privacy": "No taxpayer values, names, identifiers or filenames are included.",
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--from-dir", type=Path, required=True)
    ap.add_argument("--to-dir", type=Path, required=True)
    args = ap.parse_args()
    try:
        report = reconcile(args.from_dir, args.to_dir)
    except NotADirectoryError as exc:
        ap.error(str(exc))  # exits with status 2
    print(json.dumps(report, indent=2))
    if report["summary"].get("REVIEW_REQUIRED"):
        raise SystemExit(2)


if __name__ == "__main__":
    main()

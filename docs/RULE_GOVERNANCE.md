# IRS rule governance

## A rule is more than a formula

A production tax rule record needs a stable rule identifier and immutable version identifier; tax-year scope and valid-time interval; system-time metadata; official source URL, publication/form/instruction and exact section/page; applicability conditions and exclusions; required input concepts and expected types/units; formula or deterministic operation; rounding and precision behaviour; output concept and target field versions; tests, reviewer, approval status and change rationale.

## Authority and source handling

IRS forms, instructions and publications are important operational sources. Where legal interpretation is material, the rule owner must identify the controlling authority and record the review. A web page being current does not by itself establish that every described rule applies to every taxpayer.

The rule registry must distinguish official source material, extracted candidate rule, engineer-authored implementation, tax-domain-reviewed interpretation and approved executable rule.

## Lifecycle

DISCOVERED -> EXTRACTED -> MODELED -> TESTED -> TAX_REVIEWED -> APPROVED -> RETIRED

Only APPROVED versions can be selected by a production calculation path. A demo-only rule is explicitly labelled and cannot be mistaken for an approved IRS rule.

## Execution safety

- No dynamic eval or arbitrary Python from rule text.
- Use a small allow-listed operation set with typed inputs.
- Validate required inputs, ranges, units and dependencies.
- Record exact input hashes, rule version and output.
- Fail closed on missing or conflicting facts.
- Route legal ambiguity to a qualified reviewer.

## Current limitation

The current API includes a synthetic sum example to demonstrate graph lineage and year-version selection. It is not an IRS-approved wage computation rule and does not implement a complete tax return. The 2025 rule inventory and legal review remain project work.

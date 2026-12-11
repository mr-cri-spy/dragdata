# Temporal model

## Two clocks, plus tax-year context

A single tax_year attribute is not enough. DragData separates:

1. Valid time — when a rule, field definition or relationship applies in the tax domain.
2. System time — when the platform recorded or superseded that assertion.
3. Tax-year context — the filing year to which a return or form package belongs.

The first two are the bitemporal dimensions. The tax year is an additional domain attribute.

## Why both times matter

A rule can be legally effective from a particular date but only become known to the platform after a later publication or correction. We must be able to answer which rule applies to tax year Y and what the system knew on date T when a calculation was run.

## Recommended fields

valid_from, valid_to, recorded_at, superseded_at, tax_year, source_published_at, source_retrieved_at, rule_version_id, form_version_id, status, approved_by and approved_at.

All timestamps should be timezone-aware. Date-only legal effective dates should remain dates, not be silently converted to local timestamps.

## Version-selection contract

A calculation must select exactly one approved rule version for its tax-year context and knowledge timestamp. Zero matches means stop and request review. Multiple matches means an overlapping-version defect; do not pick one arbitrarily.

## Historical immutability

Do not overwrite a rule version after it has been used in a calculation. Create a new version, link it with SUPERSEDES, and preserve the old calculation run. If a correction is retroactive, valid time and system time let the system represent that correction without erasing what was previously recorded.

## RDF note

RDF graphs are snapshots and the core RDF data model is atemporal. Temporal information must be represented explicitly using named graphs, versioned resources, temporal vocabulary or a bitemporal application layer.

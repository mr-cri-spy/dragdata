# Architecture

## Design in one sentence

Keep source evidence, tax meaning, form layout, IRS rule versions and calculation executions separate, then connect them through explicit, time-aware relationships.

## Logical layers

1. Evidence — original documents, page references, extracted values and confidence.
2. Canonical tax data — normalized facts with taxpayer/household context, units, currency and evidence status.
3. Ontology and graph — domain concepts, versioned form fields, rules, calculations and lineage.
4. Rule selection — selects an approved rule version for a tax year and an as-of knowledge timestamp.
5. Deterministic computation — evaluates a narrowly defined, reviewed operation.
6. Validation and reconciliation — checks graph shape, arithmetic, cross-form consistency and differences from expected outputs.
7. Review and output — human approval, return rendering and immutable audit record.

## Why the graph is not the calculation engine

A graph is good at representing dependencies and answering lineage questions. It is not, by itself, a safe execution environment for tax law. The calculation service executes typed, versioned operations selected from an approved rule registry. Each run records its exact inputs and rule version.

## Node families

Taxpayer / TaxHousehold; SourceDocument / EvidenceAssertion / ExtractedValue; TaxConcept; Form / FormVersion / FieldConcept / FieldVersion; TaxRule / TaxRuleVersion; Calculation / CalculationRun; TaxReturn / ValidationFinding.

## Relationship families

CONTAINS_FIELD, REPRESENTS_CONCEPT, SUPPORTED_BY, NORMALIZES_TO, CONSUMES, EXECUTED_BY, PRODUCES, MAPS_TO, SUPERSEDES and VALIDATED_BY.

Relationships that affect calculations should themselves be versioned or point to a versioned relationship assertion. Do not mutate history in place.

## Proposed production stack

The public demonstrator uses Python, FastAPI, NetworkX and RDFLib. A production deployment should evaluate RDF/OWL and SHACL for portable semantics and graph validation; a graph store (RDF store or property graph) based on query and governance needs; PostgreSQL for transactional case data and audit records; object storage for encrypted source documents; a deterministic rule runtime; and workflow orchestration for extraction, review and calculation.

Neo4j is a candidate, not a decision already made. The choice should follow a prototype benchmark and competency review.

## Trust boundaries

The LLM is an assistant for document classification, extraction suggestions and source summarization. It cannot approve tax rules, decide legal applicability without review, or directly produce a filing-ready result. Uncertain extraction is routed to a human.

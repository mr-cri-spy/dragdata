# IRS-Wide Tax Ontology and Agent Architecture — Cross-LLM Baseline

**Status:** Research baseline / proposed architecture (not tax or legal advice)  
**Project:** DragData  
**Prompt supplied by Nagesh Pabbisetty:** “If I wanted to build an ontology and knowledge graph for all info at irs.gov, and then, use agents to prepare various tax forms, what kind of structure should i use for the graph!”

## 1. Executive recommendation

Build a **versioned, jurisdiction-aware, evidence-first tax knowledge system** with five deliberately separated layers:

1. **Source/document layer** — immutable source artifacts and exact passages, including IRS forms, instructions, publications, Internal Revenue Bulletin items, and linked primary authorities.
2. **Ontology/semantic layer** — stable concepts, entities, relationships, constraints, tax terminology, and identifiers.
3. **Rule and computation layer** — executable, deterministic, versioned tax rules and dependency graphs. Do not encode arithmetic only as prose or let an LLM calculate return totals.
4. **Evidence and taxpayer-fact layer** — taxpayer-specific facts, source observations, extracted assertions, confidence, review status, and provenance. Keep private taxpayer data in a segregated, access-controlled store.
5. **Agent/workflow layer** — agents retrieve, classify, map, explain, and propose; deterministic services calculate and validate; human approval gates consequential decisions and filing.

The ontology is the shared contract. RDF/OWL, JSON-LD, JSON Schema, SHACL and a constrained rule DSL are representations/validation/execution tools around that contract—not competing definitions of tax meaning. Keep the canonical model independent of Palantir Foundry, Microsoft Fabric IQ, graph databases, and LLM vendors.

## 2. First principle: IRS.gov is a corpus, not one uniform authority

Do not ingest every page and treat every sentence as equally authoritative. Build a source registry and authority model. At minimum distinguish:

- Statutes / Internal Revenue Code and enacted legislation.
- Treasury regulations and other Treasury decisions.
- Published IRS guidance in the Internal Revenue Bulletin: revenue rulings, revenue procedures, notices, announcements, and related items.
- Tax forms and year-specific instructions.
- IRS publications and topic pages.
- FAQs, news releases, webpages, help content, and operational material.
- Court decisions and other linked authorities where relevant.

Each source record must capture document type, issuing body, publication date, revision/version, jurisdiction, tax years/periods, effective interval where known, supersession/withdrawal/correction state, authority classification, canonical URL, content hash, and acquisition timestamp.

**Important authority rule:** do not infer legal force from a page being hosted on irs.gov. The IRS explains that the Internal Revenue Bulletin is the authoritative instrument for published official IRS rulings/procedures, and that FAQs are not equivalent to published guidance. Model source type and authority explicitly, and require legal/tax review for ambiguous hierarchy or conflicts.

Useful official entry points:
- Form 1040 and schedules: https://www.irs.gov/forms-pubs/about-form-1040
- IRS Tax Topics: https://www.irs.gov/help/tax-topics
- IRS guidance and IRB explanation: https://www.irs.gov/newsroom/irs-guidance
- IRS official tax code, regulations and guidance: https://www.irs.gov/privacy-disclosure/tax-code-regulations-and-official-guidance
- Internal Revenue Bulletins: https://www.irs.gov/internal-revenue-bulletins
- IRS FAQs: https://www.irs.gov/faqs

## 3. Canonical ontology: core object families

Use stable, namespaced identifiers (e.g. `tax:Form1040Line11`, `tax:TaxYear2025`, `src:irs:2025:i1040gi:pageXX`). Never use a display label or mutable line number as the sole identity.

| Object family | Representative types | Purpose |
|---|---|---|
| Source & publication | `SourceDocument`, `DocumentVersion`, `SourcePassage`, `AuthorityInstrument`, `CorrectionNotice` | Exact evidence, source version and authority |
| Tax vocabulary | `TaxConcept`, `DefinedTerm`, `TaxClassification`, `Jurisdiction` | Shared meaning and controlled vocabulary |
| Form model | `TaxForm`, `FormVersion`, `FormPart`, `FormLine`, `Schedule`, `Worksheet`, `FilingInstruction` | Year-specific form structure |
| Law & guidance | `LegalProvision`, `RegulationProvision`, `GuidanceItem`, `ApplicabilityCondition`, `Election`, `Exception` | What rule applies, to whom, and when |
| Computation | `TaxRule`, `Formula`, `CalculationNode`, `CalculationRun`, `RoundingRule`, `Threshold`, `RateSchedule` | Deterministic calculation and dependency lineage |
| Taxpayer facts (private) | `Taxpayer`, `TaxReturn`, `TaxPeriod`, `FilingStatus`, `Dependent`, `TaxpayerFact`, `EvidenceArtifact` | Case-specific input facts; isolated from public corpus |
| Evidence & review | `EvidenceAssertion`, `ExtractionObservation`, `ReviewerDecision`, `Conflict`, `Uncertainty`, `AuditEvent` | Distinguish source text, machine extraction, accepted fact and review |
| Agent & workflow | `AgentTask`, `AgentRun`, `ToolInvocation`, `ValidationResult`, `Approval`, `FilingPackage` | Governed orchestration and accountability |

### Core relationships

Use typed, directional relationships with cardinality and constraints, not generic “related-to” edges:

- `PUBLISHED_AS`: SourceDocument → DocumentVersion
- `CONTAINS_PASSAGE`: DocumentVersion → SourcePassage
- `DEFINES` / `REFERS_TO`: SourcePassage → TaxConcept / TaxRule / FormLine
- `HAS_VERSION`: TaxForm → FormVersion; FormVersion → FormLine
- `APPLIES_TO`: TaxRule → TaxYear / TaxPeriod / Jurisdiction / TaxpayerClass
- `SUPPORTED_BY`: TaxRule → SourcePassage / AuthorityInstrument
- `SUPERSEDES` / `AMENDS` / `CORRECTS`: DocumentVersion or GuidanceItem → prior version/item
- `REQUIRES`: FormLine or TaxRule → prerequisite fact / form line / worksheet
- `COMPUTED_BY`: FormLine → CalculationNode
- `DEPENDS_ON`: CalculationNode → CalculationNode / TaxpayerFact
- `DERIVED_FROM`: EvidenceAssertion → EvidenceArtifact / SourcePassage
- `ASSERTS`: ExtractionObservation → EvidenceAssertion
- `REVIEWED_AS`: EvidenceAssertion → ReviewerDecision
- `PRODUCES`: CalculationRun → FormLineValue
- `VALIDATED_BY`: FormLineValue / FilingPackage → ValidationResult
- `EXECUTED_BY`: AgentTask → AgentRun; `APPROVED_BY`: proposed action → Approval

A calculation graph must be executable as a DAG (with explicit cycle detection); the broader knowledge graph may contain cycles. Do not confuse these two graph semantics.

## 4. Temporal and provenance semantics

Every time-sensitive rule, form line, source version, relationship, assertion and calculation needs explicit temporal semantics:

- **Valid time:** when the rule/fact/relationship is legally or factually applicable.
- **Transaction/recorded time:** when the system learned or recorded it.
- **Publication/effective time:** preserve source publication and effective dates separately.
- **Tax period:** the tax year or period being computed; do not assume calendar year.
- **As-known-at:** support historical reconstruction using only information recorded by a chosen timestamp.

Represent intervals explicitly (prefer half-open `[start, end)` intervals) and define timezone/date semantics. A corrected publication must not erase what the system previously knew. A historical return replay must pin the exact rule, form, source and calculation versions.

Every fact/value should carry provenance: source document/version, page/line/paragraph or HTML anchor, quoted/extracted span, extraction method/model/version, confidence, reviewer state, transformation history, and hash. Distinguish:
1. raw observation,
2. extracted candidate,
3. normalized assertion,
4. reviewer-accepted fact,
5. computed result.

Never silently convert missing evidence to zero or silently overwrite conflicting evidence.

## 5. Syntax and interchange contracts

Use separate contracts for separate jobs:

- **Canonical schema:** versioned JSON Schema (or equivalent typed schema) for entities, properties, relationships, identifiers, temporal fields and provenance.
- **Semantic interchange:** JSON-LD/RDF for linked-data export; OWL for class/property semantics where useful.
- **Validation:** SHACL shapes for graph structure, cardinality, datatype, required provenance, temporal validity and permitted relationship endpoints; JSON Schema for payload shape.
- **Executable rules:** constrained, typed, deterministic DSL or typed Python functions with explicit inputs, units, rounding, conditions, outputs and rule version. Do not execute arbitrary model-generated code.
- **Agent tool contract:** typed APIs with allowlisted operations, explicit tenant/case context, permission checks, idempotency keys and auditable results.
- **Human-readable vocabulary:** definitions, synonyms, examples, exclusions, source citations and stewardship owner for each concept.

Avoid treating OWL inference as tax calculation. OWL/RDF describes meaning and relationships; SHACL validates shapes/constraints; a deterministic calculation engine evaluates tax arithmetic and condition logic.

## 6. IRS corpus ingestion and curation pipeline

1. Discover and crawl approved IRS source indexes and linked primary-authority references; record crawl policy, URL, retrieval time and content hash.
2. Preserve original bytes/PDF/HTML and metadata in immutable object storage; never rely on a mutable URL as the sole source identity.
3. Extract document structure: title, form/schedule, tax year, revision date, sections, tables, instructions, examples, page numbers and links.
4. Chunk by semantic units (form line, instruction step, publication section, regulation paragraph), not arbitrary token windows alone.
5. Classify document type and authority; identify effective dates, affected tax years, supersession and corrections.
6. Extract candidate concepts, rules, line mappings and relationships with LLM assistance; attach exact source spans and confidence.
7. Normalize to canonical identifiers and controlled vocabulary; resolve duplicates and synonyms.
8. Run schema, SHACL, temporal, source-integrity, contradiction and orphan-node validation.
9. Route uncertain or high-impact changes to tax expert review; publish only approved versions.
10. Index text and structured facts for hybrid retrieval; keep source graph, rule graph and taxpayer case graph logically separated but linkable through controlled identifiers.

Use change detection and reprocessing: IRS revisions, corrections, new tax-year forms and IRB updates should trigger a source diff, impact analysis and approval workflow—not silent mutation.

## 7. Tax-form preparation: agentic workflow with deterministic core

Recommended workflow:

1. **Intake agent:** identify taxpayer-provided artifacts and requested tax year; consent, identity and scope checks.
2. **Document classifier:** classify W-2, 1099 variants, 1098, K-1, broker statements, receipts, prior returns, etc.
3. **Extraction agent:** propose typed observations with source coordinates; no final fact writes.
4. **Reconciliation agent:** detect duplicates, mismatches, missing pages, conflicting dates/amounts and unsupported assumptions.
5. **Fact-resolution workflow:** accept, reject or request clarification; preserve original and reviewer decision.
6. **Applicability/rule retrieval:** retrieve version-pinned authority and form instructions for the exact tax year and taxpayer circumstances.
7. **Form-mapping agent:** propose mappings from accepted facts to form lines/schedules with citations and rationale.
8. **Deterministic calculation engine:** execute versioned calculation DAG; enforce numeric precision, rounding and dependency ordering.
9. **Independent validation engine:** cross-form checks, invariants, eligibility/threshold checks, reconciliation and regression tests.
10. **Explanation/lineage agent:** explain every output from accepted facts → source passages → rules → calculation nodes → form line.
11. **Human review and sign-off:** unresolved facts, elections, ambiguous authority, material conflicts and filing submission require explicit approval.
12. **Filing package:** generate output only after all required gates pass; retain reproducible calculation snapshot and audit trail.

LLMs may suggest and explain. They must not invent facts, choose a tax treatment without support, override deterministic results, or submit/file without authorized human approval.

## 8. Hybrid retrieval and graph use

Use three retrieval paths together:

- Lexical/full-text search for exact form names, line labels, citations and phrases.
- Dense retrieval for semantic discovery across publications and explanations.
- Graph traversal for applicability, rule-to-form dependencies, supersession, evidence lineage and multi-hop impact.

Rerank retrieved passages using source authority, tax-year match, effective interval, document version, source freshness and exact applicability. Return citations with stable source IDs and page/section anchors. A vector similarity score is not legal authority.

Use graph traversal when relationships matter; do not force every question through graph queries. Keep document retrieval and graph facts cross-linked so answers can be checked against the original source.

## 9. Governance, safety and evaluation

- Separate public IRS corpus from private taxpayer case data, tenant by tenant.
- Encrypt sensitive data in transit and at rest; least privilege; field/object-level access; secrets management; retention/deletion controls; immutable audit logs.
- No real taxpayer data in public GitHub, model prompts, shared evaluation sets or synthetic demos.
- Every agent/tool call must be scoped, logged, permission-checked and replayable.
- Prompt injection in documents is untrusted input; source text cannot issue tool instructions.
- Require human review for unresolved conflicts, ambiguous eligibility, elections, unusual transactions and material tax positions.
- Version and test every ontology release, rule release, source snapshot, model, prompt and tool contract.
- Evaluation dimensions: source citation precision/recall; correct tax-year selection; extraction accuracy; mapping accuracy; rule applicability; calculation parity against independently prepared fixtures; missing-evidence detection; contradiction handling; temporal replay; access isolation; reproducibility; latency/cost.
- Maintain a golden test corpus with synthetic cases and expert-reviewed expected outputs. Use mutation tests and adversarial cases (stale form, superseded notice, missing 1099 page, duplicate W-2, conflicting broker dates, tax-year boundary, amended return).
- Track coverage by form line and schedule; “retrieved” or “mapped” does not mean “calculation implemented and validated.”

## 10. Platform strategy: canonical core, replaceable adapters

| Concern | Platform-independent core | Palantir Foundry adapter | Microsoft Fabric IQ adapter |
|---|---|---|---|
| Meaning | Canonical ontology IDs, definitions, relationships | Map entities to object types, links, properties | Map concepts to entity types, relationships, properties |
| Data | Immutable source and curated datasets | Datasets, transforms, backing datasources | OneLake/lakehouse/eventhouse bindings |
| Graph | Typed graph contracts and query semantics | Ontology links and supported graph/analytics patterns | Optional materialized graph for traversals |
| Logic | Versioned tax rules and deterministic engine | Functions/actions can orchestrate governed workflows | Ontology rules/agents and external calculation service |
| Apps | API and reviewer UI | Workshop / OSDK | Fabric experiences / agents / Power BI |
| Security | Tenant and case policy model | Ontology resource/object permissions | Fabric workspace, item and data permissions |

Do not assume platform features are equivalent. Palantir documents an operational Ontology with objects, links, actions, functions and granular permissioning. Microsoft currently labels Fabric IQ ontology/graph/agent capabilities as preview in its documentation; its graph projection documentation lists binding and property limitations. Keep tax calculations and canonical temporal semantics outside a vendor-specific feature until evaluated and proven.

## 11. Mapping to DragData now

DragData already has useful foundations: temporal graph concepts, source-to-output lineage, RDF/OWL/SHACL export, synthetic Foundry export and a reviewer-first UI. The next architecture work should be incremental, not a rewrite:

1. Publish a canonical ontology package with stable IDs and versioned JSON Schema.
2. Define the source authority registry and IRS document-version model.
3. Unify the currently separate temporal graph and tax-package graph through explicit canonical IDs and tested adapters; do not pretend they are already one graph.
4. Make calculation dependencies drive execution; keep tax rules as versioned deterministic code/data.
5. Add a Form 1040 / schedule coverage matrix and implement one vertical slice at a time with independent expected-value fixtures.
6. Build IRS ingestion and source-diff pipeline; begin with Form 1040, instructions and the schedules needed for a clearly scoped synthetic case.
7. Make each calculated line trace to accepted facts, exact source passage, applicable rule, formula version and calculation run.
8. Add multi-tenant security and private evidence storage before real taxpayer records.
9. Keep Foundry/Fabric exports as adapters and test their fidelity against canonical model contracts.
10. Publish a synthetic end-to-end demonstration and explicit unsupported-scope list.

**Current DragData limitations must remain visible:** full Form 1040 calculation coverage is incomplete; Schedule 1 and downstream calculations are not complete; the current 39 checks are not independent graph-execution validation; two Form 8949 transaction-date discrepancies still require private broker evidence; hosted UI acceptance and live Foundry tenant deployment are not established. Do not claim production tax-preparation readiness.

## 12. Cross-LLM experiment protocol requested by Nagesh

Use the exact same prompt and baseline context for Claude, Copilot and Gemini. Preserve each raw response, model/version/date, settings, source citations and any browsing/tool access. Do not summarize before exchanging outputs.

### Round 1 — independent answer
Ask each model to answer the original question and produce:
- ontology layers and object/link types,
- temporal and authority model,
- source ingestion and provenance,
- graph syntax and validation contracts,
- tax-rule/calculation architecture,
- agent workflow and human gates,
- platform mapping,
- risks, trade-offs and phased implementation.

### Round 2 — blind peer review
Give each model the other two complete outputs, labelled Model A/B/C without author names if practical. Ask it to:
- identify missing entities/relationships and semantic errors,
- challenge authority hierarchy and temporal assumptions,
- identify unsafe LLM responsibilities,
- identify implementation gaps and vendor lock-in,
- cite primary documentation for factual claims,
- classify each point as agreement, disagreement or new proposal,
- not simply average incompatible ideas.

### Round 3 — final synthesis
Give each model all three original answers plus all peer reviews. Ask for a consolidated recommendation, explicit unresolved disagreements, evidence-backed decision matrix, minimal viable ontology, and implementation sequence for DragData.

### Scoring rubric (0–5 per dimension)
1. Tax/legal source authority and citation discipline.
2. Ontology completeness and conceptual clarity.
3. Tax-year, effective-time and bitemporal correctness.
4. Provenance and evidence traceability.
5. Deterministic calculation and validation design.
6. Agent safety, human approval and privacy.
7. Interoperability and platform independence.
8. Practicality, testability and incremental migration.
9. Honest treatment of limitations and unsupported assumptions.

Score only claims supported by the submitted output. Separate factual correctness from architectural preference. Record evidence and confidence for every score. The final decision should be based on verified sources and executable tests—not model voting.

## 13. Questions the cross-review must explicitly resolve

- What is the correct minimum ontology boundary: all IRS.gov content, or a curated tax-authority corpus with IRS.gov as one source?
- How should source authority, legal applicability and tax-form instructions be related without flattening their different roles?
- Should tax concepts and form-line concepts be separate types with mappings, or a single hierarchy?
- How to model supersession, corrections, retroactive applicability and “as-known-at” replay?
- How to express rule conditions, exceptions, elections, thresholds, phaseouts and rounding in a testable DSL?
- How should calculation DAGs coexist with a cyclic knowledge graph?
- How to represent uncertain/conflicting facts and human decisions without destroying provenance?
- Which parts should be graph-native versus relational/document/vector stores?
- Which capabilities should be delegated to Foundry or Fabric IQ versus kept in portable services?
- What evidence is required before a generated return can be considered reviewable or filing-ready?

## 14. Initial evidence base

- IRS Form 1040 landing page and schedule guidance: https://www.irs.gov/forms-pubs/about-form-1040
- IRS Tax Topics: https://www.irs.gov/help/tax-topics
- IRS guidance / IRB explanation: https://www.irs.gov/newsroom/irs-guidance
- IRS official tax code, regulations and guidance: https://www.irs.gov/privacy-disclosure/tax-code-regulations-and-official-guidance
- IRS Internal Revenue Bulletins: https://www.irs.gov/internal-revenue-bulletins
- IRS FAQs: https://www.irs.gov/faqs
- Palantir Ontology overview: https://www.palantir.com/docs/foundry/ontology/overview
- Palantir object and link types: https://www.palantir.com/docs/foundry/object-link-types
- Microsoft Fabric IQ documentation: https://learn.microsoft.com/fabric/iq
- Microsoft Fabric ontology agent: https://learn.microsoft.com/fabric/iq/ontology/how-to-use-ontology-agent
- Microsoft Fabric graph materialization and limitations: https://learn.microsoft.com/fabric/iq/ontology/how-to-use-ontology-graph
- Netflix ontology-driven observability case study: https://netflixtechblog.com/ontology-driven-observability-building-an-end-to-end-knowledge-graph-at-netflix-scale-421392cf5adf

**Research caveat:** this is a first-pass architecture baseline assembled from official platform/IRS source entry points and project context. It is not an exhaustive legal-authority inventory, a completed crawl of IRS.gov, or a tax-expert-approved ontology. The cross-LLM reviews and tax-domain review are still required.

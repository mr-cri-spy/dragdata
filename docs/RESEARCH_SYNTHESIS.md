# DragData research synthesis: knowledge graphs, ontology, temporal lineage, and agent workflows

**Assignment owner:** Nagesh Pabbisetty, bFirst.ai  
**Project:** DragData  
**Scope:** Apply the supplied knowledge-graph readings to the FROM_Account → TO_Account tax-preparation problem.  
**Status:** Research synthesis and architecture decisions; not a claim of complete IRS rule coverage or a deployed Palantir Foundry tenant.

## 1. Assignment interpretation

The assignment is not simply to draw a graph or build a tax calculator. It asks for a strategy for representing tax information—ontology, syntax, semantics—and a working explanation of how source documents in FROM_Account lead to final returns in TO_Account. Both nodes and computational relationships must have a time dimension.

The system therefore needs to answer, reproducibly:

> For a source field and a tax year, which output fields depend on it, through which transformations and conditions, under which rule versions, and on what evidence?

A graph path is only trustworthy when every step carries provenance, applicability, validation state, and enough information to reproduce the result.

## 2. Research review

### 2.1 Ontology is an evolving engineering process, not a one-time diagram

**Source:** Konrad Kaliciński, [Building an Ontology for a Knowledge Graph Is a Process, Not a Diagram](https://medium.com/neo4j/building-an-ontology-for-a-knowledge-graph-is-a-process-not-a-diagram-b30efb8cc632).

The article frames ontology development as an iterative process: establish entity categories, decide what belongs in nodes versus properties, formalize relationships, and evolve the model as the domain changes. It points to established ontology-engineering methods and competency questions.

**Application to DragData:** begin with competency questions, not a diagram. Examples:
- Which source evidence supports Form 1040 line 1a for tax year 2025?
- Which rule version made a dependency valid?
- What downstream fields must be reconsidered if a source document is corrected?
- Can the system reproduce the graph as it was known at a prior system time?

The ontology should be reviewed against these questions as forms, rules and tax years are added. A tax concept should not become a node merely because it appears in a PDF; model it as an entity when it has independent identity, relationships, lifecycle or governance significance. Use properties for simple attributes.

### 2.2 OKF and RAG: distinguish curated authority from probabilistic discovery

**Sources supplied:**
- [Beyond RAG: How Google's Open Knowledge Format (OKF) Is Replacing the Vector Database](https://secret-dev.medium.com/beyond-rag-how-googles-open-knowledge-format-okf-is-replacing-the-vector-database-2ffb5bc2f8eb)
- [OKF + RAG: The Ultimate AI Agent Architecture](https://medium.com/@ravishkhullar/okf-rag-the-ultimate-ai-agent-architecture-26b9ceed44f1)

The second article describes a two-memory pattern: a curated, reviewed knowledge base for canonical definitions and rules, alongside RAG over a broader unstructured corpus for discovery. It argues that semantic similarity is not the same as factual authority. The first supplied article was not independently retrievable in full during this review; its specific claims should therefore be verified before being treated as established facts. The OKF architecture is treated here as a proposal described by the supplied authors, not as a verified replacement for all vector databases.

**Application to DragData:**
- IRS forms and instructions are authoritative rule sources; store exact source URL, tax year, publication/revision metadata, form line, and verification state.
- Curated rule records are the canonical execution source after review.
- RAG may discover candidate IRS passages, related guidance, and relevant documentation, but must not directly authorize a tax calculation.
- Keep retrieved passages and generated interpretations separate from approved rules.
- Require a deterministic rule identifier and version for every executed calculation.

### 2.3 Agent workflows: constrain deterministic work; keep loops for uncertainty

**Source:** LangChain, [3 Years of Graph Engineering with LangGraph](https://www.langchain.com/blog/3-years-of-graph-engineering-with-langgraph).

The article distinguishes deterministic nodes, model calls, tool calls and agent steps. It emphasizes that graphs encode valid paths and conditional transitions; production workflows may require cycles for retries, missing information, validation and human approval. It also warns against forcing open-ended research into an unnecessarily fixed graph.

**Application to DragData:** tax calculation and reconciliation should be deterministic code, not free-form LLM output. LLMs can assist with document classification, candidate field extraction, research synthesis and exception explanations. A controlled workflow should validate extraction, resolve ambiguity, select a year-specific rule, calculate, reconcile and route exceptions. Loops are appropriate for low-confidence extraction, missing evidence and failed validation, but must not silently bypass a failed control.

### 2.4 Ontology and semantic layer have different responsibilities

**Source:** OceanBase, [Ontology vs. Semantic Layer: Why Your AI Agent Needs Both](https://en.oceanbase.com/blog/29558573568).

The article's central distinction is useful: an ontology describes what domain concepts are and how they relate; a semantic layer defines how metrics or values are computed consistently. A knowledge graph contains instances connected through those modeled relationships. The article also describes combining ontology, semantic definitions, lineage, quality and access policy as a governed context layer.

**Application to DragData:**
- Ontology: TaxForm, TaxField, TaxConcept, TaxRule, RuleVersion, SourceDocument, Evidence, Calculation and TaxCase.
- Semantic/calculation layer: explicit, testable formulas and transformations with typed inputs and outputs.
- Knowledge graph: actual case-specific document, field, rule and output instances.
- Governance: source citations, quality status, access restrictions, approval and audit trail.

Do not place all formula logic inside ontology labels or descriptions. The ontology supplies meaning and relationships; the calculation engine executes versioned, tested logic.

### 2.5 Knowledge graphs support reliable, explainable AI

**Source supplied:** Joakim Söderberg, [Knowledge Graphs as a Foundation for Reliable AI — A Practical Example](https://medium.com/@joakim.soderberg/knowledge-graphs-as-a-foundation-for-reliable-ai-a-practical-example-de11fb1e06e1).

The LinkedIn article preview identifies the topic and author but the full supplied article was not independently retrieved in this review. Its detailed claims should be checked before quoting or attributing specific techniques.

**Application to DragData:** use graph-backed provenance and explicit relationships to constrain AI assistance. An LLM may explain a validated path, but the path and computed result must come from inspectable graph data and deterministic rules.

### 2.6 Ontology-driven observability: correlate evidence, do not confuse correlation with causation

**Source:** Netflix Technology Blog, [Ontology-Driven Observability: Building an End-to-End Knowledge Graph at Netflix Scale](https://netflixtechblog.com/ontology-driven-observability-building-an-end-to-end-knowledge-graph-at-netflix-scale-421392cf5adf).

The article describes a shared ontology across specialist domains, typed entities, consistent identifiers, enrichment pipelines and a correlation engine that uses temporal proximity and evidence to propose hypotheses. It explicitly distinguishes proposing evidence-backed correlations from making causal conclusions.

**Application to DragData:**
- Use canonical identifiers and explicit types across forms, fields, rules and evidence.
- Record each enrichment and mapping as a traceable operation.
- Preserve rejected or superseded hypotheses and their reasons.
- Treat a graph path as a dependency/provenance claim only when rule semantics support it; temporal proximity alone does not establish tax causation.
- Separate observed facts, inferred relationships and verified computational dependencies.

### 2.7 Semantic layer as a translation boundary

**Source:** Vu Trinh, [What the f*** is a semantic layer?](https://blog.dataengineerthings.org/what-the-f-is-a-semantic-layer-01aba6f7e964).

The article describes the semantic layer as a translator between modeled data and its consumers. It argues that semantic layers depend on sound underlying data modeling; they do not repair ambiguous entities, inconsistent definitions or missing join keys by themselves. It also explains why predefined, governed metrics can make agent queries more reliable than asking an LLM to invent SQL.

**Application to DragData:** define stable tax concepts, keys, cardinalities, field types and dependency semantics before exposing a natural-language interface. Expose only approved calculations and mappings to an AI assistant. Do not let the assistant infer joins or tax formulas from column names.

### 2.8 Supplied LinkedIn reference

**Source:** [Mahesh Londhe — supplied AI engineering post](https://www.linkedin.com/posts/mahesh-londhe-24a47aab_aiengineering-rag-llm-share-7518895476092522496-frUo/).

The post was not independently accessible in the research environment. Do not attribute specific claims to it until it has been reviewed in an authenticated browser session.

## 3. Resulting architecture decisions

| Concern | Decision | Reason |
|---|---|---|
| Domain meaning | Explicit ontology with competency questions | Prevents a diagram-only ontology and supports iterative evolution |
| Canonical rule knowledge | Curated, version-controlled IRS rule records | Similarity retrieval is not authority |
| Discovery | Optional RAG over IRS and project documents | Useful for finding candidate evidence, not approving formulas |
| Calculation | Deterministic, typed, tested rule engine | Reproducibility and auditability |
| Agent workflow | Hybrid graph: deterministic stages plus bounded agent steps and exception loops | Constrains consequential operations without preventing recovery |
| Temporal model | Valid time plus system/transaction time on nodes and relationships | Supports tax-year applicability and historical reconstruction |
| Provenance | Every output has source, rule, transformation and validation trace | Enables reviewer inspection |
| Uncertainty | Explicit confidence, status and missing-evidence objects | Prevents silent assumptions |
| User experience | Graph explorer plus lineage, rule and reconciliation views | Makes reasoning inspectable |
| Enterprise platform | Map ontology objects, links, actions, functions and Workshop views to Foundry if an authorized tenant exists | Uses Foundry's operational ontology model without claiming access that has not been verified |

## 4. Temporal model: node and relationship versioning

A node or edge must not be updated in place when its meaning or applicability changes.

Recommended shared temporal metadata:

- `valid_from`: start of domain applicability.
- `valid_to`: end of domain applicability (exclusive boundary recommended).
- `recorded_at`: when this system recorded the assertion.
- `superseded_at`: when the system stopped treating this record as current.
- `tax_year`: tax-year scope where applicable.
- `source_reference`: IRS or other authoritative source.
- `version_id`: immutable version identifier.
- `verification_status`: candidate, reviewed, verified, rejected or superseded.

For an edge, also retain:
- `relationship_type`
- `source_node_version_id`
- `target_node_version_id`
- `rule_version_id`
- `condition_expression` or a reference to a typed condition
- `transformation_id`
- `evidence_ids`

A historical query must select both the node versions and edge versions valid for the requested tax year and known to the system at the requested system time. This avoids a subtle error: selecting a 2025 field definition but accidentally traversing a relationship introduced only in a later rule release.

## 5. Syntax and semantics

**Syntax** is the machine-readable representation: RDF triples, typed properties, stable identifiers, explicit edge records, JSON/YAML rule definitions and validation shapes.

**Semantics** is what those representations mean: e.g. “W-2 Box 1 is wage income reported by an employer” and “this particular tax-year rule maps an eligible source field to a destination field under stated conditions.”

A graph should not rely on edge labels alone. Define:
- Domain and range types for each relationship.
- Cardinality and uniqueness constraints.
- Units, currency and precision for numeric values.
- Whether a field is an amount, date, identifier, boolean or category.
- Whether a relationship is direct, conditional, derived, supporting or merely informational.
- The rule and evidence that justify a computational edge.

Use RDF/OWL for shared domain semantics and SHACL for graph-shape validation. Use explicit rule schemas and code tests for calculations; SHACL does not replace tax-law validation.

## 6. Foundry mapping

Palantir's official documentation describes an Ontology composed of object types, link types, action types and functions, with applications such as Workshop consuming the operational model. This aligns with the DragData domain model:

| DragData concept | Foundry concept |
|---|---|
| TaxCase, SourceDocument, TaxForm, TaxField, TaxRule, RuleVersion, Calculation, Evidence | Object types |
| CONTAINS_FIELD, MAPS_TO, DEPENDS_ON, GOVERNED_BY, DERIVED_FROM, SUPPORTED_BY | Link types |
| Start case, validate mapping, request review, reconcile | Action types |
| Temporal traversal, lineage resolution, calculation orchestration | Functions |
| Case overview, lineage explorer, year comparison, exception queue | Workshop application |
| Versioned source/rule/output tables | Backing datasets and pipelines |

Official references:
- [Foundry developer documentation](https://www.palantir.com/docs/foundry/developers)
- [Foundry platform summary](https://www.palantir.com/docs/foundry/getting-started/foundry-platform-summary-llm)
- [Ontology backend architecture](https://www.palantir.com/docs/foundry/object-backend)
- [Functions overview](https://www.palantir.com/docs/foundry/functions/overview)

**Access boundary:** this mapping is an implementation design. It is not evidence that a Foundry tenant has been provisioned or that objects have been created in one. Actual Foundry deployment requires authorized tenant access and suitable permissions.

## 7. Proposed end-to-end tax workflow

1. Register source documents without exposing sensitive contents in logs.
2. Identify document type and tax year; retain classification confidence.
3. Extract candidate fields and preserve source-page/field provenance.
4. Validate field types and detect duplicates or conflicting evidence.
5. Resolve each field to a TaxConcept and a versioned TaxField.
6. Select IRS RuleVersion using tax year and valid-time interval.
7. Traverse only valid, typed, condition-satisfied dependencies.
8. Execute deterministic transformations and calculations.
9. Produce output-field values with complete lineage.
10. Reconcile against the supplied TO_Account reference output.
11. Route mismatches, missing evidence and low-confidence extraction to review.
12. Preserve the complete run, rule versions and graph snapshot for replay.

## 8. Competency questions for acceptance testing

- Given a source field and tax year, can the system find all valid downstream outputs?
- Can it show the exact rule version and IRS source for every computational edge?
- Can it distinguish a direct mapping from a conditional calculation?
- Can it reproduce a prior run using the rule and graph versions known at that time?
- Can it show what changed between two tax years without inventing differences?
- Can it identify missing evidence rather than assume a value?
- Can it explain why a path was rejected?
- Can a reviewer trace an output back to a source document and exact field?
- Can the graph be validated independently of the LLM?
- Can the same ontology be projected into Foundry without losing temporal metadata?

## 9. Limitations and verification notes

- The supplied OKF article about Google's Open Knowledge Format and the supplied LinkedIn post were not independently retrieved in full in this review. Treat their details as pending verification.
- The supplied Joakim Söderberg article was identified through a LinkedIn preview; its full text was not independently inspected.
- Research articles are design inputs, not tax authorities.
- IRS instructions and forms remain the source of tax-rule authority.
- The current DragData implementation has selected 2025 mappings and a synthetic multi-year demonstration; it is not complete field coverage or a production tax preparation system.
- Foundry tenant access and actual deployment must be verified separately.

## 10. References

All nine original references are listed in the assignment's source register. The accessible articles and official Palantir documentation are linked inline above. Foundational standards:
- [W3C RDF 1.1 Concepts](https://www.w3.org/TR/rdf11-concepts/)
- [W3C SHACL](https://www.w3.org/TR/shacl/)

---

## Appendix — reading-to-design matrix (v0.2 implementation)


Nine sources were assigned. Eight were read (directly or via a scraper summary). The LinkedIn post (Mahesh Londhe) could not be retrieved from this environment; it is listed as **not read** rather than summarised from guesswork. Paste its text and it will be added.

Each entry gives the idea in a sentence or two and the concrete design decision it produced.

| # | Source | Key idea | Applied in DragData |
|---|---|---|---|
| 1 | Kaliciński — ontology building (Neo4j blog) | An ontology is built iteratively from **competency questions**, top-down, bottom-up or middle-out, and must be maintained against drift; sometimes you don't need one. | Middle-out: started from the real 2025 package (bottom-up) and IRS form structure (top-down). The competency questions are the assignment's: *"Given this source field and year, which outputs depend on it, through which calculations, under which rules?"* — each is a test. Drift is handled by versioning, not editing. |
| 2 | Open Knowledge Format (Secret Dev) | Deterministic navigation of structured, authoritative knowledge beats probabilistic retrieval when answers must be exact. | Tax lineage is answered by graph traversal, never by vector similarity. Every arc cites its IRS source. |
| 3 | OKF + RAG hybrid (Khullar) | Use authoritative structured knowledge for precise facts and RAG for broad search. | Graph = system of record for rules and dependencies. Retrieval (future) only finds *which IRS page* to read when drafting a `candidate` rule; a human promotes it. |
| 4 | LangGraph | Graphs encode known structure; there is a spectrum from determinism to agency; cycles support retries, human review and missing information. | Calculation DAG is fully deterministic. The *human loop* is explicit: `MISSING_EVIDENCE` → `BLOCKED` → `markEvidenceMissing` / `attachEvidence` actions, and `candidate` → `approveCandidateMapping`. Open-ended work (reading new IRS PDFs) is kept out of the DAG. |
| 5 | OceanBase — semantic layer vs ontology | Ontology says *what things mean*; a semantic layer says *how metrics are calculated*. You need both. | `TaxConcept`/`OutputField` (meaning) are separate from `Calculation`/`RuleVersion` (how it is computed). AGI keeps one meaning while its formula and printed line vary by year. |
| 6 | Söderberg — insurance KG | LLM extraction → ontology mapping → SHACL + SPARQL validation, with layers kept separate. | RDF export validated by SHACL (`temporal-shapes.ttl`) including SPARQL constraints. Extraction, mapping and validation are separate modules (`pdf_locator`, `tax_catalog`, `temporal_rdf`). |
| 7 | Netflix knowledge graph | RDF/OWL/SHACL/SPARQL; identity first; ontology as code; snapshot per harvest; LLMs constrained to typed predicates; humans approve. Little on temporal modelling. | Identity first: logical ids (`out:1040:agi`) are separate from printed lines. Ontology as code: the graph is generated from `tax_catalog.py`, reviewed in Git. Snapshots by (year, as_of). **Gap we fill:** Netflix snapshots per harvest; DragData adds bitemporal time on each node *and arc*. |
| 8 | Data Engineer Things — semantic layer | Conceptual introduction to semantic layers. | Same conclusion as #5; reinforced keeping calculation definitions declarative and cited. |
| 9 | LinkedIn — Londhe | **Not read** (access denied from this environment). | — |

### Where the sources fell short for tax

None of the sources handles **time on relationships**. Tax needs it: in 2025 the SALT limit depends on AGI; in 2024 it did not. That is an arc that exists in one year and not the other, with a different worksheet on a surviving arc. DragData's bitemporal arcs are the contribution beyond the reading list.

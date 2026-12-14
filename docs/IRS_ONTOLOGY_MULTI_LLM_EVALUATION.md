# IRS-wide Ontology and Agentic Tax Preparation — Architecture Evaluation

**Prepared:** 14 December 2026  
**Project:** DragData  
**Status:** Research-backed architecture recommendation; Stage A multi-LLM baselines captured 14 December 2026 (see §12 tracker); Stage B reviews partly pending  
**Audience:** Technical review with Nagesh Pabbisetty

> **Evidence note:** Sections 1–11 and 13 were written before any model was queried. On 14 December 2026 the Stage A prompt was run in Copilot, Gemini and Claude, and their raw answers are preserved; see the §12 tracker. Stage B reviews are partly pending. Model output is not legal validation.

## 1. Executive recommendation

Do not build one giant graph by indiscriminately crawling every page on IRS.gov. Build a **modular, versioned federal-tax knowledge system** with a small stable core ontology, domain modules, a source/authority graph, tax-year-specific form schemas, and a separate taxpayer-case graph. Connect these with explicit, typed, provenance-bearing links.

The recommended architecture is:

1. **Source and authority layer:** preserve each source artifact, its version, publisher, publication date, retrieval time, source type, jurisdiction, citation and authority/reliance classification.
2. **Canonical tax-domain ontology:** model stable concepts such as wage income, filing status, basis, deduction, credit, withholding and taxable income independently of a form's printed line labels.
3. **Versioned forms and schema layer:** model Form 1040, schedules, attachments, field concepts, field versions, MeF XML schema versions and business-rule versions by tax year and revision.
4. **Evidence and assertion layer:** represent facts extracted from source documents as evidence-backed assertions with page/field location, extraction method, confidence, review state and links to the original evidence.
5. **Rule and calculation layer:** represent tax rules as reviewed, immutable, effective-dated versions. Execute calculations in a deterministic, typed rule engine—not in an LLM or free-form graph query.
6. **Agent and workflow layer:** use agents for discovery, classification, extraction suggestions, retrieval, explanation and workflow coordination. Require deterministic validation and human approval before any filing-ready output.
7. **Governance and observability layer:** track provenance, version selection, lineage, access, corrections, evaluation, agent actions, validation outcomes and reviewer decisions.

Use a **hybrid architecture**: relational storage for cases and transactions; object storage for encrypted evidence; a graph/RDF representation for semantic relationships and lineage; search/vector retrieval for long-form source text; and a deterministic computation service for tax arithmetic and rule execution. OKF can serve as a portable knowledge interchange and agent-context format. It is not the ontology, authoritative source repository, calculation engine or complete replacement for RAG.

Keep the ontology and rule contracts vendor-neutral. Evaluate Palantir Foundry and Microsoft Fabric IQ as deployment options behind adapters. Fabric IQ ontology is documented as **preview** in current Microsoft Learn documentation; do not treat preview status as production readiness or claim a cost/performance winner without a controlled workload benchmark.

## 2. The critical scope correction: “all information at IRS.gov”

“Everything on IRS.gov” is not a single homogeneous knowledge domain. It contains material with different purposes and levels of authority: forms, instructions, publications, official guidance, Internal Revenue Bulletin content, FAQs, news, data/statistics, manuals, developer documentation, e-file specifications and service information. Some electronic filing schemas and business rules are distributed through the registered e-Services Secure Object Repository rather than freely downloadable public pages.

The first release should create a **source inventory and source classification system**, not attempt to turn every page into an executable tax rule.

### Source classes and treatment

| Source class | Examples | Graph treatment | Can it directly approve a tax rule? |
|---|---|---|---|
| Statutory authority | Internal Revenue Code, Title 26 U.S.C. | Cite and link to statutory sections; capture enactment/amendment history | Primary law; legal interpretation still requires review |
| Treasury regulations | 26 CFR, final/temporary regulations and Treasury Decisions | Versioned authority, section, effective date, amendments | High-authority published guidance; qualified review required |
| Published IRS guidance | Revenue rulings, revenue procedures, notices, announcements in the Internal Revenue Bulletin | Separate document and ruling/procedure objects; cite exact sections and supersession links | May be precedential as described by IRS; review applicability and later developments |
| Forms and instructions | Form 1040, schedules, line instructions | Form/version/field schema and operational instructions | Useful operational guidance; not equivalent to statute or regulations |
| IRS publications and webpages | Publications, topic pages, FAQs | Searchable explanatory source; record source type and caveats | Not automatically controlling authority |
| IRS internal manuals | Internal Revenue Manual (IRM) | Administrative/process source, explicitly labelled | Not a substitute for tax law |
| E-file technical specifications | MeF XML schemas, business rules, WSDLs | Versioned technical contract for e-file structure and validation | Technical acceptance rules, not independent legal authority |
| Statistics and datasets | SOI and other public data | Dataset, observation, dimensions, release and methodology | Evidence for analysis, not tax-law rules |
| News/service content | News releases, notices about IRS services | Search/index and operational knowledge | No |

The IRS states that the Internal Revenue Bulletin is its authoritative instrument for announcing official rulings and procedures, and it distinguishes published guidance from informal guidance such as FAQs. It also explains that the Internal Revenue Code is enacted by Congress and Treasury regulations provide the official Treasury interpretation. Therefore, **the graph must model source type and authority separately from relevance and retrieval rank**. A highly relevant FAQ must never outrank a controlling statute or applicable regulation merely because a vector search scored it higher.

Important source constraints:
- The IRS MeF page says schemas and business rules are distributed through the registered user portal / e-Services mailbox for relevant form families. Do not assume all technical artifacts are public crawl targets.
- IRS API access is product-specific and may require an approved application and client ID. A public web page is not the same thing as an unrestricted API.
- IRS.gov is not the whole universe of federal tax authority. The system must link to official U.S. Code, eCFR, Federal Register and relevant judicial decisions when needed, while preserving the IRS source as the publisher of IRS guidance.

## 3. Proposed ontology: modular, versioned, evidence-first

### 3.1 Stable core classes

| Class | Purpose | Important properties |
|---|---|---|
| SourceArtifact | Logical identity of a published source | source ID, title, publisher, source type, jurisdiction |
| SourceVersion | Exact retrieved/published revision | canonical URL, content hash, published date, retrieved time, version label, status |
| SourceSection | A section, paragraph, table, line or page within a source | locator, heading, page/line, text hash |
| Authority | Authority/reliance classification | authority class, jurisdiction, reviewer rationale |
| Citation | Typed citation to a specific source version and locator | citation string, source version, pinpoint |
| TaxConcept | Stable tax-domain meaning | canonical ID, label, definition, aliases, unit/dimension |
| TaxRule | Stable identity of a rule | rule ID, topic, rule family |
| TaxRuleVersion | Immutable version of rule logic and applicability | valid time, tax years, conditions, operation, status, reviewer |
| TaxForm | Logical form identity | form number, title, filing purpose |
| FormVersion | Exact year/revision of a form | tax year, revision, release date, schema version |
| FieldConcept | Stable meaning represented by one or more form fields | concept ID, definition, datatype, unit |
| FieldVersion | Specific line/box/checkbox on a form version | field ID, label, line, datatype, requiredness |
| TaxYear | Tax-year context | year, start/end rules, fiscal/calendar type |
| EvidenceItem | A source document or evidence object | encrypted object reference, hash, document type, owner/case |
| FactAssertion | A proposed or accepted fact extracted from evidence | value, datatype, unit, confidence, review status, time |
| CalculationDefinition | Named deterministic operation | operation ID, input contract, output contract, rounding policy |
| CalculationRun | One immutable execution | input hashes, selected rule versions, engine version, output hash, timestamp |
| ReturnPackage | A tax return and its schedules/attachments | taxpayer/case reference, tax year, lifecycle status |
| OutputAssertion | A value proposed for a form field | field version, value, provenance, calculation run |
| ValidationConstraint | A machine-checkable rule or consistency check | scope, severity, expression/operation, version |
| ValidationFinding | Result of a validation | pass/fail/review, evidence, explanation |
| ReviewEvent | Human approval, rejection or correction | reviewer role, timestamp, decision, rationale |
| AgentRun | An AI-assisted workflow execution | agent/model/version, prompt version, tools, input/output hashes, trace |

### 3.2 Core relationship vocabulary

Use explicit direction and domain/range contracts. The names below are suggested canonical predicates; map existing DragData runtime arc names through a documented crosswalk rather than silently changing their meaning.

- PUBLISHED_BY: SourceArtifact → Publisher
- HAS_VERSION: SourceArtifact → SourceVersion
- HAS_SECTION: SourceVersion → SourceSection
- CITES: SourceSection → SourceSection / Authority
- SUPERSEDES: SourceVersion or TaxRuleVersion → prior version
- INTERPRETS: TaxRuleVersion → statutory/regulatory provision
- IMPLEMENTS: TaxRuleVersion → CalculationDefinition
- APPLIES_DURING: TaxRuleVersion → valid-time interval / TaxYear
- DEFINES_CONCEPT: SourceSection → TaxConcept
- HAS_FORM_VERSION: TaxForm → FormVersion
- HAS_FIELD_VERSION: FormVersion → FieldVersion
- REPRESENTS_CONCEPT: FieldVersion → FieldConcept / TaxConcept
- SUPPORTED_BY: FactAssertion → EvidenceItem / SourceSection
- NORMALIZES_TO: extracted field assertion → canonical TaxConcept
- CONSUMES: CalculationRun → FactAssertion / prior CalculationRun
- EXECUTES: CalculationRun → CalculationDefinition / TaxRuleVersion
- PRODUCES: CalculationRun → OutputAssertion
- VALIDATES: ValidationConstraint → assertion / package
- HAS_FINDING: validation run → ValidationFinding
- REVIEWED_BY: rule/assertion/output → ReviewEvent
- DERIVED_FROM: any derived assertion → one or more source assertions

A calculation should be a first-class node/run, not merely an edge from an input field to an output field. A calculation can have many inputs, conditions, rule versions, rounding policies, intermediate outputs and validation events.

### 3.3 Keep three graphs logically distinct

1. **Knowledge/authority graph:** public tax concepts, sources, citations, rules, forms and versions. No taxpayer-specific values.
2. **Case/evidence graph:** a tenant- and case-isolated graph of taxpayer evidence, extracted facts, return fields, calculation runs and reviews. Strict access control and retention.
3. **Operational/agent graph:** ingestion jobs, model runs, source retrieval, agent actions, tool calls, validation results and human approvals.

They may be linked by stable identifiers and governed interfaces, but should not be one unrestricted graph. This separation reduces accidental exposure of taxpayer data and prevents agent workflow telemetry from becoming confused with tax-law assertions.

## 4. Temporal model: bitemporal plus tax-year and form version

A tax-year field alone is insufficient. Each source, rule, form field and relationship may change over time.

Use:
- **Valid time:** when the legal or domain assertion applies.
- **System time:** when DragData recorded, corrected or superseded the assertion.
- **Tax-year context:** which return year is being prepared.
- **Publication/retrieval time:** when the source was published and when the system retrieved it.

This enables questions such as:
- What rule version applied to tax year 2025?
- What did the platform know on 15 March 2026 when it produced a calculation?
- Was a later IRS correction retroactive?
- Which returns and outputs are affected by a newly published rule or form revision?

Rule selection must return exactly one approved version. Zero matches or overlapping matches must block the calculation and raise a review finding. Never choose the “latest” rule solely by retrieval date.

## 5. Syntax and semantic contracts

Treat syntax, semantics and ontology as separate deliverables.

### Syntax
- Stable identifiers and namespaces.
- JSON Schema / typed API contracts for interchange.
- RDF serialization for graph semantics.
- OWL axioms for class/property definitions and logical constraints.
- SHACL shapes for graph validation.
- MeF XSD and business-rule versions for e-file-specific form structure and validation.
- Canonical units, decimal precision, date/time formats and language tags.

### Semantics
- Definitions, synonyms, units and dimensions for each TaxConcept.
- Relationship direction and intended meaning.
- Authority/reliance category and jurisdiction.
- Rule applicability conditions, exclusions, thresholds, phaseouts and rounding semantics.
- Explicit distinction between “unknown”, “not applicable”, “not provided”, “estimated”, “conflicting” and numeric zero.

### Ontology governance
- Domain modules (individual income, business income, partnership, S-corporation, credits, deductions, withholding, estate/gift, employment, excise).
- Stable core concepts with year-specific form modules.
- Versioned change proposals, owner, reviewer, rationale and test cases.
- Competency questions as acceptance tests.
- Mapping and deprecation policy; never silently equate terms with only approximate semantic similarity.

## 6. Agent architecture for preparing tax forms

LLMs should propose and coordinate work; they should not be the final tax-law authority or arithmetic engine.

1. **Source discovery agent:** discovers candidate source pages/files and metadata. It cannot declare legal authority.
2. **Document classification agent:** identifies form, tax year, revision, source family and document type; uncertain cases go to review.
3. **Evidence extraction agent:** proposes candidate facts with exact page/box/field coordinates, quoted evidence span, normalized value, unit and confidence.
4. **Concept mapping agent:** maps extracted facts to stable TaxConcept and FieldConcept IDs; ambiguous mappings are review-required.
5. **Rule research agent:** retrieves candidate rules and source citations; it proposes, but does not approve, rule versions.
6. **Rule authoring/review workflow:** tax professional verifies legal source, applicability, effective dates, exclusions, formula, rounding and tests. Only approved rule versions enter the executable registry.
7. **Return planning agent:** builds a dependency plan from the form/field ontology and identifies missing evidence.
8. **Deterministic calculation service:** runs allow-listed, typed operations with approved rule versions. No dynamic eval or arbitrary code from model output.
9. **Validation/reconciliation service:** runs schema, arithmetic, cross-form, temporal and evidence checks. Unknown or conflicting inputs block affected outputs.
10. **Explanation/reviewer agent:** explains each proposed value with source, rule version, input lineage and validation status; human reviewer approves, edits or rejects.
11. **Output assembler:** renders the reviewed return package using the correct form/schema version; filing/transmission remains a separate gated capability.

**Hard safety boundary:** no agent should autonomously file or transmit a return, invent missing facts, silently convert unknown to zero, approve a tax rule, or bypass human review for legally material ambiguity.

## 7. Retrieval and knowledge representation: use the right tool for each job

| Technology | Best role | Not a substitute for |
|---|---|---|
| Keyword/BM25 search | Exact citations, form numbers, phrases, section IDs | Semantic concept graph |
| Vector retrieval | Candidate passages and paraphrased questions | Authority ranking or deterministic rules |
| Hybrid RAG | Retrieve and explain source passages with citations | Canonical facts, version control or arithmetic |
| RDF/OWL | Shared formal semantics and portable graph representation | Transactional case store or tax computation runtime |
| SHACL | Validate graph structure and required properties | Legal correctness |
| Property graph | Operational traversal, impact and lineage queries | A formal cross-system semantic contract |
| SQL/relational | Case data, workflow state, transactions and audit records | Rich semantic relationships |
| OKF | Human/agent-readable interchange of curated knowledge and context | Legal authority, ontology logic, source archive or rule engine |

OKF v0.3 is intentionally a minimal human- and agent-readable knowledge format, based on Markdown with YAML frontmatter. DragData's existing JSON bundle is a project-specific interchange contract. Keep the distinction explicit: **OKF is a useful exchange/context layer, not the canonical tax ontology**. Preserve source citations, temporal metadata, authority labels and provenance in any conversion.

## 8. Platform strategy: Foundry, Fabric IQ and a portable core

The project should own the tax-domain contract and avoid making vendor-specific object types the canonical definition.

- **Portable core:** versioned ontology, source/authority registry, rule contract, temporal model, provenance contract, validation suite and synthetic benchmark data.
- **Palantir Foundry adapter:** map canonical entities/links to Foundry ontology objects and actions; use Foundry for governed data integration, operational workflows and application surfaces where tenant access and licensing permit.
- **Microsoft Fabric IQ adapter:** map canonical entities/relationships and bindings to Fabric ontology, OneLake and graph/data-agent capabilities where the preview/GA status and tenant configuration support the required workload.
- **Open implementation adapter:** use RDF/OWL/SHACL plus a graph store and relational/object storage to preserve portability and provide a baseline for comparison.

Microsoft Learn currently describes Fabric IQ and its ontology item as preview. Microsoft documents the ontology as entity types, properties, relationships, rules and bindings to OneLake sources; Graph in Fabric is described as node/edge storage and traversal. Preview terms matter: availability, support, performance and production guarantees must be checked for the exact feature and tenant before making a deployment decision.

Do not claim Foundry or Fabric is “better” on performance or cost from product descriptions. Run the same representative workload through each available implementation and record configuration, data volume, query mix, concurrency, latency percentiles, ingestion throughput, correctness, governance behavior and total cost. No live Foundry tenant is currently confirmed for this project, so a live comparison is not yet possible.

## 9. Delivery sequence and acceptance gates

| Phase | Deliverable | Exit criteria |
|---|---|---|
| 0. Scope and source register | Inventory of source families, access conditions and authority categories | Every source class has an owner, ingestion policy and reliability label |
| 1. Core ontology | Core classes, properties, IDs, definitions, units and competency questions | Domain reviewer approves vocabulary; examples pass RDF/OWL/SHACL checks |
| 2. One vertical slice | Form 1040 + W-2 + one schedule, one tax year | Each output traces to evidence, rule version and deterministic calculation |
| 3. Temporal/versioning | Valid/system time, form versions, supersession and as-of queries | Historical as-of tests and overlap/missing-rule fail-closed tests pass |
| 4. Agent workflow | Extraction, mapping, retrieval, review and output planning | Golden-set extraction metrics, citation accuracy, abstention and reviewer acceptance measured |
| 5. More tax domains | Add schedules and form families incrementally | Each module passes source coverage, rule review and regression tests |
| 6. Platform adapters | Foundry/Fabric/open adapters | Same contract and test fixtures pass on each available platform |
| 7. Production readiness | Security, privacy, retention, monitoring, incident response and operational controls | Threat model, access review, recovery test, legal/tax review and formal release approval |

Do not define “all IRS information” as a day-one acceptance criterion. Start with a bounded, high-value tax-return workflow and expand by form family and authority type.

## 10. Evaluation: what should be measured

- **Source coverage:** source families, form families, tax years, document revisions, missing or inaccessible sources.
- **Provenance completeness:** proportion of assertions with source version, pinpoint locator, content hash and extraction trace.
- **Authority correctness:** source classification and correct treatment of superseded/informal material.
- **Extraction quality:** field-level precision/recall, normalized value accuracy, coordinate accuracy and calibrated confidence.
- **Concept mapping quality:** exact match, ambiguity rate, reviewer correction rate.
- **Rule quality:** reviewed coverage, effective-date correctness, overlap detection, regression pass rate.
- **Calculation correctness:** deterministic golden tests, rounding tests, cross-form reconciliations and reproducibility.
- **Agent quality:** tool correctness, citation support, abstention when evidence is missing, prompt-injection resistance and trace completeness.
- **Operational quality:** latency p50/p95/p99, throughput, cost per document/return, graph query latency, ingestion lag and failure recovery.
- **Governance:** tenant isolation, access-control tests, retention/deletion, audit completeness and human approval coverage.

No performance or cost number should be published until the workload, hardware/tenant, data volume, concurrency and measurement procedure are recorded.

## 11. Initial DragData fit and gaps

DragData already has useful foundations: a bitemporal graph model, stable tax concepts separated from year-specific fields, rule/version references, lineage traversal, deterministic synthetic calculations, RDF/OWL/SHACL starter assets, a portable OKF-style bundle and a Foundry export specification.

The next engineering priorities are:
1. Complete RDF provenance parity so source title, publication date, confidence and note are represented and validated consistently.
2. Move from a generic runtime NodeVersion/Arc RDF projection toward typed tax-domain classes and typed relationships, preserving backward compatibility through an explicit versioned mapping.
3. Expand the ontology with source artifacts/versions/sections, authority classifications, fact assertions, calculation runs, output assertions, review events and agent traces.
4. Add a source authority register and source ingestion policy before bulk crawling.
5. Define deterministic rule contracts and approval gates; keep LLM-proposed rules non-executable until reviewed.
6. Add competency-question tests and synthetic end-to-end golden cases.
7. Keep taxpayer case data isolated from the public knowledge/authority graph.

The existing repository is a demonstrator, not production tax-preparation software. No live Foundry deployment, Fabric deployment or cross-platform benchmark is claimed.

## 12. Multi-LLM experiment protocol requested by Nagesh

### Stage A — independent baseline

Submit the exact same prompt, independently, to:
- Anthropic Claude (record exact model/version shown in the UI)
- Microsoft Copilot (record exact product/model mode shown in the UI)
- Google Gemini (record exact model/version shown in the UI)

Use the same prompt, the same supplied context, and web/search access enabled where available. Ask each model to cite primary sources and separate facts from assumptions. Do not show one model another model's output during Stage A.

### Exact baseline prompt

> I want to build an ontology and knowledge graph for all relevant information published on IRS.gov, and then use AI agents to help prepare various U.S. federal tax forms. What structure should I use for the graph and the overall system?
>
> Give a practical, implementation-level architecture. Cover:
> 1. Scope and classification of IRS source material, including statutes, Treasury regulations, Internal Revenue Bulletin guidance, forms/instructions, publications, FAQs, IRM, MeF schemas/business rules and datasets. Explain which sources are legal authority, which are explanatory or operational, and which may require registered access.
> 2. A proposed ontology: classes, properties, relationship direction, identifiers, tax-year/form-version modelling, units and constraints.
> 3. Source provenance, citations, document versions, supersession and bitemporal modelling.
> 4. How to separate the public tax knowledge graph from taxpayer evidence/case data and agent execution telemetry.
> 5. An agent workflow for source ingestion, document classification, evidence extraction, concept mapping, rule research, tax-professional review, deterministic calculation, validation, human approval and output generation.
> 6. How to combine graph retrieval, hybrid RAG, relational storage, object storage, RDF/OWL/SHACL and Open Knowledge Format (OKF). State what each is and is not suitable for.
> 7. Security, privacy, prompt-injection resistance, auditability, tax-rule governance and human-in-the-loop controls.
> 8. A phased roadmap, acceptance tests, metrics, and a realistic first vertical slice.
> 9. A vendor-neutral core and a fair evaluation of Palantir Foundry and Microsoft Fabric IQ. Clearly distinguish documented capabilities, preview status, assumptions and features that need a live tenant test.
>
> Constraints: Do not assume that every IRS.gov page is legal authority. Do not invent APIs or claim public access to restricted MeF artifacts. Do not let an LLM execute or approve tax calculations. Do not silently treat missing evidence as zero. Cite primary official sources with URLs and dates where possible. Identify uncertainty and disagreements instead of hiding them.
>
> Output structure: executive recommendation; source/authority matrix; ontology class/property table; architecture diagram in text; agent workflow; technology trade-offs; security/governance; phased roadmap; risks/open questions; source list.

### Stage B — cross-review

After all three baseline outputs are collected, anonymize them as **Output A**, **Output B** and **Output C**. Send the complete three-output packet to each of the same three models. Each model must receive all three outputs, including the one it authored, and the same review prompt below. Do not let a model see another model's review until all three reviews are complete.

### Exact cross-review prompt

> You are acting as an independent architecture review board member. You have been given three independently generated proposals (Outputs A, B and C) for an IRS-wide tax ontology, knowledge graph and agent-assisted tax-form preparation platform.
>
> Review all three outputs. Do not assume any output is correct because it is detailed or confidently written. Identify:
> - Correct and mutually supported recommendations.
> - Unique insights worth retaining.
> - Contradictions and incompatible design decisions.
> - Unsupported claims, missing primary citations and outdated/preview product claims.
> - Legal-authority mistakes, tax-year/versioning gaps and missing provenance.
> - Unsafe agent autonomy, calculation, filing, privacy or security assumptions.
> - Scalability and operational risks.
>
> Score each output from 1–5 on: tax-source accuracy; ontology quality; temporal/versioning design; provenance; agent safety; technical feasibility; platform neutrality; evaluation rigor. Explain each score with evidence.
>
> Then produce a final consolidated architecture. For every major recommendation, state which output(s) support it, what you changed, and why. Include a dissent/risk register and a list of claims that still require human/tax-professional verification. Do not invent model agreement or citations. Prefer primary official sources and clearly label uncertainty.

### Stage C — synthesis and evidence record

A human reviewer consolidates the three cross-reviews into one final decision record. Retain:
- provider/product and exact model/version,
- date/time and access mode,
- exact prompt and supplied context hash,
- full raw output and review output,
- source URLs and retrieval dates,
- disagreements, resolution rationale and unresolved questions.

Do not publish private prompts, account details or taxpayer data. Do not treat model consensus as legal validation.

### Model-run evidence tracker

| Provider | Baseline response captured? | Peer review of A/B/C captured? | Model/version and date recorded? |
|---|---|---|---|
| Claude | Captured 14 Dec 2026 (personalized by account instructions; see evidence README) | Pending: not run because of the owner's usage limit | "Haiku 5.5", incognito, 14 Dec 2026 |
| Microsoft Copilot | Captured 14 Dec 2026 | Submitted; blocked by a "verify you are human" check that needs the owner | "Auto", 14 Dec 2026 |
| Gemini | Captured 14 Dec 2026 | Submitted 14 Dec 2026; in progress when this was recorded | "Neon", 14 Dec 2026 |

Results, raw answers and primary-source checks: [IRS_ONTOLOGY_CROSS_LLM_RESULTS_2026-12-14.md](IRS_ONTOLOGY_CROSS_LLM_RESULTS_2026-12-14.md) and [evidence/cross-llm-2026-12-14/](evidence/cross-llm-2026-12-14/README.md).

## 13. Preliminary recommendation before external model review

The strongest defensible starting point is a **federated, modular, bitemporal tax knowledge graph with a vendor-neutral ontology and a deterministic calculation boundary**.

Do not choose a graph database or platform first. First agree on:
- the core vocabulary and identifiers,
- source/authority taxonomy,
- form/field version model,
- provenance and temporal contracts,
- deterministic rule execution contract,
- case-data privacy boundary,
- competency questions and golden tests.

Then test a bounded W-2 → Form 1040 wage/withholding path, followed by one schedule with branching rules. Once the contract works, compare adapters and platforms with the same synthetic workload.

This recommendation is consistent with the IRS's own distinction between law, regulations, published guidance and informal guidance; with the technical separation between MeF schemas and business rules; and with the documented preview status of Fabric IQ ontology. It is an engineering recommendation, not tax or legal advice.

## 14. Primary references

1. IRS, [Tax code, regulations and official guidance](https://www.irs.gov/privacy-disclosure/tax-code-regulations-and-official-guidance).
2. IRS, [Understanding IRS guidance — a brief primer](https://www.irs.gov/newsroom/understanding-irs-guidance-a-brief-primer).
3. IRS, [General overview of taxpayer reliance on guidance published in the IRB and FAQs](https://www.irs.gov/newsroom/general-overview-of-taxpayer-reliance-on-guidance-published-in-the-internal-revenue-bulletin-and-faqs).
4. IRS, [Modernized e-File schemas and business rules](https://www.irs.gov/e-file-providers/modernized-e-file-mef-schemas-and-business-rules).
5. IRS, [Publication 4164 — Modernized e-File Guide for Software Developers and Transmitters](https://www.irs.gov/pub/irs-pdf/p4164.pdf).
6. IRS, [Get an API client ID](https://www.irs.gov/tax-professionals/get-an-api-client-id).
7. Microsoft Learn, [Fabric IQ documentation](https://learn.microsoft.com/en-us/fabric/iq).
8. Microsoft Learn, [What is ontology (preview)?](https://learn.microsoft.com/en-us/fabric/iq/ontology/overview).
9. Microsoft Learn, [Ontology FAQ](https://learn.microsoft.com/en-us/fabric/iq/ontology/resources-frequently-asked-questions).
10. Open Knowledge Format, [OKF v0.3 specification](https://github.com/open-knowledge-format/open-knowledge-format/blob/main/SPEC.md).
11. Netflix TechBlog, [Ontology-Driven Observability: Building an End-to-End Knowledge Graph at Netflix Scale](https://netflixtechblog.com/ontology-driven-observability-building-an-end-to-end-knowledge-graph-at-netflix-scale-421392cf5adf).
12. W3C, [RDF 1.1 Concepts](https://www.w3.org/TR/rdf11-concepts/), [OWL 2 Overview](https://www.w3.org/TR/owl2-overview/), [SHACL](https://www.w3.org/TR/shacl/) and [PROV-O](https://www.w3.org/TR/prov-o/).

---
**Decision requested from reviewer:** approve the modular ontology and authority model as the target architecture; validate the first vertical slice and the source-authority rules with a tax-domain expert; then run the three-provider baseline and cross-review experiment and append the actual outputs before claiming multi-LLM validation.

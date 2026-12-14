# Stage A baseline — Google Gemini

- Product: Google Gemini web app (gemini.google.com), signed in with the owner's Google account
- Model shown in UI: "Neon" (header shows "Gemini Neon")
- Date: 14 December 2026, about 23:27 IST (17:57 UTC)
- Prompt: `stage-a-prompt.txt` (SHA-256 d6377651d1f8a284c7d9e8f7e7b96cc6a73bb6bfd78095aca70c3b4e4db83b87), submitted as one line
- Capture: rendered page text via the browser's text extraction. Tables lost their markdown formatting; text otherwise verbatim. UI suggestion chips after the answer are omitted.

---

1. Executive Recommendation

Build a three-plane, vendor-neutral architecture that strictly separates public tax law and guidance (Plane 1), taxpayer case data and evidence (Plane 2), and agent execution telemetry (Plane 3). Do not attempt to store all of IRS.gov in a single undifferentiated vector store or property graph, and do not use an LLM to perform tax math or legal sign-off.

Core architectural decisions:

Authority-first knowledge modeling: Treat the Internal Revenue Code (IRC), Treasury Regulations, and Internal Revenue Bulletin (IRB) guidance as the primary legal authority layer. Model IRS forms, instructions, publications, and FAQs as explanatory or operational artifacts linked to—never overriding—underlying legal authority.

Deterministic execution boundary: Use LLMs exclusively for unstructured document classification, evidence extraction, concept mapping, rule research, and drafting audit-ready explanations. Execute all tax calculations, phase-outs, and schema validations in a deterministic, versioned rules engine (e.g., Python/Rust/DMN or compiled MeF-aligned validators) where missing evidence is explicitly typed as MISSING or UNVERIFIED—never coerced to 0.

Hybrid storage stack: Use Object Storage for immutable raw source artifacts, PostgreSQL (with relational + pgvector + JSONB) for taxpayer case state, bitemporal metadata, and deterministic audit logs, RDF/OWL + SHACL for formal ontology governance and constraint validation, a Property Graph or Graph-RAG index for multi-hop legal/form dependency traversal, and Open Knowledge Format (OKF) as a portable, Git-versioned narrative context layer for AI agents.

GitBook

Vertical slice first: Start with Tax Year 2025/2026 Form 1040 (Core Wage & Interest Return: W-2, 1099-INT, Standard Deduction, Schedule B) before attempting multi-form corporate or partnership returns.

2. Source & Authority Matrix

Not everything published on irs.gov carries legal weight. Your ingestion pipeline must tag every ingested artifact with an explicit authorityTier and accessMode so retrieval and agents never conflate an informal FAQ with a Treasury Regulation.

Source Category Primary Official Location Legal Authority Status Operational Role in System Access Mode & Constraints
Statutes (IRC, Title 26 U.S.C.) U.S. House OLRC (uscode.house.gov); referenced on irs.gov Binding Primary Law Root legal authority for all tax rules and definitions. Public download (XML/USLM).
Treasury Regulations (26 C.F.R.) eCFR (ecfr.gov) / Federal Register; linked from irs.gov Binding Primary Authority (Final/Temp); Proposed regs are non-binding Interprets IRC; defines substantial authority and penalty relief standards. Public API / XML (eCFR).
IRB Guidance (Rev. Rul., Rev. Proc., Notices, Announcements) irs.gov/irb Authoritative Administrative Guidance (IRS bound to Rev. Rul./Rev. Proc. on substantially similar facts) Annual inflation adjustments (Rev. Proc.), safe harbors, procedural rules. Public HTML/PDF on irs.gov.
Forms & Instructions irs.gov/forms-instructions Operational / Explanatory (not binding law, though filing format is legally required) Defines line-item structure, worksheets, and filing mechanics. Public PDF/HTML; no guaranteed stable REST API for line semantics.
IRS Publications (e.g., Pub 17, Pub 501) irs.gov/publications Explanatory Only (non-binding; taxpayers rely "at their peril" per Miller v. Comm'r, 114 T.C. 184) Helpful for plain-language explanations and edge-case discovery; never overrides IRC/Regs. Public HTML/PDF/XML.
IRS FAQs & Fact Sheets irs.gov/newsroom/fact-sheets-for-frequently-asked-questions Non-binding, except Fact Sheet FAQs linked to an IRS news release provide penalty-relief / substantial-authority protection under Treas. Reg. § 1.6662-4(d) & § 1.6664-4(b) Rapid operational guidance; must track Fact Sheet ID and release date for penalty-relief provenance. Public HTML/PDF; subject to silent updates unless archived.
Internal Revenue Manual (IRM) irs.gov/irm Internal Operational Policy (non-binding on taxpayers; does not confer legal rights) Explains IRS examination, processing, and math-error procedures. Public HTML.
MeF XML Schemas & Business Rules irs.gov/e-file-providers/modernized-e-file-mef-schemas-and-business-rules Technical / Filing Specification (mandatory for e-file acceptance) Exact XML element names, data types, and reject criteria (business rules in .pdf and .xlsm). Restricted / Registered Access: Distributed via the Registered User Portal and e-Services mailbox (Secure Object Repository / SOR). Requires an active e-Services account; not publicly downloadable via open API.
SOI & Public Datasets irs.gov/statistics Statistical / Informational Benchmarking, anomaly detection, synthetic test generation. Public CSV/XLSX.
3. Proposed Ontology (Classes, Properties, Constraints)
Identifier & Versioning Strategy

Persistent URIs: Use deterministic, opaque-or-structured URIs:

Legal authority: urn:us:irc:26:sec:63:c or urn:us:cfr:26:1.6662-4:d

Form line (versioned): urn:irs:form:1040:ty2025:v1:line:1a

MeF element: urn:irs:mef:1040:ty2025:v5.4:WagesAmt

Tax-Year & Form-Version Modeling: Never attach mutable rules directly to a timeless Form1040 node. Separate the abstract concept (FormSeries) from its tax-year instantiation (FormVersion, e.g., TY2025 Rev. 2025-12) and its MeF schema package (SchemaVersion, e.g., 2025v5.4).

IRS

Units & Missingness: Monetary amounts use xsd:decimal (never floating-point double) with explicit currency="USD" and roundingMode (HALF_UP_DOLLAR vs EXACT_CENTS). Taxpayer fact values use a reified FactAssertion with a mandatory valueState enum: {ASSERTED, DERIVED, MISSING, UNVERIFIED, NOT_APPLICABLE}.

Core Class & Property Table
Class Key Properties (Datatype) Outgoing Relationships (Direction → Target) Constraints / Notes
AuthorityDocument docId, title, authorityTier (enum), citationString, sourceUrl, sha256Hash, publishedDate

hasProvision → LegalProvision

supersedes → AuthorityDocument

amends → LegalProvision

Immutable per version; authorityTier strictly enforced via SHACL.
LegalProvision provisionId, textHash, effectiveFrom, effectiveTo, validForTaxYears[]

partOf → AuthorityDocument

cites → LegalProvision

governsConcept → TaxConcept

Bitemporal: tracks legal effective dates vs. system ingestion dates.
TaxConcept conceptId, preferredLabel, altLabels[], definition, dataType, unit

definedBy → LegalProvision

broaderThan → TaxConcept

Canonical semantic anchor (e.g., AdjustedGrossIncome, EarnedIncome).
FormVersion formNumber, taxYear, revisionDate, mefSchemaVersion

hasLine → FormLine

hasInstruction → AuthorityDocument

validatedBy → MeFBusinessRule

Links abstract form to specific tax year and MeF schema release.
FormLine lineCode (e.g., 1a), label, mefXPath, dataType, roundingRule

mapsToConcept → TaxConcept

computedBy → CalculationRule

dependsOnLine → FormLine

Explicit DAG of line dependencies; cycles forbidden by SHACL.
CalculationRule ruleId, expressionRef (code/DMN URI), ruleVersion, approvalStatus

implements → LegalProvision

appliesToTaxYear → TaxYear

requiresInput → TaxConcept

Executable code reference only—never raw LLM prompt text.
MeFBusinessRule mefRuleId (e.g., F1040-001), severity (Reject/Alert), effectiveSchemaVersion

validatesLine → FormLine

sourcedFrom → AuthorityDocument

Sourced from registered SOR .xlsm/.pdf packages.
TaxpayerCase (Plane 2) caseId, taxYear, filingStatus, caseStatus

hasEvidence → EvidenceDocument

hasAssertion → FactAssertion

Strictly isolated in Plane 2; encrypted per tenant.
FactAssertion (Plane 2) assertionId, value (decimal/string), valueState (enum), confidence, verifiedBy

forConcept → TaxConcept

extractedFrom → EvidenceDocument

MISSING ≠ 0. Must link to evidence or human attestation.
Provenance, Supersession & Bitemporal Modeling

Every knowledge artifact and rule carries four timestamps (bitemporal model):

Valid Time (effectiveFrom, effectiveTo): When the tax law or form rule applies legally (including retroactive legislation).

Transaction Time (ingestedAt, supersededAt): When your system learned about or retired the version.

When an IRS Fact Sheet FAQ is updated or a new Rev. Proc. modifies an inflation threshold, never overwrite in place. Create a new AuthorityDocument / LegalProvision version, set supersededAt on the prior node, and link them via supersedes. This guarantees that an audit of a TY2025 return prepared in March 2026 can be replayed against the exact legal state known on that date.

4. Architecture Diagram (Text)
Plaintext
================================================================================
PLANE 1: PUBLIC TAX KNOWLEDGE (Read-Only at Runtime | Versioned & Governed)
================================================================================
[IRS.gov / eCFR / OLRC / Registered MeF SOR*]
│
▼ (Ingestion & Diff Pipeline + SHA-256 Hashing)
+------------------+ +------------------------+ +----------------------+
| Object Storage | | RDF/OWL + SHACL Store | | Hybrid Search & Graph|
| (Raw PDF/XML/ |───▶| (Canonical Ontology, |───▶| (pgvector/BM25 + |
| HTML Snapshots) | | Bitemporal Citations) | | Property Graph DAG) |
+------------------+ +------------------------+ +----------------------+
│
▼ (Export / Git-Versioned)
+------------------------+
| OKF Narrative Bundles | <-- Agent-readable Markdown
| (Cross-linked Concepts)| + YAML frontmatter
+------------------------+
│
================================================================================
PLANE 2: TAXPAYER CASE & EVIDENCE (Tenant-Isolated | PII Encrypted)
================================================================================
[Taxpayer Docs: W-2, 1099, Prior Return]
│
▼
+------------------+ +------------------------+ +----------------------+
| Encrypted Object |───▶| PostgreSQL Case DB |───▶| Deterministic Tax |
| Store (PII Docs) | | (FactAssertions, | | Rules Engine (Python/|
+------------------+ | MISSING vs 0 State) | | Rust + MeF Validator)|
+------------------------+ +----------------------+
▲ │
│ (Read/Propose Only) ▼ (Verified XML/PDF)
================================================================================
PLANE 3: AGENT ORCHESTRATION & TELEMETRY (Auditable | Human-in-the-Loop)
================================================================================
[Orchestrator] ──▶ Extraction Agent ──▶ Concept Mapper ──▶ Rule Research Agent
│
[Telemetry & Audit Log: Prompts, Citations, Diffs, Approvals] ◀──┤
▼
[Tax Professional Review & Sign-Off]

*MeF schemas/business rules ingested via authorized e-Services SOR workflow, never public scraping.

5. Agent Workflow (End-to-End)

Source Ingestion (Offline/Scheduled): Polls public feeds (OLRC, eCFR, irs.gov/irb, forms/instructions) and imports authorized MeF SOR packages. Computes SHA-256 hashes, detects diffs, and stages updates for tax-SME governance approval before publishing to Plane 1.

Document Classification (Agentic): Classifies uploaded taxpayer files (W-2, 1099-INT, 1099-NEC, brokerage statements) and rejects/quarantines unrecognized or corrupted files.

Evidence Extraction (OCR + LLM): Extracts fields with bounding-box coordinates and confidence scores. Writes FactAssertion records to Plane 2. If a required field is unreadable or absent, writes valueState = MISSING (never 0).

Concept Mapping (Agentic + Graph): Maps extracted fields to canonical TaxConcept and FormLine URIs for the target taxYear using the Plane 1 ontology.

Rule Research (Hybrid RAG + Graph + OKF): For non-standard items (e.g., potential credit eligibility, residency, ambiguous 1099-MISC), the research agent traverses FormLine → TaxConcept → LegalProvision and retrieves primary authority citations, flagging any conflict between an IRS Publication/FAQ and the IRC/Regulations.

Tax-Professional Review (Gate 1): A CPA/EA reviews low-confidence extractions, all MISSING values, and any legal-authority flags. Missing evidence must be resolved (requested from taxpayer or explicitly attested as NOT_APPLICABLE / 0 by a human).

Deterministic Calculation (Non-LLM): The versioned rules engine executes the form DAG using only verified Plane 2 FactAssertions and Plane 1 CalculationRules. Produces line-by-line calculation traces.

Validation (Deterministic): Runs SHACL structural checks and MeF Business Rules (reject/alert criteria) against the calculated return. Any reject rule failure halts output generation and routes back to Gate 1.

Human Approval (Gate 2): The tax professional reviews the completed return, calculation trace, and citation memo, then applies cryptographic sign-off.

Output Generation (Deterministic): Generates the MeF-conformant XML submission package and human-readable PDF return + audit workpapers.

6. Technology Trade-Offs & Platform Evaluation
Component Role Matrix
Technology Best Used For NOT Suitable For
Object Storage (S3/GCS/ADLS) Immutable raw IRS PDFs/HTML/XML, taxpayer uploads, audit snapshots. Querying relationships or structured calculations.
Relational DB (PostgreSQL) Plane 2 taxpayer cases, FactAssertion state, bitemporal metadata, ACID audit logs. Deep multi-hop legal citation traversals.
RDF / OWL / SHACL Formal ontology schema, URI identity, authority-tier constraints, DAG cycle detection. High-throughput transactional case updates or free-text search.
Property Graph / Graph-RAG Multi-hop traversal (FormLine → TaxConcept → IRC → Rev. Proc.), impact analysis when a statute changes. Executing decimal tax arithmetic or storing raw binary files.
Hybrid RAG (BM25 + Vectors) Finding exact IRC section numbers/citations (BM25) + semantic matching of taxpayer scenarios to guidance (vectors). Authoritative rule execution or guaranteeing completeness without graph traversal.
Open Knowledge Format (OKF) Portable, Git-versioned Markdown + YAML frontmatter bundles giving AI agents clean, cross-linked narrative context without platform lock-in. Real-time transactional data, streaming updates, or replacing a database/search index (OKF v0.1 is an early-stage format spec, not a runtime).
Vendor-Neutral Core vs. Palantir Foundry vs. Microsoft Fabric IQ

A vendor-neutral core (PostgreSQL + pgvector, Oxigraph/GraphDB for RDF/SHACL, Python/Rust deterministic engine, Git-backed OKF bundles, OpenTelemetry) avoids lock-in, supports exact Decimal arithmetic natively, and keeps sensitive taxpayer PII under your direct encryption keys.

Dimension Palantir Foundry (Ontology + AIP) Microsoft Fabric IQ (Ontology Preview)
Documented Capabilities Mature operational Ontology (Object Types, Link Types, Action Types), strong RBAC/markings, TypeScript/Python Functions on Objects, built-in edit history, branching, and unit testing. Semantic ontology layer in OneLake binding entity types, properties, relationships, rules, and Power BI metrics to lakehouses/warehouses; optional Graph execution layer for multi-hop traversal; integrates with Foundry IQ for unstructured document knowledge graphs.
Maturity / Preview Status Generally available, battle-tested in regulated enterprise/government environments. Public Preview (as of late 2026). Documented preview limitations include no built-in item versioning (requires Git integration), manual/scheduled graph refresh, regional availability gaps, and no Decimal column support in Graph (returns null unless rebuilt as Double).
Fit for Tax Engine Strong for Plane 2 case management, human-in-the-loop review workflows, and Plane 3 governance; still requires deterministic Python/TS calculation functions outside LLMs. Promising if your organization is already standardized on OneLake/Microsoft 365, especially pairing Fabric IQ (structured) with Foundry IQ (unstructured). Unacceptable for tax math inside Graph until native Decimal support ships.
Needs Live Tenant Test Cost/licensing at scale for high-volume taxpayer cases; latency of Action-based human review queues; MeF XML export ergonomics. GQL multi-hop query performance on IRS citation graphs; Git-based bitemporal change control; exact behavior of Decimal workarounds and PII isolation boundaries.
7. Security, Privacy & Governance

PII & IRC § 7216 Compliance: Plane 2 (taxpayer return information) must be physically or cryptographically isolated from Plane 1. Never feed taxpayer PII into public/shared model training pipelines. Enforce strict tenant-level encryption (envelope encryption with customer-managed keys) and IRC § 7216 consent tracking before any data leaves the core preparation boundary.

Prompt-Injection Resistance: Treat all uploaded taxpayer PDFs and scraped web pages as untrusted input. Separate system instructions from document content using strict structural delimiters, run extraction agents with zero write access to Plane 1 or the calculation engine, and validate all extracted outputs against strict JSON/Pydantic schemas.

Tax-Rule Governance: Plane 1 updates follow a GitOps-style promotion workflow: Ingested → Diff Reviewed by Tax SME → SHACL + Regression Test Suite Passed → Published (Immutable Release Tag).

Auditability: Every prepared return stores an immutable Audit Bundle: Plane 1 release tag, Plane 2 FactAssertion snapshot, deterministic engine commit hash, MeF validation report, and Plane 3 agent trace + human sign-off timestamp.

8. Phased Roadmap & First Vertical Slice
Realistic First Vertical Slice (Phase 1)

Scope: TY2025/2026 Form 1040 for single/MFJ filers with W-2 wages, 1099-INT interest (Schedule B), and Standard Deduction.

Why: Exercises every architectural layer (IRC §§ 1, 61, 63; Rev. Proc. inflation tables; Form 1040 + Schedule B DAG; W-2/1099-INT extraction; MISSING vs 0 handling; MeF schema validation) without the combinatorial explosion of Schedule C/D/E or K-1s.

Phased Rollout
Phase Deliverables Key Acceptance Tests & Metrics
Phase 1: Core Slice (Months 1–3) Plane 1 ingestion for IRC §§ 1/61/63 + Form 1040/Sch B; PostgreSQL Plane 2; deterministic Python engine; W-2/1099-INT extraction; Gate 1/2 review UI. 100% deterministic calculation match against 50+ IRS/tax-pro golden test returns; 0 silent MISSING→0 coercions; ≥98% extraction precision on W-2/1099-INT.
Phase 2: Graph & MeF Integration (Months 4–6) Authorized e-Services SOR MeF schema/business rule ingestion; RDF/SHACL validation; OKF narrative bundles; Hybrid RAG + Graph research agent. 100% MeF XML schema validation pass rate; 100% citation grounding (every legal claim linked to a verified Plane 1 URI and authority tier).
Phase 3: Expanded 1040 & Multi-Year (Months 7–12) Schedules A, C, D, E; bitemporal replay across TY2024–TY2026; automated IRS diff-alerting pipeline. Bitemporal replay reproduces prior-year returns bit-for-bit; SME review time reduced by ≥40% with zero increase in error rate.
9. Risks & Open Questions

MeF Access & Licensing: Obtaining and maintaining an authorized e-Services account and SOR access requires formal IRS e-file provider/software developer registration.
Confirm your organization's eligibility early.
IRS

Silent IRS.gov Changes: IRS web pages and non-Fact-Sheet FAQs can change without version numbers. Rely on immutable raw snapshots + SHA-256 hashing rather than live URLs.

Legal Ambiguity & Unsettled Law: Tax law contains gray areas (e.g., reasonable compensation, passive activity grouping) where primary authorities conflict or are silent. Your UI must surface disagreement and uncertainty explicitly to the tax professional rather than forcing a single confident answer.

Platform Preview Volatility: If evaluating Microsoft Fabric IQ, validate whether Decimal support and native versioning have reached GA before committing production tax workloads.

10. Source List

IRS — General Overview of Taxpayer Reliance on Guidance Published in the Internal Revenue Bulletin and FAQs (Reviewed/Referenced 2023–2026): [https://www.irs.gov/newsroom/general-overview-of-taxpayer-reliance-on-guidance-published-in-the-internal-revenue-bulletin-and-faqs](https://www.irs.gov/newsroom/general-overview-of-taxpayer-reliance-on-guidance-published-in-the-internal-revenue-bulletin-and-faqs)

IRS — Modernized e-File (MeF) Schemas and Business Rules (May 29, 2026): [https://www.irs.gov/e-file-providers/modernized-e-file-mef-schemas-and-business-rules](https://www.irs.gov/e-file-providers/modernized-e-file-mef-schemas-and-business-rules)

IRS — Release Memo for Tax Year 2025 MeF Schema for Individual Tax Returns v5.4 (Updated Oct. 9, 2026): [https://www.irs.gov/e-file-providers/release-memo-for-tax-year-2025-modernized-e-file-schema-for-individual-tax-returns-version-5-point-4](https://www.irs.gov/e-file-providers/release-memo-for-tax-year-2025-modernized-e-file-schema-for-individual-tax-returns-version-5-point-4)

IRS — Release Memo for Tax Year 2026 MeF Schema and Business Rules (Form 2350 v4.0) (Nov. 5, 2026): [https://www.irs.gov/tax-professionals/release-memo-for-tax-year-2026-modernized-e-file-schema-and-business-rules-for-form-2350-version-4-point-0](https://www.irs.gov/tax-professionals/release-memo-for-tax-year-2026-modernized-e-file-schema-and-business-rules-for-form-2350-version-4-point-0)

National Taxpayer Advocate — Annual Report to Congress (MSP #3: IRS Transparency, citing Miller v. Comm'r, 114 T.C. 184) (Jan. 2024): [https://www.taxpayeradvocate.irs.gov/wp-content/uploads/2024/01/ARC23_MSP_03_Transparency.pdf](https://www.taxpayeradvocate.irs.gov/wp-content/uploads/2024/01/ARC23_MSP_03_Transparency.pdf)

Google Cloud — How the Open Knowledge Format (OKF v0.1) Can Improve Data Sharing (June 12, 2026): [https://cloud.google.com/blog/products/data-analytics/how-the-open-knowledge-format-can-improve-data-sharing](https://cloud.google.com/blog/products/data-analytics/how-the-open-knowledge-format-can-improve-data-sharing)

Microsoft Learn — What Is Ontology (Preview)? (Microsoft Fabric IQ) (Oct. 16, 2026): [https://learn.microsoft.com/en-us/fabric/iq/ontology/overview](https://learn.microsoft.com/en-us/fabric/iq/ontology/overview)

Microsoft Tech Community — Foundry IQ: Introducing Knowledge Graphs, Engineered for Agents (Nov. 17, 2026): [https://techcommunity.microsoft.com/blog/azure-ai-foundry-blog/foundry-iq-introducing-knowledge-graphs-engineered-for-agents/4572683](https://techcommunity.microsoft.com/blog/azure-ai-foundry-blog/foundry-iq-introducing-knowledge-graphs-engineered-for-agents/4572683)

Palantir Foundry Documentation — Ontology Overview: [https://palantir.com/docs/foundry/ontology/overview/](https://palantir.com/docs/foundry/ontology/overview/)

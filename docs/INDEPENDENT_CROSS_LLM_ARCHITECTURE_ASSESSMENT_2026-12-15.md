# DragData — independent cross-LLM architecture assessment (15 December 2026)

**Repository:** https://github.com/mr-cri-spy/dragdata  
**Scope:** Independent engineering assessment of the three Stage A proposals and the one captured Stage B peer review.  
**Important evidence boundary:** This is the DragData evaluator's assessment, not a fourth external-model response. Gemini Stage B has no captured final response in the repository; Claude Stage B was not run. The three-provider Stage B experiment is therefore **not complete**, and no three-model review consensus is claimed.  
**Data boundary:** Only public architecture proposals and public primary sources are considered. No taxpayer records or private case data are included.

## 1. Executive decision

Adopt a **vendor-neutral, source-first, bitemporal tax knowledge system with a deterministic calculation boundary and separately governed taxpayer case data**.

Do not implement an IRS-wide graph as one undifferentiated corpus. Begin with a bounded, tax-year-specific vertical slice and prove the source-to-evidence-to-rule-to-calculation-to-output chain.

The recommended baseline is:
1. PostgreSQL as the initial system of record for source metadata, rule metadata, case workflow metadata and audit events.
2. Immutable object storage for source artifacts and taxpayer evidence, with separate security boundaries, keys and access policies for public-source material and private case material.
3. A versioned domain ontology and source-authority registry independent of any vendor's object model.
4. Bitemporal source, rule, form, fact and decision records, with immutable snapshots/hashes and explicit supersession.
5. Deterministic, decimal-based calculation modules. LLMs may propose extraction, mapping and explanations, but cannot activate rules, resolve legal conflicts, approve returns or file.
6. Human review gates with explicit evidence, reviewer identity, timestamp, rationale and approval scope.
7. RDF/OWL exports and SHACL validation when concrete competency questions justify them. Do not require a dedicated property graph, GraphRAG stack or OKF runtime dependency for the first slice.
8. Foundry and Fabric adapters only after the portable contract and synthetic acceptance suite exist and an authorized tenant is available.

## 2. Evidence status and limitations

| Evidence | Status | Conclusion |
|---|---|---|
| Gemini Stage A | Captured | Proposal exists; retrieval and model-label caveats are recorded. |
| Claude Stage A | Captured | Proposal exists; capture says no live retrieval and records personalized account instructions. |
| Copilot Stage A | Captured | Proposal exists; mode shown as Auto. |
| Copilot Stage B | Captured | One external peer review is available. |
| Gemini Stage B | Submitted; no final capture | Cannot treat as a completed review or infer its conclusions. |
| Claude Stage B | Not run | Cannot treat as a completed review or infer its conclusions. |
| Primary-source checks | Partial | Specific claims can be verified; model agreement is not legal validation. |

The anonymization key is A = Gemini, B = Claude, C = Copilot. Claude's Stage A capture explicitly says no live retrieval occurred and notes that account custom instructions persisted in incognito. This is a material confounder. Copilot's Stage B ranking of Output B as strongest is one reviewer opinion, not an objective or independently replicated result.

## 3. Independent scorecard

Scores are this evaluator's engineering judgment based on captured proposal text and evidence caveats. Scale: 1 = materially weak; 3 = adequate but incomplete; 5 = strong and well-supported. Scores are not legal opinions and are not averages of model scores.

| Dimension | A — Gemini | B — Claude | C — Copilot |
|---|---:|---:|---:|
| Tax-source accuracy | 3.5 | 3.0 | 4.0 |
| Ontology quality | 4.5 | 4.0 | 4.0 |
| Temporal/versioning design | 4.5 | 4.0 | 3.5 |
| Provenance | 4.5 | 4.0 | 3.5 |
| Agent safety | 4.5 | 4.5 | 4.5 |
| Technical feasibility | 3.5 | 4.5 | 4.0 |
| Platform neutrality | 3.5 | 4.0 | 4.0 |
| Evaluation rigor | 3.5 | 3.0 | 3.5 |
| **Mean (descriptive only)** | **4.0** | **3.9** | **3.9** |

### Score explanations

**Output A — Gemini**
- Strong domain model: explicit FormSeries / FormVersion / SchemaVersion, typed fact-state assertions, bitemporal treatment, authority tiering and detailed source taxonomy.
- Good operational instincts: separate public knowledge from taxpayer case data; missing evidence must not become zero; deterministic calculation boundary.
- Deductions: product-specific assertions need primary documentation or tenant tests; the proposed hybrid stack may be expensive to operate; its Fabric versioning claim was contradicted by Microsoft's documented named-version feature; the Decimal support claim remains unverified.
- Platform neutrality is reduced by product claims not consistently tied to tested capability/version evidence.

**Output B — Claude**
- Strong practical implementation direction: Postgres-first, object storage, optional vector retrieval, deterministic decimal engine, human review and explicit business/revenue framing.
- Strong safety and case separation; appropriately labels several unknowns.
- Deductions: capture states no live retrieval and explicitly records account-instruction contamination. Several source URLs were described by the model itself as unverified. Tax-source accuracy and evaluation rigor therefore cannot receive the highest score.
- The recommendation to begin with a narrow CPA/EA workflow is a plausible product hypothesis, not validated customer discovery.

**Output C — Copilot**
- Strong source taxonomy and practical three-plane separation; clear deterministic execution boundary and MeF access caution.
- More concrete authority matrix than some alternatives.
- Deductions: citation-chip placeholders reduce auditability; its FAQ description is incomplete if read to mean no reliance relevance. IRS guidance recognizes certain good-faith reasonable reliance on FAQs and informal guidance for penalty relief, and a special substantial-authority treatment for qualifying Fact Sheet FAQs linked to news releases.
- Less implementation depth on bitemporal constraints, provenance invariants and evaluation than A/B.

## 4. Cross-review findings

### Recommendations to retain

| Recommendation | Baseline support | Board decision |
|---|---|---|
| Separate public authority knowledge, private taxpayer evidence and agent/execution telemetry | A, B, C | Mandatory separation. Use distinct security boundaries, not merely logical labels in one shared table. |
| Deterministic calculation engine | A, B, C | Mandatory. LLM output is never executable tax logic or a calculation result. |
| Explicit source-authority and reliance metadata | A, B, C | Retain and extend: authority tier, precedential status, reliance treatment, jurisdiction, effective period and supersession are separate fields. |
| Tax-year/form/schema versioning | A, B, C | Mandatory; model FormSeries, FormVersion, FormLineVersion and SchemaVersion separately. |
| Valid time and system/recorded time | A, B, C | Mandatory for source/rule/fact/decision records. |
| Missingness as a typed state | Strongest in A; supported in B/C | Retain ASSERTED, DERIVED, MISSING, UNVERIFIED, NOT_APPLICABLE, with reason and evidence references. |
| Human review and no autonomous filing | A, B, C | Mandatory; filing and tax-position decisions remain outside system authority. |
| Start with a bounded vertical slice | A, B, C | Mandatory. No “all IRS.gov” acceptance claim for v1. |

### Unique insights to retain

- **From A (Gemini):** explicit valueState model; FormSeries / FormVersion / SchemaVersion; line dependency DAG; source hashes and provenance chain.
- **From B (Claude):** Disagreement as a first-class object; uncertainty labels; separation of filing decision from system output; Postgres-first implementation; Circular 230/PTIN issues as legal questions to investigate rather than product claims.
- **From C (Copilot):** broad authority taxonomy; explicit MeF registered-access warning; three-plane architecture; emphasis on keeping taxpayer data out of public knowledge.

### Contradictions and resolution

1. **Dedicated graph stack vs Postgres-first.** Start with PostgreSQL/object storage and maintain RDF export/validation. Add a dedicated graph engine only after measured competency queries demonstrate need.
2. **OKF as core vs optional interchange.** Treat OKF as an optional, version-pinned export/context format. Do not make it the canonical ontology or runtime dependency.
3. **Court decisions omitted vs first-class authority.** Include CourtDecision, Court, Jurisdiction, Docket, Holding, ProceduralPosture and AppealPath. Do not encode a universal linear court ranking: precedential force depends on jurisdiction, issue, posture, appeal rights and subsequent treatment.
4. **MeF generation/transmission vs no filing in v1.** v1 may validate against public filing documentation and synthetic fixtures; no live transmission or filing authority.
5. **Strong Claude Stage B score vs contaminated Claude baseline.** Retain the review as one opinion, but qualify its confidence because the underlying Claude baseline lacked live retrieval and was personalized. The other two Stage B reviews remain missing.

## 5. Legal/source-model corrections

### Source authority is not a single numeric ranking

Model these independently:
- authority_type (statute, final/temporary/proposed regulation, published guidance, court decision, written determination, form, instruction, publication, FAQ, IRM, technical specification, dataset, etc.);
- precedential_status;
- binding_scope and jurisdiction;
- reliance_treatment;
- effective_period;
- publication/retrieval/version metadata;
- superseded_by and overruled_by relations.

The IRS taxpayer-reliance overview says only guidance published in the Internal Revenue Bulletin has precedential value, but it also explains that reasonable good-faith reliance on FAQs and informal guidance may be relevant to reasonable-cause penalty relief. It further identifies a specific treatment for FAQs in a Fact Sheet linked to an IRS news release for the substantial-authority exception. Therefore, “nonprecedential” must not be encoded as “irrelevant for reliance.”

The ontology must not make a general-purpose LLM decide whether a particular taxpayer's reliance was reasonable or whether substantial authority exists. Those are fact-sensitive legal determinations for qualified review.

### Court authority requires jurisdiction-aware modelling

A CourtDecision node alone is not enough. Record court, jurisdiction, date, publication status, precedential status, appeal path, relevant issue/holding, subsequent history, and whether a decision is limited, reversed, vacated or distinguished. Do not infer binding status solely from court name.

### MeF is versioned and access-controlled

The IRS MeF page states schemas and business rules are distributed through the registered user portal/e-Services mailbox, with an active registered e-Services account required for SOR access. The IRS has also published TY2026 Form 1040 schema/business-rule release information specifying qualifying e-file application roles. Do not assume a public API or anonymous bulk download. Each package needs tax year, form family, version, issue date, ATS dates, production dates and access provenance.

### Calculation is not a substitute for legal review

Deterministic calculation is a reproducibility and control requirement. It does not itself resolve legal ambiguity, establish eligibility, determine a taxpayer's legal position or provide professional sign-off. The product must distinguish arithmetic correctness, source correctness, evidence sufficiency and legal approval.

## 6. Consolidated target architecture

### Logical planes

**Plane 1 — Public authority and tax knowledge**
- Source registry and ingestion policy.
- Immutable source artifacts and versioned normalized sections.
- Authority/reliance/jurisdiction model.
- Tax concepts, rules, forms, schedules, form lines, thresholds and evidence requirements.
- Public retrieval index filtered by authority, tax year, jurisdiction, publication date and supersession state.

**Plane 2 — Private taxpayer case and evidence**
- Tenant-scoped case, taxpayer facts, documents, extracted assertions, workpapers and reviewer decisions.
- Separate encryption keys, access policies, storage namespace and retention/deletion lifecycle.
- No private evidence in public graph, public demo, model-training corpus or shared vector index.
- Every fact is an assertion with state, provenance, confidence, extractor/version and review state.

**Plane 3 — Execution, agent workflow and telemetry**
- Deterministic rules/calculation service.
- Validation and reconciliation service.
- Agent orchestration limited to bounded tools and typed outputs.
- Append-only execution trace and approval events.
- No autonomous filing, rule activation, source-authority adjudication or conflict resolution.

### Core ontology

| Class | Purpose / essential fields |
|---|---|
| SourcePublisher | Issuing body, official identity, source domain |
| SourceArtifact | Stable artifact identity, title, source URI, artifact type |
| SourceVersion | Content hash, retrieved/published/modified timestamps, parser version, license/access mode |
| AuthorityAssessment | Authority type, precedential status, reliance treatment, jurisdiction, reviewer and basis |
| LegalProvision | Code/regulation/provision identifier and text span |
| CourtDecision | Court, jurisdiction, docket, holding, date and subsequent history |
| TaxConcept | Stable domain concept independent of tax year |
| TaxRuleVersion | Rule expression/reference, tax year, valid time, recorded time, status and approval |
| FormSeries / FormVersion | Stable form family and year/revision-specific form |
| FormLineVersion | Version-specific line identifier, label, type, constraints |
| SchemaVersion | MeF schema package version and distribution metadata |
| EvidenceRequirement | Required evidence type, condition and validation method |
| FactAssertion | Value or protected value reference, valueState, unit, period, source and review status |
| CalculationDefinition | Deterministic implementation/version, dependencies and rounding contract |
| CalculationRun | Inputs snapshot, rule versions, code digest, output and execution trace |
| OutputAssertion | Form-line result linked to calculation, rules and evidence |
| ReviewDecision | Reviewer, scope, decision, rationale, time and evidence reviewed |
| Disagreement | Conflicting claims/sources, issue, status, resolution and reviewer |
| AgentRun | Model/tool versions, prompt template hash, input references, outputs, policy checks and trace |

### Temporal contract

For every versioned source/rule/fact/decision:
- valid_from, valid_to: when the assertion/rule applies in the modeled world.
- recorded_from, recorded_to: when the system believed/recorded it.
- published_at, retrieved_at, superseded_at: separate source lifecycle facts where relevant.
- Immutable content hash and source locator (page/section/line/table/cell).
- No destructive overwrite of a previously relied-on rule or source version.

Enforce non-overlap where the domain requires it. Provide “as known on date X” and “valid for tax year/date Y” queries. Historical replay must pin source snapshots, rule bundle, code digest, input snapshot and rounding policy.

### Storage and technology choices

| Component | v1 choice | Deferred until justified |
|---|---|---|
| System of record | PostgreSQL | Distributed relational sharding |
| Raw documents/evidence | Object storage with distinct public/private security boundaries | Multi-cloud replication |
| Search | PostgreSQL full-text + optional vector index, authority/year filters mandatory | Dedicated search/vector platform |
| Formal ontology | Versioned RDF/OWL and SHACL artifacts in Git; validate exports in CI | Always-on RDF triplestore |
| Graph traversal | Relational recursive queries for bounded lineages; measure complexity | Dedicated property graph / GraphRAG |
| Portable agent context | Versioned JSON/Markdown contract; optional OKF export | OKF as runtime dependency |
| Vendor integration | Adapter interfaces | Foundry/Fabric tenant-specific adapters and benchmarks |

### Agent workflow and hard gates

1. Ingest only from allowlisted sources and access modes.
2. Preserve raw artifact, hash, timestamps, license/access terms and source locator.
3. Classify source type and propose authority metadata; human review for legal authority classifications that affect rules.
4. Parse and extract with schema-constrained outputs; untrusted document content cannot issue tool instructions.
5. Map concepts and form lines with confidence and evidence pointers.
6. Create candidate rules as non-executable drafts.
7. Tax-domain reviewer approves source interpretation and rule scope.
8. Deterministic engine executes only approved, version-pinned rules.
9. Validation checks missingness, units, rounding, dependencies, tax-year match and source freshness.
10. Reviewer sees source evidence, calculation trace, conflicts and warnings; reviewer explicitly approves or rejects.
11. Generate output artifacts. No e-file transmission in v1.
12. Append immutable audit/agent trace with no secrets or unnecessary PII.

## 7. First vertical slice and acceptance criteria

**Recommended slice:** synthetic W-2 wages and federal withholding → tax-year-specific Form 1040 wage/withholding line(s), with source-to-output trace. Do not expand to credits or tax liability until the first slice is stable.

Acceptance:
- 100% of generated outputs trace to a pinned source/evidence assertion, approved rule version and calculation run.
- No missing or unverified required fact is silently converted to zero.
- All calculations use decimal arithmetic and explicit rounding.
- Replaying identical pinned inputs/rules/code produces identical outputs.
- Historical “as known on” and “valid for” tests pass.
- Superseded rules are not silently selected for current work.
- Prompt injection in source documents cannot trigger tools or change rules.
- Unauthorized cross-tenant reads/writes fail tests.
- Reviewer decisions are attributable and append-only.
- Golden cases cover positive, negative, boundary, duplicate, missing, contradictory and stale evidence.
- Model extraction and mapping are measured against a human-labelled synthetic gold set; confidence calibration and abstention are measured, not guessed.

## 8. Dissent and risk register

| Risk | Severity | Required control |
|---|---|---|
| Cross-tenant taxpayer evidence leakage | Critical | Separate tenant authorization tests, encryption/key boundaries, access logging and penetration testing |
| Incorrect authority/reliance classification | High | Source register, primary citations, qualified reviewer approval |
| Retroactive rule/form changes corrupt historical replay | High | Bitemporal data, immutable snapshots, pinned code/rule/input bundles |
| Court precedent applied outside jurisdiction | High | Jurisdiction/appeal-path modelling and legal review |
| MeF package access/version assumptions become stale | High | IRS release-monitoring and access-role verification |
| LLM explanation mistaken for legal opinion | High | UI labels, citation checks, abstention and reviewer approval |
| Human reviewer fatigue | Medium | Risk-based queues, conflict prioritization, sampled quality audits |
| Overbuilt graph/storage stack | Medium | Competency-query benchmarks and explicit adoption gates |
| Source page changes without stable archive | Medium | Hash snapshots, retrieval timestamp, diff and supersession workflow |
| Vendor preview features treated as production guarantees | High | Versioned capability register and live tenant acceptance |
| License obligations misunderstood | High | Legal review of dependencies and deployment model |

## 9. Claims requiring human or specialist verification

- Whether a specific FAQ/informal-guidance reliance fact pattern qualifies for penalty relief.
- Whether a specific item has substantial authority under the applicable law and facts.
- Circular 230, PTIN, paid-preparer and e-file provider obligations for the proposed business model.
- Court precedent and appeal-path treatment for each jurisdiction and issue.
- Current MeF schema/business-rule access and usage terms for each form family.
- Tax-year-specific amounts, thresholds, phase-outs, elections and transitional provisions.
- Fabric IQ preview/GA status, decimal support, versioning behavior and performance in the intended tenant.
- Palantir Foundry ontology/action semantics and security/governance behavior in an authorized tenant.
- OKF specification maturity, governance and adoption claims.
- Whether the proposed first vertical slice is commercially valuable; this requires customer interviews, not model consensus.

## 10. Primary-source verification log

The following public sources were checked for this assessment; record retrieval date as 15 December 2026 in the source registry:

1. IRS, [General overview of taxpayer reliance on guidance published in the IRB and FAQs](https://www.irs.gov/newsroom/general-overview-of-taxpayer-reliance-on-guidance-published-in-the-internal-revenue-bulletin-and-faqs). Supports the distinction between precedential IRB guidance and informal guidance, and the separate penalty-reliance treatment.
2. IRS, [Modernized e-File schemas and business rules](https://www.irs.gov/e-file-providers/modernized-e-file-mef-schemas-and-business-rules). Supports the registered e-Services/SOR access requirement.
3. IRS, [TY2026 Form 1040 MeF schema and business rules release memo, version 5.0](https://www.irs.gov/e-file-providers/release-memo-for-tax-year-2026-modernized-e-file-schema-and-business-rules-for-individual-tax-returns-version-5-point-0), dated 5 November 2026. Supports form-year/version and qualifying e-file application role details.
4. IRS, [MeF status](https://www.irs.gov/e-file-providers/modernized-e-file-mef-status). Supports current distribution and processing-year information.
5. Microsoft Learn, [Manage ontology version history (preview)](https://learn.microsoft.com/en-us/fabric/iq/ontology/how-to-use-version-history). Confirms named ontology versions exist in the documented preview feature; does not establish production readiness or all desired versioning semantics.
6. W3C, [PROV-O](https://www.w3.org/TR/prov-o/), [RDF 1.1 Concepts](https://www.w3.org/TR/rdf11-concepts/), [OWL 2 Overview](https://www.w3.org/TR/owl2-overview/) and [SHACL](https://www.w3.org/TR/shacl/). Technical standards, not tax-law authority.

## 11. Task completion status

**Engineering synthesis:** complete in this document.

**Three-provider Stage B protocol:** incomplete. Only Copilot's Stage B response is captured. Gemini's final submitted response is not present; Claude Stage B was not run. Do not call the experiment complete or describe the result as three-model consensus until those two actual outputs are captured, hashed and independently assessed.

**Next single task after this gate:** obtain and capture Gemini Stage B. Do not start ontology implementation until the user explicitly accepts the documented limitation or the missing external review evidence is obtained.

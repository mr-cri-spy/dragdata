# IRS ontology question — cross-LLM results (14 December 2026)

**Question (from Nagesh Pabbisetty):** *If I wanted to build an ontology and knowledge graph for all information at IRS.gov, and then use agents to prepare various tax forms, what kind of structure should I use for the graph?*

The question was put to three assistants with the identical protocol prompt from [IRS_ONTOLOGY_MULTI_LLM_EVALUATION.md §12](IRS_ONTOLOGY_MULTI_LLM_EVALUATION.md). Raw answers, prompts, hashes and caveats are in [`docs/evidence/cross-llm-2026-12-14/`](evidence/cross-llm-2026-12-14/README.md).

This document has three layers, kept apart deliberately:

1. **Verified facts:** checked against primary sources on 14 December 2026.
2. **Model findings:** what the three models said. Not verified unless stated.
3. **Recommendation:** written by the evaluator (Claude, running the DragData session). **Conflict of interest:** the evaluator is a Claude model and one of the three answers is Claude's. Read section 3 against the raw answers, not instead of them.

## Status of the protocol

| Stage | Copilot ("Auto") | Gemini ("Neon") | Claude ("Haiku 5.5", incognito) |
|---|---|---|---|
| A — independent baseline | Done | Done | Done, **personalized by account instructions** (see caveat 1 in the evidence README) |
| B — review of anonymized A/B/C packet plus consolidated architecture | **Done** (`stage-b-copilot.md`); owner cleared a human-verification check | Submitted; still reasoning after 20+ minutes when last checked (see evidence folder) | **Not run**: the owner's weekly Claude usage reached 89% during this session |

The Stage B prompt and packet are in the evidence folder, so pending reviews can be run by hand with the same input (SHA-256 recorded).

## 1. Verified facts (primary sources)

- **Authority.** The Internal Revenue Bulletin is the authoritative instrument for official rulings and procedures, and only guidance published there has precedential value. Rulings and procedures in it do not have the force of regulations but may be used as precedents. FAQs, forms, instructions, publications and IRS.gov pages are not precedential. ([IRS reliance overview](https://www.irs.gov/newsroom/general-overview-of-taxpayer-reliance-on-guidance-published-in-the-internal-revenue-bulletin-and-faqs))
- **Reliance still matters.** Reasonable, good-faith reliance on FAQs or informal guidance is considered for reasonable-cause penalty relief (Treas. Reg. § 1.6664-4(b)). FAQs in a Fact Sheet linked to a news release are authority for the substantial-authority exception (Treas. Reg. § 1.6662-4(d)). (same page) → The graph needs both an *authority tier* and a *reliance/penalty-relief* attribute, plus the version and date a taxpayer relied on.
- **Fabric IQ ontology is in preview,** and its overview says definitions can be organized with namespaces, inheritance and **named versions**. ([Microsoft Learn, dated 2026-10-16](https://learn.microsoft.com/en-us/fabric/iq/ontology/overview))
- **Form 1040 total income and AGI** (2024 and 2025 forms), as implemented and tested in DragData PR #45:
  - line 9 = 1z + 2b + 3b + 4b + 5b + 6b + 7 (7a) + 8;
  - line 11 (11a) = 9 − 10.

## 2. Model findings (Stage A)

### Where all three agree

- **Separate stores.** Keep three planes: public tax knowledge; taxpayer case and evidence data; agent execution and telemetry. Taxpayer data never goes in the public graph.
- **Authority tiers.** Classify every source by authority tier. IRC and Treasury regulations bind; IRB guidance is official; forms, instructions, publications, FAQs and the IRM are explanatory or operational; MeF schemas and business rules are technical and partly restricted.
- **Year-specific versions.** Version forms, lines, rules and thresholds per tax year and never overwrite. Supersession is an edge.
- **Two time axes.** Use valid time and recorded time.
- **No LLM arithmetic or approval.** LLMs may classify, extract, map, research and draft. They must not calculate, approve or file. Calculation is deterministic code.
- **Missing is not zero.** Missing evidence is a distinct state that blocks; only a human may declare not applicable.
- **Use each store for its job.** RDF/OWL/SHACL for ontology and structural validation, not arithmetic; relational storage for case state and audit; object storage for raw artifacts; hybrid retrieval only with authority and year filters.
- **Start narrow.** Begin with a Form 1040 wage-and-interest slice, not "all of IRS.gov".

### Where they differ

| Dimension | Copilot | Gemini | Claude |
|---|---|---|---|
| Form versioning | Form and field with year in the identifier | FormSeries → FormVersion → SchemaVersion (MeF package) | Form → FormVersion → FormLine, with `inheritedFrom` |
| Semantic anchor | TaxConcept, TaxRule | TaxConcept with `definedBy → LegalProvision`; FormLine `mapsToConcept` | ConceptElement with `definedBy → LegalProvision`; FormLine `implements` |
| Missing-value model | "unresolved" | `valueState` ∈ {ASSERTED, DERIVED, MISSING, UNVERIFIED, NOT_APPLICABLE} | `valueKind` ∈ {present, absent, unknown, not_applicable} plus reason codes |
| Bitemporal implementation | Described | "Four timestamps" | Postgres `tstzrange` with exclusion constraints |
| Citation check | Not specified | Every legal claim linked to a verified authority URI | Cited snippet must exist verbatim in the stored snapshot |
| Human gates | Review, then approval | 2 gates | 4 gates (mapping, rule activation, extraction, final review) |
| OKF | Interchange layer (no source) | Markdown + YAML, cites a Google Cloud blog of June 2026 | Could not verify; do not depend on it |
| Fabric IQ | Generic Fabric capabilities | Preview, with specific limitations (one contradicted, one unverified; see evidence README) | Could not verify |
| Live retrieval | Yes (irs.gov, eCFR) | Yes (dated sources) | No (said so) |
| First slice | 1040 + W-2, 1099-INT/DIV, 1098, Schedule A | 1040 + W-2, 1099-INT, Schedule B, standard deduction | 1040 single filer, W-2, standard deduction (TY2026) |

### Errors and weak points found

- **Copilot:**
  - Its FAQ statement omits the penalty-relief reliance the IRS page describes.
  - It puts a "tax analysis agent" before professional review with no stated limits on what that agent may conclude.
  - Its Fabric section does not address the Fabric IQ ontology itself.
- **Gemini:**
  - "No built-in item versioning" in Fabric IQ is contradicted by Microsoft Learn.
  - The Decimal-in-Graph limitation is unverified.
  - Phase 2 assumes MeF business-rule access, which needs registration (Gemini flags this itself).
  - "Bit-for-bit" replay and "≥40% SME time reduction" are targets, not evidence.
- **Claude:**
  - Not a neutral baseline (personalized).
  - No live sources; every URL is unverified.
  - It could not assess OKF or Fabric IQ.
  - Its strengths are the most concrete validation design: citation snippet checks, a red-team injection suite, and determinism tests.

## 2b. Stage B — Copilot's review of the anonymized outputs

Key: A = Gemini, B = Claude, C = Copilot. Copilot was not told which output was its own.

- **Scores** (mean of 8 criteria): **B 5.0, A 4.25, C 3.75**. Copilot scored its own baseline lowest.
- **Kept from A:** the authority-tier model, the `FactAssertion.valueState` enum, and the explicit form-line dependency DAG.
- **Kept from B:** uncertainty labelling, `Disagreement` nodes, keeping filing outside the system's authority, and Circular 230 / PTIN positioning.
- **Kept from C:** court decisions as an authority layer, and the TaxRule / LegalConcept / FormField separation.
- **Contradictions it resolved:**
  - Model court decisions.
  - Postgres-first, with RDF as export rather than a day-one graph stack.
  - OKF optional until verified.
  - Phase 1 stops before e-file transmission.
- **Gaps in all three:** judicial hierarchy, **Golsen-rule** implications and jurisdiction-specific precedent.
- **Claims it asked to verify:**
  - A's FAQ penalty-relief statement: **now verified** (section 1).
  - Fabric IQ limitations: partly contradicted, partly unverified (section 1).
  - Whether A conflated Palantir Foundry with Microsoft Foundry IQ: **not checked here**. A names both separately, but the Foundry IQ source was not opened.
- **Caveat:** a single reviewer's scores are not ground truth. Copilot's preference for B rests mainly on B's uncertainty labelling, and B had no live retrieval.

## 3. Recommendation (evaluator's own, for review)

This keeps the consensus, corrects the errors above against primary sources, and maps onto what DragData already has.

### Core ontology (public plane)

| Class | Purpose | Key relationships |
|---|---|---|
| `AuthorityDocument` (+ `DocumentVersion`) | Any published source, with a snapshot hash | `hasVersion`, `supersedes`, `publishedIn → IRBIssue` |
| `LegalProvision` | IRC section or regulation paragraph | `partOf → AuthorityDocument`, `interprets`, `amends` |
| `TaxConcept` | Stable meaning (wages, AGI) | `definedBy → LegalProvision` |
| `FormSeries` / `FormVersion` / `FormLine` | Printed form identity by tax year | `hasLine`, `mapsToConcept → TaxConcept`, `mefElement → MeFElement` |
| `RuleVersion` / `Calculation` | Executable rule for one year, with its formula reference | `implements → LegalProvision`, `INPUT_TO`, `PRODUCES`, `GOVERNED_BY` |
| `Parameter` | Year-specific threshold or amount | `sourcedFrom → AuthorityDocument` (e.g. Rev. Proc.) |
| `MeFSchemaVersion` / `MeFElement` / `MeFBusinessRule` | Filing specification, with an access class | `validates → FormLine` |
| `CourtDecision` | Judicial authority, with court level and circuit (added from Copilot's Stage B review) | `interprets → LegalProvision`; applicability depends on the taxpayer's circuit (Golsen rule; needs tax-professional design) |
| `Disagreement` | A recorded conflict between sources (from B, kept by Copilot's review) | `between → AuthorityDocument` ×2; resolved only by `ReviewerDecision` |

Each source carries:
- `authorityTier`: statute, regulation, IRB guidance, informal, internal, technical;
- `precedential`: true or false;
- `relianceForPenaltyRelief`: none, reasonable-cause, or substantial-authority;
- `accessClass`: public, registered, or taxpayer-authorized.

The reliance attribute comes from the verified IRS page above. None of the three models stated it fully.

### Case and agent planes

- **Case plane, tenant-isolated:**
  - `TaxCase`, `SourceDocument` (hash only; content in encrypted object storage), and `EvidenceAssertion` (value, `valueState`, page and region, extraction confidence).
  - `ReviewerDecision` (who, when, rationale) and `CalculationRun` (rule versions, inputs hash, knowledge fingerprint).
- **Telemetry plane:** `AgentRun` (model, prompt version, tool calls), redacted at write time, with short retention.

### Temporal model

Every node and arc version has `validFrom`/`validTo` (closed dates) and `recordedAt`/`supersededAt` (half-open). Corrections append; nothing is overwritten. Queries take `(taxYear, asOf)`. DragData implements this today (`temporal_kg.py`; RDF projection fixed in PR #29).

### Calculation and agents

- **Deterministic engine.** Graph arcs must equal the executable definitions at runtime (DragData PR #48). Missing evidence blocks downstream lines (DragData since PR #10; extended to all total-income inputs in PR #45).
- **Agents propose, never commit:**
  - an extraction agent writes `EvidenceAssertion` proposals;
  - a mapping agent proposes `FormLine → TaxConcept` edges;
  - a research agent drafts `RuleVersion` specifications with tests.
  Each needs a human gate. Gates are enforced by the workflow engine, not by prompts.
- **Approval boundaries.** Concept mapping, rule activation, low-confidence extraction and final review are human decisions, as are filing and taxpayer elections. No agent has write access to the public plane or the engine.

### Retrieval

1. Structured lookup: `(form, line, year, asOf)` → rule versions.
2. Graph traversal to provisions and parameters, filtered by valid time and authority tier.
3. Hybrid text search only to draft explanations. Every cited span must match a stored snapshot.

### Validation

- SHACL for structure.
- Golden synthetic returns, built from IRS worked examples and reviewed by a tax professional.
- Determinism and replay tests.
- A prompt-injection red-team corpus.
- Citation span checks.
- Graph/engine parity at runtime.

### Platform adapters

Keep the vendor-neutral core: RDF/SHACL + JSON Schema, Postgres, object storage, and a Python engine. Foundry and Fabric IQ are deployment adapters only.

| Platform | Mapping | Before relying on it |
|---|---|---|
| **Foundry** | Arcs map to a `Dependency` object type, because Foundry links carry no properties (as in DragData's export). | Needs an authorized tenant and a parity test. |
| **Fabric IQ** | Ontology is in preview (verified). | Named versions exist (verified). Decimal handling and graph refresh need a tenant test before any money math is placed near them. |

### What DragData already covers vs. what is missing

| Covered (tested in this repository) | Missing |
|---|---|
| Bitemporal node and arc versions; correction replay; RDF/SHACL projection with arc traceability; missing-evidence blocking; deterministic engine with runtime graph parity (pending PR #48); source-to-output trace; synthetic Foundry export | `LegalProvision` layer and authority/reliance attributes; MeF mapping; durable case store with tenant isolation; `ReviewerDecision` objects; agent and telemetry plane; Form 1040 lines 16–37; tax-professional review |

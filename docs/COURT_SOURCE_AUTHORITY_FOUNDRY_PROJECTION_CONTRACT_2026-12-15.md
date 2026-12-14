# Court and source authority Foundry projection contract (15 December 2026)

## Status and purpose

This document defines a future, additive Foundry projection for the source-authority and court-precedent registries now present in the Python domain model. It is a schema and governance contract, not an implemented exporter or a live Foundry deployment.

The current Foundry export remains the synthetic tax-graph export described in `docs/FOUNDRY_ARCHITECTURE.md`. This proposal does not change it. No tenant is available, no dataset has been uploaded, and no ontology has been deployed.

Use synthetic fixtures and IRS-public metadata only. Never export taxpayer documents, private case facts, broker records, account identifiers, taxpayer-specific legal positions, credentials, or source-document bytes.

## 1. Compatibility boundary

- Keep the existing OKF v0.3 bundle and JSON schema unchanged.
- Keep the existing tax-graph Foundry datasets and their primary keys unchanged.
- Add court/source authority datasets only through a separately reviewed exporter and ontology revision.
- Do not infer that a structurally valid registry record is legally correct, current, binding, controlling, or applicable to a taxpayer.
- Do not activate tax rules or change calculation behavior from this projection.
- A local export or passing preflight is not a Foundry deployment, legal review, tax approval, or production approval.

The projection is an interoperable view of registry metadata. The Python registries remain the authoritative validation implementation until a separately approved persistence design exists.

## 2. Proposed object types

Each record is an immutable, append-only object row. The Foundry primary key must be the exact registry identifier, not a display label or a synthesized latest-version key.

| Object type | Primary key | Required purpose |
|---|---|---|
| SourceArtifact | `artifact_id` | Stable identity of a public legal or administrative source artifact. |
| SourceVersion | `source_version_id` | Exact immutable retrieved/publication version, including canonical URI and content metadata. |
| AuthorityAssessment | `assessment_id` | Separately governed assessment of source type, precedential status, reliance treatment, jurisdiction, issue scope and review state. |
| Jurisdiction | `jurisdiction_id` | Explicit jurisdiction identity and optional parent relationship. |
| Court | `court_id` | Court identity, court type, level and registered jurisdiction. |
| Docket | `docket_id` | Court docket identity and docket number/caption metadata. |
| CourtDecision | `decision_id` | Stable decision identity within a docket. |
| OpinionVersion | `opinion_version_id` | Exact immutable opinion/source version, publication status, retrieval/publication metadata and supersession reference. |
| LegalIssue | `issue_id` | Versioned taxonomy identity and definition for an issue. |
| Holding | `holding_id` | Issue-scoped holding extraction tied to one decision and exact opinion version, including holding type and extraction status. |
| ProceduralPosture | `posture_id` | Time-aware procedural posture for a decision, including standard of review and disposition when known. |
| AppealPath | `appeal_path_id` | Explicit relationship between distinct dockets, without inferring reversal or legal effect. |
| SubsequentTreatment | `treatment_id` | Issue-scoped treatment of a target decision/holding by a treating decision or exact external source version. |
| CourtAuthorityAssessmentLink | `link_id` | Explicit append-only linkage of one authority assessment to one decision/opinion version and issue/posture/holding scope. |

No object may be silently overwritten. Corrections create a new registry record with an explicit supersession reference where the domain model supports it. Historical rows remain queryable.

## 3. Required relationship model

Use explicit Foundry link types backed by exact object primary keys. Where a relationship itself has meaningful properties or independent history, retain its domain object (for example, AppealPath, SubsequentTreatment, and CourtAuthorityAssessmentLink) and link to it; do not flatten it into an untraceable edge.

Minimum relationships:

- SourceArtifact `HAS_VERSION` SourceVersion.
- AuthorityAssessment `ASSESSES_VERSION` SourceVersion.
- Court `IN_JURISDICTION` Jurisdiction.
- Docket `HEARD_BY` Court.
- CourtDecision `IN_DOCKET` Docket.
- OpinionVersion `VERSION_OF` CourtDecision.
- OpinionVersion `USES_SOURCE_VERSION` SourceVersion.
- Holding `IN_DECISION` CourtDecision.
- Holding `EXTRACTED_FROM` OpinionVersion.
- Holding `ADDRESSES_ISSUE` LegalIssue.
- ProceduralPosture `FOR_DECISION` CourtDecision.
- AppealPath `FROM_DOCKET` Docket and `TO_DOCKET` Docket.
- SubsequentTreatment `TARGETS_DECISION` CourtDecision, optionally `TARGETS_HOLDING` Holding, and `ADDRESSES_ISSUE` LegalIssue.
- SubsequentTreatment `SUPPORTED_BY_SOURCE_VERSION` SourceVersion; optionally `ISSUED_BY_DECISION` CourtDecision.
- CourtAuthorityAssessmentLink `LINKS_ASSESSMENT` AuthorityAssessment, `LINKS_DECISION` CourtDecision, `LINKS_OPINION_VERSION` OpinionVersion, `IN_JURISDICTION` Jurisdiction, and links to each scoped LegalIssue, ProceduralPosture and optional Holding.

Every endpoint must resolve to an exact primary key. No relationship may use a display label, fuzzy match, docket caption, or implicit latest-version lookup.

## 4. Temporal and identity requirements

- Preserve each registry's original identifiers and timestamps.
- Preserve source and opinion version identity separately from stable artifact and decision identity.
- Carry valid-time and recorded-time fields where present in the source record; do not synthesize a legal effective date from retrieval time.
- Preserve the exact `source_version_id` referenced by an assessment, opinion, decision, or treatment.
- Preserve explicit supersession edges/references. Do not delete or rewrite earlier versions.
- For as-of views, apply both valid-time and system-time constraints where both dimensions exist. Do not substitute a current record when the requested historical version is absent.
- Export unknown, candidate, discovered, source-verified, legal-review-required, reviewed and rejected states exactly as stored. Do not normalize unknown to false, nonprecedential, or not applicable.

## 5. Validation and fail-closed preflight

A future exporter/preflight must reject the projection unless all of the following are true:

1. Every object dataset declared by the ontology exists and has at least one synthetic/public fixture row.
2. Every primary key is present, non-empty and unique within its object type.
3. Every link type is declared and every source/target endpoint resolves to the exact object key.
4. Every OpinionVersion references an existing CourtDecision and SourceVersion.
5. Every CourtDecision references an existing Docket; every Docket references an existing Court; every Court references an existing Jurisdiction.
6. Every Holding references an existing decision, exact opinion version belonging to that decision, and registered issue.
7. Every ProceduralPosture references an existing decision.
8. Every AppealPath references two existing, distinct dockets.
9. Every SubsequentTreatment references an existing target decision, registered issue, exact source version, and either a registered treating decision or external source version according to the model's exclusive-reference rule. Optional target holding must belong to the target decision and same issue.
10. Every CourtAuthorityAssessmentLink references an existing assessment, decision, opinion version, jurisdiction and registered scoped records; the assessment source version must exactly match the linked opinion version's source version.
11. The court's jurisdiction, assessment jurisdiction and link jurisdiction agree explicitly.
12. All issue/posture/holding scope checks from the Python registries are represented in export tests; the Foundry projection must not weaken them.
13. Correction/supersession references resolve and preserve the same identity/scope constraints as the source registry.
14. No exported field or fixture contains private taxpayer data, source-document bytes, secrets, or unsupported legal conclusions.

The preflight report should emit only dataset/type names, stable error codes, row positions and aggregate counts. It must not echo row contents or sensitive values.

## 6. Semantic and legal-review boundaries

Keep these concepts separate in both object properties and Workshop views:

- source authenticity and retrieval verification;
- source publication/version status;
- authority type;
- precedential status;
- jurisdiction and issue-specific scope;
- persuasive weight;
- reliance treatment;
- procedural posture;
- subsequent treatment;
- applicability to particular facts.

A link, graph path, preflight pass, confidence value, or LLM output must never promote an assessment to reviewed, binding, precedential, controlling, relied upon, or applicable. Legal classifications and taxpayer-specific applicability remain human legal-review decisions supported by exact sources.

## 7. Synthetic acceptance fixtures

Before any tenant upload, automated tests must include at least:

- a synthetic source artifact with two immutable source versions;
- an assessment tied to one exact source version and retaining unknown/legal-review-required values;
- a synthetic court, docket, decision and corrected opinion version;
- distinct majority, dissent and dicta holding records;
- two issue-scoped subsequent-treatment records with different treatment types and explicit review states;
- a procedural posture and an appeal path between distinct dockets;
- a CourtAuthorityAssessmentLink with exact version, jurisdiction, issue, posture and holding references;
- negative cases for dangling keys, duplicate keys, cross-decision opinions, mismatched source versions, mismatched jurisdiction, wrong-issue holdings, wrong-decision postures and invalid supersession;
- deterministic regeneration of the same fixtures;
- a privacy assertion that exported rows contain synthetic/public metadata only.

Tests must show that a structurally valid projection preserves every original registry classification and does not alter tax calculations or OKF v0.3 output.

## 8. Deployment gate and non-goals

A tenant deployment requires explicit owner approval, an authorized Foundry tenant/project, permission review, a fresh export from the reviewed commit, successful preflight, dataset/ontology parity checks, Workshop acceptance, access-control validation and recorded rollback evidence.

This contract does not select a graph database, implement a Foundry exporter, create a tenant, upload data, deploy an ontology, build Workshop screens, classify real authorities, ingest real court decisions, resolve legal conflicts, or determine taxpayer-specific legal applicability. It does not change the existing tax calculation scope.

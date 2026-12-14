# Source authority registry contract (15 December 2026)

## Status

Design contract for the next bounded implementation slice. This document does not claim that the registry is implemented, that any source has been legally classified, or that DragData is tax-domain approved.

## Why this is needed

The current runtime provenance record captures a source URL, title, publication-date label, jurisdiction, confidence, verification status and note. The IRS source register inventories the current documents and facts. Those are useful provenance fields, but they do not independently express legal authority, precedential force, the scope in which a source binds, or how reliance on a source may be treated.

Do not overload `verification_status` or `confidence` to represent legal authority. A source can be accurately retrieved and verified as a document while having limited or no precedential force. Conversely, a nonprecedential source may still have a separately defined reliance relevance.

## Registry entities

The implementation should introduce a source registry separate from taxpayer evidence and calculation execution.

### SourceArtifact

Stable identity for a source as a work or publication.

Required fields:
- `source_id`: stable, immutable identifier.
- `title`: official or published title.
- `publisher`: issuing body or court.
- `source_kind`: controlled vocabulary (statute, regulation, revenue ruling, revenue procedure, notice, announcement, form, instruction, publication, FAQ, IRM, technical specification, court opinion, dataset, other).
- `canonical_uri`: canonical public locator where one exists.
- `jurisdiction`: structured jurisdiction identifier.
- `language`: language tag when known.

### SourceVersion

Immutable publication/revision record for an artifact.

Required fields:
- `source_version_id`, `source_id`.
- `published_at`, `retrieved_at`, `effective_from`, `effective_to` (nullable and distinct).
- `revision_label` and/or `edition` when supplied by publisher.
- `content_sha256` when the public artifact bytes are lawfully and safely retained; never store taxpayer evidence here.
- `supersedes_source_version_id` (nullable).
- `retrieval_method` and `retrieval_evidence` sufficient to reproduce the public-source retrieval.

A current web page URL is not itself a stable version identifier. Preserve the exact source version used for each rule assessment.

### AuthorityAssessment

An independently versioned, reviewable assessment of how a source may be used for a defined issue and jurisdiction.

Required fields:
- `assessment_id`, `source_version_id`.
- `authority_type`: controlled authority category.
- `precedential_status`: e.g. precedential, nonprecedential, binding-only-within-scope, persuasive, administrative/informal, unknown, not-applicable.
- `binding_scope`: explicit jurisdiction/court/issue scope, not a global numeric rank.
- `reliance_treatment`: separate controlled value and explanatory rationale; do not infer it from precedential status.
- `issue_scope`: one or more defined tax/legal issues.
- `valid_from`, `valid_to`, `recorded_at`, `superseded_at`.
- `review_status`: discovered, candidate, source-verified, legal-review-required, reviewed, rejected.
- `reviewer_role`, `reviewed_at`, `review_rationale` when reviewed.
- `superseded_by_assessment_id` when corrected.

Authority assessments are issue- and jurisdiction-specific. Do not assign a universal rank to a source or infer a court decision's binding force from court name alone.

## Relationships

- SourceArtifact 1-to-many SourceVersion.
- SourceVersion 1-to-many AuthorityAssessment.
- SourceVersion may supersede another SourceVersion of the same SourceArtifact.
- AuthorityAssessment may supersede a prior assessment for the same source version, issue and jurisdiction.
- TaxRuleVersion references the exact SourceVersion and, where applicable, the AuthorityAssessment relied upon.
- CourtDecision records should additionally reference Court, Jurisdiction, Docket, Holding/Issue, ProceduralPosture, AppealPath and subsequent treatment. A decision's publication and precedential status must be explicit.

## Non-negotiable semantic invariants

1. Document verification is not legal authority: `verification_status` remains about evidence/retrieval/engineering verification.
2. Precedential status and reliance treatment are independent fields.
3. `nonprecedential` must never be normalized to `irrelevant_for_reliance`.
4. Unknown authority or reliance treatment stays unknown; no LLM may silently promote it.
5. A source's effective period, publication date, retrieval date and system-recorded date are different facts.
6. Supersession is append-only and bitemporal; historical assessments remain queryable.
7. Jurisdiction and issue scope are mandatory for any claim of binding force.
8. A source URL, hash, or successful HTTP retrieval does not prove the source is current, controlling, correctly interpreted or legally applicable.
9. TaxRuleVersion must preserve the exact source version and assessment used at approval time.
10. Legal interpretation and taxpayer-specific reliance decisions require qualified human review.

## Controlled vocabulary governance

Controlled values must be centrally declared, documented and tested. Unknown or future values must fail validation or be retained as explicitly unrecognized data; they must not be coerced into a stronger authority category.

The first implementation should use a small vocabulary and include `unknown` rather than pretending the IRS source inventory is already legally classified. Add categories only with definitions, examples, source evidence and migration tests.

## Migration and compatibility

Do not silently add legal semantics to the existing `Provenance` dataclass. It currently has a stable serialized representation in OKF bundle v0.3. A compatible implementation should:

1. Add a standalone registry module and typed records first.
2. Add schema validation and unit tests for the controlled vocabularies and invariants.
3. Add explicit optional references from TaxRuleVersion to SourceVersion and AuthorityAssessment.
4. Version the OKF bundle contract before exporting these new entities; preserve v0.3 read compatibility.
5. Keep existing provenance fields intact and map only facts that are actually supported by current records.
6. Do not backfill legal classifications for the existing IRS register without source-specific review.

## Acceptance criteria for implementation

- SourceArtifact, SourceVersion and AuthorityAssessment have immutable identifiers and validated required fields.
- Publication, effective, retrieval and system times remain distinct.
- Assessment records require jurisdiction and issue scope.
- Precedential status cannot determine reliance treatment by default.
- Unknown values remain explicit and cannot be promoted by confidence score.
- Supersession preserves historical records and rejects identity changes.
- Rule references resolve to exact source versions and assessments.
- Unit tests cover invalid values, missing scope, time ordering, supersession, unknown classifications and the nonprecedential/reliance distinction.
- OKF v0.3 remains readable; a new bundle version is introduced only when registry entities are exported.
- Synthetic/public source metadata only. No taxpayer documents, taxpayer values, private broker data, paid infrastructure or external deployment.

## First implementation boundary

Implement the typed registry and its validation independently of the tax calculation engine. Seed only a tiny number of public IRS source records after their metadata is checked. Leave authority assessments as `unknown` until a qualified review supports a classification. Do not expand the Form 1040 calculation scope in this task.

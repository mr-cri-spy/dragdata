# Court authority assessment linkage contract (15 December 2026)

## Status and purpose

This contract specifies the structural relationship between the court-precedent domain model and the existing source-authority registry. It documents identity, scope, temporal and review boundaries. It is not a legal interpretation standard, a court hierarchy, or an automated applicability test.

The runtime adapter is \`dragdata.court_authority.CourtAuthorityAssessmentRegistry\`. It is deliberately a traceability layer: it validates that linked records refer to the same exact public source version and compatible decision scope. It does not decide what legal effect a decision has.

Use synthetic fixtures and public metadata only. Do not add taxpayer records, private case facts, broker records, account identifiers or taxpayer-specific legal positions.

## 1. Domain boundary

The three registries retain distinct responsibilities:

- \`SourceRegistry\`: stable source artifacts, immutable source versions and independently governed authority assessments.
- \`CourtPrecedentRegistry\`: jurisdictions, courts, dockets, decisions, opinion versions, legal issues, holdings, procedural postures, appeal paths and subsequent treatment.
- \`CourtAuthorityAssessmentRegistry\`: explicit, append-only links joining an authority assessment to the precise decision/opinion and issue/posture/holding scope it assesses.

A link is not an assessment. It cannot upgrade an assessment's review status or fill unknown legal classifications.

## 2. Link record

\`CourtAuthorityAssessmentLink\` is immutable and contains:

| Field | Requirement | Meaning |
|---|---|---|
| \`link_id\` | Required, unique | Immutable link identity. |
| \`assessment_id\` | Required | Existing \`AuthorityAssessment\` identity. |
| \`decision_id\` | Required | Stable court-decision identity. |
| \`opinion_version_id\` | Required | Exact immutable opinion publication/version. |
| \`jurisdiction_id\` | Required | Explicit jurisdiction of the deciding court. |
| \`issue_ids\` | Required, non-empty, unique | Registered legal issues in the assessment scope. |
| \`posture_ids\` | Required, non-empty, unique | Registered procedural postures for the decision. |
| \`holding_ids\` | Optional, unique | Holdings in the linked decision and exact opinion version. |

Identifiers are opaque registry keys. Human-readable labels are not substitutes for registered IDs.

## 3. Required validation

On insertion, the registry must reject a link unless all of the following hold:

1. The link ID is new; records are append-only and cannot be overwritten.
2. The authority assessment exists.
3. The court decision exists.
4. The opinion version exists and belongs to the linked decision.
5. The assessment's \`source_version_id\` exactly equals the opinion version's \`source_version_id\`. Matching titles, URLs, hashes or artifact IDs alone are insufficient.
6. The linked jurisdiction exists and exactly matches the jurisdiction of the court handling the decision's docket.
7. The assessment jurisdiction explicitly matches the jurisdiction ID or its canonical registered name.
8. Every linked issue exists in the court registry and its exact issue ID appears in the assessment's \`issue_scope\`. Similar labels do not count.
9. Every linked posture exists and belongs to the linked decision.
10. Every optional holding exists, belongs to the linked decision, cites the exact linked opinion version, and has an issue ID included in the link's issue scope.

Invalid or missing references fail closed with a validation error. The adapter must not silently infer missing scope from a court name, issue label, parent jurisdiction, docket caption, or neighboring assessment.

## 4. Semantics that remain separate

The following dimensions must never be collapsed into one score or inferred from one another:

- source authenticity / retrieval verification;
- publication status and opinion version;
- precedential status;
- jurisdiction and issue-specific binding scope;
- persuasive weight;
- reliance treatment;
- procedural posture;
- subsequent treatment;
- legal applicability to a particular taxpayer's facts.

A structurally valid link proves only that the records are consistently connected. It does not prove that the source is controlling, current, correctly interpreted, or applicable.

The adapter must preserve the linked \`AuthorityAssessment\` exactly as stored, including \`unknown\` values and review status such as \`legal_review_required\`. No LLM, confidence score, or successful validation may promote an assessment to reviewed, binding, precedential, or relied upon.

## 5. Temporal and correction behavior

- Source versions and opinion versions are immutable.
- Corrected opinions are represented as new \`OpinionVersion\` records with explicit supersession, not in-place edits.
- Assessments remain independently versioned and reviewable.
- A new assessment or corrected scope requires a new link record with a new \`link_id\`; the earlier link remains available for historical reconstruction.
- The link itself does not add a new legal effective date or override source, opinion, assessment, posture or treatment timestamps.
- Consumers must resolve the exact referenced records rather than substituting the latest version implicitly.

## 6. Security and execution boundaries

- Public court metadata and private taxpayer evidence remain separate security planes.
- The adapter must not ingest or persist taxpayer evidence, private case facts, credentials, or source-document bytes.
- No legal conclusion, tax calculation, rule activation, filing decision, or taxpayer-specific recommendation may be produced by this registry.
- No Foundry deployment, external deployment, paid infrastructure, or new third-party service is part of this contract.
- OKF v0.3 serialization remains unchanged. Exporting these new entities requires a separately versioned bundle contract and compatibility tests.

## 7. Acceptance tests

The implementation is acceptable only when synthetic tests demonstrate:

- exact source-version equality between assessment and opinion;
- opinion ownership by the linked decision;
- court jurisdiction and assessment jurisdiction matching;
- explicit registered issue IDs in the assessment scope;
- posture ownership by the decision;
- holding ownership by decision, exact opinion version and linked issue;
- rejection of missing, duplicate and cross-record identifiers;
- append-only link identity and read-only collection access;
- preservation of unknown classifications and legal-review-required status.

Tests must also confirm that a structurally valid link does not mutate or upgrade its source assessment.

## 8. Non-goals

This contract does not define a universal court hierarchy, automatically determine binding or persuasive authority, rank decisions, infer legal rules from holdings, resolve conflicts between authorities, assess subsequent treatment, or determine legal applicability. Those remain explicit, source-backed, issue-specific tasks requiring qualified human legal review.

It does not expand tax calculation coverage or change the existing Form 1040 vertical slice.

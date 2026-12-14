# Court decision and precedent model contract (15 December 2026)

## Status and boundary

Design contract for a bounded follow-on to the source authority registry. This document defines the domain model and acceptance criteria; it does not implement runtime entities, classify any real decision, provide legal advice, or claim that DragData has complete case-law coverage.

Use public decision metadata and synthetic examples only. Do not place taxpayer records, private case facts, broker records, account identifiers, or taxpayer-specific legal positions in this model. Keep private taxpayer evidence and review workflows in their separate security plane.

## 1. Design objective

Represent a court decision as a versioned legal source whose potential precedential effect is explicit, issue-specific, jurisdiction-dependent, procedurally qualified, temporally bounded, and subject to subsequent treatment.

A court name or a single numeric court rank is not enough to determine whether a decision binds a later matter. The model must preserve the facts needed for qualified review without autonomously deciding legal applicability.

The model extends the source authority registry; it does not replace `SourceArtifact`, `SourceVersion`, or `AuthorityAssessment`.

## 2. Core entities

### Court

Stable identity for a judicial institution.

Required attributes:
- `court_id`: immutable identifier.
- `name`: published court name.
- `jurisdiction_id`: jurisdiction in which the court operates.
- `court_level`: descriptive, controlled value where known; not a universal authority score.
- `court_type`: e.g. federal, state, territorial, tribal, or other applicable system-specific category.

Optional attributes include official URI, aliases, and active dates. Court reorganizations or name changes must not silently rewrite historical decision identity.

### Jurisdiction

A legal territory or authority domain within which a court may exercise jurisdiction.

Required attributes:
- `jurisdiction_id`: immutable identifier.
- `name`: canonical name.
- `jurisdiction_type`: country, federal, state, territory, circuit, or other defined scope.
- `parent_jurisdiction_id`: optional relationship, not an automatic rule of precedent.

Jurisdiction hierarchy is descriptive. Do not infer binding force solely by traversing parent-child jurisdiction links.

### Docket

A case proceeding identifier as assigned by the relevant court.

Required attributes:
- `docket_id`: DragData immutable identifier.
- `court_id`: court handling the proceeding.
- `docket_number`: exact public docket number where published.
- `case_title`: public caption where available.

Docket identifiers are court-scoped. Consolidated, transferred, appealed, or related proceedings should be represented through explicit relationships, not by merging docket identities.

### CourtDecision

Stable identity for a judicial decision associated with a docket.

Required attributes:
- `decision_id`: immutable identifier.
- `docket_id`: originating docket.
- `decision_date`: date of decision, when established.
- `decision_kind`: controlled category such as opinion, order, judgment, memorandum, or other.
- `source_version_id`: exact `SourceVersion` containing the public decision artifact, when available.

A decision may have multiple published versions, corrections, slip opinions, or reporter publications. Do not conflate the decision identity with one particular copy or publication.

### OpinionVersion

An immutable public text or publication version associated with a decision.

Required attributes:
- `opinion_version_id`: immutable identifier.
- `decision_id`: parent decision.
- `source_version_id`: exact source-registry version.
- `publication_status`: e.g. slip, published, unpublished, corrected, withdrawn, or unknown.
- `retrieved_at`: timezone-aware retrieval timestamp.

Optional fields include reporter citation, official citation, publication date, correction note, content hash, and superseded opinion-version reference. A corrected opinion creates a new version; do not overwrite the earlier version.

### LegalIssue

A stable, versioned issue concept used to scope holdings and assessments.

Required attributes:
- `issue_id`: immutable identifier.
- `label`: concise issue name.
- `definition`: scope definition sufficient to distinguish neighboring issues.

Issue taxonomy changes must be versioned or mapped through explicit reviewed equivalence relations. Similar labels do not establish identical legal issues.

### Holding

A specific proposition or disposition attributed to a decision and scoped to an issue.

Required attributes:
- `holding_id`: immutable identifier.
- `decision_id`: decision containing the holding.
- `opinion_version_id`: exact opinion version supporting the extraction.
- `issue_id`: issue addressed.
- `holding_text_or_summary`: concise statement with a traceable supporting pinpoint.
- `holding_type`: controlled category such as majority, plurality, concurrence, dissent, procedural, or unknown.
- `pinpoint_reference`: page, paragraph, section, or equivalent locator where available.
- `extraction_status`: discovered, candidate, source-verified, reviewed, or rejected.

A holding is not automatically a rule of general application. Preserve whether it is a majority holding, plurality rationale, concurrence, dissent, procedural disposition, or uncertain characterization. Dicta and commentary must not be silently promoted to holdings; if represented, model them as a distinct proposition type.

### ProceduralPosture

A time-specific description of the procedural context relevant to a decision or holding.

Required attributes:
- `posture_id`: immutable identifier.
- `decision_id`: decision to which the posture applies.
- `posture_type`: controlled value such as trial, summary judgment, appeal, remand, rehearing, jurisdictional dismissal, or other.
- `recorded_at`: system-recorded timestamp.

Optional attributes include standard of review, issue preserved, disposition, and explanatory note. Posture can materially constrain what a decision establishes; it must not be inferred from court level.

### AppealPath

An explicit relationship between proceedings or decisions.

Required attributes:
- `appeal_path_id`: immutable identifier.
- `from_docket_id` and `to_docket_id`, or corresponding decision references.
- `relationship_type`: appealed_to, transferred_to, remanded_to, reheard_by, consolidated_with, or related_proceeding.
- `recorded_at`: system-recorded timestamp.

Appeal paths describe procedural relationships; they do not by themselves establish affirmance, reversal, precedential status, or the scope of a mandate. Record the resulting treatment separately.

### SubsequentTreatment

An independently versioned event describing later judicial or authoritative treatment of a decision or holding.

Required attributes:
- `treatment_id`: immutable identifier.
- `target_decision_id` and optional `target_holding_id`.
- `treating_decision_id` or exact external authority source reference.
- `treatment_type`: affirm, reverse, vacate, remand, overrule, abrogate, distinguish, limit, criticize, follow, adopt, decline_to_follow, rehear, or unknown.
- `issue_id`: issue-specific scope.
- `source_version_id`: exact source version supporting the treatment.
- `recorded_at`: system-recorded timestamp.
- `review_status`: discovered, candidate, source-verified, legal-review-required, reviewed, or rejected.

Treatment must be scoped to the issue and portion actually addressed. For example, reversal of one holding does not automatically erase every proposition in the opinion. A later citation or mention is not necessarily positive treatment.

## 3. Authority assessment integration

Use the existing `AuthorityAssessment` as the governed assessment layer. A court-decision assessment must reference:
- the exact `SourceVersion` / `OpinionVersion` being assessed;
- the relevant court and jurisdiction;
- one or more explicit `LegalIssue` identifiers;
- the applicable procedural posture;
- the defined binding or persuasive scope;
- the review status, reviewer role, timestamp, and rationale when reviewed.

Keep these dimensions separate:
- source authenticity and publication status;
- whether the decision or opinion is precedential;
- the court/jurisdiction/issue scope in which it may bind;
- persuasive weight, if separately assessed;
- reliance treatment;
- subsequent treatment and current status.

No global numeric court hierarchy may substitute for these fields. Do not infer reliance treatment from precedential status. Unknown remains unknown until qualified review.

## 4. Temporal and immutability rules

1. Preserve decision date, publication date, effective/legal applicability dates where relevant, retrieval time, and system-recorded time as distinct facts.
2. Use valid time and recorded/system time for assessments and treatment events.
3. Corrected opinions, revised assessments, and newly discovered subsequent treatment create new records; never overwrite historical records.
4. Supersession must preserve the prior record and identify the replacement.
5. A replacement assessment must preserve the target source version and issue/jurisdiction scope unless an explicit correction record explains the changed scope.
6. Historical queries must be able to answer both “what was known then?” and “what do we currently know about this decision?”
7. A source URL, citation, successful retrieval, or citation count does not prove precedential force, current validity, or legal applicability.

## 5. Relationships and cardinality

- Court 1-to-many Docket.
- Jurisdiction 1-to-many Court and may have descriptive parent-child relationships.
- Docket 1-to-many CourtDecision.
- CourtDecision 1-to-many OpinionVersion.
- OpinionVersion references one exact SourceVersion.
- CourtDecision 1-to-many Holding.
- Holding references one or more LegalIssue records only through explicit scoped relations.
- CourtDecision 1-to-many ProceduralPosture snapshots.
- Docket/decision may participate in multiple AppealPath relationships.
- CourtDecision/Holding 1-to-many SubsequentTreatment events.
- CourtDecision/OpinionVersion may have multiple AuthorityAssessment records over time.

Do not encode the whole precedent system as one simple edge such as `COURT_RANK > BINDS`. Binding effect is a scoped legal assessment, not a deterministic consequence of court hierarchy alone.

## 6. Safety and governance invariants

1. LLMs may suggest candidate decision metadata, issue labels, holdings, pinpoints, and treatment events; they cannot approve legal classifications.
2. Every extracted holding and treatment must cite an exact opinion/source version and pinpoint where available.
3. Distinguish majority, plurality, concurrence, dissent, procedural disposition, dicta, and unknown.
4. No automatic promotion from cited/followed/cited-by counts to precedential status or reliance treatment.
5. No automatic assumption that an appeal, remand, or later citation reverses or invalidates the entire earlier decision.
6. Jurisdiction, issue, posture, and treatment scope are mandatory before a binding-scope claim can be reviewed.
7. Unreviewed and conflicting classifications remain explicit and visible.
8. Legal conclusions and taxpayer-specific application require qualified human review.
9. Keep public case-law metadata separate from private taxpayer evidence and agent telemetry.
10. Synthetic/public metadata only in repository fixtures, CI, demos, and Foundry exports.

## 7. Compatibility and implementation sequence

This is an additive domain extension:
1. Keep `SourceArtifact`, `SourceVersion`, and `AuthorityAssessment` contracts intact.
2. Introduce court/jurisdiction/docket/decision/opinion/issue/holding/posture/appeal/treatment records in a separate module.
3. Add schema and invariant tests before seeding any real decisions.
4. Preserve OKF bundle v0.3 read compatibility. If these entities are exported, introduce a separately versioned bundle contract rather than silently changing v0.3.
5. Keep the existing `Provenance` serialization unchanged.
6. Do not change tax calculations, tax-year coverage, or the private reconciliation workflow in this slice.
7. Do not seed legal classifications until each record is verified against primary public sources and reviewed by a qualified person.

## 8. Acceptance criteria for the implementation PR

- Typed immutable identifiers and controlled vocabularies exist for the entities above.
- Decision identity is distinct from docket identity and opinion publication/version identity.
- Holding records preserve issue, opinion version, holding type, and pinpoint provenance.
- Procedural posture is explicit and time-aware.
- Appeal paths and subsequent treatment are separate relationships/events.
- Treatment events identify the exact source version and the decision/holding/issue they affect.
- Binding scope cannot be inferred from court name, court level, appeal path, or citation count alone.
- Historical records remain queryable after corrections and supersession.
- Tests cover majority vs dissent, dicta vs holding, corrected opinion versions, issue-scoped treatment, appeal without assumed reversal, partial reversal/limitation, unknown classifications, temporal ordering, and exact source-version references.
- Existing source registry tests and all current tax calculation tests remain green.
- OKF v0.3 read compatibility is preserved.
- CI and synthetic export contain no taxpayer data or private source material.

## 9. Explicit non-goals

- No automated legal research opinion or taxpayer-specific conclusion.
- No comprehensive ingestion of U.S. federal or state case law.
- No universal numeric ranking of courts or decisions.
- No automated rule activation, return preparation approval, or filing.
- No graph database selection or deployment.
- No paid infrastructure, tenant deployment, or external demo changes.

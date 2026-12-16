# DragData — Foundry action governance contract

**Status:** offline policy contract only. These are requirements for the target Foundry enrollment; no action permissions, groups, submission criteria or markings have been configured or tested in Foundry.

## 1. Security boundary

The existing manifest defines four role intents:

| Role intent | Intended capability |
|---|---|
| `dragdata-viewer` | Read the approved synthetic graph and run read-only exploration functions |
| `dragdata-preparer` | Attach synthetic evidence, flag evidence as missing and run synthetic calculations |
| `dragdata-rule-editor` | Append candidate rule versions |
| `dragdata-rule-approver` | Approve candidate rule versions after source review |

These strings are not Foundry groups and do not grant permissions. The tenant owner must create the groups, assign users, configure object and action access, and prove the resulting behavior with test identities.

**Separation of duties:** no identity may hold both `dragdata-rule-editor` and `dragdata-rule-approver`. A user must not approve a candidate they created, even if group membership has been configured incorrectly. The action must independently compare the authenticated actor with the candidate's recorded creator.

## 2. Action-by-action policy

| Action | Target / operation | Role intent | Required policy |
|---|---|---|---|
| `recordRuleVersion` | Create immutable `RuleVersion` | `dragdata-rule-editor` | Create only with `verification_status=candidate`; require an IRS HTTPS source, publication date and valid interval; preserve the previous version and record the actor |
| `approveCandidateMapping` | Create a verified copy of a candidate `RuleVersion` | `dragdata-rule-approver` | Candidate must still be in candidate state; require an IRS source and reviewer note; reject self-approval; append a new version and supersede the candidate rather than editing it |
| `attachEvidence` | Create `EVIDENCED_BY` link from `Evidence` to `SourceDocument` | `dragdata-preparer` | Case must be synthetic-only; evidence must belong to that case; source document must be synthetic or IRS-public and contain no real taxpayer identifiers or values |
| `markEvidenceMissing` | Execute a new blocked calculation run | `dragdata-preparer` | Case must be synthetic-only; evidence must belong to the case; reason is required and recorded in the audit trail; create new run objects, never mutate an earlier run |
| `runCalculations` | Execute deterministic calculation service and append run objects | `dragdata-preparer` | Case must be synthetic-only; optional `as_of` must be timezone-aware; use deterministic inputs and idempotent request handling; never overwrite prior run results |

No delete action is in scope. No action may use a user-supplied actor identifier to decide whether a user is authorised; the actor must come from the authenticated Foundry execution context.

## 3. Important adapter gaps to resolve before tenant configuration

The manifest is a contract, not an implementation. The following translations must be explicit in the native action or function layer:

1. **Object references to engine identifiers.** `runCase` currently takes a case identifier and optional evidence identifiers. The action adapter must resolve the selected `TaxCase` and `Evidence` references to their stable logical identifiers and reject mismatched or superseded versions.
2. **Missing-evidence reason.** The `markEvidenceMissing` action carries a required `reason`, while the current `runCase` signature does not. Preserve the reason in a new auditable event or extend the run request schema; do not silently discard it.
3. **Evidence-to-case relationship.** Before attaching or dropping an Evidence object, verify that it belongs to the selected case. Do not rely on a frontend filter alone.
4. **Creator identity.** Record the authenticated actor on candidate rule versions in a tenant-managed, non-user-editable field. Use that value for self-approval checks.
5. **Append-only lifecycle.** Approval creates a new verified version with lineage to the candidate; the candidate is marked superseded. Neither operation overwrites the candidate's original formula, citation or creator.
6. **Idempotency.** A retry of the same calculation request must not create duplicate runs. Derive or require a request idempotency key and persist the request-to-run association.

## 4. Tenant acceptance tests

Run these with separate test users or groups and only synthetic fixtures:

| Test | Expected outcome |
|---|---|
| Viewer reads a permitted case and lineage | Allowed |
| Viewer submits any of the five actions | Denied |
| Preparer attaches a synthetic evidence item to its own synthetic case | Allowed |
| Preparer attaches evidence from a different case | Denied |
| Preparer attaches a source document marked as containing taxpayer data | Denied |
| Preparer flags an evidence item missing with a reason | New blocked run created; reason is retained in audit data |
| Preparer runs the same idempotent calculation request twice | Same request resolves to one run; no duplicate run is created |
| Rule editor creates a rule candidate with an IRS HTTPS citation | Allowed; status is candidate |
| Rule editor attempts to create an already verified rule | Denied |
| Rule approver approves another editor's valid candidate | New verified version created; candidate preserved and superseded |
| Rule approver attempts self-approval | Denied |
| User with both editor and approver groups attempts approval | Denied and access configuration corrected |
| User without the required role calls an action directly, outside Workshop | Denied by the action itself |

Capture the user/group, action API name, result, audit event and tenant build for every test. A hidden or disabled Workshop button is not evidence of backend authorisation.

## 5. Foundry configuration boundary

- Configure action-type permissions for the intended groups.
- Configure submission criteria on the action type for synthetic-only cases, candidate status, valid IRS source URLs and required parameters.
- Enforce separation of duties using authenticated identity and server-side state.
- Configure object/property markings and read restrictions independently of action permissions.
- Test action behavior directly, not only through Workshop.
- Treat read/write authorizations as optional additional controls only if the target enrollment supports that beta capability. Do not make the baseline design depend on it.

## Official Palantir references

- [Action type permissions](https://www.palantir.com/docs/foundry/action-types/permissions)
- [Action submission criteria](https://www.palantir.com/docs/foundry/action-types/submission-criteria)
- [Workshop action usage](https://www.palantir.com/docs/foundry/workshop/actions-use)
- [Workshop permissions](https://www.palantir.com/docs/foundry/workshop/concepts-permissions)

Passing this policy test set would validate the synthetic workflow's configured access behavior. It would not approve real taxpayer data or establish tax correctness.

# DragData — Workshop reviewer application acceptance

**Status:** view inventory and test contract only. No Workshop application or tenant permissions have been deployed.

## 1. Permission model

Workshop module access is separate from access to the Ontology objects, actions and functions used inside the module. A user's ability to open or edit a module does not grant access to the underlying data or actions.

Use the following baseline:
- `dragdata-viewer`: Viewer role on the module; read-only access to permitted objects and read-only functions.
- `dragdata-preparer`: Viewer role on the module plus the specific preparation actions they are authorised to apply.
- `dragdata-rule-editor`: Viewer role on the module plus `recordRuleVersion`.
- `dragdata-rule-approver`: Viewer role on the module plus `approveCandidateMapping`.
- A small named set of application maintainers: Editor role on the module; this is a design/edit permission, not a data permission.

Do not grant the Workshop Editor role to all reviewers. Do not rely on hiding widgets or buttons to enforce access. Check module role, object access, action permissions and function permissions independently using Workshop's Check access panel.

Read-time row/column controls filter what a user can view, but they do not automatically protect widget exports, action writes or downstream functions. Pair access controls with the appropriate markings/classification controls for the full data flow. The synthetic-only rule must also be enforced by action/function logic.

## 2. Twelve-view acceptance matrix

Every view is synthetic-only and must show the case classification. The view inventory follows `workshopApp.views` in `src/dragdata/foundry/ontology.json`.

| # | View | Required Ontology resources | Intended capability | Acceptance evidence |
|---:|---|---|---|---|
| 1 | Case overview (synthetic) | `TaxCase`, `TaxYear`, `CalculationRun` | View case scope, filing year, status and synthetic classification | Viewer opens a known synthetic case; non-synthetic case is not visible or is blocked by policy |
| 2 | Document inventory | `SourceDocument`, `TaxDocumentType`, `Evidence`; `EVIDENCED_BY` | Inspect synthetic/public document and evidence inventory | Source, document type and evidence relationships resolve; no private document locator or taxpayer values appear |
| 3 | Field lineage graph (Vertex) | `TaxForm`, `TaxField`, `OutputField`, `DependencyBinding`; relevant concrete links | Explore the time-aware graph visually | Each displayed relationship opens the correct backing metadata and exact endpoint versions |
| 4 | Upstream/downstream trace | `Calculation`, `OutputField`, `Evidence`, `RuleVersion`; `lineage` | Follow lineage from a field to downstream calculated outputs and their sources | Results match the reference API for the same year and as-of instant; paths show blocked dependencies |
| 5 | Year-over-year compare | `TaxYear`, `TaxField`, `OutputField`, `RuleVersion`; `compareYears` | Compare 2024 vs 2025 concepts, rules and form layouts | Added/removed/changed/unchanged results match the reference API; no comparison uses tax year as a substitute for temporal validity |
| 6 | Rule and RuleVersion register | `TaxRule`, `RuleVersion`, `RuleParameter`; `recordRuleVersion`, `approveCandidateMapping` | Review IRS source, effective interval and candidate/approved version history | Editor can append a candidate; approver can approve another user's candidate; self-approval and wrong-role submissions fail |
| 7 | Calculation runs + blocked chain | `Calculation`, `CalculationRun`, `Dependency`, `DependencyBinding`, `OutputField`; `runCalculations` | Inspect deterministic run status, reproducibility and blocking chain | READY run matches reference result; missing dependency yields BLOCKED and identifies root cause; previous runs remain immutable |
| 8 | Missing-evidence queue | `TaxCase`, `Evidence`, `CalculationRun`; `markEvidenceMissing` | Simulate missing synthetic evidence and inspect impact | Preparer can mark a case evidence item missing with a required reason; run is blocked, reason is auditable, prior run is unchanged |
| 9 | Reconciliation results | `ReconciliationResult` | View status-only synthetic reconciliation examples | Rows remain `NOT_RUN`/not evaluated until a synthetic test is executed; no private broker values or document contents are exposed |
| 10 | Printed-line resolver | `TaxForm`, `OutputField`; `resolvePrintedLine` | Resolve year-specific printed form lines to stable semantic fields | Form 1040 line 11 (2024) and line 11a (2025) resolve to the same intended logical field; superseded versions are excluded |
| 11 | Provenance / IRS source panel | `SourceDocument`, `TaxRule`, `RuleVersion`, `DependencyBinding` | Inspect source URL, publication precision, verification status and confidence | Each claim shows its authoritative reference and version; missing provenance is visibly flagged |
| 12 | As-of (system time) time travel | temporal fields across node and relationship objects | Compare what was valid for a tax period with what DragData had recorded at a chosen system time | Earlier as-of queries reproduce the earlier graph state; an unknown required dependency blocks instead of becoming zero |

## 3. Cross-view reviewer journey

Use one versioned synthetic fixture and record the exact tenant build and as-of time.

1. Open a case and confirm `SYNTHETIC_ONLY`.
2. Open the document inventory and select a W-2-like synthetic document.
3. Traverse from W-2 Box 1 to the calculation and Form 1040 output.
4. Follow upstream and downstream lineage and open the relevant IRS rule/source reference.
5. Compare tax years 2024 and 2025 and resolve the relevant printed line in each year.
6. Open the calculation run and inspect its reproducibility hash and dependency chain.
7. Run the missing-evidence simulation with a reason and confirm that the new run is BLOCKED.
8. Confirm that the previous READY run remains unchanged.
9. Sign in as a viewer and verify that all read-only steps work but each action submission is denied.
10. Sign in as a rule editor and create a candidate; sign in as a different approver and approve it.
11. Attempt self-approval and wrong-role actions directly; both must fail.
12. Select an earlier system-time as-of instant and confirm the expected earlier graph snapshot.

## 4. Accessibility and operational checks

- Keyboard-only navigation through filters, tables, graph controls, forms and action confirmation dialogs.
- Visible focus indicator and meaningful accessible names on every interactive element.
- 200% zoom without clipped controls or unreachable content.
- Screen-reader review of table headers, status labels, graph node/edge summaries and validation messages.
- Test in supported desktop browsers and real mobile devices, not only responsive emulation.
- Test loading, empty, missing-evidence, forbidden, expired-session, timeout and service-error states.
- Confirm that exports, screenshots and downloaded files contain only synthetic/IRS-public information.
- Verify the module's audit trail, action outcomes and role-based access with separate test identities.

## 5. Evidence to capture

For each of the 12 views, record:
- tenant and Project identifier;
- Workshop module RID/version;
- object types, links, actions and functions used;
- test identity and group membership;
- pass/fail outcome and timestamp;
- screenshot or sanitized recording;
- reference API response and comparison result where applicable;
- any limitation or denied capability.

## Official Palantir references

- [Workshop overview](https://www.palantir.com/docs/foundry/workshop/overview)
- [Workshop permissions](https://www.palantir.com/docs/foundry/workshop/concepts-permissions)
- [Use actions in Workshop](https://www.palantir.com/docs/foundry/workshop/actions-use)

A passed synthetic Workshop journey is not tax-professional approval or permission to use real taxpayer data.

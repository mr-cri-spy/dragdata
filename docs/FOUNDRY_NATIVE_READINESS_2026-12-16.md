# DragData — Palantir Foundry native integration readiness

**Assessment date:** 2026-12-16  
**Status:** offline adapter and reproducible synthetic export implemented; no authorised Foundry enrollment is available to this project. The implementation plan and typed relationship projections are ready for tenant validation, but no native Ontology, OSDK, actions or Workshop app have been deployed.

## Executive decision

DragData now has an offline Foundry adapter foundation: 17 local object types (16 tax-domain types plus the internal `DependencyBinding` intermediary), 10 logical link types expanded into 34 concrete endpoint-type pairs, 5 action specifications, 4 function contracts, 12 proposed Workshop views, generated synthetic CSV datasets and a fail-closed preflight. The current export contains 835 resolved relationship bindings and 34 pair-specific validation projections. The export is synthetic / IRS-public only.

That is **not yet a native Foundry deployment**. The current `src/dragdata/foundry/ontology.json` remains a DragData integration manifest, not a Foundry Ontology-as-code project, SuperRepo or deployed Ontology. The offline plan expands its shorthand into 34 concrete endpoint-type pairs and declares type-specific FK properties plus the source/target many-to-one side-link proposals around `DependencyBinding`. These are local build candidates, not tenant-created link types. The action roles and submission criteria remain specification text; they have not been configured or exercised as Foundry permissions.

The recommended target is:

1. Keep the Python tax graph and deterministic calculation engine as the vendor-neutral source of tax calculation behaviour.
2. Keep the current manifest as the canonical DragData-to-platform contract. The offline adapter now emits a deterministic native integration plan, typed intermediary FKs, side-link proposals and pair-specific validation projections. A Foundry-native Ontology-as-code / SuperRepo generator and actual deployment still require the target tenant and supported Foundry toolchain.
3. Represent metadata-bearing temporal relationships with Foundry object-backed links where the tenant configuration supports the intended pattern.
4. Use Foundry's Object Data Layer and Workshop for governed exploration and review workflows; use OSDK/OAuth for an external or embedded application boundary.
5. Prove the integration in a dedicated **synthetic-only development enrollment** before describing it as Foundry-ready.

## 1. Verified baseline in DragData

| Asset | Current state | What the state means |
|---|---|---|
| Object types | 17 in `ontology.json` | 16 tax-domain types plus internal `DependencyBinding`; local schema only, not deployed object types |
| Link types | 10 logical types; 34 concrete endpoint-type pairs in `native_ontology_plan.json` | Local deterministic expansion; no native Foundry link types have been created |
| Actions | 5 in the manifest | Typed parameters, logical roles and textual submission criteria; not tenant permission configuration |
| Functions | 4 contracts | Function signatures; no Foundry function deployment or OSDK binding has been generated in a tenant |
| Workshop | 12 proposed views | View inventory only; no Workshop application has been built or accepted |
| Datasets | 17 object datasets including 835-row `objects_DependencyBinding.csv`; `links.csv` (835 rows); `calculation_runs_synthetic.csv`; 34 pair-specific validation projection CSVs; `native_ontology_plan.json` and `ontology.json` | Reproducible synthetic export; projection files are validation extracts, not extra Ontology object types or proof of Foundry indexing |
| Preflight | `READY_FOR_REVIEW` with zero local errors/warnings in the recorded release checks | Validates local export shape only; it does not call Foundry |
| Data boundary | Synthetic and IRS-public only | Private PDFs and taxpayer values remain local and must not be uploaded |

Useful existing files:
- `src/dragdata/foundry/ontology.json`
- `src/dragdata/foundry_export.py`
- `src/dragdata/foundry_preflight.py`
- `foundry/datasets/`
- `docs/FOUNDRY_ARCHITECTURE.md`
- `docs/OKF_BUNDLE_V0.3.md`
- `docs/PRODUCTION_READINESS_DESIGN.md`

## 2. Important corrections from Palantir's current documentation

### 2.1 Use Ontology-as-code / SuperRepo as the code-first delivery target

Palantir documents SuperRepo as a pro-code development model. Ontology-as-code definitions are authored in TypeScript and materialized into real Ontology entities when a product is deployed to an enrollment. SuperRepo can generate OSDK bindings from those definitions, and its preview mode runs a local approximation of Ontology behaviour. A local preview is useful, but it is not a substitute for testing against the actual enrollment.

**DragData implication:** do not represent the current JSON manifest as if it were a native Foundry import. Keep it as the vendor-neutral source contract, then implement a versioned generator/adapter that produces the native Ontology-as-code component and the associated SuperRepo structure after a tenant/toolchain is available. If a UI-first pilot is chosen, create/import the Ontology in Ontology Manager first and then import the resulting entities into a SuperRepo. Commit generated import metadata/lock files as required by the selected Foundry workflow.

Reference: https://www.palantir.com/docs/foundry/superrepo/core-concepts

### 2.2 Model temporal/provenance-rich arcs as object-backed links

Palantir supports object-backed link types. The backing object can carry relationship metadata; creating one requires the endpoint object types, a backing object type, and the required many-to-one side links from each endpoint to the backing object.

**Offline implementation completed:**
- `DependencyBinding` is declared as an internal intermediary object with one immutable row per resolved arc-version/source-version/target-version binding (835 rows in the current synthetic export).
- Its primary key is `version_id`, derived from the stable relationship-binding ID.
- The manifest declares type-specific source and target FK properties on `DependencyBinding` (24 properties across the endpoint types in the current model). Each binding row populates only the source and target FK property for its concrete endpoint types.
- The native plan proposes 16 source-side and 8 target-side many-to-one side links, all targeting `DependencyBinding` and using the endpoint `version_id` as the primary key.
- The 34 files under `foundry/datasets/native_link_backings/` are pair-specific validation projections containing the correct typed FK columns. They are supplementary extracts, not 34 distinct Foundry backing object types and not the backing object dataset.
- `objects_DependencyBinding.csv` is the single backing object dataset. `links.csv` remains the generic endpoint-resolved graph export and a cross-check.

The preflight verifies binding identity, endpoint object ownership, typed FK consistency, time/provenance and projection membership. This is offline validation only. The proposed side links and object-backed link definitions must still be configured and tested in the actual Foundry enrollment, including cardinality and whether the chosen dataset/view arrangement is accepted by that enrollment.

Do not say that Foundry has no support for relationship metadata. Its documented object-backed link model is the intended native pattern for DragData's temporal and provenance-bearing edges.

References:
- https://www.palantir.com/docs/foundry/object-link-types/create-link-type
- https://www.palantir.com/docs/foundry/object-link-types

### 2.3 Expand shorthand link endpoints into concrete type pairs

**Offline implementation completed:** `concrete_link_pairs()` deterministically expands the 10 logical manifest link types into 34 concrete source/target object-type pairs. No union or wildcard remains in the generated pair declarations. Each pair has a stable API-name proposal, cardinality, backing-object mapping, typed source/target FK names, endpoint primary keys and source/target side-link API-name proposals.

The generated plan is checked against the manifest by preflight. The 34 projection CSVs are filtered by logical link type and concrete source/target object type and are compared with the corresponding `links.csv` rows. This does not create Foundry link types; the concrete definitions and side-link proposals still need to be implemented using the selected enrollment's supported Ontology workflow. Interfaces may be evaluated later, but the first tenant pilot should validate explicit endpoint types.

References:
- https://www.palantir.com/docs/foundry/object-link-types/create-link-type
- https://www.palantir.com/docs/foundry/interfaces/interface-overview

### 2.4 Translate action intent into real Foundry governance

The current manifest's `requiredRole` and `submissionCriteria` are useful design inputs, not active Foundry permissions. Foundry action permissions determine who can view, edit and apply an action. Submission criteria can evaluate current-user attributes/group membership and action parameters. Palantir documents read/write authorizations as a beta feature that may not be available in every enrollment; where available, they can further constrain marked data an action can read or create. They must be treated as an additional control, not a baseline dependency.

**Required adapter change:**
- map DragData roles (`viewer`, `preparer`, `rule-editor`, `rule-approver`) to actual Foundry groups or equivalent tenant-managed identities;
- configure separate action permissions and submission criteria for each action;
- enforce separation of duties using the tenant's real user identity, not a client-supplied username or free-text note;
- preserve candidate → reviewed/approved append-only rule-version semantics;
- keep calculation runs immutable and write new run objects rather than mutating prior results;
- configure applicable action permissions, marking/classification policies and data access controls; evaluate read/write authorizations as an additional beta control only if enabled in the target enrollment;
- verify that preparers cannot approve their own rule changes and that no action permits real taxpayer data in the pilot.

Foundry read-time controls do not automatically secure arbitrary downstream handling of data returned to an external application. Any OSDK application must preserve markings/classification and prevent returned data from being copied into an ungoverned store or log.

References:
- https://www.palantir.com/docs/foundry/action-types/permissions
- https://www.palantir.com/docs/foundry/action-types/submission-criteria
- https://www.palantir.com/docs/foundry/action-types/read-write-authorizations

### 2.5 Add a tenant-scoped OSDK application boundary

Palantir's OSDK is generated from a selected subset of a tenant's Ontology. Developer Console configures the custom application, OAuth client and resource restrictions. OSDK provides typed access to selected object types, actions and functions.

**Required adapter change:**
- create a dedicated Developer Console application only after the development enrollment exists;
- restrict it to the DragData object types, actions and functions it actually needs;
- use the supported OAuth flow and managed service/user identity for the external calculation service;
- keep the deterministic Python engine as the one calculation implementation;
- define request/response schemas and idempotency/replay behaviour for `runCase`;
- keep secrets out of the repository and datasets;
- test user-level and service-user access separately.

No OSDK package or generated bindings can be truthfully finalized before the target tenant and its actual Ontology resource API names are known.

References:
- https://www.palantir.com/docs/foundry/ontology-sdk
- https://www.palantir.com/docs/foundry/developer-console/overview
- https://www.palantir.com/docs/foundry/developer-console/application-restrictions

### 2.6 Build the Workshop app on actual Ontology objects and actions

Workshop reads from the Object Data Layer and uses Actions for writeback and Functions for business logic. The 12 views listed in the current manifest are a useful application plan, but they are not a built Workshop app.

The first Workshop increment should include:
1. Synthetic case overview and data classification.
2. Document and evidence inventory.
3. Temporal graph / dependency view.
4. Upstream and downstream lineage.
5. 2024-versus-2025 comparison.
6. Rule and source register.
7. Calculation runs and blocked dependencies.
8. Missing-evidence workflow.
9. Reconciliation status (synthetic examples only).
10. Printed-line resolver.
11. Provenance and IRS citation panel.
12. Valid-time / system-time as-of exploration.

For the pilot, every action must be synthetic-only. Confirm that each Workshop module can only see the object sets, actions and functions intended for that role.

Reference: https://www.palantir.com/docs/foundry/workshop/overview

## 3. Target integration architecture

```text
DragData domain contract + Python temporal graph
                  |
        Foundry adapter / compiler
          |          |           |
     object types  concrete    action/security
     + properties  link pairs  mapping
          |          |           |
    Ontology-as-code / SuperRepo (tenant version)
                  |
      Foundry Project + Pipeline Builder
       raw CSV -> clean/typed datasets
                  |
        Foundry Ontology / Object Data Layer
                  |
      Workshop <-> Actions / Functions
                  |
          OSDK / OAuth boundary
                  |
      DragData Python calculation service
                  |
        append-only CalculationRun result
```

The Foundry layer should orchestrate governed data access, operational review and user experience. It should not fork or reimplement tax formulas in a second codebase. The deterministic Python engine remains the single source of executable calculation behaviour until an explicit architecture decision changes that boundary.

## 4. Offline engineering work that can be completed without a tenant

| Priority | Work item | Current state | Acceptance evidence / remaining work |
|---|---|---|---|
| P0 | Expand manifest link endpoints | **Implemented** | 10 logical link types expand deterministically to 34 concrete endpoint-type pairs; no union/wildcard remains in the plan |
| P0 | Add relationship intermediary and typed FKs | **Implemented** | 835 `DependencyBinding` rows; immutable primary keys; 24 typed endpoint FK properties; time/provenance retained |
| P0 | Add object-backed side-link proposal | **Implemented offline** | Plan declares 16 source-side and 8 target-side many-to-one side-link proposals; tenant configuration and validation remain |
| P0 | Extend local preflight | **Implemented** | Checks typed FK property declarations/values, exact endpoint versions, object ownership, pair expansion, projection membership and required keys |
| P1 | Ontology-as-code / SuperRepo generation | **Bootstrap workflow specified; native source generation remains tenant-dependent** | Import the actual dataset-backed object types into a SuperRepo, then generate/compile the native TypeScript links against those imported resources. No tenant-generated imports or deployable SuperRepo is claimed |
| P1 | Action security mapping | **Offline policy contract completed** | Action-by-action role, guard, SoD and negative-test requirements are documented. Actual groups, permissions, submission criteria and runtime tests require a tenant |
| P1 | OSDK integration | **Offline application contract completed** | Restricted client/server split, resource/operation restrictions, request/response, idempotency, retry and audit requirements are documented. Developer Console application, OAuth and generated bindings require a tenant |
| P1 | Workshop acceptance | **12-view acceptance contract completed; not deployed** | View-by-view resource, role, workflow, accessibility and evidence requirements are documented. Actual Workshop screens, access controls and action flows require a tenant |
| P2 | Versioned deployment and rollback | **Evidence-record template completed** | Blank machine-readable deployment record and rollback fields are checked in. Transaction IDs, approver, rollback rehearsal and tenant evidence still require a tenant |

The exporter and preflight are covered by CI. The latest implementation PR was merged after its four-job quality workflow passed. This is evidence of local code quality and generated-artifact consistency, not Foundry tenant compatibility.

## 5. Tenant-dependent work

These activities require an authorised Foundry enrollment and a project-level permission grant. Do not buy a subscription or incur cost without owner approval.

1. Provision a dedicated development project and confirm Project Editor, Ontology Manager, Workshop and Developer Console access.
2. Import or deploy the generated Ontology-as-code component using the supported Foundry workflow.
3. Upload the synthetic CSV files and build raw/clean datasets in Pipeline Builder.
4. Configure object types, properties, primary/title keys, cardinalities, ordinary links and object-backed links.
5. Confirm Foundry indexing, property types, primary-key uniqueness and exact version-key relationships.
6. Generate an OSDK for the selected Ontology resources and configure OAuth/resource restrictions.
7. Configure action permissions, user/group submission criteria and markings. Configure read/write authorizations only if that optional beta feature is enabled in the target enrollment.
8. Build the Workshop views and exercise every read/write workflow.
9. Test rollback and repeat deployment in the same enrollment.
10. Record screenshots, object/link counts, build IDs, action audit events, access tests and any tenant-specific limitations.

## 6. Foundry acceptance tests

A Foundry pilot is accepted only when all of the following pass on the same identified tenant/build:

- All expected object types index with the intended primary/title keys and property types.
- Every link resolves to the intended source and target object versions; no dangling or silently dropped endpoints.
- Relationship metadata is visible through the selected object-backed link configuration.
- Valid-time and system-time filters produce the same selected node/arc versions as the Python reference snapshot for agreed 2024/2025 fixtures.
- A correction creates a new version and preserves the old relationship/assertion; historical as-of queries reproduce the expected earlier state.
- Missing synthetic evidence blocks dependent outputs; it never becomes numeric zero.
- Action submission fails for the wrong role, a self-approval attempt, an invalid source URL, an unapproved rule status or a non-synthetic case.
- OSDK reads and writes are limited to the approved ontology resources and the intended user/service identities.
- Workshop users can complete the agreed 12-view reviewer journey; unauthorized roles cannot see or apply restricted actions.
- Repeated deploy and rollback leave a known, inspectable ontology and dataset state.

## 7. What we must not claim yet

Until the tenant-dependent tests pass, do not claim:
- DragData is deployed in Palantir Foundry;
- the current JSON manifest is directly deployable as a native Foundry Ontology;
- the 12 Workshop views exist;
- the action role strings enforce Foundry permissions;
- the OSDK integration or OAuth client exists;
- the object-backed temporal relationship pattern has been exercised in a tenant;
- the local preflight is equivalent to Foundry indexing or access-control validation;
- production taxpayer data is approved for Foundry.

**Current truthful status:** the offline temporal relationship adapter, exact-version dependency bindings, concrete link expansion, pair-specific validation projections, action governance contract, OSDK application contract, 12-view Workshop acceptance matrix, SuperRepo bootstrap sequence and deployment evidence template are implemented or documented. The actual Ontology-as-code source must be compiled against the types imported from the target enrollment; no Foundry tenant, deployed Ontology, OSDK, configured actions or Workshop module exists yet. The next milestone is an authorised synthetic-only tenant pilot.

## 8. Palantir documentation reviewed

Reviewed on 2026-12-16:
- SuperRepo / Ontology-as-code: https://www.palantir.com/docs/foundry/superrepo/core-concepts
- SuperRepo overview and programmatic deployment: https://www.palantir.com/docs/foundry/superrepo/overview
- Link types and object-backed links: https://www.palantir.com/docs/foundry/object-link-types/create-link-type
- Ontology SDK: https://www.palantir.com/docs/foundry/ontology-sdk
- Developer Console: https://www.palantir.com/docs/foundry/developer-console/overview
- Application restrictions: https://www.palantir.com/docs/foundry/developer-console/application-restrictions
- Action permissions: https://www.palantir.com/docs/foundry/action-types/permissions
- Action submission criteria: https://www.palantir.com/docs/foundry/action-types/submission-criteria
- Workshop: https://www.palantir.com/docs/foundry/workshop/overview
- Workshop permissions: https://www.palantir.com/docs/foundry/workshop/concepts-permissions
- Developer Console permissions: https://www.palantir.com/docs/foundry/developer-console/permissions
- OSDK Maker intermediary links: https://github.com/palantir/osdk-ts/tree/main/packages/maker
- Pipeline Builder datasets: https://www.palantir.com/docs/foundry/pipeline-builder/datasets-add

# DragData — OSDK and OAuth application contract

**Status:** design contract only. No Developer Console application, OAuth client, service user, generated OSDK or tenant resource restriction has been created.

## 1. Application boundary

Keep the deterministic Python calculation engine as the single implementation of tax calculation behavior. Foundry is the governed graph, relationship, review and application layer. A Foundry-backed UI must not reimplement tax formulas in TypeScript.

Use separate trust boundaries:

| Client | Intended use | Permission model | OAuth flow |
|---|---|---|---|
| Reviewer web application | Read cases, evidence inventory, lineage, rules and calculation runs; submit only the user-approved action workflows | User permissions | Authorization code grant |
| Optional backend integration | Server-to-server calculation orchestration or narrowly scoped write operations, only if required by the chosen deployment | Application permissions via a dedicated service user | Client credentials grant |

A client-facing application must use user permissions and authorization code flow. Never ship a client secret in the browser, desktop bundle or mobile application. The backend client is a separate application identity and must not be used as a shortcut around the reviewer's permissions.

## 2. Least-privilege resource and operation plan

Create a restricted Developer Console application. Restrict both the resources it may access and the operation scopes it may request. Effective access is bounded by the intersection of user/service-user permissions, Developer Console application restrictions and scopes requested at authorization time.

### Reviewer client — initial read-only profile

- Resources: only the object types and read-only functions required by the approved Workshop/OSDK reviewer journey.
- Initial objects: `TaxCase`, `TaxYear`, `SourceDocument`, `TaxDocumentType`, `TaxForm`, `TaxField`, `TaxConcept`, `TaxRule`, `RuleVersion`, `RuleParameter`, `Calculation`, `Dependency`, `Evidence`, `OutputField`, `ReconciliationResult`, `CalculationRun` and `DependencyBinding`, subject to the final view inventory.
- Functions: `lineage`, `compareYears`, `resolvePrintedLine`.
- Actions: none in the first read-only profile.
- Requested operation scope: `api:use-ontologies-read`, subject to the exact scopes shown by Developer Console for the generated SDK and tenant.
- Explicitly exclude unrestricted application access, dataset write access and any real taxpayer evidence.

### Optional backend client — only when a tenant workflow requires it

- Create a distinct Backend service application with a dedicated service user.
- Restrict it to the exact object types, actions and functions required for the service path. Do not expose broad access to all Ontology resources by default.
- Request read operations only where needed; add write operations only for the exact action workflow being implemented. For a restricted app, use the tenant's current `api:use-ontologies-read` and, only when required, `api:use-ontologies-write` scopes.
- Grant the service user only the corresponding Foundry resource and action permissions.
- Store the confidential client secret in a managed secret store, rotate it under the owner's policy and never commit it to Git, datasets, CI output, logs or this repository.
- Do not allow the backend service user to approve rule changes or bypass the two-person rule-review process.

The exact resource IDs, ontology RID, available scopes and any endpoint requirements are tenant-specific. Resolve them from the actual Developer Console and generated application SDK; do not hardcode guessed IDs or request broad scopes pre-emptively.

## 3. Request/response contract

The domain function signature in the current manifest includes:

```typescript
runCase(caseId: string, dropEvidence?: string[], asOf?: timestamp) -> CalculationRun[]
```


The first external service boundary should remain narrow and deterministic.

### Read operations

| Operation | Request | Response | Contract |
|---|---|---|---|
| Lineage | `logicalId`, `taxYear`, `direction`, optional timezone-aware `asOf` | Ordered paths with node/arc version identifiers and provenance references | Same result as the repository lineage API for the same catalog snapshot |
| Compare years | `logicalId`, at least two `years`, optional `asOf` | Typed arc and node differences | Preserve added, removed, rule-changed, layout-changed, unchanged and node-property-changed distinctions |
| Resolve printed line | `form`, `line`, `taxYear`, optional timezone-aware `asOf` | Matching active output-field version(s) | Superseded versions must not resolve |

### Calculation operation

If the backend client is introduced, its request must include:
- a stable case version or case identifier;
- an optional timezone-aware system-time `asOf`;
- an explicit set of evidence version identifiers to drop for the missing-evidence simulation;
- an idempotency key generated for the business request;
- an explicit `SYNTHETIC_ONLY` classification assertion that is independently checked server-side.

The response must include:
- a unique run identifier and reproducibility hash;
- calculation status (`READY` or `BLOCKED`);
- output identifiers and their exact versions;
- blocked dependency/evidence identifiers and a human-readable root cause;
- the source/rule versions used and the evaluation timestamps.

Never return a numeric zero where a required dependency is missing. Never treat a client-supplied classification flag as proof that a case is synthetic.

## 4. Reliability and operational controls

- **Idempotency:** repeated requests with the same idempotency key and same canonical payload return the original run result. Reusing the key with a different payload is rejected.
- **Timeouts:** define explicit connect, request and total execution timeouts. Return a typed timeout/error response; do not create a partial READY run.
- **Retries:** retry only transient transport/5xx failures with bounded exponential backoff and jitter. Do not automatically retry permission errors, invalid parameters, rule validation failures or blocked tax dependencies.
- **Audit:** log actor/client identity, request key, case version, selected as-of time, software/adapter version, result run ID and outcome. Exclude taxpayer values, private document contents, secrets and raw tokens.
- **Replay:** persist enough non-sensitive request metadata and reproducibility identifiers to identify a prior run. A replay creates a new run only when a new idempotency key explicitly represents a new execution.
- **Authorization:** user-facing reads use the current user's permissions. Backend service access must be independently granted and audited; do not forward or persist raw access tokens in application logs.
- **Data minimization:** return only the object properties required by the view. Use OSDK property selection and pagination rather than loading every property or all records into memory.
- **Version boundary:** record the ontology version, generated SDK version, adapter version and Python engine commit associated with each run.

## 5. Tenant acceptance checklist

- [ ] Create the reviewer application as Client-facing with User permissions and Authorization Code grant.
- [ ] Keep the application Restricted and whitelist only the required Ontology resources and API operations.
- [ ] Generate the OSDK for the exact selected Ontology subset.
- [ ] Verify that a viewer can read allowed resources but cannot apply actions.
- [ ] Verify that a preparer can invoke only the permitted preparation actions.
- [ ] Verify that no browser/mobile bundle contains a client secret.
- [ ] Where a backend client is approved, create a separate Backend service application and dedicated service user.
- [ ] Verify service-user access is limited to the approved objects/actions and cannot approve rule versions.
- [ ] Verify missing-evidence, timeout, idempotency and replay behavior against the Python reference service.
- [ ] Test expired tokens, revoked access, forbidden object resources, invalid as-of values and malformed parameters.
- [ ] Inspect application logs and traces for accidental tokens or sensitive taxpayer values.

## Official Palantir references

- [Developer Console application restrictions](https://www.palantir.com/docs/foundry/developer-console/application-restrictions)
- [Developer Console permissions](https://www.palantir.com/docs/foundry/developer-console/permissions)
- [Developer Console overview](https://www.palantir.com/docs/foundry/developer-console/overview)
- [Ontology SDK overview](https://www.palantir.com/docs/foundry/ontology-sdk)
- [TypeScript OSDK](https://www.palantir.com/docs/foundry/ontology-sdk/typescript-osdk)
- [TypeScript OSDK migration / client creation](https://www.palantir.com/docs/foundry/ontology-sdk/typescript-osdk-migration)

The operation scope examples in this document follow the current restricted-application `api:use-*` pattern. Confirm the exact operations required by the generated SDK and the target enrollment before enabling the application.

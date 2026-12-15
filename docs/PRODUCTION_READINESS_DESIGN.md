# Production-readiness design

**Status: design only. None of the controls in sections 2–13 is implemented or operational.** DragData today is a stateless, synthetic-data demonstrator. This document records the target design so the owner and a security reviewer can approve or change it before any real taxpayer evidence is processed. Section 1 lists what exists now.

## 1. What exists today

| Control | State | Where |
|---|---|---|
| Request-size limit (64 KiB default) | Implemented, tested | `request_limits.py` |
| Security headers; `no-store` on POST results | Implemented, tested | `http_security.py` |
| Per-client token-bucket rate limit (per process) | Implemented, tested | `http_security.py` |
| Optional shared API-key gate (SHA-256 digests) | Implemented, off by default; not user identity | `http_security.py` |
| Query strings removed from access logs; validation errors never echo values | Implemented, tested | `http_security.py`, `api.py` |
| Non-root container, health check, pip removed; CI runs it read-only with all capabilities dropped | Implemented, CI-verified | `Dockerfile`, CI `container` job |
| Dependency (PyPI, OSV) and image (Trivy) scans; gate on fixable HIGH/CRITICAL | Implemented, CI-verified | CI |
| Repository privacy scan, type checks, browser UI acceptance | In pull requests #73 and #76 | CI |
| Build commit reported by `/health`; PyMuPDF kept out of the image | In pull request #74 | `api.py`, `Dockerfile` |
| Persistence, identity, roles, tenancy, encryption at rest, audit log, retention, backup | **Not implemented** | — |

The application stores nothing: evidence registered through `/v2/calculate/evidence` lives for one request. The hosting platform keeps its own request logs.

## 2. Scope and assumptions

Target: a private, multi-tenant reviewer service in which preparers attach evidence to a case, the engine calculates supported lines, and reviewers approve mappings, rule versions and results. Jurisdiction, data categories and contractual obligations must be confirmed by legal and privacy review before this design is built (section 13).

## 3. Identity and authentication

- Human users sign in through OpenID Connect with the organisation's identity provider; MFA is required by the provider's policy. Sessions use short-lived tokens; the API validates issuer, audience, expiry and signature on every request.
- Services authenticate with workload identity (for example Workload Identity Federation, already used by the deploy workflow), not static keys.
- The shared API-key gate remains only for API-only, non-public demos. It is not identity and must not protect real data.

## 4. Authorization (roles and separation of duties)

| Role | Can | Cannot |
|---|---|---|
| Viewer | Read cases, lineage, results of assigned cases | Change anything |
| Preparer | Attach evidence, mark evidence not applicable, run calculations on assigned cases | Approve, change rules |
| Reviewer | Approve candidate mappings and results; record review decisions | Approve a case they prepared |
| Rule steward | Propose new rule versions with IRS citations | Activate a rule version without reviewer approval |
| Tenant administrator | Manage users and roles in their tenant | Read case evidence by default |
| Auditor | Read the audit log | Read evidence or change anything |

Every endpoint and action declares the role it needs; denial is the default. A preparer and the reviewer of the same case must be different people; the server enforces this, not the UI.

## 5. Tenant isolation

- Every stored record carries `tenant_id`, enforced in the data layer (for example PostgreSQL row-level security keyed on the authenticated tenant), not only in application filters.
- Each tenant has its own encryption key (section 6). There are no cross-tenant queries or exports.
- Tests: every endpoint called with another tenant's identifiers returns 404, and the audit log records the attempt.

## 6. Evidence storage and encryption

- Documents go to object storage with envelope encryption under a per-tenant key in a managed key service; metadata, hashes and extracted field values go to the database, encrypted at rest.
- Uploads are size- and type-limited and malware-scanned before processing. Versions are immutable; a correction is a new version (the bitemporal model already works this way).
- Document content and extracted values never appear in logs, metrics, traces, error reports, Foundry exports or public repositories.

## 7. Audit trail

Append-only audit events for sign-in, evidence access and changes, calculations, approvals, rule changes and exports: who, tenant, case, object, action, time, request id and before/after content hashes (not values). Events are hash-chained for tamper evidence, stored apart from application data with their own retention, and readable only by auditors.

## 8. Secrets

Secrets live in a managed secret store and reach the service at runtime through workload identity; nothing secret is committed or baked into images. Keys and credentials are rotated on a schedule and after any suspected exposure. CI deploys with short-lived federated credentials (the existing deploy workflow already does this).

## 9. Retention and deletion

Retention periods are set by the owner after legal review; they are not assumed here. Deletion of a case removes its objects and destroys its data key (crypto-shredding), records a deletion event, and lets backups containing it expire on their normal schedule. Subject-rights requests follow the same workflow.

## 10. Secure error handling and observability

- 4xx answers explain the problem without echoing submitted values (already true); 5xx answers are generic and carry a request id.
- Structured logs with request ids; no bodies, query strings or identifiers in logs. Metrics: latency, error rate, rate-limit hits, blocked calculations. Traces without payloads. Alerts on error-rate and availability thresholds set by the owner.

## 11. Backup and restore

Encrypted daily backups of the database and object store, kept in a separate account or project. A restore is tested at least quarterly into an isolated environment and timed. Recovery point and recovery time objectives are owner decisions.

## 12. Rate limiting and abuse protection

The current limiter is per process and keys on the client address, which behind a proxy is the proxy unless forwarded addresses are trusted. Production needs an edge or gateway limit (global and per tenant), upload quotas, and request-size limits at the edge as well as in the application.

## 13. Incident response

1. **Detect:** alerts, scanner findings, a report from a user or reviewer.
2. **Contain:** revoke credentials, disable the affected route or deployment, make a public repository or dataset private if data was exposed (repository settings are an administrator action).
3. **Assess:** which data, which tenants, which time window; preserve logs.
4. **Notify:** the owner immediately; affected customers and authorities as legal review requires.
5. **Recover:** rotate secrets, redeploy a known-good revision, restore data if needed.
6. **Review:** written post-incident review with actions and owners.

A privacy incident specific to this repository (private data committed to a public repository) also needs a history-remediation plan covering every ref, fork and cache, verified before it is called remediated (see `ACCEPTANCE_CHECKLIST.md` section 1).

## 14. Deployment and rollback

- Environments: development, staging and production in separate projects or accounts; production deploys require an approved, manually dispatched workflow.
- One image per commit, scanned in CI; the same image is promoted. `/health` reports `build.commit` so each environment shows what it runs.
- Release = a tag on a `main` commit whose CI passed, with a changelog entry.
- Rollback = redeploy the previous image or revision (Cloud Run revisions or Render's previous deploy), then confirm `/health` and the smoke checks. Database migrations must be backward compatible for one release so a rollback does not need a data restore.

## 15. Decisions needed before building

Identity provider and tenant model; hosting platform and region; data categories and retention periods (legal review); key management service; recovery objectives; whether the Foundry deployment is the reviewer interface or a secondary analytics view; budget approval for any paid service.

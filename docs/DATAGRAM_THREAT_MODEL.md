# DataGram threat model (staging demonstration)

Scope: the staging service, a free Render web service plus Neon Postgres and Neon object storage,
used with **synthetic data only**. Method: STRIDE over the data flows in
`DATAGRAM_ARCHITECTURE.md`. "Status" says what exists today. It is not a production assurance.

## Assets

Uploaded files and the graph derived from them; user accounts and sessions; the database URL,
storage keys, session and secrets keys; owners' Anthropic keys; the audit trail; and the
availability of a free-tier service.

## Trust boundaries

1. Browser to API (public internet, TLS terminated by Render).
2. Browser to object storage (presigned URLs only).
3. API/worker to Postgres and object storage (credentials in environment variables).
4. API to Anthropic (only when a key is configured and only on a Pip chat request).

## Threats and mitigations

| # | Threat (STRIDE) | Mitigation | Status |
|---|---|---|---|
| T1 | Stolen or guessed passwords (S) | scrypt, minimum length, login throttle, no sign-up | Implemented, tested |
| T2 | Session theft via XSS (S/I) | HttpOnly cookie, strict CSP (`script-src 'self'`), React escaping, no `dangerouslySetInnerHTML` for data | Implemented; CSP tested in browser acceptance |
| T3 | CSRF on state changes (T) | Required custom header plus SameSite=Lax | Implemented, tested |
| T4 | Cross-tenant reads by ID guessing (I) | Membership check first, 404 for non-members, `workspace_id` filter on every query | Implemented, tested across 23 routes |
| T5 | Privilege escalation inside a workspace (E) | Role checks on every write; owner-only member, delete and key routes | Implemented, tested |
| T6 | Tampered or swapped upload (T) | Server-side SHA-256 and size check at finalize; object deleted on mismatch; key scoped per file | Implemented, tested |
| T7 | Malicious files: zip bombs, huge rows, XML entities, macros (D/E) | Size, ratio and row limits, defusedxml, openpyxl `data_only` (formulas never run), encrypted files refused | Implemented, tested |
| T8 | Formula injection in exported CSV (T) | Prefix dangerous leading characters | Implemented, tested |
| T9 | Forged storage URLs (S/T) | SigV4 (S3) or HMAC (local) tokens bound to method, key and expiry | Implemented, tested |
| T10 | Secrets leaking to git, frontend or logs (I) | Environment variables only; privacy scan in CI; write-only encrypted BYOK | Implemented; the privacy scan passes |
| T11 | Private data sent to an LLM (I) | Pip sends no workspace data by default; summary only on per-message opt-in; never row values; audited. A function with `ask_model` does send the values it is handed, once an owner switches that on; nothing that is closed to some members | Implemented, tested |
| T12 | Abuse of the owner's Anthropic key (D, cost) | Per-user throttle, `max_tokens` cap, low effort, owner-only key management | Implemented |
| T13 | Request floods (D) | Existing rate limiter, body limits, one active job per workspace, quota | Implemented; the free tier still limits capacity |
| T14 | Lost work on restart or spin-down (D) | Durable jobs with leases and recovery; nothing permanent on local disk | Implemented, tested (restart recovery) |
| T15 | Repudiation of destructive actions (R) | Audit events for writes, merges, deletes, exports and AI calls | Implemented |
| T16 | Real client data uploaded to a public demo (I) | Synthetic sample packs; the demo script forbids real data; the landing page states the boundary | Process control. **Not technically enforced** |

## Residual risks (accepted for the demo, listed in the production gaps)

- There is no MFA, SSO or password reset by email. The bootstrap admin password is shared out of band, and should be changed after the first sign-in.
- No malware scanning of uploads. Files are parsed, never executed.
- Single region, a free-tier database with no point-in-time-recovery guarantee, and no backups beyond Neon's defaults.
- The rate limiter keys on the client address Render presents. It is not identity-aware.
- The Fernet key for owner API keys is held by the application, not a KMS.

# DataGram: what stands between this staging demo and production

DataGram on staging is a working demonstration on free infrastructure with synthetic data. It is
**not production-ready**. Below is what production would still need, roughly in priority order.

## Security and compliance

- SSO (OIDC/SAML), MFA, password reset and account lockout policy; an invitation flow instead of admin-created accounts.
- KMS-backed envelope encryption for stored secrets (today the application holds a Fernet key) and key rotation.
- Malware and content scanning of uploads (for example ClamAV in an isolated worker).
- A formal penetration test, dependency SBOM sign-off, SOC 2-style controls, data-processing agreements and data-residency choices.
- Per-tenant encryption and retention policies; verified hard delete across database and object storage; legal hold.
- An identity-aware rate limit and abuse detection; WAF in front of the service.

## Reliability and scale

- **Worker**: it runs as a thread inside the web process. Production needs a separate worker service (`python -m dragdata.datagram.worker` already exists) with a queue (Redis/Upstash or Postgres `LISTEN/NOTIFY`), autoscaling, and per-tenant fairness rather than "one active job per workspace".
- **Free-tier limits**: Render free spins down after idle time, causing about a one-minute cold start, and has 512 MB RAM. Neon free has compute auto-suspend and storage caps. Production needs paid, always-on tiers and backups with point-in-time recovery.
- Large files: streaming extraction (today files up to 25 MB are read into memory) and multipart uploads.
- Graph scale: the explorer view caps at 600 nodes and shortest path loads the workspace graph into NetworkX. Large tenants need server-side graph queries (recursive SQL or a graph store) and pagination.
- Search ranks its results but reads every row of the workspace (`DATAGRAM_SEARCH.md`). Large workspaces need an index (Postgres `pg_trgm`) and optionally vector search (pgvector or Qdrant) for semantic queries.
- Real migrations (Alembic) instead of `create_all` plus a version row.
- Observability: structured logs, metrics and traces (Sentry/Grafana are connected to the project but not yet wired in), SLOs and alerting.

## Product depth

- OCR for scanned PDFs and images (an open-source engine such as Tesseract or docTR in the worker). Today such files are marked NEEDS_REVIEW.
- Connectors: Postgres/MySQL, Google Drive, S3 buckets, email; scheduled re-ingestion.
- Entity resolution: a learned matcher with training from review decisions, multi-field blocking, and survivorship rules per property.
- Ontology: versioned approvals workflow, cross-workspace templates, more domain packs (banking, insurance, healthcare, logistics).
- "Ask": today it is deterministic patterns. Production could add an LLM planner over a typed query API, with citations and the same opt-in privacy rule.
- Collaboration: comments, assignments on review tasks, notifications.
- Changes sent at once over an open connection to the [libraries for developers](DATAGRAM_LIBRARY.md), which ask every few seconds now, and a marketplace of packs and workflows.

## Engineering hygiene

- The `dragdata.datagram` package relaxes six mypy error codes (mostly SQLAlchemy `Row | None` typing). These should be tightened with typed row helpers.
- Repository-wide `ruff` with all rules reports existing findings outside DataGram. CI checks the selected rule set only.
- Frontend unit tests (Vitest) alongside the Playwright acceptance script.
- Load testing and chaos tests for lease recovery.

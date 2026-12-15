# DragData — current release status (2026-12-15)

This snapshot records the repository state verified on 2026-12-15. It supersedes older status summaries where they conflict with the current GitHub state, but it does not erase historical audit records.

> Later on 2026-12-15, [AUDIT_2026-12-15_SIX_WORKSTREAMS.md](AUDIT_2026-12-15_SIX_WORKSTREAMS.md) audited `main` at `755fae1`. It tested the hosted demo (not accepted), found further defects and opened PRs #88–#90. Where the two documents differ, that audit is the current record.

## Verified repository snapshot

| Item | Verified state |
|---|---|
| Repository | https://github.com/mr-cri-spy/dragdata |
| Default branch | `main` |
| Main commit at review | `2df70bece8ec229207f9ce07e4f4eac43ba3c586` |
| Latest quality workflow | [Run #321](https://github.com/mr-cri-spy/dragdata/actions/runs/49476458421) — completed successfully |
| Open pull requests | 0 at time of review |
| Open issues | 0 at time of review |
| Latest tax-scope milestone | PR #86 merged; synthetic Form 1040 bridge through line 24 |
| Release posture | Engineering demonstrator; not filing-ready or production-ready |

## Six-workstream status

| Workstream | Status | Evidence / remaining gate |
|---|---|---|
| 1. Release documentation | In progress | Older audit sections contain historical snapshots. Review and reconcile current README, scope, deployment, security and release claims. |
| 2. Private evidence | Blocked on authorized local review | Issue #5 is administratively closed, but its body explicitly leaves two 1099-B/Form 8949 date discrepancies unresolved. Re-check broker statement fields and trade confirmations locally; record reviewer decision and source-page evidence in the private case record. Do not publish private records. |
| 3. Hosted acceptance | Not verified | The repository contains a local browser acceptance report (37/37 checks), but it explicitly says it is not hosted acceptance. Confirm the live service build identity and test desktop/mobile behavior against the deployed commit. |
| 4. Tax calculation engine | Partially implemented | PR #85 supports a narrow 2024/2025 MFJ line 16 worksheet path. PR #86 extends the synthetic bridge through line 24. Schedule-derived lines 17, 19, 20 and 23 are supplied evidence totals, not calculations of those schedules. W-2 box 2 to line 25a is a separate narrow vertical slice. Refund and amount-owed calculations, supporting schedules and other unsupported cases remain incomplete. |
| 5. Palantir Foundry | Prepared, not deployed | Synthetic datasets, ontology specification, export and preflight exist. No Foundry tenant deployment or Workshop acceptance is evidenced. Deployment requires an authorized tenant, permissions, synthetic-only approval and recorded acceptance evidence. |
| 6. Production security | Partially hardened; not production-ready | CI includes tests, dependency audit, container build/smoke/Trivy, type checks and privacy scan. Identity-based authentication, role authorization, tenant isolation, durable encrypted storage, managed secrets, full audit/retention controls, backup/restore, threat model and independent security approval remain outstanding. |

## Important evidence boundaries

### Issue #5 is not resolved by its closed state

The issue body records two transaction-date discrepancies and explicitly leaves the source-level broker review, classification impact, reviewer decision and graph update unchecked. Its closed state must not be represented as proof that those tasks were completed.

### Local UI checks are not hosted acceptance

The 2026-12-15 browser report records 37/37 local checks at desktop and mobile viewports. It also states that the Render-hosted demo was not tested and that the D3 CDN was blocked for the secondary graph view. Hosted acceptance requires a fresh test against the deployed build.

### Tax bridge scope must not be overstated

The Form 1040 line 17–24 implementation consumes schedule evidence totals for lines 17, 19, 20 and 23. It does not calculate Schedule 2, Schedule 3 or Schedule 8812 eligibility and amounts. The line 24 synthetic fixtures are not taxpayer estimates or professional tax determinations.

### Foundry export is not Foundry deployment

A reproducible local export and passing preflight establish packaging readiness only. They do not establish that datasets, ontology, functions, actions or Workshop views have been deployed to a tenant.

## Release decision

**Current decision: do not label this release production-ready, filing-ready, or approved for real taxpayer data.**

A responsible next release candidate requires:
1. Current documentation reconciled to the exact main commit.
2. Private discrepancy review completed by an authorized reviewer, with evidence retained privately.
3. Hosted acceptance completed against a known deployed commit.
4. Tax scope and every supported formula independently checked against applicable IRS primary sources, with unsupported paths blocked.
5. Foundry tenant deployment and acceptance completed only after authorization.
6. Production security controls implemented and independently reviewed, with owner and legal/privacy approvals recorded.

Passing GitHub CI is necessary engineering evidence, not a substitute for these gates.

## Privacy and deployment guardrails

- Keep taxpayer PDFs, values, names, account identifiers and source manifests out of public GitHub, public CI artifacts and public Foundry datasets.
- Use synthetic and IRS-public data in the public demo.
- Do not trigger paid cloud deployments or create paid Foundry resources without explicit owner approval.
- Do not mark a gate complete without reproducible evidence and the required human sign-off.

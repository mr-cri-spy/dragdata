# Post-merge verification — 2026-12-13

## Scope

Read-only verification of the public repository after PR #8 was merged. This note records repository state and documentation drift; it is not a tax, privacy, security, or Foundry deployment certification.

## Repository state

- Default branch: `main`.
- Main HEAD at verification: `876ee09954c3a0d7817d4020f6b5b42be1407e0e`.
- PR #8, "Add synthetic Foundry backing datasets and temporal CalculationRun export", is merged and closed.
- GitHub records the merge event at 2026-12-12 18:44:29 UTC and the merging account as `mr-cri-spy`. The PR was marked ready for review at 18:44:14 UTC. The PR has no submitted review records.
- The merge commit is the current main HEAD.
- Push-triggered quality workflow run [49011818149](https://github.com/mr-cri-spy/dragdata/actions/runs/49011818149) completed successfully on the merge commit.
- No open GitHub issues were returned at the time of this check.
- Issue #4 is closed and marked Done. Issue #5 is also closed and marked Done.

## What is now present in main

The repository tree contains all 16 ontology-declared object dataset CSVs, including the seven supplemental datasets added by PR #8, as well as `links.csv`, the synthetic CalculationRun export, and the generated ontology file. The CI workflow regenerates the synthetic export, runs the fail-closed preflight, uploads the export as a short-retention artifact, and runs static checks.

The PR #8 changes add synthetic/IRS-public backing rows, CalculationRun valid-time projection, stronger preflight validation, and tests. The successful push workflow confirms the repository's configured automated checks passed on the merge commit. It does not prove that Foundry accepted the schema or that a live Foundry ontology, transforms, actions, functions, or Workshop application exist.

## Documentation drift found

The following checked-in documentation was not brought fully up to date by the merge:

1. `docs/FOUNDRY_ARCHITECTURE.md` still says seven backing datasets are absent, says CalculationRun has no valid-time interval, and describes the preflight as expected to return BLOCKED. Those statements conflict with the merged exporter, generated datasets, and current CI result.
2. `foundry/IMPLEMENTATION_NOTE.md` still says the branch is a draft, that generated files still need regeneration/diff review, and that issue #4 remains open. Those statements conflict with the merged PR and current GitHub issue state.
3. `docs/STATUS.md` still has an older "Last updated" date and historical main SHAs and does not yet record the PR #8 merge and its CI run.

These docs should be reconciled against the actual main-branch exporter, preflight output, and generated artifacts. Do not simply change the narrative to claim production readiness.

## Remaining acceptance boundaries

- Foundry remains a specification/export only; no tenant deployment was verified.
- Production readiness is not established: the acceptance checklist still calls for a complete all-refs privacy audit, dependency/container vulnerability review, full field-level source-to-output lineage, tax-domain review, durable persistence, production security controls, and operational/rollback evidence.
- The public README describes a 39-check private reconciliation result, while the private transaction-date exception was tracked separately in issue #5. Closing issue #5 is not, by itself, evidence that the date discrepancy was resolved or that the exception was removed from the graph. Preserve the exception unless the private case record contains an explicit, reviewed resolution.
- No private taxpayer PDFs, values, manifests, or reconciliation artifacts were inspected or copied as part of this repository-state check.

## Recommended next work

1. Correct the three stale documentation locations using the current generated artifacts and preflight report as evidence.
2. Independently run the local demo from a clean checkout and execute the documented reviewer walkthrough.
3. Reconcile issue #5's public status with the private reviewer decision without publishing taxpayer details.
4. Continue the production acceptance checklist; do not deploy or create paid resources without explicit approval.

## Verification links

- [PR #8](https://github.com/mr-cri-spy/dragdata/pull/8)
- [Merge commit](https://github.com/mr-cri-spy/dragdata/commit/876ee09954c3a0d7817d4020f6b5b42be1407e0e)
- [Main CI run](https://github.com/mr-cri-spy/dragdata/actions/runs/49011818149)
- [Issue #4](https://github.com/mr-cri-spy/dragdata/issues/4)
- [Issue #5](https://github.com/mr-cri-spy/dragdata/issues/5)

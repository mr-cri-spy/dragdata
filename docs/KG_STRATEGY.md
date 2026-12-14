# Knowledge Graph Strategy for Tax Information

Status: implemented as a working prototype (synthetic data in every hosted place; one private 2025 package reconciled locally). **Not a complete tax preparation system.**

This is the answer to the assignment: *a Knowledge Graph strategy for representing tax information (ontology, syntax, semantics), where nodes and arcs both have a time dimension, and a demonstration of how it prepares returns from FROM_Account documents to TO_Account forms under IRS rules.*

## 1. The core design decision: separate meaning, layout, and law

A tax return mixes three things that change at different rates:

| Layer | Example | Changes when |
|---|---|---|
| **Concept** (meaning) | "Adjusted gross income" | Almost never |
| **Printed field** (layout) | Form 1040 line 11 → 11a/11b | When the IRS redesigns a form |
| **Rule** (law) | SALT cap $10,000 → $40,000 with phase-down | When Congress or the IRS changes it |

If these are fused — "line 11 = AGI" hard-coded — every form redesign silently breaks the model. DragData gives each a **logical identity** (`out:1040:agi`) and treats the printed line, formula and parameters as **time-versioned properties** of that identity.

Real example in the graph: printed line **1040 13a** means *QBI deduction* in 2025 and *Schedule 1-A deductions* in 2026 (`/v2/resolve-line?form=1040&line=13a`). A model keyed on printed lines would compute the wrong thing without any error.

## 2. Ontology (what exists)

Node kinds (Foundry object types in brackets; see `src/dragdata/foundry/ontology.json`):

- **TaxYear** — anchor for `VALID_FOR`.
- **SourceField** [TaxField] — a box on an information return: W-2 box 1, 1099-DIV box 1b, 1098 box 1.
- **EvidenceItem** [Evidence] — things that are not IRS forms but are needed: property-tax statement, medical receipts, charitable receipts. Their *absence* is modelled (see §5).
- **Parameter** [RuleParameter] — year-specific numbers: standard deduction (MFJ $29,200 in 2024; $31,500 in 2025), SALT cap, 7.5% medical floor.
- **TaxRule / RuleVersion** — an IRS instruction or worksheet, with formula, version and citation.
- **Calculation** — one computation step: inputs → output, governed by a RuleVersion.
- **OutputField** — a logical field on a return form with a year-specific `printed_line`.

Relationships:

| Graph relationship | Meaning | Foundry link |
|---|---|---|
| `INPUT_TO` | field/evidence/parameter feeds a calculation | `DEPENDS_ON` |
| `PRODUCES` | calculation writes an output field | `CALCULATED_BY` |
| `MAPS_TO` | value carries over unchanged (Schedule B line 4 → 1040 line 2b) | `MAPS_TO` |
| `GOVERNED_BY` | calculation is authorised by an IRS rule | `GOVERNED_BY` |
| `VALID_FOR` | version applies to a tax year | `VALID_FOR` |

Flow relationships (`INPUT_TO`, `PRODUCES`, `MAPS_TO`) are the ones traversed for lineage; `GOVERNED_BY`/`VALID_FOR` are context, so lineage never wanders through a shared rule node into unrelated fields.

## 3. Time on nodes *and* arcs (bitemporal)

Every node version **and every arc version** carries:

| Field | Axis | Purpose |
|---|---|---|
| `valid_from`, `valid_to`, `tax_year` | Valid time | When the fact is true in the world of tax law |
| `system_recorded_at`, `superseded_at` | System time | When DragData learned / retracted it |
| `rule_version` | — | Which rule version the arc was computed under |
| `source_reference`, `source_title`, `source_publication_date`, `jurisdiction` | Provenance | IRS citation |
| `confidence`, `verification_status` | Trust | `verified_irs_form`, `verified_irs_instructions`, `private_reconciled`, `candidate`, `conditional`, `illustrative` |

Why arcs need time, not just nodes: in 2024 SALT is limited by `min(5d, 10000)`; in 2025 the *same* arc from line 5d to 5e runs through a different worksheet that depends on line 11b (AGI). The nodes are the same; the arc changed. And 2025 added a new arc from AGI into SALT that did not exist in 2024.

Rules:

1. **Append-only.** A correction calls `supersede()`: the old version gets `superseded_at`, the new one is appended. Nothing is overwritten or deleted.
2. **Snapshot = (tax_year, as_of).** `kg.snapshot(2025, as_of=t)` returns exactly what applied to 2025 *as DragData knew it at t* — so a return computed last month can be reproduced even after a rule correction today.
3. **Ambiguity is an error.** If two versions of one logical node are valid for the same year and known at the same time, `snapshot()` raises rather than picking one.

## 4. Syntax (how it is written down)

The same model has three serialisations, all generated from one Python source (`tax_catalog.py`):

- **Property graph** (NetworkX MultiDiGraph) — runtime traversal, API.
- **RDF/Turtle** (`temporal_rdf.py`) — arcs are reified as `dd:Arc` resources so each arc can carry its own times and citation; validated with **SHACL** (`ontology/temporal-shapes.ttl`): every version must have valid and system time, a jurisdiction, an allowed verification status, `validTo ≥ validFrom`; every `INPUT_TO`/`PRODUCES` arc must name a rule version; every OutputField must state its printed line. A test deliberately removes one rule version and checks SHACL rejects the graph.
- **Foundry datasets** (`foundry_export.py`) — one CSV per object type plus `links.csv`, bitemporal columns, deterministic primary keys.

## 5. Semantics (what the graph is allowed to conclude)

- **Unknown is not zero.** If property-tax evidence is missing, SALT is not $0 — it is `MISSING_EVIDENCE`, and every downstream calculation (itemized total, line 12e, line 14, line 15) is `BLOCKED` with root cause `src:evidence:state-local-taxes`. Unrelated branches (wages, withholding) still compute. `not_applicable` is a different, explicit statement and does give 0.
- **Documents do not imply results.** A K-1, HSA contribution or medical bill does not automatically create a deduction; arcs such as medical-deduction, mortgage interest (acquisition-debt limits), itemize-vs-standard election and QBI are marked `conditional` with the condition text.
- **No invented formulas.** Every calculation formula cites the IRS page it came from. 2024 Schedule A line identities that were not independently confirmed are `candidate`, not `verified`.
- **No claimed changes without evidence.** The year-compare output reports `unchanged` arcs explicitly; a change is reported only where the IRS source differs (standard deduction, SALT cap/worksheet, new line 11b, new Schedule 1-A, renumbered lines 7a/12e/13a).

## 6. How it prepares a return

`calc_engine.run_case(case)`:

1. Take the snapshot for the case's tax year and as-of time.
2. Load parameter values for that year from the graph (never from code).
3. Register evidence: supplied → value; `not_applicable` → 0; absent → `MISSING_EVIDENCE`.
4. Topologically order calculations and `MAPS_TO` carry-overs.
5. Run each calculation or mark it `BLOCKED` with its root causes.
6. Emit, per output: logical id, printed line *for that year*, value, status, formula, rule version, IRS source, conditional flag.
7. Fingerprint the knowledge state (version ids in force) and the run → `reproducibility_hash`.

Matched synthetic MFJ case, identical facts in both years:

| Output | 2024 | 2025 | Why |
|---|---|---|---|
| Wages (1040 1a) | 200,000 | 200,000 | unchanged rule |
| AGI | 208,200 (line 11) | 208,200 (line 11a/11b) | layout change only |
| SALT (Sch A 5e) | 10,000 | 23,000 | cap $10k → $40k (phase-down not triggered) |
| Itemized / line 12(e) | 33,385 | 46,385 | follows SALT |
| Taxable income (15) | 174,815 | 161,815 | follows SALT |

These are synthetic numbers chosen to exercise the rules; they represent no taxpayer.

## 7. The real package (private, local only)

The supplied 2025 MFJ package (17 FROM, 18 TO documents) was processed locally with `reconcile_package.py`. 39 checks, defined publicly in `mappings/2025/package_checks.json` with IRS citations:

- 8 source → output (W-2 boxes 1/2/5, 1099-INT, 1099-DIV 1a/1b/2a, 1098),
- 16 cross-form carry-overs (Schedule B/D/1/2/A/E/SE, 8889, 8959, 8960, 8995, 8812 into 1040),
- 15 arithmetic checks (lines 1z, 9, 11a, 11b, 14, 15, 22, 24; Schedule A medical floor, SALT 2025 worksheet, total; Schedule D 16; Schedule 2 21; 12e ≥ standard deduction).

Result: **39 PASS, 0 REVIEW, 0 NOT_EVALUATED.** Only check ids and statuses leave the machine. Line values are located by a template-independent PDF locator (nearest printed line label to each value), not hard-coded field names.

What this shows: the private reconciliation script independently compares selected extracted source-form values with selected values and arithmetic relationships in the completed return. It does **not** load or execute the temporal graph, does not validate graph traversal or calculation-engine outputs, and does not establish that the graph's rules agree with the return. These checks are consistency checks on a limited set of package fields, not proof of a correct return. Self-employment, passive-activity limits (8582), K-1 allocations, credits (2441, 8812), NIIT/Additional Medicare computations and tax-table lookups are checked for consistency, not computed. The separate calculation engine remains a narrow synthetic demonstrator; its executable total-income and AGI implementations must be reconciled with the catalogue formulas before any end-to-end tax calculation claim.

## 8. Where an LLM fits

Deterministic graph traversal does the tax logic. An LLM is useful at the edges, and only under constraint:

- extracting fields from unstructured evidence into **typed** graph predicates, validated by SHACL before acceptance;
- drafting a `candidate` mapping from a new year's IRS instructions that a human promotes (`approveCandidateMapping` action);
- answering questions *over* graph results with citations.

It never decides a number on a return.

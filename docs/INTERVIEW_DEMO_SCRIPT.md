# Interview Presentation & Demo Script (≈15 minutes)

Audience: Nagesh Pabbisetty (bFirst.ai). Run locally: `uvicorn dragdata.api:app` → http://localhost:8000/docs.

## Slide 1 — The question (1 min)
"Can every number on a return be traced to a source document and the IRS rule that produced it *for that year*?" Assignment: KG strategy with time on nodes **and** arcs; show it preparing returns FROM → TO under irs.gov rules.

## Slide 2 — What I learned from the reading (2 min)
Ontologies should be driven by competency questions; deterministic graph navigation complements source retrieval; domain meaning and calculation execution are separate concerns; SHACL validates graph structure. DragData's design treats node versions and relationship versions as first-class temporal records. Avoid broad claims that no other system does this without comparative evidence. (docs/RESEARCH_SYNTHESIS.md)

## Slide 3 — Strategy in one picture (2 min)
Concept ≠ printed line ≠ rule. Logical id `out:1040:agi`; printed line 11 (2024) / 11a–11b (2025) is a time-versioned property. Bitemporal: valid time (tax law) vs system time (what we knew). Append-only. (docs/KG_STRATEGY.md)

## Demo 1 — Lineage (2 min)
`GET /v2/lineage/src:w2:box1?tax_year=2025`
Show: W-2 box 1 → `calc:wages` (rule `wages@2025`, IRS URL) → 1040 line 1a → total income → AGI 11a → 11b → … → taxable income line 15. Each arc has its own dates, rule version and source.
Then `direction=upstream` from `out:1040:taxable-income` and point out SALT evidence and the `param:salt-limit` node.

## Demo 2 — Same question, another year (2 min)
`GET /v2/compare/src:evidence:state-local-taxes?years=2024&years=2025`
- `rule_changed`: SALT, $10k → $40k with phase-down (cited).
- `layout_changed`: the taxable-income calculation now reads AGI from line 11b instead of line 11 (2025 splits AGI into 11a/11b). Same math; taxable income itself stays on line 15.
- `node_property_changed`: the deduction output moves from line 12 to 12e.
- `unchanged` arcs are listed explicitly; nothing is manufactured.
- `GET /v2/resolve-line?form=1040&line=13a&tax_year=2025` vs `2026`: the same printed line has two different meanings.

## Demo 3 — Preparing a return + missing evidence (2 min)
`GET /v2/calculate/synthetic?tax_year=2024` vs `2025`: same facts, taxable income 174,815 vs 161,815, and the difference is entirely SALT.
`…&drop=src:evidence:state-local-taxes`: SALT, itemized, 12e, 14 and 15 are BLOCKED, with the root cause named. Wages still compute. "Unknown is not zero."

## Slide 4 — The real package (1 min)
Run locally and privately; no values leave the machine. 39 checks covering source→output, cross-form and arithmetic: **39 PASS.** The locator reads printed line labels, not template field names. Be clear about what it is: a consistency proof for the modelled relationships, not a full preparer.

## Slide 5 — Foundry (1 min)
Foundry specification (16 object types, 10 links, actions and 12 proposed Workshop views) plus exported datasets with bitemporal columns. The arc is represented as a `Dependency` object in the export design. **Not deployed:** no authorized Foundry tenant is connected, and no live Workshop app or ontology is claimed.

## Slide 6 — Limits & next steps (1 min)
Not computed yet: tax tables, credits, SE tax, 8582 passive limits, K-1 allocation, other filing statuses. Next: deploy to Foundry once access is granted; LLM-drafted `candidate` rules with human approval; 2026 rules.

## Likely questions
- *Why not just a relational DB?* You could store it there, but the questions asked are path questions with time filters on every hop. The graph makes the hop the first-class thing that carries time and provenance.
- *How do you know the rules are right?* I don't claim they are proven. Every arc cites an IRS page, and statuses separate verified, candidate and conditional. SHACL checks **structure only**: every arc has times, a rule version and a source, and output fields have a printed line. It cannot tell whether a formula gives the right amount. The 39 local checks show the modelled relationships agree with **one** supplied, already-prepared package. That is consistency evidence, not proof of rule correctness. A qualified tax reviewer still has to sign off.
- *Where does an LLM help?* Extraction into typed predicates and drafting candidate rules. Never deciding a number.

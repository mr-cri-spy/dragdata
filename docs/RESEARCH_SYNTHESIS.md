# Research Synthesis — applied to DragData

Nine sources were assigned. Eight were read (directly or via a scraper summary). The LinkedIn post (Mahesh Londhe) could not be retrieved from this environment; it is listed as **not read** rather than summarised from guesswork. Paste its text and it will be added.

Each entry gives the idea in a sentence or two and the concrete design decision it produced.

| # | Source | Key idea | Applied in DragData |
|---|---|---|---|
| 1 | Kaliciński — ontology building (Neo4j blog) | An ontology is built iteratively from **competency questions**, top-down, bottom-up or middle-out, and must be maintained against drift; sometimes you don't need one. | Middle-out: started from the real 2025 package (bottom-up) and IRS form structure (top-down). The competency questions are the assignment's: *"Given this source field and year, which outputs depend on it, through which calculations, under which rules?"* — each is a test. Drift is handled by versioning, not editing. |
| 2 | Open Knowledge Format (Secret Dev) | Deterministic navigation of structured, authoritative knowledge beats probabilistic retrieval when answers must be exact. | Tax lineage is answered by graph traversal, never by vector similarity. Every arc cites its IRS source. |
| 3 | OKF + RAG hybrid (Khullar) | Use authoritative structured knowledge for precise facts and RAG for broad search. | Graph = system of record for rules and dependencies. Retrieval (future) only finds *which IRS page* to read when drafting a `candidate` rule; a human promotes it. |
| 4 | LangGraph | Graphs encode known structure; there is a spectrum from determinism to agency; cycles support retries, human review and missing information. | Calculation DAG is fully deterministic. The *human loop* is explicit: `MISSING_EVIDENCE` → `BLOCKED` → `markEvidenceMissing` / `attachEvidence` actions, and `candidate` → `approveCandidateMapping`. Open-ended work (reading new IRS PDFs) is kept out of the DAG. |
| 5 | OceanBase — semantic layer vs ontology | Ontology says *what things mean*; a semantic layer says *how metrics are calculated*. You need both. | `TaxConcept`/`OutputField` (meaning) are separate from `Calculation`/`RuleVersion` (how it is computed). AGI keeps one meaning while its formula and printed line vary by year. |
| 6 | Söderberg — insurance KG | LLM extraction → ontology mapping → SHACL + SPARQL validation, with layers kept separate. | RDF export validated by SHACL (`temporal-shapes.ttl`) including SPARQL constraints. Extraction, mapping and validation are separate modules (`pdf_locator`, `tax_catalog`, `temporal_rdf`). |
| 7 | Netflix knowledge graph | RDF/OWL/SHACL/SPARQL; identity first; ontology as code; snapshot per harvest; LLMs constrained to typed predicates; humans approve. Little on temporal modelling. | Identity first: logical ids (`out:1040:agi`) are separate from printed lines. Ontology as code: the graph is generated from `tax_catalog.py`, reviewed in Git. Snapshots by (year, as_of). **Gap we fill:** Netflix snapshots per harvest; DragData adds bitemporal time on each node *and arc*. |
| 8 | Data Engineer Things — semantic layer | Conceptual introduction to semantic layers. | Same conclusion as #5; reinforced keeping calculation definitions declarative and cited. |
| 9 | LinkedIn — Londhe | **Not read** (access denied from this environment). | — |

## Where the sources fell short for tax

None of the sources handles **time on relationships**. Tax needs it: in 2025 the SALT limit depends on AGI; in 2024 it did not. That is an arc that exists in one year and not the other, with a different worksheet on a surviving arc. DragData's bitemporal arcs are the contribution beyond the reading list.

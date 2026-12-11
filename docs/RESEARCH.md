# Research and source register

This is a living research note. It distinguishes standards and official tax sources from engineering interpretation. Links should be rechecked before a rule is approved for a tax year.

## Knowledge representation and validation

- W3C RDF 1.1 Concepts: https://www.w3.org/TR/rdf11-concepts/ — RDF is a graph data model; temporal information must be represented explicitly.
- W3C OWL 2 Overview: https://www.w3.org/TR/owl2-overview/ — formal ontology language for classes, properties and logical axioms.
- W3C SHACL: https://www.w3.org/TR/shacl/ — language for describing and validating RDF graphs.
- W3C PROV-O: https://www.w3.org/TR/prov-o/ — vocabulary for provenance, activities, agents and entities.
- Neo4j documentation: https://neo4j.com/docs/ — candidate property-graph database and Cypher query language.

## IRS sources for the first capital-gains path

- 2025 Instructions for Form 8949: https://www.irs.gov/instructions/i8949 — reports sales/dispositions and reconciles broker-reported information with return reporting. Instructions require completing Form 8949 before specified Schedule D lines, subject to exceptions.
- 2025 Instructions for Schedule D: https://www.irs.gov/instructions/i1040sd — aggregates relevant capital gain/loss information and receives totals from Form 8949 where applicable.
- Publication 544 (2025): https://www.irs.gov/publications/p544 — additional guidance on sales and dispositions of assets.

## IRS sources to investigate for other sample paths

- Form 1040 and instructions: https://www.irs.gov/forms-pubs/about-form-1040
- Form W-2: https://www.irs.gov/forms-pubs/about-form-w-2
- Schedule E: https://www.irs.gov/forms-pubs/about-schedule-e-form-1040
- Form 8582: https://www.irs.gov/forms-pubs/about-form-8582
- Form 8995: https://www.irs.gov/forms-pubs/about-form-8995
- Form 8889: https://www.irs.gov/forms-pubs/about-form-8889
- Schedule A: https://www.irs.gov/forms-pubs/about-schedule-a-form-1040

## Supplied readings from Nagesh

The research log should track the following readings and mark each reviewed only after its content has actually been read:
- Building an Ontology for a Knowledge Graph Is a Process, Not a Diagram.
- Beyond RAG: Google's Open Knowledge Format (OKF).
- OKF/RAG agent architecture.
- Three Years of Graph Engineering with LangGraph.
- Ontology vs. Semantic Layer.
- Knowledge Graphs as a Foundation for Reliable AI.
- Netflix-scale ontology-driven observability.
- Semantic layer explainer.

## Design conclusions

1. Keep ontology design iterative and grounded in actual tax documents and rules.
2. Keep semantic concepts separate from year-specific form fields.
3. Treat formulas as versioned executable artefacts, not prose embedded in an LLM prompt.
4. Use provenance for every extracted fact and every approved rule.
5. Model time explicitly; do not assume RDF itself provides bitemporal semantics.
6. Use graph traversal for lineage and impact analysis, not as a substitute for a validated calculation runtime.

# Ontology interoperability crosswalk

## Purpose

The crosswalk at `src/dragdata/mappings/ontology-crosswalk-v0.1.json` makes the representation boundaries explicit across:

- the runtime bitemporal graph (`TemporalKnowledgeGraph`);
- the metadata-only OKF 0.3 bundle;
- the RDF temporal serializer and reified arc resources;
- the starter OWL tax vocabulary;
- the Palantir Foundry ontology/export specification.

It is a mapping contract, not a claim that these representations are already semantically identical or deployed on every platform.

## Current-state findings

1. The runtime graph is narrower than the full domain model in `docs/ONTOLOGY.md`. It currently has seven node kinds and five relationship types in the calculation catalogue.
2. OKF preserves those runtime kinds and relationship names. It does not add domain classes that are only present in the broader ontology design.
3. The RDF serializer emits generic `dd:NodeVersion` and `dd:Arc` resources for temporal identity, and also asserts explicit OWL domain classes for all seven runtime node kinds. Relationship arcs remain generic reified `dd:Arc` resources; they are not yet projected into OWL object-property assertions.
4. The OWL vocabulary now includes `TaxYear`, `RuleParameter`, `SourceFieldVersion` and `OutputFieldVersion`. It remains a starter vocabulary and does not define an object-property equivalent for every runtime relationship.
5. Foundry's 16 object types and 10 link types describe the export/deployment target. Some are specification-only or have synthetic seed rows; they must not be reported as live Foundry objects.

## Mapping rules

- Keep API identifiers separate from human-readable labels.
- Preserve logical IDs and immutable version IDs; never use a printed form line as a stable identity.
- Preserve valid time and system time on both nodes and arcs.
- Preserve provenance and verification status. A missing target property is a documented gap, not a reason to silently discard data.
- Where the OWL property direction differs from runtime edge direction, record the inversion explicitly.
- Where an OWL datatype property is not an object property, do not pretend it represents a graph link.
- Mark specification-only mappings separately from implemented runtime mappings.
- Use only synthetic fixtures for interoperability tests.

## Temporal and provenance semantics

The crosswalk records the exact field correspondence for the four temporal fields and seven provenance fields. The RDF serializer currently omits some provenance details (including source title, publication date, confidence and note); these are visible gaps to close in a later RDF parity milestone. Foundry CSV export and OKF preserve the richer values.

## Platform boundary

**Foundry:** `src/dragdata/foundry/ontology.json` and `foundry/datasets/` are local export/specification artifacts. The project has no connected Foundry tenant, and no deployment is claimed.

**Microsoft Fabric IQ:** no Fabric-specific adapter is implemented. The current crosswalk is platform-neutral and can serve as the semantic contract for a future Fabric mapping. Do not claim parity, performance or cost equivalence without a same-workload benchmark.

## Validation

`tests/test_ontology_crosswalk.py` checks that every runtime node kind and relationship has a crosswalk entry, that Foundry identifiers exist in the current ontology specification, and that temporal/provenance fields are represented. These tests prevent silent mapping drift; they do not establish legal tax correctness or vendor-platform deployment readiness.

## Next engineering steps

1. Close RDF provenance parity and add deterministic round-trip tests.
2. Refine the OWL vocabulary so TaxYear, RuleParameter, OutputField, EvidenceItem and versioned field roles are explicit.
3. Add a versioned adapter contract for Foundry datasets and a separate Fabric mapping only when a real target schema/tenant is available.
4. Benchmark both adapters on the same synthetic workload before making scalability or cost claims.

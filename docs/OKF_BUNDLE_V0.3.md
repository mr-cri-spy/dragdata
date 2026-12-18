# DataGram knowledge bundle v0.3 (formerly "OKF bundle")

> **Name change.** This JSON envelope was called the "OKF bundle". It is **not** the Open Knowledge
> Format (OKF), which is a directory of Markdown files with YAML front matter. To avoid confusion it is
> now called the **DataGram knowledge bundle**. Nothing about the format changed: the identifier
> `org.dragdata.okf-bundle`, version `0.3.0`, the JSON Schema file name and the module
> `dragdata.okf_bundle` stay the same for compatibility. A real OKF v0.3 export of a DataGram workspace
> is available from `GET /api/dg/workspaces/{ws}/ontology/export?format=okf` (see
> `docs/DATAGRAM_SEMANTIC_EXPORTS_AND_MCP.md`).

## Purpose

DragData's portable bundle is a versioned interchange envelope for sharing a validated
snapshot of knowledge metadata across storage and execution platforms. It is designed to
support platform-independent transfer between DragData, a future Foundry adapter, and a
future Microsoft Fabric IQ adapter.

The bundle does **not** replace:
- the typed RDF/OWL ontology and SHACL constraints;
- authoritative IRS source documents and their canonical URLs;
- hybrid retrieval/RAG indexes and source passages;
- the deterministic tax calculation engine; or
- reviewer approval and tax-domain validation.

The bundle contains knowledge-graph metadata only. Source-document bytes, taxpayer documents,
credentials, private case values and retrieval indexes are not embedded.

## Current implementation

Module: `src/dragdata/okf_bundle.py`

Public functions:
- `build_bundle(kg, bundle_id, created_at)`: export the existing bitemporal graph.
- `validate_bundle(bundle)`: validate format/version, manifest counts, temporal fields,
  provenance, logical edge endpoints, uniqueness and content digest.
- `serialize_bundle(bundle)`: canonical UTF-8 JSON serialization.
- `load_bundle(payload)`: parse and validate before returning a bundle.
- `to_knowledge_graph(bundle)`: import a verified bundle into the existing in-memory graph.

Example:

```python
from datetime import UTC, datetime
from pathlib import Path

from dragdata.okf_bundle import build_bundle, serialize_bundle
from dragdata.tax_catalog import build_catalog

kg, _ = build_catalog()
bundle = build_bundle(
    kg,
    bundle_id="dragdata-tax-catalogue-demo",
    created_at=datetime(2026, 12, 14, tzinfo=UTC),
)
Path("dragdata.okf.json").write_bytes(serialize_bundle(bundle))
```

## Envelope contract

A v0.3 document contains:
- `format`: `org.dragdata.okf-bundle`;
- `version`: `0.3.0`;
- `manifest`: bundle identity, creation time, jurisdiction, represented tax years,
  record counts and an explicit statement that source documents are not included;
- `nodes`: logical node identity, immutable version identity, type, label, tax year,
  valid/system time, provenance and typed properties;
- `edges`: logical edge identity, immutable version identity, logical endpoints,
  relationship, rule version, tax year, valid/system time, provenance, conditions and properties;
- `integrity`: SHA-256 digest over the canonical JSON document excluding the integrity block.

Canonical JSON uses UTF-8, sorted object keys, compact separators and rejects NaN/Infinity.
Records are ordered by immutable version ID during export. The digest detects accidental or
unauthorised content changes; it is not a digital signature and does not establish publisher
identity.

## Temporal and provenance semantics

- `valid_from` / `valid_to`: legal/business valid time.
- `system_recorded_at` / `superseded_at`: when DragData knew a version.
- Corrections remain append-only versions; old versions are not silently overwritten.
- Every node and edge carries a provenance object with source reference, source title,
  publication date, jurisdiction, confidence, verification status and note.
- Verification status is preserved as supplied. The bundle validator does not promote
  candidate or illustrative knowledge into verified tax authority.

## Validation boundaries

The current validator checks the envelope and graph-level integrity. It does not prove:
- that an IRS citation is authoritative, reachable, current or correctly interpreted;
- that a tax formula is legally correct;
- that an ontology mapping is semantically complete;
- that all required graph relationships have been exported;
- that a recipient platform enforces equivalent access controls; or
- that a bundle has a trusted publisher (the digest is not a signature).

A valid bundle is therefore structurally portable, not automatically tax-approved or
production-ready. Importers must retain the source provenance and verification status.

## Published JSON Schema

The machine-readable structural contract is packaged at
`src/dragdata/schemas/okf-bundle-0.3.0.schema.json` and uses JSON Schema Draft 2020-12.
It constrains the envelope, manifest, temporal fields, provenance, node/edge records and
integrity block. Dynamic graph properties remain open objects by design.

The schema is a structural contract, not a replacement for `validate_bundle()`: application
validation additionally checks the digest, record counts, logical edge endpoints, unique
version IDs and temporal ordering. Consumers should run both checks. The schema is included
in built distributions as package data.

Compatibility policy for v0.3:
- Consumers must reject unknown major/minor format versions they do not support.
- The 0.3.0 schema is strict about envelope and record fields; additive envelope changes
  require a versioned schema update.
- Dynamic `properties` payloads are extension points and must remain JSON objects.
- A future incompatible structural change requires a new bundle version and schema ID.
- Never treat schema validity or a matching digest as evidence that tax content is legally
  correct or that a publisher is authenticated.

## Tests

`tests/test_okf_bundle.py` covers:
- bitemporal graph round-trip for 2024 and 2025;
- preservation of node history and graph counts;
- deterministic serialization for a fixed creation timestamp;
- content tampering detection;
- unresolved edge endpoint rejection; and
- unsupported version / malformed JSON rejection.

Run with `pytest -q tests/test_okf_bundle.py`.

## Next integration work

1. Publish a formal JSON Schema and compatibility policy for future minor versions.
2. Add explicit ontology/schema identifiers and mapping-version metadata.
3. Add bundle signing and publisher-key rotation if trusted distribution is required.
4. Add adapters for RDF/OWL, Foundry and Fabric IQ with parity tests.
5. Add streaming/partitioned bundles for large IRS corpora, with external source-object references.
6. Add policy-controlled import, review and conflict-resolution workflows.

No live Foundry tenant or Fabric IQ workspace is assumed by this implementation.

# DataGram: the syntax, semantic and ontology layers

This page answers one question: **where, exactly, does DataGram keep structure, meaning and
model?** Every claim points at the code that implements it. Where something is design intent or a
gap, it says so.

DataGram has two ontology stacks that share vocabulary but not storage:

- **DataGram Core** (`src/dragdata/datagram/`): the generic platform. It discovers an ontology from
  uploaded files and keeps it in Postgres, per workspace.
- **The IRS tax domain pack** (`ontology/`, `src/dragdata/temporal_kg.py`, `temporal_rdf.py`,
  `okf_bundle.py`, `src/dragdata/foundry/ontology.json`): a hand-modelled, bitemporal, W3C-standard
  ontology. It plugs into Core through `domain_packs.py`.

## The three layers in one picture

```mermaid
flowchart TB
  subgraph SYN["1 · Syntax layer: how values are written"]
    F["Files: CSV, XLSX, XLS, JSON, JSONL, Parquet, PDF, DOCX, TXT, MD<br/>extract/*.py"]
    P["Column profiles: integer, decimal, date, datetime, bool, email, url, text<br/>profiling.py"]
    N["Normalisation: '(1,200.50)' → -1200.50, '03/04/2025' → ISO date, null markers → None"]
    W["Wire formats: JSON API, GraphML, CSV, RDF/Turtle (tax), OKF-style JSON bundle (tax)"]
  end
  subgraph SEM["2 · Semantic layer: what values mean"]
    T["Semantic tags: identifier, monetary + currency, temporal, categorical, contact"]
    R["Entity resolution: deterministic key IDs, stubs, fuzzy duplicate review"]
    A["Assertions with evidence: file → row/page → value"]
    C["Conflicts: disagreeing sources kept side by side, never overwritten"]
    TM["Time: object versions (system time); tax pack adds valid time"]
  end
  subgraph ONT["3 · Ontology layer: the model"]
    OT["Object types: key, title, properties, status, version"]
    LT["Link types: source → target via a column"]
    MP["Mappings: column → key | property | link | linked property | ignored, with rationale"]
    OV["Ontology changes: numbered version log with actor"]
    TAX["Tax pack: OWL classes, SHACL shapes, Foundry object/link/action types"]
  end
  F --> P --> N --> T
  T --> R --> A --> C
  N --> MP
  MP --> OT & LT
  A --> TM
  OT -. governs .-> A
  OV -. records .-> OT
  TAX -. imported as a pack .-> OT
```

Plain-language definitions used throughout (they match `docs/ONTOLOGY.md`):

| Layer | Question it answers | Example |
|---|---|---|
| **Syntax** | How is this value written, and in what format does it travel? | `"$1,200.50"` is a decimal with a `$`; the column is a CSV string |
| **Semantics** | What does this value mean, and which real thing is it about? | It is a *monetary amount in USD* that belongs to *Invoice INV-7*, asserted by `invoices.csv` row 12 |
| **Ontology** | What kinds of things exist, what may they have, and how may they connect? | `Invoice` has `amount`; `Invoice —customer_id→ Customer` |

---

## 1. Syntax layer

### 1.1 Inputs and extraction (`extract/`)

| Format | Extractor | What it produces | Location kept |
|---|---|---|---|
| CSV, TXT tables | `tabular.py` | `Table` | row number |
| XLSX, XLS | `tabular.py` | one `Table` per sheet | sheet + row |
| JSON, JSONL | `structured.py` | `Table` per array, flattened | JSON path + index |
| Parquet (optional `parquet` extra) | `tabular.py` | `Table` | row number |
| PDF, DOCX, TXT, MD | `documents.py` | document `Block`s, plus any tables | page + paragraph |

A zip-bomb guard and size and row limits run before extraction. Scanned PDFs with no text layer are
marked `NEEDS_REVIEW`, because there is no OCR yet.

### 1.2 Type inference and normalisation (`profiling.py`)

- `infer_kind` assigns each column one of `integer, decimal, date, datetime, boolean, email, url,
  text, mixed, empty`.
- `parse_number` understands thousands separators, currency symbols and accounting negatives:
  `(1,200.50)` → `-1200.50`. It uses `Decimal`, not `float`, so money keeps its precision.
- `parse_date` tries nine date and five datetime layouts and returns ISO 8601.
- **Missing stays missing.** `""`, `null`, `n/a`, `-`, `#N/A` and similar become `None`, never `0`.
- The raw string is kept in `extracted_records.data`. The normalised value goes in
  `extracted_records.normalized`. Lineage can always show both.

### 1.3 Schemas and their versions (`db.py`)

| Table | Holds |
|---|---|
| `datasets.columns`, `datasets.profile` | the observed physical schema of each table or sheet |
| `dataset_schema_versions` | a new row whenever a re-upload changes the columns (schema drift) |
| `datasets.quality` | findings: high null rate, duplicate keys, mixed types |

### 1.4 Wire formats

| Format | Where | Scope |
|---|---|---|
| JSON REST API (68 routes, `/api/dg`) | `api.py` | everything |
| Graph export: JSON and GraphML | `graphops.export_graph` | Core graph |
| CSV dataset export | `api.py` `/datasets/{id}/export.csv` | Core datasets |
| RDF/Turtle with reified, bitemporal arcs | `temporal_rdf.py` | tax pack only |
| OWL vocabulary (20 classes) and SHACL shapes | `ontology/tax-core.ttl`, `tax-shapes.ttl`, `src/dragdata/ontology/temporal-shapes.ttl` | tax pack only |
| JSON interchange bundle `org.dragdata.okf-bundle` 0.3.0, with JSON Schema | `okf_bundle.py`, `schemas/okf-bundle-0.3.0.schema.json` | tax pack only |
| Foundry ontology spec (17 object types, 10 link types, 5 action types, 4 functions) | `src/dragdata/foundry/ontology.json` | tax pack, specification only |

**Gap:** Core's discovered ontology cannot yet be exported as RDF/OWL/SHACL. Only the tax pack can.
See the comparison doc for why this is the first gap to close.

**Naming note:** the repository's "OKF bundle" predates Google's **Open Knowledge Format** (OKF
v0.1, June 2026), which is a directory of Markdown files with YAML front matter. They are different
formats that share an acronym. See `DATAGRAM_VS_FABRIC_IQ_FOUNDRY.md`, section 4.

---

## 2. Semantic layer

### 2.1 Column meaning (`profiling.profile_column`)

Each column gets semantic tags alongside its syntactic type:

| Tag | Rule |
|---|---|
| `identifier` | the name ends in id, number, code, key, ref, uuid or sku |
| `monetary` | numeric, and either the name contains a money word (amount, price, total and so on) or the values carry a currency symbol. The currency is recorded if it can be seen, and otherwise left as **unknown**, not guessed |
| `temporal` | date or datetime |
| `categorical` | text with few distinct values |
| `contact` | email |

`id_concept("Customer_ID")` → `customer`. This is what lets a column in one file *mean* a key in
another file.

### 2.2 Identity and entity resolution (`pipeline.py`, `graphops.py`)

```mermaid
flowchart LR
  row["Row: order_id=O-9, customer_id=C-1"] --> k{"Key column found?"}
  k -- yes --> id["obj_ = sha256(ws, type, normalised key)"]
  k -- no --> cid["Each row is its own object, identified by its content"]
  id --> up["Same ID on every upload → upsert, never a duplicate"]
  row --> fk["customer_id → link to Customer C-1"]
  fk --> st{"Customer C-1 exists?"}
  st -- no --> stub["Create a stub; it is filled in when customers.csv arrives"]
  st -- yes --> lk["lnk_ = sha256(...) with evidence"]
  up --> fz["Fuzzy title match ≥ 0.86 (difflib, blocked on 3 characters)"]
  fz --> rv["Review task: always a person; merges are reversible"]
```

- **Deterministic first.** Stable IDs are SHA-256 prefixes of workspace, type and normalised key.
  Re-ingesting a file is idempotent.
- **Probabilistic only as a suggestion.** Fuzzy duplicates are *never* auto-merged. A merge stores
  an undo payload (`merges.undo`), and `undo_merge` restores the assertions and links.
- **Documents.** Mentions of known keys or multi-word titles in PDF/DOCX text become
  evidence-backed links to those objects. This also happens retroactively when the object arrives
  later (`link_mentions`).

### 2.3 Assertions, not overwrites (`recompute_objects`)

Every property value is a row in `source_assertions` that points at its file, record, source
column, transform and location (page, row, sheet). An object's displayed properties are
*recomputed* from its active assertions:

1. The most recent active assertion is shown as the value.
2. If active assertions disagree, the object gets a `conflicts` entry *and* a review task. Both
   values and their sources are kept.
3. Resolving a conflict deactivates the losing assertions and writes a `review_decision` assertion
   that names the reviewer. Nothing is deleted.

This is the semantic contract: **every value can answer "who said so, where, and when"**
(`graphops.lineage`).

### 2.4 Time

| Clock | Core | Tax pack |
|---|---|---|
| System time (when DataGram learned it) | `created_at` / `updated_at` on every row; `object_versions` keeps each change with its job and reason; the graph's "as of" filter uses `created_at` | `system_recorded_at`, `superseded_at` |
| Valid time (when it is true in the world) | rows of history files have a first and last day (`DATAGRAM_VALID_TIME.md`). Other date columns are ordinary properties | `valid_from`, `valid_to`, plus `tax_year` |
| Version selection | latest assertion wins | exactly one approved rule version, or stop for review (`docs/TEMPORAL_MODEL.md`) |

**Gap:** Core is "system-time with history", not bitemporal. The tax pack is fully bitemporal. The
comparison doc proposes lifting the tax pack's two-clock model into Core.

### 2.5 Asking questions (`ai.py`, `assistant.py`)

"Ask" is deterministic. It pattern-matches paths, counts, conflicts and neighbourhoods against the
ontology's type names, and returns cited objects. An LLM summary is opt-in per workspace and is
given only the already-computed result. Pip, the assistant, is the same: its guide tips are built
from workspace state, and Claude is used only with a server key or an encrypted workspace key.

---

## 3. Ontology layer

### 3.1 The Core ontology model (`db.py`)

```mermaid
erDiagram
  ONTOLOGY_OBJECT_TYPES ||--o{ GRAPH_OBJECTS : "instances"
  ONTOLOGY_OBJECT_TYPES ||--o{ ONTOLOGY_LINK_TYPES : "source / target"
  ONTOLOGY_LINK_TYPES ||--o{ GRAPH_LINKS : "instances"
  DATASETS ||--o{ ONTOLOGY_MAPPINGS : "column mappings"
  ONTOLOGY_MAPPINGS }o--|| ONTOLOGY_OBJECT_TYPES : "targets"
  GRAPH_OBJECTS ||--o{ OBJECT_VERSIONS : "history"
  GRAPH_OBJECTS ||--o{ SOURCE_ASSERTIONS : "evidence"
  ONTOLOGY_CHANGES }o--|| WORKSPACES : "numbered log"
  ONTOLOGY_OBJECT_TYPES {
    string name
    string concept
    string key_property
    string title_property
    json properties
    string status "auto_approved|approved|proposed|rejected"
    string origin "discovered|domain_pack"
    int version
  }
  ONTOLOGY_LINK_TYPES {
    string name
    string via_property
    string status
    text rationale
  }
  ONTOLOGY_MAPPINGS {
    string source_column
    string kind "key|property|link|linked_property|ignored"
    string transform
    text rationale
    json evidence
  }
```

| Foundry / Fabric term | DataGram Core term | Implemented? |
|---|---|---|
| Object type / entity type | `ontology_object_types` | yes |
| Property | `properties` JSON on the type (name, type, sources) | yes, but not yet typed or shared across types |
| Link type / relationship | `ontology_link_types` (source → target via a column) | yes, many-to-one from a key column; no many-to-many link datasets yet |
| Data binding | `ontology_mappings`: column → role, transform, written rationale and evidence | yes |
| Ontology versioning | `ontology_changes` (one numbered row for each change, with actor) plus a `version` on each type | yes; change log only, no named checkpoints or restore |
| Action type | — | **no**. Edits are fixed endpoints: patch type, patch mapping, resolve review, merge, undo |
| Function | — | **no** in Core; the tax pack has 4 in its Foundry spec |
| Interface | `ontology_interfaces` | yes ([details](DATAGRAM_INTERFACES.md)) |
| Shared property | `ontology_shared_properties` | yes ([details](DATAGRAM_SHARED_PROPERTIES.md)) |
| Rules / metrics | — | **no** in Core; the tax pack has executable rule versions and calculations |

### 3.2 How the ontology is discovered (`discovery.plan_table`)

1. **Concept:** taken from the table name (`customers.csv` → `customer`). When a column's name
   matches an existing type, the column is mapped to that type.
2. **Key:** the first complete (≤5% null), unique (≥98%) identifier column whose concept matches
   the table. Failing that, the only one that matches an existing type, or the first complete and
   unique column. Failing that too, a column of names such as `csv-import`: complete, unique, at least
   20 of them and none with a space. Otherwise a row is known by its content, and a scheduled pull warns
   that a row which changes then becomes a new record.
3. **Links:** other identifier columns (`customer_id`) become link types to that concept.
4. **Linked properties:** `customer_name` next to `customer_id` belongs to *Customer*, not *Order*.
5. **Every decision carries a sentence of rationale and its evidence** (uniqueness, null rate,
   whether the target type exists). The UI shows these, and an editor can correct a mapping. The
   correction rewrites only that dataset's assertions and recomputes the affected objects.

### 3.3 The tax pack ontology

| Artifact | Content |
|---|---|
| `ontology/tax-core.ttl` | OWL vocabulary: 20 classes (`TaxYear`, `FormVersion`, `FieldVersion`, `TaxRuleVersion`, `CalculationRun`, `EvidenceAssertion`…) |
| `ontology/tax-shapes.ttl`, `src/dragdata/ontology/temporal-shapes.ttl` | SHACL: every node and arc has valid time, system time and provenance; `validTo ≥ validFrom`; flow arcs must cite a rule version; verification status comes from a closed list |
| `temporal_kg.py` | the running bitemporal graph: immutable node and edge versions, `supersede`, `snapshot(tax_year, as_of)` |
| `src/dragdata/foundry/ontology.json` | Foundry target: 17 object types, 10 link types, 5 action types (`recordRuleVersion`, `attachEvidence`, `approveCandidateMapping`…), 4 functions |
| `mappings/ontology-crosswalk-v0.1.json` | how runtime ↔ RDF ↔ OWL ↔ bundle ↔ Foundry correspond, with gaps marked |

`domain_packs.import_pack("irs-tax")` copies the pack into a workspace as `origin="domain_pack"`
types, with its source references as assertion locations. Core and the pack then share one graph
view, one lineage model and one review queue.

---

## 4. What this means for the demo

- **Syntax** is broad (ten formats) and honest (missing stays missing, raw values are kept).
- **Semantics** is evidence-first: deterministic identity, reviewed fuzzy matches, conflicts kept
  visible, and lineage to the row or page.
- **Ontology** is *discovered and explained* rather than hand-built first. That is DataGram's
  difference from Foundry and Fabric IQ, which both expect a modeller.
- The tax pack proves the formal end (OWL, SHACL, bitemporal, Foundry spec). The open work is to
  give Core the same formal exports and the missing ontology primitives, such as functions. These are ranked in `DATAGRAM_VS_FABRIC_IQ_FOUNDRY.md`.

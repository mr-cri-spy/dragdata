# DataGram vs Microsoft Fabric IQ and Palantir Foundry, and what to adopt

Researched on 18 Dec 2026 from the vendors' current documentation, Google's OKF announcement and
Netflix's engineering blog (sources at the end). It compares product capabilities; nothing here is
benchmarked. DataGram's side is taken from the code (see `DATAGRAM_ONTOLOGY_LAYERS.md`).

> **Updated 22 Dec 2026.** For Foundry, use the newer `DATAGRAM_VS_PALANTIR_SCORECARD.md`. It corrects
> two points below: Foundry can now generate ontology with HyperAuto, Pilot and AI FDE, so
> "modeller-first" is too strong, and Foundry documents no OWL/RDF import, so the open-standards
> exports feed Fabric IQ rather than Foundry. Items 1 to 3 of section 5 (OWL/SHACL export, OKF export,
> MCP server) have since been built, so the "today" column predates them.

## Five lines for the deck

1. **Fabric IQ and Foundry are modeller-first: a person defines the ontology, then binds data to
   it. DataGram is evidence-first: it *discovers* the ontology from the files and explains every
   decision.** That is the differentiator to lead with.
2. All three agree on the core primitives: object or entity types, properties, links, governed
   edits, and an AI agent that reads the ontology. DataGram has the first three, and its review
   queue is a proposal-first workflow. It is missing **action types, functions or rules, metrics
   and interfaces**.
3. DataGram is **stronger on per-value provenance and conflicts**: every value traces to a file and
   a row or page, and disagreements are kept, not overwritten. Neither vendor makes that the default
   unit of the model.
4. DataGram is **weaker on reach**: it copies data in and supports ten file formats, where both
   vendors bind to live sources in place, at enterprise scale, with row- and column-level security.
5. The open-standards path (RDF/OWL/SHACL out, Google OKF out, an MCP server in front) is cheap for
   us, because `rdflib` is already a dependency. It makes DataGram *feed* Fabric IQ and agents
   rather than compete with them head-on.

## 1. What each one is, in one paragraph

**Microsoft Fabric IQ** is part of Microsoft IQ, alongside Work IQ, Foundry IQ and Web IQ. It has
three layers: OneLake (unified data), Power BI semantic models (business intelligence) and the
**ontology item, still in preview** (operational intelligence). The ontology defines *entity
types, properties, relationships, metrics* (DAX measures carried over from semantic models),
*rules* (natural-language business logic linked to concepts), namespaces, inheritance and shared
properties. **Data bindings** map these to lakehouses, warehouses, eventhouses and SQL sources *in
place*, without copying. Graph is an *optional* materialised execution layer for multi-hop
questions. An **ontology agent** generates definitions and bindings under a *proposal-first* model.
Named version history, **import of RDF/Turtle/OWL** and export to RDF/Turtle are supported. Data
agents and operations agents consume the ontology to answer questions and to "trigger governed
actions". The old ontology experience retires on 31 Jan 2027.

**Palantir Foundry Ontology** is a "digital twin" made of *object types, properties, shared
properties, link types, action types* (governed sets of edits with side effects), *functions*
(code over objects), *interfaces* (polymorphism), roles (permissions) and object views. Its
dataset analogy is exact: dataset → object type, row → object, column → property, join → link
type. Palantir now exposes the ontology to external agents through **Ontology MCP**.

**Google's Open Knowledge Format (OKF v0.1, June 2026)** is not an ontology engine. It is a
*format*: a directory of Markdown files, one per concept, with YAML front matter (`type` is the
only required field; `title, description, resource, tags, timestamp` are conventional). Concepts
are linked with ordinary Markdown links. It has optional `index.md` and `log.md`. Google's
Knowledge Catalog ingests it.

**Netflix's Observability Ontology (Oct 2026)** is an in-house RDF/OWL/SHACL/SPARQL ontology over
operational data, stored in a home-grown quad store. Its key ideas are: one authoritative identity
catalogue per entity kind, validated before creation; "enrichers" in which stochastic steps (LLMs,
fuzzy matching) may only emit **typed triples** that fit the ontology; a correlation engine that
*proposes chains with confidence and evidence* (it discards anything under 0.6); a "knowledge
flywheel" that turns resolved incidents into detection rules; and humans as the approvers of every
proposal.

## 2. Side by side

| Capability | DataGram (today) | Fabric IQ | Foundry |
|---|---|---|---|
| How the ontology is made | **Discovered** from uploaded files; every type, key and link has a written rationale; an editor corrects | Authored, generated from Power BI semantic models, imported from RDF/OWL, or proposed by the ontology agent | Authored in Ontology Manager on top of pipelines |
| Entity / object types, properties | yes | yes | yes |
| Links | yes: many-to-one via a key column, plus document-mention links | yes: relationships, including ones without join tables | yes: link types, including many-to-many |
| Shared properties, inheritance, interfaces | no | shared properties, inheritance | shared properties, interfaces |
| Namespaces | one workspace = one namespace | yes | ontologies and spaces |
| Governed edits | review queue (merge, conflict choice, mapping fix), audited and reversible; **no declarative action types** | operations agents "trigger governed actions" | **action types**: typed parameters, validation, side effects |
| Logic | deterministic "ask"; tax pack has executable rules and calculations | rules (natural language), metrics (DAX) | functions (TypeScript/Python) |
| Data location | **copied in** (Postgres + object storage) | **bound in place** (virtual layer over OneLake) | indexed from datasets into the object store |
| Per-value provenance | **every value is an assertion with file + row/page** | source bindings at the type/property level | dataset lineage; per-edit history |
| Conflicting sources | **kept side by side + review task** | not a first-class concept in the docs | not a first-class concept in the docs |
| Entity resolution | deterministic IDs + fuzzy suggestions, always reviewed, reversible merges | not a core ontology feature | separate tooling in pipelines |
| Time | system-time history in Core; **bitemporal** in the tax pack | named ontology versions (manual checkpoints) | edit history, time-series properties |
| Unstructured documents | PDF/DOCX → blocks → evidence links to objects | via other Microsoft IQ parts (Foundry IQ) | via AIP / document pipelines |
| Open standards | tax pack: OWL, SHACL, RDF; Core: JSON/GraphML only | **imports RDF/TTL/OWL**, exports RDF/TTL | proprietary model; OSDK, APIs, MCP |
| Agent access | Pip + deterministic ask (in-app only) | data agents, operations agents, ontology agent | AIP agents, **Ontology MCP** |
| Security | workspace roles, CSRF, scrypt, encrypted keys | Fabric permissions + OneLake RLS/OLS/CLS | ontology roles, markings, granular policies |
| Scale | one free instance; 600-node view cap | enterprise | enterprise |
| Cost to a client | open source, runs on free tiers | Fabric capacity licence | enterprise contract |

## 3. Where DataGram genuinely differs

- **Zero-modelling start.** Drop files and get a typed, linked, explained graph in minutes. Both
  vendors assume an ontology author or an existing semantic model. For SMBs and for first-week
  pilots this is the wedge.
- **Evidence-first semantics.** "Who said this value, in which file, on which row or page, and who
  disagreed?" is answered for every property. That matters in audit-heavy domains such as tax,
  finance and compliance.
- **Formal domain packs.** The IRS pack shows the same core carrying a bitemporal OWL/SHACL model.
  Neither vendor ships domain-specific packs at that depth.
- **Honest gap:** DataGram is a single-instance product with no live bindings, no action types and
  no external agent interface. It should not be pitched as a Fabric or Foundry replacement for an
  enterprise. Pitch it as the fastest route *from messy files to a governed ontology*, which can
  then be exported into those platforms.

## 4. The OKF naming collision

The repository's "OKF bundle v0.3" (`okf_bundle.py`, format id `org.dragdata.okf-bundle`) is a JSON
envelope for the tax graph. It predates Google's OKF and is **not** conformant with it.

**Decision: keep and extend, do not replace.** The JSON bundle carries things Google's OKF does not
define (bitemporal fields, provenance, a content digest, a JSON Schema) and has tests. But:

- In prose, call it the **"DataGram knowledge bundle"**. Keep the format id for backwards
  compatibility.
- Add a separate **Google OKF v0.1 producer**. It is small, and it puts DataGram's output directly
  into agent and Knowledge Catalog workflows (item 2 below).

## 5. What to adopt, in order

The rule applied: **replace only where the alternative is clearly better; otherwise extend.**
Nothing below replaces a working component. Every item uses open-source, free-tier tooling.

| # | Adopt | Inspired by | Why it matters | Effort | Replace or extend |
|---|---|---|---|---|---|
| 1 | **Export a workspace's discovered ontology as OWL + SHACL (Turtle)**, and instances as RDF | Fabric IQ RDF/OWL import; Netflix; our tax pack | Fabric IQ can *import* it today, so DataGram becomes the on-ramp into Fabric without a proprietary adapter. `rdflib` is already a dependency | ~1–2 days | extend |
| 2 | **Google OKF v0.1 export**: one Markdown concept file per object type and dataset (schema, keys, links, rationale), plus `index.md` and a `log.md` built from `ontology_changes` | Google OKF | Agent-readable context and Knowledge Catalog ingest. It is plain files, so it is free | ~1 day | extend |
| 3 | **DataGram MCP server**: read tools (search, object, neighbours, lineage, ask) and *propose-only* write tools that land in the review queue | Palantir Ontology MCP; Fabric data agents | Any agent (Claude, Copilot, Cursor) can use a client's graph with citations. This is the platform play | ~2–3 days | extend |
| 4 | **Action types**: declare the existing edits (merge, choose value, fix mapping, approve type) plus new ones as typed, validated, audited actions, with proposal → approval | Foundry action types; Fabric proposal-first; Netflix humans-as-approvers | Governance language that enterprises expect, and the safe way for agents to write | ~3–5 days | extend: wraps the current endpoints |
| 5 | **Typed LLM extraction for documents**: the LLM may only emit assertions whose type and property exist in the ontology, each with confidence and source span. Below threshold, it goes to review | Netflix "constrain stochastic tools with a type system" | Turns PDFs and DOCX into structured assertions, not just mentions, without hallucinated schema | ~3–4 days | extend |
| 6 | **Rules and metrics**: natural-language rules linked to types, compiled to SHACL checks where possible; named, governed aggregates (for example "overdue invoice total") | Fabric IQ rules and metrics | Agents and "ask" reuse one definition instead of re-deriving it | ~1 week | extend |
| 7 | **Valid time in Core**: lift the tax pack's two-clock model (`valid_from/to` next to system time) into assertions | our tax pack; Fabric/Foundry are weaker here | True "as of" questions; a real differentiator | ~1 week | extend |
| 8 | **Shared properties and interfaces** (for example `Party` over Customer/Vendor) | Foundry interfaces; Fabric inheritance | Cross-domain queries without remodelling | ~1 week | extend |
| 9 | **Live bindings** (Postgres/MySQL connectors queried in place, alongside upload) | Fabric data bindings | Enterprise data that cannot be copied | 2+ weeks | extend |
| 10 | **Insight flywheel**: confidence-scored correlation chains over object histories and conflicts, stored with their evidence; accepted ones become rules | Netflix correlation engine and flywheel | Moves the product from "graph" to "answers" | 2+ weeks | extend |

Items 1–3 are the recommended next sprint: about a week, no paid resources, and each one is
demo-able.

### Deliberately *not* replaced

| Component | Alternative considered | Verdict |
|---|---|---|
| Postgres as the system of record | RDF quad store (Netflix-style) or a graph DB | **Keep.** Postgres gives transactions, assertions and multi-tenant security on a free tier. *Project* to RDF for interoperability instead (item 1) |
| Deterministic key-based identity | ML entity resolution | **Keep** as the base layer. Add a learned matcher *only* as more review suggestions, later |
| Deterministic "ask" | LLM-only question answering | **Keep** as the grounded layer. An LLM planner can sit on top and call it (item 3) |
| The JSON knowledge bundle | Google OKF | **Keep both** (section 4) |
| NetworkX shortest path, `LIKE` search | graph DB, pgvector | Fine for the demo. Upgrade when a tenant outgrows it (already listed in `DATAGRAM_PRODUCTION_GAPS.md`) |

## 6. Positioning sentence

> DataGram turns a pile of business files into a governed, explainable ontology in minutes, with
> every value traceable to its source, and exports it in open standards that Fabric IQ, Foundry
> and AI agents can use.

## Sources

- Microsoft Learn, *What is Fabric IQ?* (updated 20 Nov 2026): https://learn.microsoft.com/en-us/fabric/iq/overview
- Microsoft Learn, *What is ontology (preview)?*: https://learn.microsoft.com/en-us/fabric/iq/ontology/overview
- Palantir, *Ontology core concepts*: https://palantir.com/docs/foundry/ontology/core-concepts/
- Palantir, *Ontology MCP*: https://palantir.com/docs/foundry/ontology-mcp/overview/
- Google Cloud, *Introducing the Open Knowledge Format* (12 Jun 2026): https://cloud.google.com/blog/products/data-analytics/how-the-open-knowledge-format-can-improve-data-sharing
- Netflix Technology Blog, *Ontology-Driven Observability: Building an End-to-End Knowledge Graph at Netflix Scale* (16 Oct 2026): https://netflixtechblog.com/ontology-driven-observability-building-an-end-to-end-knowledge-graph-at-netflix-scale-421392cf5adf

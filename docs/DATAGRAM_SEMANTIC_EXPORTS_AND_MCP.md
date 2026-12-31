# DataGram: open-standard exports and the MCP server

These three additions let a DataGram workspace be used *outside* DataGram, by ontology tools, by
Microsoft Fabric IQ and by AI agents. They do not change the system of record. They are read-only
projections, plus two propose-only writes that land in the review queue.

| Addition | Entry point | Standard |
|---|---|---|
| Ontology as OWL + SHACL, with optional instances | `GET /api/dg/workspaces/{ws}/ontology/export?format=ttl[&instances=true]` | W3C RDF 1.1 Turtle, OWL 2, SHACL, PROV-O |
| Open Knowledge Format bundle | `GET /api/dg/workspaces/{ws}/ontology/export?format=okf` (zip) | OKF v0.3 (Markdown + YAML front matter) |
| Hosted MCP | `POST /api/dg/mcp` with an agent token | Model Context Protocol over HTTPS |
| MCP server | `python -m dragdata.datagram.mcp_server --workspace ws_…` | Model Context Protocol over stdio |

Code: `src/dragdata/datagram/semantic_export.py`, `src/dragdata/datagram/mcp_server.py`. Tests:
`tests/datagram/test_semantic_export.py`, `tests/datagram/test_mcp_server.py`.

## 1. OWL + SHACL export

What is emitted, for every object type that has not been rejected:

| DataGram | RDF |
|---|---|
| object type | `owl:Class` with label, description, `dg:status`, `dg:origin`, `dg:objectCount` |
| property | `owl:DatatypeProperty` named `Type.property` (scoped per type until DataGram has shared properties), `rdfs:domain`, `rdfs:range` from the profiled type (`xsd:integer`, `xsd:decimal`, `xsd:date`, `xsd:dateTime`, `xsd:boolean`, `xsd:anyURI`, else `xsd:string`) |
| key property | `dg:keyProperty` on the class, and `sh:minCount 1` in the shape |
| link type | `owl:ObjectProperty` with domain and range, `dg:viaColumn`, `dg:rationale`; `sh:class` constraint in the source shape |
| column mapping | `dg:ColumnMapping` with source column, role, transform and the written rationale |
| shape | one `sh:NodeShape` per class: `sh:maxCount 1` per property (DataGram shows one current value and keeps conflicts separately) and `sh:datatype` where the profiled type is precise |
| with `instances=true` | each active object (up to 5,000) as an individual, its current values as typed literals, its links, and `prov:wasDerivedFrom` to every file that asserted one of its values |

IRIs are `https://dragdata.mashnu.ai/datagram/{workspace}/{Type}` and are built from stable
DataGram identifiers, so exporting the same workspace twice gives isomorphic graphs (tested).
A test also checks that the instance export **validates against its own SHACL shapes** with
pySHACL. A value that does not fit its column's profiled type is exported as a plain string, and
SHACL then reports it: the export does not hide data-quality problems.

**Microsoft Fabric IQ.** According to Microsoft's documentation, a Fabric IQ ontology item can
import RDF, Turtle and OWL into an empty ontology, and it reports which elements were preserved,
adjusted or unsupported. This export is designed for that path. **It has not been tried against a
real Fabric tenant**, because the project has none. Expect SHACL shapes and the `dg:` annotations
to be reported as unsupported or ignored, and classes, datatype properties and object properties to
carry over. Record the importer's report the first time it is run.

## 2. Open Knowledge Format (OKF) v0.3 export

OKF has moved from Google's `knowledge-catalog/okf` (v0.1, v0.2) to
`open-knowledge-format/open-knowledge-format`, which publishes **v0.3**. The bundle targets v0.3:

```
datagram-okf/
  index.md                 okf_version: "0.3", title, description  (bundle metadata, §8.1)
  log.md                   ontology change history, newest day first (§9, no front matter)
  object-types/index.md
  object-types/<Type>.md   type: DataGram Object Type   # Schema, # Relationships, # Sources
  datasets/index.md
  datasets/<name>-<id>.md  type: DataGram Dataset       # Schema (profile + mapping + why), # Quality
```

- Each concept has `type`, `title`, `description`, `resource`, `tags`, `generated: {by: datagram/<version>, at}`
  and `sources` (object types cite their datasets; datasets cite their uploaded file with
  `last_modified`). Footnotes keyed to `sources[].id` attribute claims, as §5.1 asks.
- `status` follows DataGram's review state: `approved` → `stable`, and `auto_approved` or
  `proposed` → `draft`. Rejected types are left out. No `verified` events are written, because
  DataGram does not yet record *which person* approved a type in a form that can be shared. The
  OKF trust tier is therefore "unverified", which is the honest answer.
- DataGram-specific values use the reserved extension prefix: `x-datagram-status`,
  `x-datagram-object-count`, `x-datagram-schema-version`, `x-datagram-sha256`.
- Editors' email addresses never appear. The log says "a workspace editor" (tested).
- The zip is byte-for-byte deterministic for an unchanged workspace (tested).

## 3. DataGram MCP server

```
DATABASE_URL=postgresql://… python -m dragdata.datagram.mcp_server --workspace ws_123 --actor claude-desktop
```

Claude Desktop / Claude Code configuration (`mcpServers` entry):

```json
{
  "datagram": {
    "command": "python",
    "args": ["-m", "dragdata.datagram.mcp_server", "--workspace", "ws_123", "--actor", "claude-desktop"],
    "env": { "DATABASE_URL": "postgresql://…" }
  }
}
```

| Tool | What it returns |
|---|---|
| `datagram_ontology` | object types (properties, key, counts) and link types with their rationale |
| `datagram_search` | objects matching text, optionally of one type |
| `datagram_get_object` | properties, conflicts, links and the source files behind each value |
| `datagram_neighbors` | linked objects, up to 3 hops |
| `datagram_path` | the shortest chain of links between two objects |
| `datagram_lineage` | file → row/page → mapping → property chains |
| `datagram_ask` | the deterministic question answering already in the app, with its plan and sources |
| `datagram_reviews` | the review queue |
| `datagram_export_ontology` | Turtle, or the OKF index and object-type documents |
| `datagram_propose_change` | **proposes only**: opens an `agent_proposal` review task and writes an audit event |
| `datagram_measures` | the workspace's metrics and rules with current results, and the objects behind one of them |
| `datagram_sql` | the rows of one [read-only SQL query](DATAGRAM_SQL.md) over the objects, or of a saved one by its name and inputs. Without a query, the tables and the saved queries there are |
| `datagram_function` | the answer of one of the [functions in code](DATAGRAM_CODE_FUNCTIONS.md#asking-a-function), with the records that it looked at. Without a name, the functions there are |
| `datagram_actions` | lists the workspace's defined actions with their input schemas and checks |
| `datagram_usage` | what feeds a type or property, and which metrics, rules, actions and interfaces use it |
| `datagram_submit_action` | **submits only**: validates the inputs and checks, then waits for a person to approve |

**Safety model.**

- **One workspace per process.** The workspace is fixed at start-up. No tool takes a workspace
  argument, unknown arguments are rejected, and objects from other workspaces answer "not found"
  (tested).
- **No direct writes.** The only write tool adds a review task, and repeating the same proposal is
  idempotent. A person resolves it with the normal review endpoint.
- **No data leaves through DataGram.** `datagram_ask` runs with external summaries switched off.
  The calling agent is the model.
- **Results are capped** at 60,000 characters, with a note telling the agent to narrow the query.
- Protocol: JSON-RPC 2.0 over stdio, one message per line. Supported protocol versions are
  2026-07-28 (no handshake), 2025-11-25, 2025-06-18, 2025-03-26 and 2024-11-05. It needs no new dependency.

## 4. Hosted MCP: agents over HTTPS

An owner creates a token under **Integrations, AI agents and programs**. The agent then uses the web app's own
address, with no Python and no database password on its machine:

```
claude mcp add --transport http datagram https://YOUR-HOST/api/dg/mcp --header "Authorization: Bearer dgat_…"
```

It offers the same tools as the local server. Code: `src/dragdata/datagram/agent_access.py`. Tests:
`tests/datagram/test_agent_access.py`.

| Rule | How it works |
|---|---|
| One workspace | The token decides the workspace. Nothing in the request can name another one |
| Two scopes | `read` opens the fourteen read tools. `propose` adds `datagram_propose_change` and `datagram_submit_action`. No scope can change the graph |
| Expiry | Required, from 1 to 365 days, 30 by default |
| Revoking | Works on the next request. A token also stops when the owner who made it leaves, is deactivated or is no longer an owner |
| Storage | Only a SHA-256 digest and the last four characters. The token is shown once |
| Record | Creating, revoking, proposing and submitting are in the audit log. Each token shows its last use and number of calls. Reads are counted, not logged one by one |
| Separation | An agent token opens this address and the one for [programs](DATAGRAM_LIBRARY.md), and nothing else of the web API. A browser session opens neither |

The transport is Streamable HTTP without sessions or an event stream, which the MCP specification
allows: protocol 2026-07-28 and the older handshake versions, one JSON-RPC message in, one JSON answer out, `405` for `GET` and `DELETE`. Requests from
other web pages (a foreign `Origin`) are refused, and a message may be at most 256 KB.

### Sign-in instead of a token

An app that supports the sign-in part of the MCP specification (OAuth 2.1) needs only the address
`https://YOUR-HOST/api/dg/mcp`. It opens DataGram in the browser, and a workspace owner chooses the
workspace, whether the app may propose changes, and how long the connection lasts. The connection then
appears in the same **AI agents and programs** list as the tokens, and every rule in the table above applies to it.

It is on only when DataGram knows its own public address: `DATAGRAM_PUBLIC_URL`, or the
`RENDER_EXTERNAL_URL` that Render sets by itself. Code: `src/dragdata/datagram/oauth.py`. Tests:
`tests/datagram/test_oauth.py`.

| Rule | How it works |
|---|---|
| Who the app is | The address of a metadata document that the app publishes (Client ID Metadata Document). DataGram reads it over public HTTPS only, without redirects, at most 16 KB |
| Where the answer goes | Only to a return address in that document, matched exactly. A program on the person's own computer may use any port, and the page then shows a warning |
| Proof | PKCE with S256 is required. A code lasts two minutes and works once |
| Renewal | An access token lasts an hour. A refresh token is replaced at each use |
| Reuse | A code used twice, or an old refresh token that comes back more than 30 seconds later, ends the connection |
| Storage | Codes and tokens are stored only as SHA-256 digests |

**Tested and not tested:** the whole flow is tested with a made-up app, on SQLite and Postgres and in a
browser. On 30 December 2026 three real clients connected to a server on the same machine, with made-up data:

| Client | How | What worked |
| --- | --- | --- |
| Official MCP library for Python, 2.4.1 | OAuth sign-in, with the consent given in a browser | All 16 tools listed, a search answered, an expired token renewed by itself |
| MCP Inspector, 2.21.0 | Token with `read` | 14 tools listed, a SQL question answered |
| Claude Code, 2.1.358 | Token | It says "Connected". No question was asked through it |

No client has connected over a public address yet, nor any chat app such as Claude on the web.

**Not yet done:**

- Dynamic client registration. The specification has deprecated it, and it would let anyone write to
  the database. Apps that need it can use a token.
- Limiting an agent to some object types or properties. Its token reads the whole workspace. A token for a
  [program](DATAGRAM_LIBRARY.md#a-token-for-chosen-parts) can be limited to chosen parts.
- A limit per token. The app's limit per network address applies.
- If `DRAGDATA_API_KEY_SHA256` is set, that gate reads the same `Authorization` header and refuses
  agent tokens. DataGram deployments do not need the gate.

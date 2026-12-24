# What depends on this?

Lineage answers "where did this number come from?". This answers the opposite question: "what
changes if I touch this?". Both answers are exact, and no AI model is called.

## Before a file is deleted

The delete button on **Uploads** first shows what the delete would do:

- how many objects of each type go away, change or stay as they are, and how many links go away;
- each metric and rule that would move, with its value now and after, and how many of its groups change.

DataGram works this out by deleting the file inside a database transaction, reading the results, and
taking the transaction back. It runs the same function as the real delete (`pipeline.remove_file`), so
the preview and the delete cannot follow different rules.

| Rule | How it works |
|---|---|
| Who | Owners, because only an owner can delete a file |
| Large files | A file with more than 60,000 values is not tried out. The dialog says so |
| Many metrics | The first 25 that use the data are worked out. The dialog says how many are left |
| Other work | On PostgreSQL the preview gives up after one second if a load is changing the same objects. Once it has started, a load that needs the same objects waits for it, about 7 seconds at most in the test below |
| Fresh | The numbers are true when the dialog opens. A file loaded before the owner confirms can change them |
| Failed | If the preview fails, the delete button stays off until a retry works |

## Before a file is uploaded

**Uploads, Preview a file** shows what a file would do, and stores nothing until you choose **Upload it**:

- whether it replaces an earlier version (the same file name), and which columns are gone or new;
- how many objects of each type are new, changed, removed or the same, and how many links come and go;
- each metric and rule that would move, with its value now and after.

It works like the delete preview. The file is loaded by the same function as a real upload
(`pipeline.write_extraction`), measured, and taken back.

| Rule | How it works |
|---|---|
| Who | Editors and owners. An editor from whom a property is hidden is refused, because "same" or "changed" would give hidden values away |
| Large files | Up to 5 MB. If the file and the version it replaces hold more than 60,000 values, only its columns are compared. A file with more than 500 columns is not looked at |
| Changes by others | The preview compares two views of the same moment. If someone uploads the same file name before you do, your upload replaces theirs |
| Same content | A file that is already here changes nothing, and the preview says so |
| Other work | As with a delete, it gives up after one second if a load is changing the same objects |

It does not count possible duplicates, which are looked for after a load. The call is
`POST /api/dg/workspaces/{ws}/uploads/preview?filename=...` with the file as the body.

## What uses a type or a property

**Ontology, What uses this** lists for each property of an object type:

- the files and columns it comes from, including a column in another table that links to the type, with a mark where a property that is in use has only one source;
- each interface, metric, rule, dashboard, saved exploration, saved query, action and automatic request that reads or changes it, and how. Only
  owners see the automatic requests, as on the page that lists them. A
  metric that is divided by another one also counts as a user of what the other one reads.

Rejecting a type shows the same list first. An AI agent gets it with the MCP tool `datagram_usage`.

## The whole flow at once

**Lineage** opens with a map of the workspace, read from left to right: pulls and files, the
[combined tables](DATAGRAM_COMBINED_TABLES.md) made from them, the object types they fill, and the metrics, rules, dashboards
and actions that use those. Choosing a step lights up everything it comes from and everything it reaches, and lists both.

- A combined table says when its last run failed or was held, and when a table it is made from is newer than that run.
- With more than 40 files, files that fill the same types are drawn as one step. A file that a combined table or a pull
  names keeps its own step.
- Only owners see pulls and automatic requests, as elsewhere. A reader with a hidden property or limited objects is refused.
- The map is drawn from the same definitions as "What uses this", so the two agree. The call is
  `GET /api/dg/workspaces/{ws}/flow`.

Open-source lineage tools were considered: Marquez with OpenLineage, DataHub and OpenMetadata, all under Apache 2.0. They
collect lineage from many separate systems, and each is a service of its own to host. DataGram already holds every
definition in one database, so it reads them there. Sending OpenLineage events to such a tool is not built.

Not on the map: schedules, saved or shared maps, and starting a run from it. Foundry's
[Data Lineage](https://www.palantir.com/docs/foundry/data-lineage/overview/) has more ways to
[colour its graph](https://www.palantir.com/docs/foundry/data-lineage/node-coloring/), such as permissions, build time and storage.

## Speed

Measured on one container with local PostgreSQL 16: a preview for a file of 12,000 rows and five
metrics takes about 7 seconds. Deleting rows had been slow because an index was missing (27 seconds
for the same file). The index is added when the app starts.

## Not covered

- What a scheduled pull would do. A pull that loses columns or half its rows waits for a person instead.
- CashFlow records. Deleting a file does not remove them.
- Exports, webhooks and saved links outside DataGram.

Code: `src/dragdata/datagram/impact.py` and `flow.py`. Tests: `tests/datagram/test_impact.py`, `test_flow.py` and `test_upload_preview.py`.

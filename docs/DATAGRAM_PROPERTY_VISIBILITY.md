# Who can see a property

A workspace owner can limit one property of an object type, such as a customer's phone number, to
**editors and owners** or to **owners only**. The setting is on the Ontology page, in the "Who sees
it" column. Everyone sees everything until an owner changes it.

`PUT /api/dg/workspaces/{ws}/ontology/types/{type_id}/visibility` with
`{"property": "phone", "visible_to": "viewer" | "editor" | "owner"}`

To show a value only to some people whatever their role, use a [security label](DATAGRAM_LABELS.md).

## What a limit covers

| Where | What a person below the limit gets |
|---|---|
| Object page, lists, lineage, history | The object without the value. The page names what is hidden |
| Source tables | The column stays, marked hidden. CSV export leaves it out |
| Search and row filters | A hidden value cannot be found by searching for it |
| Conflicts, actions, action history, requests | Entries that use the property are left out |
| Duplicate suggestions | Reasons that compare the property are left out |
| Metrics and rules | One that uses the property says so and gives no number |
| Downloading a source file | Refused if the file fed the property, or has not been read yet |
| Graph and ontology exports | Refused |
| Editing | They cannot set, undo or build an action or rule on the property |

**Agents count as viewers**, whoever created their token. So do webhooks: the message says the
property changed, and leaves out both values. Limited values are never sent to an AI service.

A property keeps its limit when it is renamed, under its former names too, and files uploaded later follow it.

## How it is built

- `visibility.py` holds one `View` per reader. The functions that return object data require a
  `View`, so a caller cannot leave it out by accident.
- A new endpoint is **closed by default** to anyone with something hidden, until it is added to
  `CLEARED`.
- `tests/datagram/test_visibility.py` calls every workspace `GET` route with every real id and fails
  if a hidden value appears in any response. It does the same for every agent tool that reads.

## Limits

- **Documents.** Text inside an uploaded PDF or Word file is not covered. If a contract mentions the
  phone number, people who can open the workspace can read it there. A [security label on the file](DATAGRAM_LABELS.md#whole-files) closes it.
- **Copies.** The limit is on one property of one type. The same number under another property, or in a
  column mapped to another type, needs its own limit. Typing the value into a note also gets round it.
- **Names and keys** cannot be limited, because they label the object everywhere.
- **Rows** are limited separately, for one member at a time: [who can see an object](DATAGRAM_ROW_LIMITS.md).
- **CashFlow pages** close completely to someone who cannot see one of the fields they show.
- **Past exports**, and webhook messages already sent, cannot be recalled. A message that still waits goes out without the value.

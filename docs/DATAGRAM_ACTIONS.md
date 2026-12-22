# DataGram actions

An action is a named, checked change to the graph, such as "Raise the credit limit". People run
actions from an object's page. AI agents submit them through MCP. Both use the same definition,
checks and history.

## What a definition holds

| Part | Meaning |
|---|---|
| Object type | The kind of object the action changes |
| Parameters | The inputs: text, number, date, yes/no, choice, or another object |
| Checks | Conditions on a property or an input, each with the message to show when it fails |
| Edits | Set a property (from an input, a fixed value, the date it is applied, or who asked), or add a link |
| Role | Who may run and approve it: editors, or owners only |
| Approval | Whether a person's request waits for someone else. An agent's request always waits |

Definitions are data. DataGram never evaluates code or expressions from them. Only owners can save
or retire one, and each save makes a new version.

## Life of a run

`waiting` becomes `applied` or `rejected`, and `applied` can become `undone`.

- Checks run when the request is made **and again when it is approved**, because the data may have
  changed. If a check fails at approval, nothing changes and the request stays open.
- If the definition changed after the request, the request must be made again.
- People cannot approve their own request unless they own the workspace.
- All edits in a run succeed together or not at all.
- Undo reverses the edits, newest first. It refuses if someone has changed the same value since.
- Pass an `idempotency_key` when submitting to make a retry safe.

One-off edits, manual links and approved agent proposals are stored in the same history and are
undone the same way.

## API

All paths start with `/api/dg/workspaces/{ws}`.

| Call | Role | Does |
|---|---|---|
| `GET /action-types` | viewer | List definitions |
| `PUT /action-types` | owner | Create one, or a new version of the one with the same `name` |
| `DELETE /action-types/{id}` | owner | Retire one. Its history stays |
| `POST /action-types/{name}/runs` | editor | Submit `{object_id, parameters, note, idempotency_key}` |
| `POST /reviews/{id}/resolve` | editor | Approve or reject a waiting run |
| `GET /action-runs?object_id=` | viewer | History |
| `POST /action-runs/{id}/undo` | editor | Undo an applied run |

```json
{
  "name": "raise_limit",
  "title": "Raise the credit limit",
  "object_type_id": "ot_...",
  "parameters": [{"name": "limit", "label": "New limit", "type": "number"}],
  "checks": [{"parameter": "limit", "op": "lte", "value": 10000, "message": "The limit cannot pass 10,000"}],
  "edits": [
    {"op": "set_property", "property": "creditLimit", "parameter": "limit"},
    {"op": "set_property", "property": "reviewedOn", "special": "today"}
  ],
  "required_role": "editor",
  "requires_approval": true
}
```

Check operators: `eq`, `ne`, `gt`, `gte`, `lt`, `lte`, `in`, `not_in`, `is_set`, `is_empty`. Values
compare as numbers when both sides are numbers. A missing value fails every comparison but `ne`,
`not_in` and `is_empty`.

## Limits today

- An action changes one object and its links. It cannot create or merge objects.
- Nothing is sent to outside systems yet.
- An editor can still edit a property directly, without the action's checks.

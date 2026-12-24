# DataGram actions

An action is a named, checked change to the graph, such as "Raise the credit limit". People run
actions from an object's page. AI agents submit them through MCP. Both use the same definition,
checks and history.

## What a definition holds

| Part | Meaning |
|---|---|
| Object type | The kind of object the action changes, or an [interface](DATAGRAM_INTERFACES.md#actions-on-an-interface) such as `Party` to cover several |
| Parameters | The inputs: text, number, date, yes/no, choice, or another object |
| Checks | Conditions on a property or an input, each with the message to show when it fails |
| Edits | Set a property (from an input, a fixed value, the date it is applied, or who asked), set a property on every [linked record](#changing-linked-records), add a link, or [create a record](#creating-a-record) |
| Role | Who may run and approve it: editors, or owners only |
| Approval | Whether a person's request waits for someone else. A request from an agent or from a [rule](DATAGRAM_AUTOMATIONS.md) always waits |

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

## Changing linked records

One action can also change the records linked to its object. "Stop credit" on a customer can put
each of that customer's open invoices on hold:

```json
{"op": "set_linked", "link_type_id": "lt_...", "property": "status", "value": "on hold",
 "only_if": {"property": "status", "op": "eq", "value": "open"}}
```

- The person who runs it sees the linked records first, and the run is refused if the list has changed
  since. The approver sees each one with its value now and after.
- If a different set of records is linked, or meets `only_if`, by the time someone approves, the
  approval is refused and the request must be made again. Nobody approves a list they did not see.
- Everything in the run is applied together and undone together. If any one of the records was
  changed again later, the undo is refused and nothing moves.
- A record that already has the value is left alone. If two edits reach the same property of the same
  record, the later one wins.
- An edit whose optional input is left blank changes nothing.
- The run appears in the history of every record it changed.
- One edit can change at most 200 linked records. More than that is refused, not cut short.
- The property must exist and cannot be the identity key.
- `then` goes one link further, and changes the records linked to the linked ones. "Stop credit" can then
  stop the shipments of that customer's invoices:

  ```json
  {"op": "set_linked", "link_type_id": "lt_invoice_customer", "then": {"link_type_id": "lt_shipment_invoice"},
   "property": "state", "value": "stopped", "only_if": {"property": "state", "op": "eq", "value": "ready"}}
  ```

  The records in between are not changed, and `only_if` is about the records at the end. The object
  itself is never one of them. All the rules above hold: the same preview, approval, undo and limit of 200.
  A second edit without `then` can change the records in between in the same run.
- `direction` (`out` or `in`) is needed only when the link joins two objects of the same type.
- An action on an interface names a [shared link](DATAGRAM_INTERFACES.md#links-that-the-types-share) in
  `link_type_id`, and leaves out `direction`. Each type then follows its own link.
- A person who cannot see the property on the linked type cannot run or approve the action, and does
  not see it in the list of actions.
- Each run keeps the list of properties it read and changed. Hiding one of them closes the run's
  history, undo and repeated requests, even if the action was redefined since.
- If two people change the same records at the same moment, one may be told to try again.

## Creating a record

An action can also create a record that is linked to its object, such as a follow-up on a customer or
an invoice typed in by hand:

```json
{"op": "create_object", "new_type": "Follow up", "link_name": "about",
 "values": [{"property": "subject", "parameter": "subject"}, {"property": "status", "value": "open"}]}
```

- Name a stored type with `object_type_id`, or a new kind of record with `new_type`. DataGram adds the
  new type, its properties and its link when the action is saved. Saving again reuses them.
- `link_type_id` picks a stored link. Without it, DataGram makes one, named by `link_name` if given.
- `key` names the input that identifies the record, such as the invoice number. If there is none, or
  it is left blank, DataGram gives a number such as `FU-Y9M33SY2`.
- A number that is already in use is refused, both when asked and when approved. Nothing is overwritten.
- Every value keeps who entered it and why. A file loaded later with the same number adds to the
  record, and a different value is shown as a conflict.
- Undo hides the record and its link. It is refused once anything else has changed the record, linked
  to it or merged it. After an undo, the same number can be used again.
- Requests from an agent or a rule wait for a person, who sees the new record before it exists.
- An action on an interface cannot do this. Nor can it create the CashFlow, tax and document types,
  which DataGram fills in itself.
- A person who cannot see one of the properties it fills in cannot run it or see its history.

Before going back to a version of DataGram without linked edits or created records, undo or keep a copy of the runs that
used them and retire those actions. An older version can neither run them nor check who may see their
linked values.

One-off edits, manual links and approved agent proposals are stored in the same history and are
undone the same way.

## One action on many objects

On the [Explore page](DATAGRAM_EXPLORE.md), **Run an action** changes every object that was found, such as putting all open
invoices of one customer on hold.

- First you see the list: each object with its value now and after, and those left out with the reason. A check that
  fails, or a value that is already there, leaves an object out.
- What runs is what was shown. If another object fits by then, or a value, the action or an input has changed, nothing
  happens and you look at the new list.
- Either all of them are changed or none is. One request can change at most 200, so a person can still read the list.
- If the action needs approval, all of them are one request. The checks run again on approval, and one object that fails
  stops the whole request, with its name.
- Each object has its own run, in its own history, and can be undone by itself. **Undo all of them** undoes the rest
  together. If one was changed again since, nothing is undone.
- Only actions that fill in properties can do this. One that links, creates or changes other records runs on one object
  at a time, and so does one on objects of several types at once.
- On a 4-core container with PostgreSQL 16, 193 objects took about five seconds. Free hosting is slower.

## API

All paths start with `/api/dg/workspaces/{ws}`.

| Call | Role | Does |
|---|---|---|
| `GET /action-types` | viewer | List the definitions that use nothing hidden from the reader. `applies_to` holds the types each one works on |
| `PUT /action-types` | owner | Create one, or a new version of the one with the same `name` |
| `DELETE /action-types/{id}` | owner | Retire one. Its history stays |
| `GET /action-types/{name}/linked?object_id=&given=` | viewer | The linked records it would change now. `given` names each optional input that is filled in |
| `POST /action-types/{name}/runs` | editor | Submit `{object_id, parameters, note, idempotency_key, linked}`. `linked` is optional: the record ids that were shown, one list for each linked edit |
| `POST /reviews/{id}/resolve` | editor | Approve or reject a waiting run |
| `GET /action-runs?object_id=` | viewer | History |
| `POST /action-runs/{id}/undo` | editor | Undo an applied run |
| `POST /explore/actions/{name}/plan` | editor | What it would do to every object of `explored`, given as for `/explore`, with `parameters`. Changes nothing |
| `POST /explore/actions/{name}/runs` | editor | The same body with `shown` from the plan and `together`, a name of your choice. Sending it again changes nothing twice |
| `POST /action-runs/undo` | editor | Undo every run with the same `together` |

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

## Webhooks

Owners add webhooks on the Integrations page. DataGram then sends a signed message when a change is
applied or undone. A request that is waiting or rejected sends nothing. A third event,
`cashflow.follow_up`, is sent when a person sends a [CashFlow follow-up](CASHFLOW_INTELLIGENCE.md#follow-ups).

- Messages follow the open [Standard Webhooks](https://www.standardwebhooks.com/) scheme. The headers
  are `webhook-id`, `webhook-timestamp` and `webhook-signature`, so its free libraries can verify them.
- The message is saved together with the change, so none is lost if the server restarts.
- A failed delivery is tried six times over about 15 hours, with the same `webhook-id`. Receivers
  should ignore an id they have already handled, and should reject old timestamps.
- Only public HTTPS addresses are allowed, and redirects are not followed.
- The signing secret is shown once and stored encrypted. Only owners can see webhooks.

```json
{
  "type": "action.applied",
  "timestamp": "2026-12-22T18:14:03+00:00",
  "data": {
    "workspace_id": "ws_...", "run_id": "run_...", "action": "raise_limit", "requested_via": "agent",
    "object": {"id": "obj_...", "type": "Customer", "key": "c1", "title": "Asha Traders"},
    "changes": [{"op": "set_property", "property": "creditLimit", "previous": 5000, "value": 9000}]
  }
}
```

A change to a linked record also carries its own `object`, with the id, type, key and title. So does
`create_object`, which lists the new record's `values`. One that viewers cannot see is marked `hidden`.

## Limits today

- An action changes one object, its links and the records one or two links away, or fills in properties on up to 200 objects at once. It can create records linked to that object. It cannot merge objects.
- Webhooks tell another system about a change. They do not read its answer back into the graph.
- Merges made from a duplicate review or the Merge button have their own undo. They are not in this
  history and send no webhook.
- An editor can still edit a property directly, without the action's checks.

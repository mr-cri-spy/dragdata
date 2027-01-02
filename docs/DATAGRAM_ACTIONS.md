# DataGram actions

An action is a named, checked change to the graph, such as "Raise the credit limit". People run
actions from an object's page. AI agents submit them through MCP. Both use the same definition,
checks and history.

## What a definition holds

| Part | Meaning |
|---|---|
| Object type | The kind of object the action changes, or an [interface](DATAGRAM_INTERFACES.md#actions-on-an-interface) such as `Party` to cover several |
| Parameters | The inputs: text, number, date, yes/no, choice, another object, or a file. One can take [several values or records](#several-values-and-files). Each can [start with a value, be asked for only when it matters, or offer only some records](#a-form-that-adapts) |
| Lookups | Up to five values found when the action runs: what a [saved query](#values-that-a-saved-query-works-out) works out, a property of a [chosen record](#values-from-a-chosen-record), or what a [formula](#values-from-a-formula) gives |
| Checks | Conditions on a property, an input, a lookup or [who asks](#checks-with-alternatives), each with the message to show when it fails |
| Edits | Set a property (from an input, a lookup, a fixed value, the date it is applied, or who asked), set a property on every [linked record](#changing-linked-records), add a link, [create a record](#creating-a-record), or [remove a link or delete the record](#removing-a-link-or-deleting-a-record) |
| Starts from | A record that is there, or [nothing](#creating-a-record-on-its-own) when the action creates one on its own |
| Notes | Who is [told in the app](#telling-people) once it is applied, and what |
| Role | Who may run and approve it: editors, or owners only |
| Approval | Whether a person's request waits for someone else. A request from an agent or from a [rule](DATAGRAM_AUTOMATIONS.md) always waits |

Definitions are data. DataGram never evaluates code or expressions from them. Only owners can save
or retire one, and each save makes a new version. They can do so in a [draft](DATAGRAM_DRAFTS.md) too.
The [team of a folder](DATAGRAM_LABELS.md#the-team-of-a-folder) can ask for a change to an action in it, which waits until an owner approves it.

## Life of a run

`waiting` becomes `applied` or `rejected`, and `applied` can become `undone`.

- Checks run when the request is made **and again when it is approved**, because the data may have
  changed. If a check fails at approval, nothing changes and the request stays open.
- If the definition changed after the request, the request must be made again.
- People cannot approve their own request unless they own the workspace.
- All edits in a run succeed together or not at all.
- Undo reverses the edits, newest first. It refuses if someone has changed the same value since.
- Pass an `idempotency_key` when submitting to make a retry safe.

## A form that adapts

An owner sets this for each input under **More…** when defining the action.

- **Starts with.** What the input holds when the form opens: a value, a property of the record, today's date, or the
  email address of who asks. The person can change it. It only helps to fill in the form: a request through the API that
  leaves the input out is not given it, because nobody saw it.
- **Ask for it only if.** A condition on an input above it, on a property of the record, or on who asks. While it does
  not hold, the input is not shown, is not required, and is refused when it is sent all the same. Through the API up to
  five conditions can be given, and all of them must hold.
- **Only those where.** For an input that takes a record of one type: which ones can be chosen, such as open invoices, or
  those of at least the amount filled in above. The form lists the ones that fit, 20 at a time, and reads at most
  20,000 records to find them. Through the API up to five conditions can be given.
- **Heading above it** and **Help next to it.** A long form is easier to read in parts. A heading counts for its input and
  those after it, until the next one. Agents are given the help as well.

These are rules, not only help on the page. They hold when the request is made and again when it is approved, for people,
agents and other programs. If the record changed in between and another input is needed by then, the approval says which
one. A property that is hidden from some members cannot decide which records can be chosen, as the list would tell its
value. When it is hidden later, the action is refused.

An action whose form depends on the record itself runs on one record at a time, and a rule cannot ask for it.

## Several values, and files

An input can take a list. An owner ticks **Several** next to it, or sets `"several": true`. The person then writes one
value on each line, ticks more than one choice, or chooses more than one record.

- A list of text, numbers, dates or choices is saved in a property that [holds a list](DATAGRAM_MODELLING.md#properties-that-hold-a-list). If the
  action is the first to fill in the property, it becomes one. If the property holds one value, the
  action cannot be saved.
- A list of records adds or removes a link to each of them, all or none. Those that are linked already stay as they are.
- A [check](#checks-with-alternatives) on the input holds only if *every* value meets it, so one good value cannot carry a bad one through. "Is" and "is
  not", next to such an input, ask whether it has the value. Deciding what to ask for works as for any list: one value is enough.
- An input takes up to 100 values, and each is kept once. A saved query, a formula, a function and the number of a new record
  take one value, so they cannot use a list.

An input of the kind **A file** takes a file, such as a signed contract, for a property that
[holds one](DATAGRAM_MODELLING.md#properties-that-hold-a-file), of the object or of the record that the action creates. What follows holds for each file.

- The file is uploaded as soon as it is chosen, and stays apart until the action is applied. Only the person who uploaded it
  can use it, and once. If the action is refused by a check, the same file can be sent again.
- While the request waits, whoever can see it in the review queue can open the file. Approval puts it on the record. Rejection
  deletes it, and a file that no action took is deleted a day after the upload. If the
  storage does not answer then, the file goes on counting for the workspace's storage, and DataGram tries again every hour.
- With **Several**, it takes up to 50 files, for a property that holds [several](DATAGRAM_MODELLING.md#properties-that-hold-a-list). They go beside those that the
  record has already, all or none: if one of them is not there any more, or there is no room for all, nothing is changed.
- Undo takes the files off the record. They stay in the record's earlier files, as with any attached file.
- AI agents and rules cannot give a file. A [program](DATAGRAM_LIBRARY.md#attached-files) can. An action that asks for one runs on one object at a time.

## Checks with alternatives

A check passes when its condition holds, or one of up to five alternatives: "the discount is at most 10, **or** the role
of who asks is owner". A condition can compare with a value, with another input ("the end is after the start") or with a
property of the record. Next to a blank there is nothing to compare with, so it does not hold.

Each alternative can hold up to six conditions that must all be true: "the discount is at most 10, **or** the role of who asks
is owner **and** a reason is filled in". For an input that takes several values, each of them has to pass the whole check:
"Pune **or** Goa" lets a list with both through, and none with Delhi in it. Any mix of "and" and "or" can be written this way, so there are no brackets within
brackets.

"Looks like" compares a text with [a shape](#what-a-text-looks-like).

A condition on who asks reads their email address, their role in the workspace, or whether they are in the
[team of a folder](DATAGRAM_LABELS.md#the-team-of-a-folder), as it is at that moment: "the amount is at most 50,000, **or** who
asks is in the team of Accounts". The team of a folder is also that of the folders inside it. An owner is in a team only if the
team names them. A folder whose team an action asks about cannot be deleted. On
approval it is still about who asked, not who approves. An agent or a rule is not a person, so no such condition holds
for it, "is not" neither.

## What a text looks like

"Looks like" and "does not look like" compare the whole text with a shape. It is written as an example, not as a regular
expression, so that anyone can read it and none can slow the server down.

| In the shape | Stands for |
|---|---|
| `A` | One letter |
| `9` | One digit |
| `X` | One letter or digit |
| `?` | Any one sign |
| `*` | Any number of signs, or none |
| Anything else | Itself. A small `a` or `x` is that letter. `\` before a sign makes it stand for itself |

A PAN is `AAAAA9999A`, a GSTIN `99AAAAA9999AXZX` and an invoice number perhaps `INV-*`. Capitals make no difference. It checks
the look only, not whether such a PAN exists. A blank does not look like anything, so for an input that can be left out, add "or it is empty".
The same two comparisons work in Explore, metrics and rules, for example to count the customers whose PAN looks wrong.

## Values that a saved query works out

A check often needs more than the object itself: what a customer owes over all of their invoices, or how many orders are
late. An owner can let a [saved SQL query](DATAGRAM_SQL.md#inputs-and-saved-queries) work that out when the action runs. A check can
then refuse the action, and an edit can write the value. This is what a function behind an action does in Foundry, with SQL
for the function.

On the Ontology page, under **Actions**, choose **Look up a value** in a new action. Pick the query and say what fills in
each of its inputs: the object's own `_id`, one of its properties, something the person fills in, today's date or a fixed
value. The query has to give one value.

- The person sees the value before they send the request, and the reviewer sees the values that will be written. They are
  worked out again when the action runs and again on approval. If a value that would be written is not the same as the
  one shown, the action is refused and says so.
- Runs of the same action wait for each other, so two orders at once cannot both pass a limit that only one of them fits.
  Another action, an import or an edit by hand can still change the records in between.
- The query sees only what every member may see. If it reads something that is hidden from some members, the action is
  refused for everyone until an owner changes it.
- While an action uses a query, only an owner can change or delete that query.
- An empty answer counts as blank: a check on it fails, except "is empty" and "is not", and nothing is written.
- It has two seconds to read the objects and two for the query. Such an action runs on one object at a time, and a rule
  cannot ask for it yet.

## Values from a chosen record

A new order often takes its price from the product that the person picks. A lookup can read one property of a chosen record:

```json
"parameters": [{"name": "product", "type": "object", "object_type_id": "ot_product"}],
"lookups": [{"name": "price", "chosen": "product", "property": "price", "type": "number"}]
```

- The input must be for one type, or one interface, so that the property is known.
- It works like a value from a saved query: shown first, read again when the action runs and on approval, and refused if a
  value to be written changed in between. It can also be used in a check.
- Unlike a saved query, it also works in an action that [starts from nothing](#creating-a-record-on-its-own).
- If the property is hidden from the person, so is the action.
- On the Ontology page, add an input of the kind **Record to read**, or say which type a link goes to. Then choose
  **Look up or work out a value**.

## Values from a formula

An order line is worth its price times its quantity. A lookup can work that out with a [formula](DATAGRAM_FORMULAS.md):

```json
"parameters": [{"name": "product", "type": "object", "object_type_id": "ot_product"}, {"name": "quantity", "type": "number"}],
"lookups": [
  {"name": "price", "chosen": "product", "property": "price", "type": "number"},
  {"name": "worth", "formula": "round(price * quantity, 2)", "type": "number",
   "inputs": [{"name": "price", "lookup": "price"}, {"name": "quantity", "parameter": "quantity"}]}
]
```

- `inputs` says what each name in the formula stands for: an input of the action (`parameter`), a `property` of the record,
  a fixed `value`, `"special": "today"`, or what a `lookup` above it found. A saved query can use an earlier lookup the same way.
- It has the operators and functions of a formula on a type, but cannot add up linked records. Use a saved query for that.
- If a value it needs is missing, the result is empty, never zero. `first(discount, 0)` says otherwise.
- It works like the other lookups: shown before the action runs, usable in a check and in what is written, and worked out
  again on approval. If the result to be written is no longer the same, the action is refused.
- A formula that cannot work, or that gives a date where a number is promised, is refused when the action is saved.
- It cannot use a property that is hidden from some members.
- It also works in an action that [starts from nothing](#creating-a-record-on-its-own), without properties.
- On the Ontology page, choose **Look up or work out a value**, then **A formula**. The names it can use are listed below it.
  An input that only the formula needs, such as a discount, is marked **Only used below** under **More…**, and is not saved.

## Values from a function

A [function in code that reads records](DATAGRAM_CODE_FUNCTIONS.md#one-value-from-other-records) can give the value too:

```json
{"name": "open", "label": "Still open", "function": "owes", "type": "number",
 "inputs": [{"name": "customer", "special": "object_id"}]}
```

An input for a record is the object itself, or an input that holds a chosen record. What it gives is shown first and worked
out again, as with a saved query. If an input that it needs is blank, so is the value. It works on one type, not on an interface.

## Telling people

The bell at the top of every page lists what the app tells you:

- **To approve**: someone asks for a change that you may approve. One note stands for all waiting requests of an action,
  says how many there are, and goes away once none waits.
- **Approved** or **Rejected**: what became of your own request.
- **A note from an action**, which its owner defines:

  ```json
  "notify": [{"to": "owners", "message": "{by} raised the limit of {record} to {limit}"},
             {"members": ["asha@example.com"], "message": "{record} has a new limit"}]
  ```

  `to` is `submitted_by`, `owners` or `editors` (owners too). `members` names people by email address, and they must be
  members of the workspace. `property` names a property of the record that holds a member's email address, such as
  `"property": "assignedTo"`. It is read after the change, so an action that hands a record to someone can tell that person.
  A value that is no member's address tells nobody. A message can name the inputs and lookups of the action, `{record}` and `{by}`. An action holds up to five.

A note is saved with the change, so there is never one without the other. It is written once the action is applied, not when
it is asked for. Whoever makes a change is not told about it as an owner or editor. One action on many objects gives one note.

Someone who may not see the change does not see its note either, and that is asked each time they look. Limited members get
none.

**An email when notes wait.** Each member can tick "Email me when something waits here" under the bell, for one workspace at
a time. It starts off. The email says how many notes wait and links to them. It never says what they say, because a mailbox
does not ask who may see a value. The next one comes after 15 minutes at the earliest. What was read by then, or may not be
seen, is not counted. A failed email is tried again four times, and the bell says so.

It needs a mail server, which whoever runs DataGram [sets once](DATAGRAM_DEPLOYMENT_GUIDE.md#email). Without one the choice is
not shown. It is also off where anyone can sign up, because there nobody has shown that an address is theirs. There are no
phone messages, and a note goes to members only, never to an outside address.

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

### A value of its own for each linked record

Instead of one value for all, a [function in code](DATAGRAM_CODE_FUNCTIONS.md) can work out what each record gets. "Record
a payment" on a customer then spreads what came in over that customer's invoices, the oldest first:

```python
def spread(received: number, open: list[number]) -> list[number | None]:
    """What each invoice gets of a payment, the first one first."""
    out = []
    for amount in open:
        part = min(received, amount)
        received -= part
        out.append(part if part > 0 else None)
    return out
```

```json
{"op": "set_linked", "link_type_id": "lt_...", "property": "paid",
 "each": {"function": "spread", "sort_by": "dueDate",
          "inputs": [{"name": "received", "parameter": "received"}, {"name": "open", "linked": "amount"}]}}
```

- The function gets lists with one value for each record (`linked`), next to inputs of the action, properties of the
  object, looked up values, today or a fixed value. `sort_by` says in which order the records come. Those without a
  value there come last.
- It gives a list back, as long as there are records and in the same order. A blank in it leaves that record as it is.
  A list of another length is refused.
- **Every value is shown first**, to the person who runs it and to the approver. If a record, an input or the function has
  changed by then and a value would come out different, nothing is done.
- **Unknown is not left out.** If a record has no value for a list that does not take blanks, the action is refused and
  says which input is missing it.
- What a member is not allowed to see cannot be handed to the function, as its answer is written where others see it.
- It runs once over all records of the edit, at most 200. Two such edits in one action do not see what the other writes.
- On an [interface](DATAGRAM_INTERFACES.md) every type has to have the properties it uses, under the same name.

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

### Changes that a function decides

A [function in code](DATAGRAM_CODE_FUNCTIONS.md#a-function-that-decides-everything-an-action-changes) can decide everything that
an action does: which records to change, create, link or delete.

```json
{"op": "by_function", "function": "settle",
 "inputs": [{"name": "customer", "special": "object_id"}, {"name": "received", "parameter": "received"}]}
```

- It is the only edit of its action. The action still has its inputs, looked up values, checks, role, approval and notes.
- An input for a record is the object itself (`object_id`), or an input of the kind `object` with an `object_type_id`.
- **The whole list is shown first**, to the person who runs it and to the approver. When it is applied, every record that the
  function read is locked and the function runs again. If the list is no longer the same, nothing is done.
- All of it happens or nothing does, it is one run in the history, and one undo takes it back.
- A person who cannot see a property that the function read or set cannot run the action or see that run.
- It works on one type and not on an interface, needs a record to start from, and runs on one object at a time. A rule cannot
  ask for it. An agent can, and a person approves.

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
- A number that is already in use is refused, both when asked and when approved. Nothing is overwritten, unless the action
  says to [change the record that is there](#creating-or-changing-whichever-fits).
- Every value keeps who entered it and why. A file loaded later with the same number adds to the
  record, and a different value is shown as a conflict.
- Undo hides the record and its link. It is refused once anything else has changed the record, linked
  to it or merged it. After an undo, the same number can be used again.
- Requests from an agent or a rule wait for a person, who sees the new record before it exists.
- An action on an interface cannot create a linked record. It can create one [on its own](#creating-a-record-on-its-own).
- No action can create the CashFlow, tax and document types, which DataGram fills in itself.
- A person who cannot see one of the properties it fills in cannot run it or see its history.

## Creating a record on its own

"Add a customer" has no record to start from. Such an action has `"starts_from": "nothing"`, creates one record of its
own type, and is run from the Ontology page, the API or MCP without an `object_id`:

```json
{"name": "add_customer", "title": "Add a customer", "object_type_id": "ot_customer", "starts_from": "nothing",
 "parameters": [{"name": "number", "type": "text"}, {"name": "name", "type": "text"}],
 "edits": [{"op": "create_object", "object_type_id": "ot_customer", "key": "number",
            "values": [{"property": "name", "parameter": "name"}]}]}
```

- It can also link the new record to records the person chooses, with `add_link`.
- Its checks can only be about what the person fills in. It cannot use a saved query, because there is no record to ask about,
  but it can read a property of a [chosen record](#values-from-a-chosen-record) and use a [formula](#values-from-a-formula).
- On an [interface](DATAGRAM_INTERFACES.md#actions-on-an-interface) such as `Party`, the person also chooses the type, in
  an input called `_type`. The shared names are saved under each type's own property.
- A rule cannot ask for one, because a rule always finds a record first.
- Numbers, approval, conflicts and undo work as in [Creating a record](#creating-a-record).

## Creating or changing, whichever fits

"Record this month's rent for flat 12" should work whether or not somebody did so before. With `"if_exists": "change"`, an
action that creates a record changes the one that has the number already, and creates one only if there is none:

```json
{"op": "create_object", "object_type_id": "ot_invoice", "link_type_id": "lt_...", "key": "number", "if_exists": "change",
 "values": [{"property": "amount", "parameter": "amount"}]}
```

- It needs a `key`. If that input is optional and left blank, a new record is created with a number from DataGram.
- Only the values that differ are changed, and an input that is left blank changes nothing. The record is linked to the
  object if it is not yet. If nothing is left to do, it says so.
- The person sees which of the two it is before running it, with the values the record holds now. If a record with the
  number is added or goes away between looking and running, or before the approval, nothing happens and it is asked again.
- A program that runs it without looking first can leave out `fits`, and gets whichever is right at that moment.
- The number of a deleted record is refused, and so is that of one that was merged into another.
- Undo puts back what this run did: the earlier values if it changed the record, and hides the record if it created it.
- It works in an action on an object, and in one that starts from nothing, also on an interface.
- In Foundry the person picks the record to change, or none for a new one. Here the number decides.

## Removing a link or deleting a record

An editor can do both by hand on a record's page: the cross on the **Links** tab, and **Delete**. An owner can also make
them part of an action:

```json
{"op": "remove_link", "link_type_id": "lt_...", "parameter": "invoice"}
{"op": "delete_object"}
```

- **A file does not undo a person's decision.** A removed link stays removed when a file states it again, and a deleted
  record stays deleted when a file with its number is loaded.
- A deleted record disappears from lists, search, metrics, questions, exports and the graph, with its links. Its page
  still opens by its address, and shows its history. "As of" an earlier day still shows it.
- Undo brings it back with what the files say **by then**. If no file or person holds anything about it any more, it stays hidden.
- The number of a deleted record cannot be given to a new one. Undo the deletion instead.
- `remove_link` is refused if the two records are not linked that way, both when asked and when approved. Its undo is
  refused if the same link was added again since, or if the link's limit is already used up.
- An action that deletes can first set properties, such as why. It cannot also link or create.
- The CashFlow, tax and document records, and the links CashFlow works out, cannot be deleted or removed this way.
- An agent can only ask. A person approves.

Before going back to a version of DataGram without linked edits, created records, records that are created or changed, removed links, deleted records, notes,
values from a chosen record, a formula or a function, changes that a function decides, a form that adapts or a check with an alternative, undo or
keep a copy of the runs that used them and retire those actions. An older version can neither run them nor check who may
see their linked values, and may show a deleted record or a removed link again when a file states it.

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
- Only actions that fill in properties or delete can do this. One that links, creates or changes other records runs on one object
  at a time, and so does one with a looked up value, or on objects of several types at once.
- On a 4-core container with PostgreSQL 16, 193 objects took about five seconds. Free hosting is slower.

## API

All paths start with `/api/dg/workspaces/{ws}`.

| Call | Role | Does |
|---|---|---|
| `GET /action-types` | viewer | List the definitions that use nothing hidden from the reader. `applies_to` holds the types each one works on |
| `PUT /action-types` | owner | Create one, or a new version of the one with the same `name` |
| `DELETE /action-types/{id}` | owner | Retire one. Its history stays |
| `GET /action-types/{name}/linked?object_id=&given=` | viewer | The linked records it would change now. `given` names each optional input that is filled in |
| `POST /action-types/{name}/worked-out` | viewer | What its lookups find for `{object_id, parameters}`, and why it would be refused, if so. Also the `changes` that a function decides, with their `code`. Changes nothing |
| `POST /action-types/{name}/fits` | viewer | For the same body, the records it would [change and not create](#creating-or-changing-whichever-fits), or why it would be refused. Changes nothing |
| `POST /action-types/{name}/form` | viewer | For the same body, which inputs are `asked` for, and what each has at the `start`. Without an `object_id`, what depends on the record is blank. Changes nothing |
| `POST /action-types/{name}/choices` | viewer | The records that can be chosen for one input: the same body with `parameter` and a search text `q`. `more` says that there may be others. Changes nothing |
| `POST /objects/{id}/delete` | editor | Delete a record. The answer holds the `run_id` to undo |
| `POST /links/{id}/remove` | editor | Remove a link, in the same way |
| `POST /action-files?filename=` | editor | Upload the body as a file for an input. The `value` in the answer is what the input is given |
| `GET /action-runs/{id}/files/{file}` | viewer | A link, for two minutes, to a file that waits with a request |
| `POST /action-types/{name}/runs` | editor | Submit `{object_id, parameters, note, idempotency_key, linked, worked_out, fits}`. `linked` is optional: the record ids that were shown, one list for each linked edit. `worked_out` is optional too: the values that were shown and will be written, by the name of the lookup, and for a function that decides the changes their `code` as `code:`. `fits` is optional as well: for each record to create, the id of the one that was shown as there already, or `null`. An action that starts from nothing takes no `object_id` |
| `POST /reviews/{id}/resolve` | editor | Approve or reject a waiting run |
| `GET /action-runs?object_id=` | viewer | History |
| `GET /notices` | viewer | Your own latest 50 notes, and how many are unread |
| `POST /notices/read` | viewer | Mark yours as read: `{"ids": [...]}`, or `null` for all |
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

With a saved query, the definition also holds:

```json
"lookups": [{"name": "owes", "label": "Owes in total", "query": "sq_...", "type": "number",
             "inputs": [{"name": "customer", "special": "object_id"}, {"name": "more", "parameter": "amount"}]}],
"checks": [{"lookup": "owes", "op": "lte", "value": 400000, "message": "That is over the credit limit"}]
```

With a form that adapts, and a check with an alternative:

```json
"parameters": [
  {"name": "city", "start": {"property": "city"}},
  {"name": "why", "type": "choice", "choices": ["asked", "other"], "start": {"value": "asked"}},
  {"name": "reason", "asked_if": [{"parameter": "why", "op": "eq", "value": "other"}]},
  {"name": "invoice", "type": "object", "object_type_id": "ot_...", "only": [{"property": "status", "op": "eq", "value": "open"}]}
],
"checks": [{"parameter": "city", "op": "ne", "with_property": "city", "message": "Only an owner can confirm the same city",
            "either": [{"person": "role", "op": "eq", "value": "owner"}]}]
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

- An action changes one object, its links and the records one or two links away, or fills in properties on, or deletes, up to 200 objects at once. It can create records linked to that object, or one record on its own, or change the one that has the number already. It cannot merge objects.
- An input for yes or no holds one value. An input for files takes up to 50, and any other list up to 100 values.
- What an action works out comes from a saved query, a formula or a function in a small part of Python, without libraries. One with any of these cannot run on many objects at once, and a rule cannot ask for it.
- Notes go to members only, in the app. An email says that something waits, not what, and needs a mail server. There are no phone messages.
- Webhooks tell another system about a change. They do not read its answer back into the graph.
- Merges made from a duplicate review or the Merge button have their own undo. They are not in this
  history and send no webhook.
- An editor can still edit a property directly, without the action's checks.

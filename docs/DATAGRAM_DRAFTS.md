# Drafts: several changes to definitions at once

Some changes only make sense together: a new formula, the metric that adds it up, and a clearer name for a column.
In a draft you make them one after the other, look around as if they were made, and then make all of them in one go.
Until then nobody else sees any difference, unless you share the draft. It is the same idea as a branch in Foundry, for definitions.

## Working in one

1. On the Ontology, Metrics or Dashboards page choose **Work in a draft** and give it a name. Editors and owners can.
   Owners also find it on the Datasets page.
2. Change definitions as usual. Each one is added to the draft instead of being made. A change can build on an earlier
   one, such as a metric over a formula, or a dashboard over a metric, that only the draft has.
3. A bar above every page says that you are in a draft. Ontology, Metrics, Dashboards and Explore show the workspace as
   the draft would have it, with real numbers, and so does the list of combined tables. Everything else is live.
4. **See changes** lists them, and **See what would change** gives every metric and rule whose value or groups differ.
   An owner also sees which [checked questions](DATAGRAM_CHECKED_QUESTIONS.md) would get a wrong answer.
5. **Make all changes** makes all of them, or none. Where [an owner approves changes](DATAGRAM_REVIEWED_CHANGES.md), it
   says **Ask an owner to approve** instead. The owner finds the draft in the review queue, can look around in it, and
   decides about all of it at once.

**Leave** takes you back to the live workspace, and the draft stays. You can remove one change, take back a draft that
waits for an owner, or discard it.

## Several people in one

Whoever started a draft can tick **Let the other editors and owners work in it too** under **See changes**. They then find it
under **Work in a draft**.

- Each change keeps the name of who made it, and is made with that person's rights.
- Everyone who works in it can add and remove changes. Only the person who started it, or an owner, finishes or discards it.
- Who finishes or approves a draft makes the changes that are on their card. If it was changed meanwhile, that is refused and
  they look again. A program that approves over the API sends the `seen` of the task, and one that finishes a draft with
  changes of others the ids of the changes it looked at.
- If an editor started it and others added something, an owner has to approve it, also where changes are not reviewed
  otherwise. So nobody makes with a colleague's rights what they could not make themselves.
- What an owner adds about an action or an automatic request is shown to the others as "A change to an action", without
  details. For them the pages also show actions as they are now, without the properties that such an action would add.
- How a value is shown can name the value. Where something is hidden from the reader, a change of the format is told without
  details for a hidden property, and for one that only the draft has under that name.
- When two people save at the same moment, the second change is tried again on top of the first. Who has the draft open
  is told within 15 seconds that somebody changed it.

## What it checks

- A change is tried on top of the others before it is added, so what could never be made is refused at once.
- A change that another one needs cannot be removed first. The message names the one that needs it.
- If somebody else changes one of the same definitions meanwhile, the draft says which change can no longer be made.
  Remove it and make it again. Nothing of theirs is overwritten.
- Changes are made with the rights of the person who made them, as they are on that day.
- What cannot be part of a draft, such as a saved exploration or query, or who sees a property, is refused
  while you are in one. So is running an action, which would change data. It is never made live by mistake.

## What can be in a draft

Metrics and rules, formulas, interfaces, an object type's name, description, status and title, the name of a property,
how many records a link may lead to, and which property a column fills. Also [dashboards](DATAGRAM_DASHBOARDS.md) and, for owners,
[actions](DATAGRAM_ACTIONS.md), [functions in code](DATAGRAM_CODE_FUNCTIONS.md),
[automatic requests](DATAGRAM_AUTOMATIONS.md) and [combined tables](DATAGRAM_COMBINED_TABLES.md). An editor cannot put one of those four in a draft. So a function, the formula
that calls it, the rule over that formula and what the rule asks for can be tried together. For a function, **See changes** shows
the lines of code that go and those that come.

Where an owner approves drafts, a dashboard in one waits for them too, although it would not outside a draft.

## Combined tables in a draft

In a draft an owner can make a new combined table, or change the steps of one, and nothing is loaded. **Combine tables** also offers the tables
that only the draft has, so a whole chain can be prepared.

**See what would change** then makes each of these tables twice from the same rows, with the draft and without it. It gives the number of
rows that come and go, the first few of each, and the columns that are added or gone. Tables are compared too that the draft does not
change itself, but that read a changed table or call a changed function. It compares up to 10 tables.

When the draft is made, the tables are loaded in their order: one that reads another waits until that one is there.

## What it does not do

- It holds how a combined table is made, not its rows. What metrics and rules would make of the new rows is not worked out, and
  object types follow only after the rows are loaded.
- Files, scheduled pulls, the checks on a table and its use in CashFlow cannot be part of a draft. Nor can deleting a combined table.
- An action in a draft can be read, not tried. You run it after the draft is made. An automatic request in a draft asks for nothing until then.
- A draft holds up to 30 changes, and a person up to 10 drafts.
- Nothing is stored twice: each page makes the changes again and takes them back. On a type with many thousands of
  objects, a new property name in the draft therefore makes its pages slower.
- While DataGram is loading a file into the same objects, a draft with a new property name asks you to try again in a moment.

## In the API

`POST /workspaces/{ws}/drafts` starts one. Send its id in the header `X-DataGram-Draft` with any request about
definitions, metrics or Explore. A change then answers `"drafted": true`. `GET /drafts/{id}` lists the changes,
`POST /drafts/{id}/finish` makes them or asks an owner,
`POST /drafts/{id}/share` with `{"shared": true}` lets others work in it, and `GET /reviews/{id}/effect` says what would differ.

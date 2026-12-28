# Drafts: several changes to definitions at once

Some changes only make sense together: a new formula, the metric that adds it up, and a clearer name for a column.
In a draft you make them one after the other, look around as if they were made, and then make all of them in one go.
Until then nobody else sees any difference. It is the same idea as a branch in Foundry, for definitions.

## Working in one

1. On the Ontology, Metrics or Dashboards page choose **Work in a draft** and give it a name. Editors and owners can.
2. Change definitions as usual. Each one is added to the draft instead of being made. A change can build on an earlier
   one, such as a metric over a formula, or a dashboard over a metric, that only the draft has.
3. A bar above every page says that you are in a draft. Ontology, Metrics, Dashboards and Explore show the workspace as
   the draft would have it, with real numbers. Every other page shows what is live.
4. **See changes** lists them, and **See what would change** gives every metric and rule whose value or groups differ.
   An owner also sees which [checked questions](DATAGRAM_CHECKED_QUESTIONS.md) would get a wrong answer.
5. **Make all changes** makes all of them, or none. Where [an owner approves changes](DATAGRAM_REVIEWED_CHANGES.md), it
   says **Ask an owner to approve** instead. The owner finds the draft in the review queue, can look around in it, and
   decides about all of it at once.

**Leave** takes you back to the live workspace, and the draft stays. You can remove one change, take back a draft that
waits for an owner, or discard it.

## What it checks

- A change is tried on top of the others before it is added, so what could never be made is refused at once.
- A change that another one needs cannot be removed first. The message names the one that needs it.
- If somebody else changes one of the same definitions meanwhile, the draft says which change can no longer be made.
  Remove it and make it again. Nothing of theirs is overwritten.
- Changes are made with the rights of the person who made the draft, as they are on that day.
- What cannot be part of a draft, such as a saved exploration or query, or who sees a property, is refused
  while you are in one. So is running an action, which would change data. It is never made live by mistake.

## What can be in a draft

Metrics and rules, formulas, interfaces, an object type's name, description, status and title, the name of a property,
how many records a link may lead to, and which property a column fills. Also [dashboards](DATAGRAM_DASHBOARDS.md) and, for owners,
[actions](DATAGRAM_ACTIONS.md), [functions in code](DATAGRAM_CODE_FUNCTIONS.md) and
[automatic requests](DATAGRAM_AUTOMATIONS.md). An editor cannot put one of those three in a draft. So a function, the formula
that calls it, the rule over that formula and what the rule asks for can be tried together. For a function, **See changes** shows
the lines of code that go and those that come.

Where an owner approves drafts, a dashboard in one waits for them too, although it would not outside a draft.

## What it does not do

- It holds definitions, not data, sources or combined tables. What a new function would do to the rows of a table is not
  shown.
- An action in a draft can be read, not tried. You run it after the draft is made. An automatic request in a draft asks for nothing until then.
- One person works in a draft. Others cannot add to it.
- A draft holds up to 30 changes, and a person up to 10 drafts.
- Nothing is stored twice: each page makes the changes again and takes them back. On a type with many thousands of
  objects, a new property name in the draft therefore makes its pages slower.
- While DataGram is loading a file into the same objects, a draft with a new property name asks you to try again in a moment.

## In the API

`POST /workspaces/{ws}/drafts` starts one. Send its id in the header `X-DataGram-Draft` with any request about
definitions, metrics or Explore. A change then answers `"drafted": true`. `GET /drafts/{id}` lists the changes,
`POST /drafts/{id}/finish` makes them or asks an owner, and `GET /reviews/{id}/effect` says what would differ.

# Reviewed changes to definitions

A metric that quietly changes its meaning is worse than a wrong one. An owner can therefore ask that every change an
editor makes to a definition is approved first. Foundry has a similar idea, called ontology proposals.

## Switching it on

In **Administration**, under Workspace, tick "An owner approves what editors change in definitions". It is off by default.

## What waits for an owner

With the setting on, an editor's change to one of these is kept as a question in the review queue, under Definitions:

- metrics and rules
- formulas
- interfaces
- an object type's name, description, status and title
- the name of a property
- how many records a link may lead to
- which property a column fills

An owner's own changes are made at once.

One change waits for an owner also with the setting off: what the [team of a folder](DATAGRAM_LABELS.md#the-team-of-a-folder) asks for an action in it.

## What the owner sees

- Each part that differs, as it is now and as it would be.
- **See what would change** makes the change, reads every metric and rule again, and takes the change back. It lists
  the ones whose value or groups differ. For a formula it also shows a few objects, and for a new name what else is updated.
  A reader sees only numbers they may see anyway.
  An owner also sees which [checked questions](DATAGRAM_CHECKED_QUESTIONS.md) would get a wrong answer.

The owner approves or rejects. The editor who asked can take it back. After approval the history of the ontology names the
editor, and the audit log names both people.

## What it checks

- A change that could never be made, such as a formula that cannot be read, is refused at once, while the editor
  can still correct it.
- If the definition has changed since, the approval is refused, so nobody's work is overwritten.
- The change is made with the rights of the person who asked. If that person is no longer an editor, it cannot be approved.

## What it does not do

- Outside a [draft](DATAGRAM_DRAFTS.md), each change is reviewed on its own, so a new formula must be approved before a
  metric can use it. Put both in a draft to have them reviewed together.
- New files still add types and properties by themselves. "Apply deterministic mappings automatically" controls that.
- Actions, automations, sources, combined tables and who sees what can be changed by owners only, so they do not wait.
  Dashboards do not wait either, and editors can change them.
- On a type with many thousands of objects, trying a new property name takes as long as making the change.

In the API, a change that waits answers with `"proposed": true` and a `review_id`. `GET /reviews/{id}/effect` gives the
effect, and `POST /reviews/{id}/resolve` decides.

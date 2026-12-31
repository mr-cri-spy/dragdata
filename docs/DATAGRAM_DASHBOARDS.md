# Dashboards a team builds itself

A dashboard puts numbers, lists and notes on a page. With several pages it becomes a small application:
choose a customer from a list, and the next page shows that customer, their invoices, their totals and the
actions that can be taken. An editor builds it in the app, without code.
Everyone in the workspace can open it. Members who may see only some objects open those that
[an owner opened to them](#for-people-who-see-only-some-records).

## What a tile can show

| Tile | What it shows |
|---|---|
| One number | A metric or a rule's count, with what it left out. It can also draw the last 90 days |
| Bars for each group | A metric that is split into groups, or a table when it is [split by two things](DATAGRAM_METRICS_AND_RULES.md#per-month-and-split-by-two-things). Choosing a bar's name filters the whole page by it |
| A list of objects | What a rule found, what a metric used, or every object of a type or interface. Up to 8 columns and 50 rows, sorted by any property or formula, with an [action](DATAGRAM_ACTIONS.md) beside each row |
| The record someone chose | Up to 8 properties of one object, with an action. It is empty until somebody chooses one |
| The answer of a saved query | The rows of a [saved SQL query](DATAGRAM_SQL.md), or one large number when that is the whole answer. Its inputs can be filled in, and one of them can take the chosen record |
| The answer of a function | What a [function in code](DATAGRAM_CODE_FUNCTIONS.md#asking-a-function) gives: a value or a list of records, with the records it looked at. One of its inputs can take the chosen record, and the others are filled in |
| A note | Plain text |

A dashboard holds up to 6 pages with 16 tiles each, and offers up to 5 filters. When a workspace has metrics and no
dashboard, one button makes a first draft from them.

A dashboard can also be made or changed in a [draft](DATAGRAM_DRAFTS.md), together with the metrics it needs. Nobody else
sees it until the draft is made.

## In a folder

A dashboard can lie in one of the [folders](DATAGRAM_LABELS.md#whole-folders) of the workspace. Choose it in the editor.

- The [team of the folder](DATAGRAM_LABELS.md#the-team-of-a-folder) makes and changes dashboards there, also if they can only read the rest.
- A security label on the folder hides its dashboards from everybody who does not hold it, with their names.
  An owner sees them all the same, unless the label has [keepers](DATAGRAM_LABELS.md). Choose keepers to keep owners out as well.
- In a [draft](DATAGRAM_DRAFTS.md) the folder cannot be chosen, because moving a dashboard changes at once who sees it.
- When the folder is deleted, its dashboards go to the folder around it.

## Pages that follow a chosen record

A number, a chart or a list can follow a chosen record of a type that its objects are linked to. "Open
invoices" that follow the chosen customer count only that customer's invoices. If two links lead to the same
type ("billed to" and "guaranteed by"), the editor says which one to follow. The record can also be two links
away: payments follow the chosen customer over their invoices.

- A list of that type gets a **Choose** button on each row. The list can also say which page to open then.
- Until something is chosen, the tiles say what to choose instead of showing a number for everybody.
- The chosen record is in the address, so a link opens the same page about the same customer.
- On a past day, the links and values are those that were known on that day.
- A saved query follows it too: say which input gets the `_id` of the chosen record, as in `WHERE l.to_id = :customer`.
- A function follows it as well. Its input for a customer gets the chosen customer.
- Only the open page is worked out, so many pages do not make one page slow.

**Start with a small application** drafts this for a type: a list to choose from, and a page about the
chosen one with the lists and metrics of up to five types linked to it, directly or over one other type. It
chooses columns that hold data. All of it can be changed before it is saved.

## Each reader sees their own numbers

Only the definition is saved, never a number. Tiles are worked out when someone opens the page, with
that person's access. A number that needs a property they may not see says so. A hidden column is
left out and counted, and a list that sorts by a hidden property is sorted by name for them, so that the
order gives nothing away.

## Filters say what they do not reach

A filter narrows every tile whose objects have that property. A tile that does not have it keeps its
whole number and says "Not filtered by city". The same holds for a metric made of parts: if one part
cannot be filtered, none is, because a filtered sum less an unfiltered one is a wrong number.

"As known at the end of" shows the page as it was on a past day. Filters and the day are in the
address, so a link opens the same view, worked out for whoever opens it.

A saved query is not narrowed by the filters, and says so. It has no answer for a past day. Each has 2 seconds to read the
objects and 2 to run, and a page can have 4 of them. A function is not narrowed either and has no
answer for a past day. It counts towards the 4, and has [its own limits](DATAGRAM_CODE_FUNCTIONS.md#why-it-is-safe-to-run).

## For people who see only some records

An owner can tick "People who see only some records can open it too" in the editor. A salesperson then opens the same
page as the sales manager, and reads [their own customers](DATAGRAM_ROW_LIMITS.md) in it.

- **Every number, chart, list and filter is worked out from the records they see**, and nothing else.
- **A tile that needs more is left out**, and the page says how many are. That is a tile about a kind of record they do not
  see, one that counts links, reads a formula over linked records, looks two links away, or uses a saved query or a function,
  and a metric made with one over records they do not see. Its title is not told, because a title can say something by itself.
- **They only look.** There are no actions, no line of the last 90 days and no page of a past day, because what they see is
  decided by the values now.
- **The names are yours to choose.** The name of the dashboard and its pages, the titles of the tiles that are left and the text of notes are shown as
  they are. So only an owner can open a dashboard to them, and while it is open, only an owner can change or delete it.

## When something changes

- Renaming a property updates the dashboards that use it.
- The list of what uses a type or a property names dashboards too.
- A deleted metric or saved query leaves a tile that says it is gone. The other tiles keep working.
- A function that a dashboard shows cannot be deleted, and its inputs keep their kind. A new version of its code shows at once.
- If two people edit at once, the second save is refused instead of undoing the first.

## API

| Call | Who | What |
|---|---|---|
| `GET /workspaces/{ws}/dashboards` | viewer | Names |
| `GET /workspaces/{ws}/dashboards/{id}?on=2026-11-30&only=[{"property":"city","value":"Pune"}]` | viewer | The dashboard, worked out |
| The same call with `page=1&of={"<type id>":"<object id>"}` | viewer | One page, about the chosen record |
| `POST /workspaces/{ws}/dashboards`, `PUT` and `DELETE` with an id | editor | Change it. `PUT` takes the `version` that was read. With `"for_limited": true` it is open to people who see only some records, and then only an owner can change it |

## Not built

Following a chosen record over more than two links, a free layout, own
buttons and scripts, pages for the public, and sharing outside the workspace.
Foundry's Workshop is a full application builder with many kinds of widget, variables and events. This
covers its most common shape: a list, the chosen record, what is linked to it, and an action.

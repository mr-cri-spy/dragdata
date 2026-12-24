# Dashboards a team builds itself

A dashboard puts numbers, lists and notes on a page. With several pages it becomes a small application:
choose a customer from a list, and the next page shows that customer, their invoices, their totals and the
actions that can be taken. An editor builds it in the app, without code.
Everyone in the workspace can open it, except members who may see only some objects.

## What a tile can show

| Tile | What it shows |
|---|---|
| One number | A metric or a rule's count, with what it left out. It can also draw the last 90 days |
| Bars for each group | A metric that is split into groups. Choosing a bar's name filters the whole page by it |
| A list of objects | What a rule found, what a metric used, or every object of a type or interface. Up to 8 columns and 50 rows, sorted by any property or formula, with an [action](DATAGRAM_ACTIONS.md) beside each row |
| The record someone chose | Up to 8 properties of one object, with an action. It is empty until somebody chooses one |
| A note | Plain text |

A dashboard holds up to 6 pages with 16 tiles each, and offers up to 5 filters. When a workspace has metrics and no
dashboard, one button makes a first draft from them.

## Pages that follow a chosen record

A number, a chart or a list can follow a chosen record of a type that its objects are linked to. "Open
invoices" that follow the chosen customer count only that customer's invoices. If two links lead to the same
type ("billed to" and "guaranteed by"), the editor says which one to follow. The record can also be two links
away: payments follow the chosen customer over their invoices.

- A list of that type gets a **Choose** button on each row. The list can also say which page to open then.
- Until something is chosen, the tiles say what to choose instead of showing a number for everybody.
- The chosen record is in the address, so a link opens the same page about the same customer.
- On a past day, the links and values are those that were known on that day.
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

## When something changes

- Renaming a property updates the dashboards that use it.
- The list of what uses a type or a property names dashboards too.
- A deleted metric leaves a tile that says it is gone. The other tiles keep working.
- If two people edit at once, the second save is refused instead of undoing the first.

## API

| Call | Who | What |
|---|---|---|
| `GET /workspaces/{ws}/dashboards` | viewer | Names |
| `GET /workspaces/{ws}/dashboards/{id}?on=2026-11-30&only=[{"property":"city","value":"Pune"}]` | viewer | The dashboard, worked out |
| The same call with `page=1&of={"<type id>":"<object id>"}` | viewer | One page, about the chosen record |
| `POST /workspaces/{ws}/dashboards`, `PUT` and `DELETE` with an id | editor | Change it. `PUT` takes the `version` that was read |

## Not built

Following a chosen record over more than two links, a free layout, own
buttons and scripts, pages for the public, sharing outside the workspace, and dashboards for members who may see only some objects.
Foundry's Workshop is a full application builder with many kinds of widget, variables and events. This
covers its most common shape: a list, the chosen record, what is linked to it, and an action.

# Dashboards a team builds itself

A dashboard puts numbers, lists and notes on one page. An editor builds it in the app, without code.
Everyone in the workspace can open it, except members who may see only some objects.

## What a tile can show

| Tile | What it shows |
|---|---|
| One number | A metric or a rule's count, with what it left out. It can also draw the last 90 days |
| Bars for each group | A metric that is split into groups. Choosing a bar's name filters the whole page by it |
| A list of objects | What a rule found, what a metric used, or every object of a type or interface. Up to 8 columns and 50 rows, sorted by any property or formula, with an [action](DATAGRAM_ACTIONS.md) beside each row |
| A note | Plain text |

A dashboard holds up to 16 tiles and offers up to 5 filters. When a workspace has metrics and no
dashboard, one button makes a first draft from them.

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
| `POST /workspaces/{ws}/dashboards`, `PUT` and `DELETE` with an id | editor | Change it. `PUT` takes the `version` that was read |

## Not built

Filters by a linked record (invoices by their customer's city), forms and pages with several steps,
sharing outside the workspace, and dashboards for members who may see only some objects.
Foundry's Workshop is a full application builder. This is a page builder over governed numbers.

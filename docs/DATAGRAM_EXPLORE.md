# Explore

The Explore page answers questions nobody prepared a metric for. It works like the core of Foundry's
[Object Explorer](https://www.palantir.com/docs/foundry/object-explorer/overview/): start with a kind of object, narrow it
down, and go on to what is linked.

1. Choose a kind of object, or an interface. DataGram shows how many there are, up to six charts, and a list.
2. Click a bar to keep only those objects, or add a filter by hand. Every chart and the list follow.
3. Go to what is linked. From "open invoices above 20,000" one click leads to the customers who have them. Up to four
   kinds of object can follow each other, and each can have its own filters. A
   [link that the types of an interface share](DATAGRAM_INTERFACES.md#links-that-the-types-share) leads on from all of them at once. A
   [link with details](DATAGRAM_DETAILED_LINKS.md) can also be filtered by those: products that were bought more than 20 at a time.
4. Keep the result. **Save** keeps [the page for your team](#saving-a-page), or makes a metric or a rule, which dashboards,
   the ask box and agents can then use.
   **Run an action** [changes all of them](DATAGRAM_ACTIONS.md#one-action-on-many-objects), after showing what would change.
   **Export CSV** gives all the objects, not only the page shown. The address keeps your place, so it can be shared.

## Comparing two sets

**Compare** keeps the objects you have now. Then change the filters, or walk to the same kind of object another way, and
both sets are shown side by side: large invoices with open ones, or the customers of September with those of October.

- Every chart counts both sets in the same bars. Each bar is a share of its own set, so a small set can be compared with a
  large one. The numbers beside the bars are counts. Totals and averages are shown for both.
- Choose what the list shows: these, those in both, only in these, only in the others, or in either. **Export CSV** and
  **Run an action** take exactly that list. "Customers who ordered in September and not in October" is one click.
- Clicks and filters change the first set. **Swap** exchanges the two.
- The other set stays while you walk to another kind of object, and is compared again once both are of the same kind.

## Saving a page

**Save** with "This page" keeps the filters, steps, comparison, charts and columns under a name. Your team opens it with
**Saved** at the top of the page. It never holds a result, so everyone gets today's objects, and only what they may see.

- Editors save, replace and delete. Everyone can open.
- One that filters by a property hidden from a reader is not listed for that reader, since a filter tells what values
  there are. If only a chart or a column is hidden from them, they get the page without it.
- It follows when a property gets a new name, and it is listed under
  [what uses a type](DATAGRAM_IMPACT.md). One that uses something that is gone, such as a shared link, says so to an
  editor from whom nothing is hidden, who can delete it.
- A workspace keeps up to 200.

## What the charts show

| Values | Bars | Also shown |
|---|---|---|
| Text, yes or no | The twelve most common values, and how many more there are | How many objects have no value |
| Numbers | Up to twelve ranges of the same round width. A range includes its first number and not its last | Total, average, smallest, largest |
| Dates | Days, months or years, with the empty ones in between. Over 40 years or more, the twelve years with the most dates | |
| [Places](DATAGRAM_MODELLING.md#properties-that-hold-a-place) | A map. Up to 250 marks, larger for more objects | How many are not written as a place |
| [Areas and lines](DATAGRAM_MODELLING.md#properties-that-hold-an-area-or-a-line) | A map. Up to 250 different ones, the most common first, with 20,000 corners in all | How many are not drawn |

A bar always filters to exactly the objects it counts: two spellings that a filter takes as equal are one bar. Keys and
names get no chart by themselves, since each object has its own, and neither does text that a program wrote for another
one, such as JSON. Totals over amounts in several currencies carry a warning.
Amounts that CashFlow keeps as text, so that no digit is lost, are charted as the numbers they are.
Numbers of 30 digits or more, and ones that small, are charted as text, because a filter compares them as text too.

## Who sees what

- A property hidden from a reader is not offered, not charted and not exported, and neither is a formula that uses it.
  An address that filters by one is refused. So is an earlier step that does.
- The warning about several currencies is not shown to a reader from whom the currency is hidden, since with filters of
  their own it would tell them which objects differ. Their totals may then mix currencies without saying so.
- What is explored stays after the `#` of the address, which browsers do not send to a server. It does stay in the
  browser's history.
- An export is written to the audit log with the number of rows.
- A member who is limited to some objects [explores those](DATAGRAM_ROW_LIMITS.md#explore-and-the-graph) and gets no export, saved exploration or action.

## Limits

- A map shows one property. Foundry's can put several layers on one map, with streets below them.
- Two sets are compared, not more. A list of what is in both or in only one cannot be saved as a metric, and its links
  cannot be followed.
- Everything is as it is today. Metrics, once saved, also show past days.
- Only the last kind of object is saved or exported, and only a search of one kind can be saved as a metric.
- Links between two objects of the same type are not followed, as their two ends mean different things.
- With more than 5,000 objects left after the filter on PostgreSQL, each different value is read once with how many objects have it, and of the
  objects only the page that is shown. On a 4-core container with PostgreSQL 16 a page took 0.6 seconds for 100,000 made-up
  invoices, with a filter on their status too, and about 5 for a million, or 9 when sorted by the amount. Free hosting is slower.
- Steps to linked objects and two sets work the same way there, if one of the steps finds more than 5,000 objects. Each took 0.7 to 1.4 seconds
  where 100,000 invoices link to 5,000 customers, instead of 1.3 to 2.9. Over a million invoices the steps took 2 to 5 seconds and comparing two sets 13 to 14.
- A filter on a range of numbers, such as an amount over 100, works the same way there: 1.0 to 1.6 seconds for 100,000 invoices instead of 2, and
  7 to 12 for a million instead of 20 to 30. A filter that leaves less than about a fifth of the objects is answered by reading those, as before.
- One page is about one moment: someone who changes a record meanwhile does not change half of it.
- Objects are still read one by one for a list of what is in either of two sets, with a formula among the
  properties, and with a filter on links, or on a property with more than 2,000 different values that are no plain numbers. The database first leaves out those that surely do not meet
  the filter. An export stops at 100,000 objects.
- Objects that other records only mention are left out and counted.

API: `POST /api/dg/workspaces/{ws}/explore` and `.../explore/export.csv` with `steps`, `columns`, `charts`, `sort`,
`descending`, `page` and `size`. To compare, add `against`, the steps of the other set, and `keep`: `both`, `here`, `there` or
`either`. Saved pages: `GET` and `PUT .../explorations` with `name`, `explored` and `replace`, and `DELETE .../explorations/{id}`.

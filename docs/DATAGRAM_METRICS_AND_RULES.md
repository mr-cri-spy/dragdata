# DataGram metrics and rules

A **metric** is a number, such as "Total open amount". A **rule** is a list of objects that need
attention, such as "Overdue unpaid invoices". Both are defined once and saved. The Metrics page, the
ask box and AI agents (through MCP) then all give the same answer.

## Why the numbers can be trusted

Every result says:

- how many objects it used, with a list that leads to each object and its source rows
- how many it left out, and why: no value, not a number, or only mentioned by another record
- whether it mixes currencies, when the type has a `currency` property

Sums use exact decimal arithmetic. No model is called. A property can also be
a [formula](DATAGRAM_FORMULAS.md), which is read by a small parser and never run as code.

## Definition

| Part | Metric | Rule |
|---|---|---|
| `object_type_id` | required: a type or an [interface](DATAGRAM_INTERFACES.md) | required |
| `conditions` | optional filter | at least one, and all must be true |
| `aggregate` | `count`, `sum`, `avg`, `min`, `max`, `count_distinct`, `percentile` | not allowed |
| `percentile` | with that aggregate: a place from 1 to 99, where 50 is the median | not allowed |
| `property` | required unless the aggregate is `count` | not allowed |
| `group_by` | optional | not allowed |
| `group_every`, `year_starts` | optional: `hour`, `day`, `week`, `month`, `quarter` or `year`, for a date in `group_by` | not allowed |
| `group_bands` | optional: up to 12 numbers at which a band starts, for a number in `group_by` | not allowed |
| `group_width` | optional: or steps of this width, such as 50 | not allowed |
| `then_by` | optional: a property that splits each group again | not allowed |
| `times` | optional: a property to multiply by, on each object, before adding up | not allowed |
| `plus`, `minus` | optional: names of up to five other metrics to add, and five to take away | not allowed |
| `over` | optional: the name of another metric to divide by | not allowed |
| `percent` | show a divided metric as a percentage | not allowed |
| `severity` | not used | `low`, `medium` or `high` |

A condition compares a property, or the number of active links of one type, or asks whether
[a saved query lists the object](#objects-that-a-saved-query-lists). On an interface,
`link_type_id` holds the name of a [shared link](DATAGRAM_INTERFACES.md#links-that-the-types-share). Its `value` can be
replaced by `days_from_today`, so `{"property": "dueDate", "op": "lt", "days_from_today": 0}` means
"due before today". Dates use the UTC day. The operators are the same as for
[actions](DATAGRAM_ACTIONS.md).

## Objects that a saved query lists

Some lists cannot be said with conditions on one object, such as "customers whose largest open invoice is most of what they
were billed". Save a [query](DATAGRAM_SQL.md#inputs-and-saved-queries) that lists those objects by their `_id`, and choose it
as a condition: `{"query": "sq_…", "op": "in", "inputs": {"share": 0.5}}`. `not_in` takes the objects that it does not list.
It goes together with other conditions, and the rule can ask for an [action](DATAGRAM_AUTOMATIONS.md) like any other. This is
close to an object set function in Foundry, with SQL for the function.

- The query has to give one column with the `_id` of objects. One that gives anything else is refused, since "not on the
  list" would then be true for everything.
- It is always read as a viewer who holds no security label. So everyone gets the same result, and a query that uses
  something hidden from some members makes the rule say so instead of showing a number.
- It answers only for today. The metric or rule, and every metric that uses it, has no past to show.
- A query cannot be deleted while a metric or rule uses it. Where an owner approves
  [changes to definitions](DATAGRAM_REVIEWED_CHANGES.md), only an owner can change such a query.
- It has 5 seconds to read the objects and 5 to run, each time the number is shown.
- A limited member cannot be given it, and an Explore page cannot filter by it.

**Before going back to an older DataGram,** delete metrics and rules that use a saved query. It cannot read them.

## Objects that a function lists

Some lists need several steps, such as "the fewest customers who together owe half of everything". An owner writes a
[function in code](DATAGRAM_CODE_FUNCTIONS.md) that gives a list of records, and a metric or rule takes it as a condition:
`{"function": "few", "op": "in", "inputs": {"share": 0.5}}`. `not_in` takes the objects that it does not list.

- It has to give a list of the type that the metric or rule is about, as in `-> list[Customer]`. For an interface, one of its
  types is enough.
- Its inputs are values that are filled in once. There is no chosen record to give it.
- It is read as a viewer who holds no security label, answers only for today, and is not for a limited member or an Explore
  page, all as with a saved query above.
- It can read up to 2,000 records and list up to 1,000, and it runs each time the number is shown. When it needs more, or cannot
  work the list out, the metric or rule says so instead of showing a number.
- While a metric or rule uses it, it cannot be deleted, and its inputs and what it gives stay of the same kind. The inputs
  that are filled in keep their names. An owner can still change what it does.

**Before going back to an older DataGram,** delete metrics and rules that use a function. It cannot read them.

## Per month, and split by two things

"Billed per month" adds up `amount`, is split by `billedOn`, and has `"group_every": "month"`. Choose a date under *Split by*
in the form and it asks for each what: a day, week, month, quarter or year, and an hour when the dates have a time.

- **Periods are in order, and an empty one is shown.** A month in which nothing was billed says 0. An average, smallest or largest
  value of nothing is empty, not 0.
- **A year can start in any month.** With `"year_starts": 4` the quarters and years are those of a financial year from April:
  `2026-27 Q1` is April to June 2026. Weeks start on Monday and are numbered as in ISO 8601.
- Objects without a date are a group of their own, at the end.
- The latest 50 periods are shown. When the first and the last are more than 400 periods apart, one of the dates is probably a
  mistake, and the empty ones in between are left out.
- A date with a time counts on the day that it was written with. It is not moved to another time zone.
- The ask box and agents also tell the last three periods, without those still to come.

`"then_by": "status"` splits each group again, and gives a table: a row for each month and a column for each status. *All* is
worked out over all objects of the row, so an average there is a real average, and not one of averages. The 12 largest columns are
shown, and the page says how many are not.

Both also work for a metric that [is worked out from others](#working-one-metric-out-from-others): each part is split in the same way.
On a dashboard the table is a tile like any other chart, but choosing a period does not filter the page.

**Before going back to an older DataGram,** delete metrics that use `group_every` or `then_by`. It cannot read them.

## The middle value, and percentiles

One very large invoice pulls an average up. The **median** does not move: half of the values are at or below it. *Percentile* asks
the same for another place, such as the days within which 90 of 100 invoices are paid: `{"aggregate": "percentile", "percentile": 90}`.

- Between two values, the result is on the line from one to the other, as with `PERCENTILE.INC` in a spreadsheet. It is worked out
  from every value, and is not an approximation. It is shown to four decimals.
- It works with `times`, split into groups, and on a past day. Of no values there is no median, and not 0.

## In bands of a number

"What is owed by age" adds up `amount`, is split by `daysOverdue`, and has `"group_bands": [0, 30, 60, 90]`. That gives *under 0*,
*0 to under 30*, *30 to under 60*, *60 to under 90* and *90 or more*, always in this order. A number that is exactly 30 is in the band
that starts at 30.

- A band with nothing in it is shown: 0 for a sum or a count, and no value for an average.
- Objects without a number are a group of their own, at the end.
- The property can be a [formula](DATAGRAM_FORMULAS.md), such as the days between a due date and today.
- `then_by` splits each band again. On a dashboard, choosing a band does not filter the page.

### In steps of one width

With `"group_width": 50` in place of the bands, a number falls into *0 to under 50*, *50 to under 100* and so on, which shows how
values are spread. Steps are counted from 0, and also go below it. The lowest 50 are shown. Empty ones in between are there too, unless
the first and the last are more than 50 steps apart.

**Before going back to an older DataGram,** delete metrics that use `percentile`, `group_bands`, `group_width` or an hour. It cannot
read them.

## A date as the result

*Smallest*, *largest*, *average*, *median* and *percentile* also take a date: the earliest due date, the last payment of each customer,
or the average day on which orders came in. The result is a day, or a day with its time when the property has one.

- An average or middle date between two days is the nearest day, and with a time the nearest second.
- It works for groups, on a past day and in the chart, which says how many days later or earlier it became.
- A date is not added up or multiplied, and does not go into a metric that is worked out from others. Such a metric is refused.
- Times with a zone are told in UTC.

## Split by a value of a linked record

"Billed per region of the customer" needs a value that is on the customer and not on the invoice. Give the invoice a formula
`region = value_of(Customer, region)`, and split by it. The formula follows hidden properties, past days and renames like
[any other over linked records](DATAGRAM_FORMULAS.md#adding-up-linked-records). An invoice with no customer, or with customers in several
regions, is in the group without a value and is not guessed.

## Multiplying on each object

"Value of stock" adds up `quantity` with `"times": "unitPrice"`: each object's quantity is multiplied by its
own price, and the results are added. It works for adding up, average, median, percentile, smallest and largest. An object with
either value missing is left out and counted, never treated as zero.

## Working one metric out from others

"Net billed" adds up the invoices and has `"minus": ["credit_notes"]`. DataGram first adds and takes
away, then divides by `over` if there is one, so margin is sales, minus costs, over sales. The parts can
be about different types, and a part can itself add or take away others.

- The page, the ask box and agents show every part: "Net billed: 320, which is 350 minus 30 (Credit notes)".
- Adding up nothing counts as zero, so a month with no credit notes still has a net. A part with no
  average, smallest or largest value leaves the whole without a value.
- The past starts on the day when every part was known.
- If one part is hidden from a reader, so is the whole.
- With `group_by`, all parts must be about the same type, and each group is worked out on its own.
- A divided metric cannot be a part, a metric cannot lead back to itself, and at most ten others can be
  involved, however deep.
- A metric that another uses cannot be deleted. Mixing currencies gives a warning.

**Before going back to an older DataGram,** delete metrics that use `plus`, `minus` or `times`. It cannot read them.

## Dividing one metric by another

"Share of invoices overdue" counts the overdue invoices and is `over` the metric "All invoices". The two
can be about different types, such as open amount per customer. The page, the ask box and agents always
show both parts, and the past is divided day by day.

- Nothing is divided by zero. The result is then "no value".
- Both parts must be visible to the reader, or the result is hidden.
- With `group_by`, both metrics must be about the same type, and each group is divided by its own group.
- A metric that others use cannot be deleted or be divided itself.
- Dividing amounts in one currency by amounts in another gives a warning.

## The past

Every metric card has a small chart of the last 30 days, 90 days or year. Choose a day on it to see the
value and the objects behind it on that day. Rules have the same chart when you open them. The ask box
answers "total open amount on 1 December 2026" and "how has total open amount changed?", and agents get
both through `datagram_measures`.

A past value is worked out, not stored: today's definition is applied to what DataGram knew at the end
of that day (UTC). So a new metric has a past at once, and changing a definition changes the whole line.

- "Today" in a condition means the day being shown. "Overdue on 1 December" compares due dates with 1 December.
- Edits, merges and their undos, deleted files, and links that came and went are all followed.
- Before DataGram first learnt of the objects there is no value, and the page says so. It never shows a zero there.
- A renamed property keeps its past. If a correction moved only one of several files to another name, the line starts at that correction.

## API

All paths start with `/api/dg/workspaces/{ws}`.

| Call | Role | Does |
|---|---|---|
| `GET /measures` | viewer | All metrics and rules with current results |
| `GET /measures/{name}` | viewer | One, with up to 200 of its objects |
| `GET /measures/{name}?on=2026-12-01` | viewer | The same, as known at the end of that day |
| `GET /measures/{name}/history?days=30` | viewer | Its value on up to 31 days, from 2 to 730 days back |
| `GET /measures/suggestions` | viewer | Ideas worked out from the columns and links |
| `PUT /measures` | editor | Create one, or a new version of the one with the same `name` |
| `DELETE /measures/{name}` | editor | Delete one |

If a property that a definition uses is renamed, the definition follows
([details](DATAGRAM_RENAMES.md)). If it is removed, the result is replaced by a message saying so.

## Limits today

- A metric covers one object type, and can add, take away and be divided by other metrics. Two metrics cannot
  be multiplied, and on each object it can only multiply two properties.
- Results are calculated on each request. The database first leaves out the objects that surely do not meet a condition on a
  value. Then it puts together those with the same values of the properties that the metric uses, and PostgreSQL adds up
  plain numbers, so a thousand open invoices of one month are looked at once. What a value means is still decided by the same
  code as for one object, so the result is the same. On a 4-core container with PostgreSQL 16, a total over 100,000 made-up
  invoices took 0.3 seconds and one over a million about 3. It took as long over a million
  that were loaded from files. Free hosting is slower.
- The same goes for a condition on how many links an object has, and for a formula over the object's own values: the formula
  is worked out once for objects with the same values of what it uses. Over 100,000 made-up invoices this took 0.2 to 0.6
  seconds instead of 0.3 to 2.6, and over a million 2 to 5 instead of 14 to 27. Adding up a formula of an amount that is
  different on nearly every invoice saves almost nothing (2.4 seconds instead of 2.7).
- A formula over linked records is worked out once for objects that are linked to the same records, such as the invoices of one
  customer, and linked records with the same values are read once. With 100,000 made-up invoices of 5,000 customers, the
  total of a formula took 0.4 to 0.9 seconds instead of 1.4 to 2.5.
- Objects are still read one by one for a metric with a formula that hands over its record or reads values over time, with a
  condition on a saved query or a function. That suits a hundred thousand objects.
- For past days, PostgreSQL finds the objects that never changed since the load that made them, and puts them together as for today, once for
  all days of a chart. Only the objects that changed are read one by one. The 30 last days of a metric took 0.8 to 1.1 seconds over 100,000
  made-up invoices that never changed, and 4 to 6 over a million. A condition on "today" is worked out for each day, so its chart takes
  longer: 6 days over a million took 11 seconds. A metric on links or with a formula, and one on a property that got another name,
  still reads the past of every object, and so does a list on a dashboard.
- A count of different values reads each of them, so counting a million different numbers takes longer.
- The past is what DataGram *knew*, by the day it was told. An old file uploaded today counts from today.
  What a file says was true on a date is a different question, answered by [valid time](DATAGRAM_VALID_TIME.md).
- With over 10,000 changed objects a chart gets fewer points, and with over 100,000 stored values of these none. Where the past of every
  object is read, all objects count for this.
- If a link was removed and later came back, the gap is not shown. The day on which an object that was only
  mentioned got a row of its own is recorded from this release on; before that it counts as having had one.
- A rule can ask for an action by itself, with a person's approval ([details](DATAGRAM_AUTOMATIONS.md)). It does not
  send email or chat messages.
- The seven CashFlow checks are still separate Python code.

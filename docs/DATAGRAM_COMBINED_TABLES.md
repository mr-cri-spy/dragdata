# Combined tables

An owner can make a new table from tables that are already loaded, from any file or source, without code. Set it up under
Datasets, "Combine tables". A combined table can be made from another one, so several of them form a pipeline.

## The steps

Start with a table and add up to 30 steps. They run in order.

| Step | Does |
|---|---|
| Join another table | Brings in columns of another table, for rows whose values are the same in up to five pairs of columns. Keeps every row, only those with a match, or only those without one |
| Add the rows of another table | Puts them below. Columns go by their name |
| Work out totals | One row for each combination of values, with a sum, number, average, smallest, largest or number of different values |
| The [cleaning steps](DATAGRAM_SOURCES.md#cleaning-the-rows-on-the-way-in) | Keep rows, calculate, tidy, replace, fill, rename, leave out, keep one of each. A formula in them can call a [function in code](DATAGRAM_CODE_FUNCTIONS.md) |

**Try it** shows what every step did, such as "4 rows matched, 1 did not", and the first ten rows. Nothing is saved yet.

- **Nothing is counted twice by accident.** When a row matches several rows, a join that brings in columns stops and says
  so. Summing an invoice once for each of its receipts is the usual mistake. An owner can allow it for that step.
- Capitals and extra spaces do not matter when values are matched. An empty value matches nothing.
- Dates and percentages are used as DataGram read them: 2026-01-05, and 0.18 for 18%.

## Every row leads back to its source

The result is saved as a file, such as `Region totals.csv`, and loaded like an upload, so its values have a file, a line and a
column as always. **Made from** goes one step further: it shows the rows of the other tables behind this row, and for a row
of another combined table, the rows behind that one. It is on the table's records and beside the sources of an object's values.

- A value that is only passed on, such as a customer's name that a join brought in, is not counted as a second source.
- Rows with the key of a type that exists add to its objects: total billed for each `customer_id` becomes a property of the
  customer. Other rows get a type of their own, named after the table.
- Which rows a row came from is kept for the version in use, not for earlier ones.

## When it is made again

By default, as soon as a table it reads is loaded again or deleted. An owner can choose every hour, day or week, or only by
hand. As with a [pull](DATAGRAM_SOURCES.md#a-bad-pull-does-not-replace-good-data), nothing is loaded when nothing changed, a result
that lost a column or more than half its rows is held, and the schedule stops after five failures in a row. A combined table can
also keep CashFlow up to date.

## What is hidden stays hidden

- A column that was worked out from a hidden property is hidden from the same people, through every step and every further
  table. The preview says which ones.
- When a hidden property decides which rows there are, every column is hidden, because the rows that are left tell something
  about it. This holds for a condition, a join that drops or repeats rows, and the columns that totals are made for.
- A hidden column is never the key or title of an object, or a link, and CashFlow does not accept it, because those are shown
  to everyone.
- If a property that feeds CashFlow through a combined table is hidden later, the records that table gave CashFlow are taken out
  at once. They come back with the next run after everyone may see it again. Records that were kept on purpose when their
  source was disconnected or deleted stay.
- "Made from" is closed to a reader who may not see a property that decided which rows belong together. Hidden cells in the
  rows it shows stay hidden.
- Hiding a property later covers what was made from it before, and the table is made again. A property that was once worked
  out from a hidden one stays hidden under that name, also if the steps no longer use it, because its history still does.

## Limits

- All tables of one combined table may have 150,000 rows together. The result has the limits of one upload: 50,000 rows and
  25 MB by default.
- "Made from" lists the first 100 source rows of a row, and says how many there are.
- The rows of one join may lead back to 2,000,000 source rows together. More is refused.
- One is made at a time. Joining 50,000 invoices with their customers and loading nothing yet takes about 2 seconds.
- Code only as a [function that works on one row](DATAGRAM_CODE_FUNCTIONS.md#in-the-steps-and-checks-of-a-table). No code over a whole table, no matching on nearly the same values, and no streaming.
- A table loaded from Word, PDF or a sheet can be used as well. Text of a document cannot.
- An older version of DataGram does not know combined tables. After going back to one, they are not made again, and it does not
  hide what they worked out from hidden properties. Delete such results first.

## Why no query engine

Tried on 100,000 rows with one join and one total, on one 4-core container:

| | Time | Extra memory | Size to install |
|---|---|---|---|
| Plain Python (used) | 0.21 s | 19 MB | none |
| SQLite in memory | 0.40 s | 31 MB | none |
| DuckDB 2.0.1 | 0.94 s | 120 MB | 66 MB |

The times include handing the rows over and back, which is most of the work at this size. DuckDB would win on far larger
tables that it reads from files itself. Polars was not timed, because installing it takes 164 MB. Plain Python also needs no second language to keep
safe, and carries the source rows along.

## API

All paths start with `/api/dg/workspaces/{ws}`. All but the last need the owner role.

| Call | Does |
|---|---|
| `GET /combined` | The tables that can be combined, with their columns. Those already made are in `GET /sources`, with `config.kind` `tables` |
| `POST /combined/preview` | What steps give with the tables as they are now. Changes nothing |
| `POST /combined` | Makes one: `name`, `config` and `every` (`change`, `hour`, `day`, `week` or `null`) |
| `PUT /combined/{id}` | Changes its steps, and makes it again |
| `PATCH`, `POST …/pull`, `…/cashflow` and `DELETE` on `/sources/{id}` | As for a scheduled pull |
| `GET /records/{id}/origins` | The rows a row was made from, up to 100 |

```json
{"name": "Region totals", "every": "change", "config": {
  "table": {"file": "invoices.csv"},
  "steps": [
    {"op": "join", "table": {"file": "customers.csv"}, "on": [{"left": "customer_id", "right": "customer_id"}], "take": ["region"]},
    {"op": "group", "by": ["region"], "totals": [{"column": "billed", "how": "sum", "of": "amount"}]}
  ]}}
```

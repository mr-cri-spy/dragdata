# Combined tables

An owner can make a new table from tables that are already loaded, from any file or source, without code or with a [step in code](#a-step-in-code). Set it up under
Datasets, "Combine tables". A combined table can be made from another one, so several of them form a pipeline.

## The steps

Start with a table and add up to 30 steps. They run in order.

| Step | Does |
|---|---|
| Join another table | Brings in columns of another table, for rows whose values are the same in up to five pairs of columns. One pair can be [names that are nearly the same](#names-that-are-nearly-the-same). Keeps every row, only those with a match, or only those without one |
| Add the rows of another table | Puts them below. Columns go by their name |
| Work through whole tables in code | Rows that a [function](#a-step-in-code) makes of all the rows of one or more tables |
| Work out totals | One row for each combination of values, with a sum, number, average, smallest, largest or number of different values |
| The [cleaning steps](DATAGRAM_SOURCES.md#cleaning-the-rows-on-the-way-in) | Keep rows, calculate, tidy, replace, fill, rename, leave out, keep one of each. A formula in them can call a [function in code](DATAGRAM_CODE_FUNCTIONS.md) |

**Try it** shows what every step did, such as "4 rows matched, 1 did not", and the first ten rows. Nothing is saved yet.

- **Nothing is counted twice by accident.** When a row matches several rows, a join that brings in columns stops and says
  so. Summing an invoice once for each of its receipts is the usual mistake. An owner can allow it for that step.
- Capitals and extra spaces do not matter when values are matched. An empty value matches nothing.
- Dates and percentages are used as DataGram read them: 2026-01-05, and 0.18 for 18%.

## Names that are nearly the same

A bank statement says "ASHA TRADERS PVT LTD" and the list of customers "Asha Traders". For one pair of columns of a join,
choose **is nearly** instead of **is**.

- A name that is the same goes first. Otherwise capitals, Pvt Ltd, M/s, a typing error, a trade word written short (Ent
  for Enterprises) and the order of the words do not matter, and Indian scripts are read as Latin letters.
- Every word that is not a trade word needs its like in the other name. "Asha Traders" is not "Asha Mehta Traders", nor
  "Asha Textiles". A word with a digit has to be the same: Unit 12 is not Unit 13.
- **When several different names fit about as well, none is taken.** The preview counts those rows. So it is when
  more than 300 names could fit. Words of more than 40 letters and names of more than 20 words have to be the same.
- **Try it** lists what was taken for the same, up to 50 pairs. Check it: a wrong match puts an amount on somebody else.
- A new table can bring names nobody has seen. Give a name under "Say in a column how each row was matched", and that
  column holds "same", "nearly the same", "several fit" or nothing. Then you can filter on it.
- A second pair of columns that has to be the same, such as the city, makes it surer.

Measured with `python scripts/measure_duplicates.py --join N` on made-up business names, each written in another way by the
script, while one in five was not on the list. The rules were set while looking at a set with other names.

| Customers on the list | Matched, and right | Found, of those on the list |
|---|---|---|
| 229 | 99.5% | 95.2% |
| 464 | 99.3% | 91.4% |
| 5,188 | 98.2% | 91.5% |

Most of the wrong ones were two businesses with the same words in another order. It has not been measured on real
statements. One join can look for 10,000 different names that are not quite the same, which takes about 5 to 10 seconds.

## A step in code

Some things need all rows at once and more than a join: paying the oldest invoices first, a running balance, giving each
payment to the invoice that fits best. An owner writes that as a small function in Python, in a step of its own:

```python
def settle(invoices: rows, payments: rows) -> rows:
    """Pays the oldest invoices of each customer first."""
    of, left = {}, {}
    for p in payments:
        who = key(p.customer_id)
        of[who] = of.get(who, []) + [p]
        left[who] = left.get(who, 0) + p.amount
    out = []
    for i in sorted(invoices, key=lambda i: i.due):
        who = key(i.customer_id)
        part = min(left.get(who, 0), i.amount)
        left[who] = left.get(who, 0) - part
        out.append(copy_row(i, of.get(who, []), paid=part, open=i.amount - part))
    return out
```

- The first input is the rows as they are at that step. A table is chosen for each of the others, up to nine. Steps before and
  after it work as always, and so do the preview, the checks and making it again when a table changes.
- `i.amount` or `i["Invoice number"]` reads a cell: a number, a date, a text or yes and no, as the table was read. A column
  "Invoice number" can also be written `i.invoice_number`. An empty cell is `None`, and so is one that cannot be read, which the
  preview counts.
- `new_row(i, p, paid=5, ...)` makes a row, and `copy_row(i, p, paid=5)` one that keeps the columns of the first table.
  Names with a space go in brackets, after the rows: `new_row(i, {"Paid in full": True})`.
- `key(i.customer_id)` gives a text as a join compares it, so that "C1" and "c1 " are the same. Without it, texts are compared as
  they are written.
- **Every row says what it is made from.** Those are the first values, one row or a list of rows, and there has to be at least
  one. They are what "Made from" shows. DataGram does not check that the code named all that it used.
- The names of columns are written in the code and cannot be worked out by it, so DataGram knows which ones it read. Each column that it
  writes counts as worked out from all of them, for [what is hidden](#what-is-hidden-stays-hidden).
- The code is run by DataGram's own interpreter, with [the same small part of Python](DATAGRAM_CODE_FUNCTIONS.md#what-it-can-do). It can call the functions of the
  workspace, and is made again when one of them changes. There is no library, no file, no network and no `today()`.
- If it cannot go on, nothing is loaded, the earlier rows stay, and the message says which line. One step can take 10 million steps
  of the interpreter, and 8,000 characters. A list can hold 150,000 values. Matching 50,000 invoices with 50,000 receipts by their number took 1.6 seconds on one 4-core
  container. A loop inside a loop over that many rows does not fit: put the rows in a table by their number first.
- A step has no versions or examples of its own, as the functions of the workspace have.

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
- Code is a small part of Python, without libraries. No streaming.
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
| Any `/combined` call with the header `X-DataGram-Draft` | Reads and changes them in a [draft](DATAGRAM_DRAFTS.md#combined-tables-in-a-draft): nothing is loaded until the draft is made |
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

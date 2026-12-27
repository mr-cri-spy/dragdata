# SQL over the objects

Some questions need a join, a group or a sum that no metric gives yet. On **Explore, SQL** a person can ask them with one
query over the objects themselves, and an AI agent can do the same with the tool `datagram_sql`. It is the same idea as
[Ontology SQL](https://www.palantir.com/docs/foundry/sql-warehousing/ontology-sql/) in Foundry.

```sql
SELECT c.name, count(*) AS invoices, sum(i.balance) AS open
FROM Invoice i
JOIN Invoice_to_Customer l ON l.from_id = i._id
JOIN Customer c ON c._id = l.to_id
WHERE i.status = 'Open'
GROUP BY c._id
ORDER BY open DESC
```

## The tables

The page lists them, and a click puts a name in the query.

| Table | Rows | Columns |
|---|---|---|
| One for each object type, such as `Invoice` | its objects | its properties and [formulas](DATAGRAM_FORMULAS.md), with `_id` and `_title` |
| One for each [interface](DATAGRAM_INTERFACES.md), such as `Party` | the objects of all its types | the shared properties, with `_id`, `_title` and `_type` |
| One for each link type, such as `Invoice_to_Customer` | its links | `from_id` and `to_id`, which are the `_id` of the two objects |

Objects that other records only refer to are left out, as they are in metrics, and the answer says how many. An `_id` in
the answer opens the object, where each value leads back to its source row. Values that a query adds up do not.

The query is kept in the address after the `#`, so a link can be shared. Whoever opens it gets the answer they may see.

## Inputs, and saved queries

A colon and a name ask for a value: `WHERE c.city = :city AND i.amount >= :least`. The page shows a field for each, where you
choose whether it is text, a number, a day, or yes or no. This is the idea of Foundry's Ontology SQL functions.

An editor can save a query with a name, a sentence about what it answers, and values to start with. Someone who replaces one
is told if it was changed since they opened the page. Then:

- a [dashboard](DATAGRAM_DASHBOARDS.md) shows its answer in a tile, where one input can take the record that someone chose;
- the team opens it under **Saved** on the SQL page, fills in the inputs and runs it;
- a [metric or a rule](DATAGRAM_METRICS_AND_RULES.md#objects-that-a-saved-query-lists) is about the objects that it lists, and an
  [action](DATAGRAM_ACTIONS.md#values-that-a-saved-query-works-out) uses the value that it works out;
- an AI agent finds it in what `datagram_sql` returns without a query, and runs it with `saved` and `inputs`. The text of the query comes with the answer;
- another program runs it with `POST /api/dg/workspaces/{ws}/sql/saved/{id}/run` and `{"inputs": {"city": "Pune"}}`.

What is filled in is handed to SQLite as a value and never put into the text, so it cannot change what the query does. An
input of a saved query is checked: a number has to be a number, and a day a real day. An empty text counts as not filled in.
It is not in the address of the page either, so a link that you pass on has the query and not what you filled in.

Only the query is saved, not its answer. Someone who may not see a property that it uses does not find it in the list,
does not see it under **Used by** on a property, and cannot run it. In a dashboard they do not get what fills in its inputs. A value that is written in the text of a query can be
read by everyone who may run it, so use an input for anything private.

When a property is renamed, saved queries follow. A new name is only written in where it is certain what is meant. If two
tables in a query have a column of the old name, write it as `i.amount`, so that it can follow. If it cannot, DataGram says
how many queries need a person, and lists them as no longer working. The same happens when something they use is deleted.

## How it stays safe

- **It cannot change anything, and it never reaches the workspace's database.** Each query runs in an empty SQLite
  database in memory. DataGram first only prepares it, to learn which tables and columns it reads, and then fills just
  those. SQLite's own authorizer refuses everything but reading these tables.
- **What is hidden is not there.** A property that a reader may not see is not a column for them, and neither is a formula
  that is worked out from it. An agent gets what everyone may see. A member who is limited to some objects has no SQL.
- **It is limited**: 200,000 objects and links read, with those that its formulas add up, 10 seconds to read them, 5 seconds
  for the query itself, 1,000 rows shown (100,000 in a CSV file), and 200,000 characters in one value.

## What to know when writing one

- The dialect is SQLite's. Text goes in `'single quotes'`, and a name that is also a word of SQL in double quotes: `"Order"`.
- `sum` and `avg` are exact, and `1/2` is 0.5. Other arithmetic keeps 15 digits, also a running total (`sum(…) OVER (…)`). A column with longer
  numbers, such as account numbers, is kept as text so that no digit is lost, and the answer says so.
- A number property with a value that is not a number is empty in that row, and the answer says how many there are.
- Dates are text like `2026-12-24`, so they can be compared. `date('now')` is today in UTC.
- A column that is neither grouped nor added up gives the value of any one row. SQLite does not refuse this.
- A sum over mixed currencies is not noticed here. A [metric](DATAGRAM_METRICS_AND_RULES.md) does notice it.

## What it does not do

- Saving a query cannot be part of a [draft](DATAGRAM_DRAFTS.md), and earlier versions of it are not kept.
- It reads the objects as they are now, not on a past day.
- It loads what a query reads for each run, which suits thousands of objects and not millions.

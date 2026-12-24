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

- A query cannot be saved with a name and inputs, and used in an action, a rule or a dashboard. Foundry's Ontology SQL
  functions can.
- It reads the objects as they are now, not on a past day.
- It loads what a query reads for each run, which suits thousands of objects and not millions.

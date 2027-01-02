# What was true on a date

DataGram keeps two clocks. **Known at** is when DataGram learnt something. **True on** is when it was
true in the business. This page is about the second one, and about [asking with both](#both-clocks-at-once).

## Which files count

Some files hold the history of a thing, with several rows for one identifier:

| customer_id | credit_limit | manager_id | effective_from | effective_to |
|---|---|---|---|---|
| C1 | 1000 | M1 | 2025-01-01 | 2025-06-30 |
| C1 | 2000 | M2 | 2025-07-01 | |

A table is read this way when it has a start column and an identifier that repeats, once per start
date. These column names are recognised, in any spelling style:

- **Start:** valid from, valid since, effective from, effective date, effective start date, applicable
  from, applicable since, with effect from, WEF.
- **End (optional):** valid to, until, till or through; effective to, until or till; effective end date;
  applicable to, till or until.

A table whose identifier does not repeat, such as contracts with a valid-to date each, stays an
ordinary table and its dates stay ordinary properties. The dataset's Mappings tab says which reading
was used and why. Files loaded before this existed change when they are reprocessed or replaced.

## Lists for one day

A list with a line above it such as "Ageing as on 31-Oct-2026" or "Stock as at 31st October 2026" tells how things stood on that day.
The list of November does not disagree with it. It takes its place from its own day on, whichever of the two is loaded first. So:

- Who is not in the newest list owes nothing, or is not in stock. The record stays, with what other files say about it.
- The "Over time" tab answers for an earlier day, such as what a customer owed on 15 November.
- A list with only its column names, or with a total of zero, says that nobody owes anything on that day.
- When the newest list is deleted, the one before it counts again.
- A row without an identifier, such as an item in one of two godowns, goes with its list.

**Which lists.** Those that name what is owed, in stock or left: outstanding, pending, overdue, receivable, payable, ageing, unpaid, dues, stock,
inventory, balance or closing, in the line above, the name of the file or a column. A list with the dates of events, such as a register
or a statement, tells what happened until that day and stays true. It is only read this way if it is about what is owed.

**Which list follows which.** Lists of the same kind: the lines above, the names of the file and the sheet, and the columns are the same but for dates and
numbers. "Stock Bhosari" and "Stock Main" never end each other. A list with another name or another column does not end the earlier one
either, and where the two differ that is a question for a person, as between any two files. Two lists for the same day are such a question too,
and where only one of them names a record, the page of the file says so, because both count.

A list that is loaded again under the same file name replaces the earlier version, as every file does. The "Over time" tab then no longer shows
the day of the earlier version, so give each list its own name to keep the days. A list for a day that is still to come is read as an ordinary one,
except that a list for tomorrow counts from today, as evening in India can be a day ahead of the server.
A list loaded before this existed is an ordinary one until it is processed again. Lists in PDF files always are.

## The rules

- On a given day, the row that started last wins, among those that have started and not ended.
- An end date is the last day the row is true. Without one, the row is true until a later one starts.
- An older row is history, not a disagreement, so it opens no review task. Two *files* that give
  different values for the same day still do.
- When every row has ended, the object keeps its name and key but not the ended values.
- Links in such rows start and end in the same way, unless something undated also supports them.
- The graph follows the calendar: DataGram looks for rows that started or ended every five minutes
  when it is idle. Dates are compared with the server's date, which is UTC.

## Where to use it

| Where | How |
|---|---|
| Object page | The "Over time" tab lists the periods and answers for any date |
| Graph | "True on" shows the links that were true that day |
| Ask | "What was the credit limit of Asha Traders on 1 March 2025?" |
| MCP | `datagram_get_object` with `on` |
| API | `GET /api/dg/workspaces/{ws}/objects/{id}/timeline?on=2025-03-01`, and `true_on` on `/graph` |

A value from a source without dates is marked "no date given". It is what the source says, and may
not have been true that day.

## Both clocks at once

"What did we believe on 1 May about the credit limit on 1 March?" needs both clocks. On the "Over time"
tab, pick the date it is about and the day whose knowledge to use. The answer uses the files, edits,
undos and merges as they stood at the end of that day (UTC), so a corrected file does not rewrite it.
The links of the object are answered in the same way.

| Where | How |
|---|---|
| API | `GET /api/dg/workspaces/{ws}/objects/{id}/timeline?on=2025-03-01&known=2026-05-01` |
| MCP | `datagram_get_object` with `on` and `known` |

`incomplete` is true when a value or a link of the object cannot be placed in time:

- It was replaced before DataGram kept the moment, which started with this feature. Links started later than values.
- Its file has been read again since, which stores its values anew.
- A CashFlow check wrote a newer value over it.

A deleted file is gone from the past too. Values appear under the names their properties have today, and
linked objects under the titles they have today.

A link keeps one earlier state per day, the one that lasted past midnight. A file that only adds support to
a link costs a number, not a copy.

## Limits

- Metrics and rules can show an earlier day, but by when DataGram learnt a value, not by these dates
  ([details](DATAGRAM_METRICS_AND_RULES.md#the-past)). Search and exports use what is true today.
- An edit or an action has no start date of its own.
- The two clocks can be combined for one object at a time, not in the graph, in metrics or in Ask.
- "True on" in the graph changes links. Names and the list of objects are today's.
- If two merged objects had the same link and one of them has ended, the kept link follows the dates of
  the object that was kept.

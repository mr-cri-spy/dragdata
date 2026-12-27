# DataGram scheduled pulls

An owner can have DataGram read a table from another system every hour, day or week. Set it up under
Integrations, "Scheduled pulls". It uses no paid service.

| Source | What it reads |
|---|---|
| PostgreSQL | One table or view. The owner can leave columns out |
| A file on the web | A CSV, JSON or Excel file at an HTTPS address, with an optional access token |
| Google Sheet | One tab, through its share link. The sheet must be open to anyone with the link |

## How a pull works

A pull is saved as a file, such as `Invoices.csv`, and loaded like an upload. Every value therefore
still leads to a file, a row and a column. Each pull replaces the one before it:

- A row that is no longer in the source leaves the graph. Its history stays.
- A row that points to another customer now has the new link only.
- What another file, a document or a person said stays.
- If nothing changed, no new file is made.

## Cleaning the rows on the way in

Press **Cleaning** next to a source and add up to 20 steps. They run in order at every pull, before the rows are
loaded:

| Step | Does |
|---|---|
| Keep only rows where | Leaves out rows for which a [formula](DATAGRAM_FORMULAS.md) is not yes, such as `status = "open"` |
| Calculate a column | A new column, or new values for one that is there, such as `amount * 0.18` |
| Remove extra spaces | At the ends, and where there are several in a row |
| Replace values | Whole values, such as Bombay by Mumbai. Capitals do not matter |
| Fill empty cells, rename a column, leave out columns | What they say |
| Keep one row for each | The first row for each combination of the chosen columns |

**Try it** shows what each step does to the rows there are now, before anything is saved. For a database that is the
first 1,000 rows. Saving starts a pull of everything.

- What a column holds (numbers, dates, and in which order) is settled when you save. The same row therefore always
  gives the same result.
- When a cell cannot be read, the result of a formula is not known. **Keep only rows where** then leaves the row out,
  and **Calculate a column** leaves the new cell empty. Each pull says how many rows were left out and how many cells
  could not be read.
- New steps may take rows and columns away without a question. If the source itself lost a column or more than half its
  rows meanwhile, or CashFlow could use fewer than half the rows it used before, that pull is still
  [held](#a-bad-pull-does-not-replace-good-data).
- A column counts as numbers when nearly all its values are. For one that is not, write `number(amount)`.
- A formula can call a [function in code](DATAGRAM_CODE_FUNCTIONS.md#in-the-steps-and-checks-of-a-table). When its code changes, the
  next pull reads everything.
- `today()` is not allowed here, because rows loaded earlier would go out of date. Use it in a formula of the object
  type.
- If a step needs a column that is gone, the pull fails, says which step, and the earlier data stays.

## Reading only what changed

For a PostgreSQL table, an owner can choose two columns in the same window: one that changes when a row does, such as
`updated_at` or a number that goes up, and one that is different for every row. A pull then reads:

- the rows changed since the last pull, and a little before it (an hour for times, more for times without a zone, one
  day for dates, 1,000 for numbers), so that a row saved late is not missed
- the second column of every row, which shows the rows that were deleted, and those added with an old date

The changed rows are put into the last file, and the result is one whole file again. Lineage, checks and history work as
for any other pull. Everything is read again when a row was added with an old date, when the columns or steps change,
after a held pull is accepted, and once a week.

A row that changes while its date does not is only found by that weekly reading, or by a pull with `"everything": true`.

To join what a source brought in with other tables, or to work out totals, use a [combined table](DATAGRAM_COMBINED_TABLES.md).

## A bad pull does not replace good data

A pull is **held**, and the earlier data stays in use, when:

- the source returns no rows
- a column from the last pull is missing
- fewer than half the rows of the last pull come back
- one of your own [checks](DATAGRAM_CHECKS.md) is broken

An owner can then choose "Load it anyway", which covers that one pull. An empty result can never be
loaded. After five failures in a row the schedule stops until an owner starts it again.

## Keeping CashFlow up to date

Press **CashFlow** next to a source and say what its rows are: orders, deliveries, invoices or payments.
Columns with a familiar name are filled in. **Check** shows how many rows can be used, and why the others
cannot, before anything is saved. From then on, each good pull:

- replaces what the pull before it gave CashFlow, runs the checks and updates the graph
- says what changed, such as "1 new, 1 changed, 1 removed. Cases: 1 opened, 2 cleared"
- leaves out, and counts, a row that has no required value, or an amount or date that cannot be read.
  Nothing is loaded as zero

A pull is also held when CashFlow could use fewer than half the rows it used last time.

Good to know:

- Without a column for a unique row ID, an invoice is known by its number. The same number twice stays two
  records, so that the duplicate check can find it.
- A record imported by hand stays, unless it has the same type and ID. The same invoice imported by hand under
  another ID shows up as a possible duplicate. The window warns when CashFlow already has such records.
- Amounts and dates are read [as in an import by hand](CASHFLOW_INTELLIGENCE.md#dates-and-amounts): 03/04/2026 is
  3 April, unless another date shows that the month comes first.
- Stopping it keeps the records, or takes them out if you ask. Deleting the source keeps them.

## Safety

- PostgreSQL is read in a read-only transaction. There is no place to type SQL. Use a view for a
  filter or a join, and a login that can only read.
- The server must be on the public internet and its TLS certificate must be valid. A provider that
  signs its own certificate needs its CA certificate pasted in.
- Addresses are checked and pinned as for [webhooks](DATAGRAM_ACTIONS.md), also at every redirect. An
  access token is never sent on to another host.
- Passwords and tokens are stored encrypted, and never shown again.
- Only owners can see or change sources. Each change and check is in the audit log.

## API

All paths start with `/api/dg/workspaces/{ws}`, and all need the owner role.

| Call | Does |
|---|---|
| `GET /sources` | Every source with its last ten pulls |
| `POST /sources/look` | Tries a connection: the tables, or the columns and five rows. Stores nothing |
| `POST /sources` | Adds one, and starts the first pull |
| `PATCH /sources/{id}` | Changes the schedule: `hour`, `day`, `week` or `null` |
| `POST /sources/{id}/pull` | Pulls now. `{"accept_changes": true}` loads a held pull, `{"everything": true}` reads all rows |
| `POST /sources/{id}/reading/preview` | What cleaning steps would do to the rows there are now. Changes nothing |
| `PUT /sources/{id}/reading` | Saves `steps`, `changed_by` and `key`, and pulls everything |
| `GET /sources/{id}/cashflow` | The columns and five rows of the last pull |
| `POST /sources/{id}/cashflow/preview` | How many rows CashFlow could use. Changes nothing |
| `PUT /sources/{id}/cashflow` | Uses the source in CashFlow, starting with the last pull |
| `DELETE /sources/{id}/cashflow` | Stops that. `?remove_records=true` also takes its records out |
| `DELETE /sources/{id}` | Stops it and deletes its password. What it loaded stays |

## Limits

- One pull has the limits of one upload (50,000 rows and 25 MB by default) and must finish in three
  minutes.
- The table must fit in those limits, also when only changes are read. The pull is one
  whole file, but only its changed rows are loaded (see [below](#a-newer-version-of-a-file)).
- A file on the web is always read whole.
- An older version of DataGram ignores cleaning steps. After going back to one, a pull is held or loads the rows as they are.
- Older versions stay in storage and count towards the workspace's quota.
- A pull runs only while DataGram is running. On a free host that sleeps, it runs after the next visit.
- To change an address or a password, delete the source and add it again with the same name.
- A private Google Sheet is not supported. That needs a Google service account.
- CashFlow takes at most 5,000 rows from one source. A larger pull fails with that message. Use a view, such as
  open invoices only.
- Reading a real Google Sheet has not been tested, because the test environment cannot reach Google.
  PostgreSQL was tested over verified TLS against a local server.

## A newer version of a file

This holds for a pull and for an upload that replaces a file. Rows that did not change are moved to the new version
instead of read again. They keep the day they were first read, and nothing is stored twice. The result is the same as
after reading everything, which the tests check.

Everything is read again when a row could mean something else: other columns, a column that is now read as another kind,
another mapping, rows with a first and last day, no column with a different value in every row, or more than half of the rows
changed. A row is also read again when it takes part in a disagreement.

Reading a file again by hand reads all of it, so its values then count as known from that day on. Deleting the newest
version also removes the values its unchanged rows had from earlier versions.

# Checks on the rows that come in

An owner can say what must be true of the rows of a [scheduled pull](DATAGRAM_SOURCES.md), a
[combined table](DATAGRAM_COMBINED_TABLES.md) or an [uploaded file](#files-that-people-upload). New rows are checked before they replace the earlier ones. This is what Foundry
calls [data expectations](https://www.palantir.com/docs/foundry/maintaining-pipelines/define-data-expectations/).

Press **Checks** next to a source under Integrations, next to a combined table under Datasets, or on the page of a dataset that
came from an uploaded file:

| Check | Broken when |
|---|---|
| A column is filled in | A cell is empty, or holds a mark for nothing such as `n/a` |
| No two rows are the same in | An earlier row has the same values in all the chosen columns |
| A column holds only these values | A cell holds something else. Capitals do not matter, and an empty cell is fine |
| Every row follows a rule | A [formula](DATAGRAM_FORMULAS.md) such as `amount >= 0` gives no, or a cell it needs cannot be read. An empty cell is fine |
| The newest date is recent | It is more than so many days ago |
| There are enough rows | There are fewer, or more, than you said |

**Try them** shows what the checks say of the rows there are now, with the numbers of the first rows that break one. From 20
rows on, DataGram suggests checks that those rows pass. The first four can allow a share of the rows to break them.

## What happens when one is broken

- **Stop, and keep the earlier rows:** the pull is held. Combined tables, metrics and CashFlow go on with the earlier rows,
  since nothing replaced them. An owner can choose "Load it anyway" for that one pull, which still says what was wrong.
- **Load the rows, and say so:** the result of the pull says which check is broken.

Owners get a note under the bell when a pull is held, fails, or breaks a check that only warns. The same trouble is said once,
not every hour. Whoever asked for it also gets [an email that something waits](DATAGRAM_ACTIONS.md#telling-people).

## Files that people upload

Checks on a dataset are for the next versions of its file, which have the same name. If the name changes each month, write `*`
for the part that does: `invoices*.csv` covers `invoices jan.csv` and `invoices feb.csv`. In a workbook with several sheets,
each sheet has its own checks. The only sheet of a workbook may change its name, but once there are several, the checks stay
with the sheet that has the name it had when they were set. If a sheet with checks is gone or has a new name, the file is held, since nothing says that its
rows are fine. Load it anyway, and **Checks** on any of its sheets then offers to use the checks of the lost sheet there, or to
remove them.

- **A file that breaks a check that stops is held.** Nothing in it is loaded, and the version before it stays in use. The
  Uploads page says why, and the owners and the person who uploaded it get a note.
- **Upload a corrected file**, and it replaces the version in use, not the held one. Or change the checks and press "Check
  again". An owner can press "Load it anyway" for that one file. Neither works once a newer version is there.
- **"Preview a file"** says beforehand if a check would hold it, for a file of at most 5 MB.
- **A file that is in use already is never held.** If you reprocess it, the result says which check is broken.

Everyone in the workspace can see why a file was held, so that text names columns and counts, and not your limits or lists.
Checks are deleted with the last loaded file that they are for.

## Good to know

- Checks run on every row that would be loaded, after the [cleaning steps](DATAGRAM_SOURCES.md#cleaning-the-rows-on-the-way-in), also when only the changed rows were read.
- What a column holds (numbers, dates, and in which order) is settled when you save. If amounts later arrive as words,
  the rule about amounts is broken. It does not pass because nothing could be compared.
- A check on a column that is gone is broken.
- Saving checks does not remove what is loaded already.
- Messages name columns, counts and row numbers, never the value of a row.

## Limits

- The first file of a name cannot be checked before it is loaded, unless a name with `*` covers it already.
- A table inside a PDF or Word file can be checked, but which table is which goes by its order there.
- A check reads one table. "Every customer on an invoice is a known customer" needs a combined table that joins the two.
- A rule can call a [function in code](DATAGRAM_CODE_FUNCTIONS.md#in-the-steps-and-checks-of-a-table), such as one that looks at the last
  digit of a number.
- `today()` cannot be used in a rule. Use the check on the newest date.
- A source, or one table or sheet of a file, has at most 20 checks. It needs one good load before the first can be made.

API, for owners: `GET` and `PUT /api/dg/workspaces/{ws}/sources/{id}/checks` with `checks`, and `POST .../checks/preview`. For uploaded files the same three are under
`/datasets/{id}/checks`, with `files` for the name, `astray` for the
checks whose sheet is gone and `drop` with the ids of those to remove, and `POST .../files/{id}/load-anyway` loads a held file.

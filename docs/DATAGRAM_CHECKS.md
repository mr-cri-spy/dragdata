# Checks on the rows that come in

An owner can say what must be true of the rows of a [scheduled pull](DATAGRAM_SOURCES.md) or a
[combined table](DATAGRAM_COMBINED_TABLES.md). New rows are checked before they replace the earlier ones. This is what Foundry
calls [data expectations](https://www.palantir.com/docs/foundry/maintaining-pipelines/define-data-expectations/).

Press **Checks** next to a source under Integrations, or next to a combined table under Datasets:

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
not every hour. Nothing is sent by email.

## Good to know

- Checks run on every row that would be loaded, after the [cleaning steps](DATAGRAM_SOURCES.md#cleaning-the-rows-on-the-way-in), also when only the changed rows were read.
- What a column holds (numbers, dates, and in which order) is settled when you save. If amounts later arrive as words,
  the rule about amounts is broken. It does not pass because nothing could be compared.
- A check on a column that is gone is broken.
- Saving checks does not remove what is loaded already.
- Messages name columns, counts and row numbers, never the value of a row.

## Limits

- Files uploaded by hand are not checked. The page Data quality lists what looks odd in them.
- A check reads one table. "Every customer on an invoice is a known customer" needs a combined table that joins the two.
- `today()` cannot be used in a rule. Use the check on the newest date.
- A source has at most 20 checks, and needs one good pull before the first can be made.

API, for owners: `GET` and `PUT /api/dg/workspaces/{ws}/sources/{id}/checks` with `checks`, and `POST .../checks/preview`.

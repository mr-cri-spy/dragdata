# Calculated properties

An editor can give an object type a property that is worked out from its others, such as
`amount - first(paid, 0)` as `balance`, or from the records linked to it, such as `total(Invoice, balance)` on a customer. Go to Ontology, find the type and choose **Add a formula**. The result on real
objects shows while you type, with how many of them have no value.

## Why the numbers can be trusted

- **Nothing is stored.** The value is worked out when it is read, so it is never out of date, and every input
  still leads to its source row.
- **A formula is not code.** A small parser knows the operators and functions below and nothing else.
- **Kinds are checked when you save.** Multiplying a date, or an `if` that gives a number in one case and a text in
  the other, is refused with the reason.
- **Unknown is not zero.** If a value it needs is missing or cannot be read, or it would divide by zero, the result is
  empty. Write `first(paid, 0)` to say that a missing value counts as zero.
- **Hidden stays hidden.** Someone who may not see an input does not see the result. Agents count as viewers.

## What you can write

| | |
|---|---|
| Numbers | `+ - * /` and brackets. Decimals are exact. Results keep ten decimals |
| Comparing | `= != < <= > >=`. Texts are compared without looking at capitals |
| Conditions | `and`, `or`, `not`, `yes`, `no` |
| Dates | `date + 30` is a date, and one date minus another is a number of days. The time of day is not used |
| Texts | in `"double"` or `'single'` quotes |
| Names | as on the type. A name with a space, or one of the words above, goes in brackets: `[net pay]` |

Functions: `if`, `first`, `is_empty`, `round`, `abs`, `min`, `max`, `today`, `days_between`, `distance`, `inside`, `area_km2`, `length_km`, `year`, `month`, `concat`,
`lower`, `upper` and `contains`. The form explains each one. An owner can add others by writing
[functions in code](DATAGRAM_CODE_FUNCTIONS.md).

A formula can use other formulas of the same type, but not in a circle.

## Adding up linked records

| Write | It gives |
|---|---|
| `count(Invoice)` | how many invoices are linked |
| `total(Invoice, amount)` | their amounts, added up |
| `total(Invoice, amount - first(paid, 0), due < today())` | the same for a value worked out on each, and only where the last part is yes |
| `average`, `smallest`, `largest` | written the same way. The last two also take dates |
| `value_of(Customer, region)` | the value itself, a number, a date, a text or a yes or no. Empty if several linked records say different things |
| `different(Invoice, status)` | how many different values there are. Capitals make no difference |
| `values_of(Invoice, status)` | the different values as one text, such as *open; paid*. The first 20, and how many more |
| `latest(Reading, takenAt, pressure)` | the value of the record with the latest date or time. `earliest` gives the first one |
| `series(Reading, takenAt, pressure)` | all of them in order, as a line on the page of the record |
| `my_function(list(Invoice, amount))` | the value of each, handed to a [function in code](DATAGRAM_CODE_FUNCTIONS.md#a-list-from-linked-records) |
| `my_function(this)` | the record itself, handed to a [function in code that reads other records](DATAGRAM_CODE_FUNCTIONS.md#a-formula-that-hands-over-its-record) |

The first word says which records: the name of the linked type, or the name of the link when several links lead to that
type. The form has a button for each. What follows is about each linked record, and can use the formulas of its type.

- **A linked record counts once**, however many files mention the link.
- **Unknown is not zero here either.** If one record that counts has no usable value, or it cannot be known whether it
  counts, the result is empty. Write `first(paid, 0)`, or leave such records out with a condition. A record that is
  only mentioned by another file counts in `count(Invoice)`, and has no values there. `value_of` without a condition gives what that file
  says about it: a salary sheet names the employee, so salaries can be split by name before the list of employees is loaded.
- With nothing linked, `count`, `different` and `total` give 0 and the others are empty.
- **Hidden stays hidden.** Someone who may not see a property that is added up does not see the total. A member who
  sees [only some objects](DATAGRAM_ROW_LIMITS.md) never sees a value from linked records, as others may be in it.
- For a past day, the links and the values are those of that day.
- Renaming the linked type or its properties changes the formula too. A formula that others add up cannot be deleted
  or changed so that they would stop.

### Values over time

The readings of a pump, the prices of a product or the balances of an account are records of their own, each with a date and a
number. `series(Reading, takenAt, pressure)` on a pump puts them in order and draws them on its page. A condition at the end
picks some, such as `takenAt > today() - 30`. Nothing is copied: a new file with readings makes the line longer.

- `latest` and `earliest` give one value, a number, a date, a text or a yes or no. Metrics, rules, Explore and other formulas use that,
  as in a rule for pumps whose `latest(Reading, takenAt, pressure)` is above 9. The line itself is only for the page of a record, and for
  agents and programs that read the record.
- **The time of day counts** when the date is a property as it is stored. A date that is worked out is a whole day. Times with a zone
  are told in UTC.
- **A line says what is missing.** Records without a usable date or value are left out and counted below it.
- **An end that is not certain is empty**: when a record has no date, as it could be the last one, or when two records at that
  time have different values. Leave such records out with a condition, as in `not is_empty(takenAt)`.
- More than 1,000 values are drawn as 400 averages, each with the lowest and highest value of its stretch, so a short peak still
  shows.
- Before a release with these words, a workspace could have a [function in code](DATAGRAM_CODE_FUNCTIONS.md) called `latest`,
  `earliest`, `series`, `value_of`, `different` or `values_of`. A formula that calls it now says that it needs attention. Give that function another name.

### Two links away

Give the type in between a formula, and add that up. With `received` as `total(Receipt, value)` on an invoice, a customer
can have `total(Invoice, amount - received)`: what they still owe, from receipts two links away. Everything above also
holds over the second link. A receipt that is linked to two invoices counts in each of them, and so twice for the
customer.

Two links are the limit, and a change that would make an existing formula reach further is refused. Links from a type to
itself cannot be used. [Combined tables](DATAGRAM_COMBINED_TABLES.md) do both.

## Where it works

- [Metrics and rules](DATAGRAM_METRICS_AND_RULES.md), as the value, a condition or the way to split, and so also in
  the ask box and [automatic requests](DATAGRAM_AUTOMATIONS.md). For a past day, `today()` is that day.
  The formula itself is always today's: an earlier version of it is not kept for past days.
- The page of an object, and MCP (`datagram_get_object`, `datagram_ontology`).
- "What uses this" lists it, and [renaming a property](DATAGRAM_RENAMES.md) changes the formula too.

Not in: interfaces, search, exports, the checks of an action (an action can have
[its own formula](DATAGRAM_ACTIONS.md#values-from-a-formula) and check that), and limits on what a member sees.

If a later file brings a column with the same name, the formula stops and says so. The formulas and metrics that use
it stop too, instead of quietly using the column. Rename the new property to start them again. An object type can have 30 formulas.

An older DataGram ignores formulas, and shows metrics that use one as needing attention. While an older
version still runs beside a newer one, do not approve automatic requests whose rule uses a formula: the older one
cannot check that they still match.

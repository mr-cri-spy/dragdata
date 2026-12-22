# DataGram metrics and rules

A **metric** is a number, such as "Total open amount". A **rule** is a list of objects that need
attention, such as "Overdue unpaid invoices". Both are defined once and saved. The Metrics page, the
ask box and AI agents (through MCP) then all give the same answer.

## Why the numbers can be trusted

Every result says:

- how many objects it used, with a list that leads to each object and its source rows
- how many it left out, and why: no value, not a number, or only mentioned by another record
- whether it mixes currencies, when the type has a `currency` property

Sums use exact decimal arithmetic. No model is called and no expression is evaluated.

## Definition

| Part | Metric | Rule |
|---|---|---|
| `object_type_id` | required: a type or an [interface](DATAGRAM_INTERFACES.md) | required |
| `conditions` | optional filter | at least one, and all must be true |
| `aggregate` | `count`, `sum`, `avg`, `min`, `max`, `count_distinct` | not allowed |
| `property` | required unless the aggregate is `count` | not allowed |
| `group_by` | optional | not allowed |
| `severity` | not used | `low`, `medium` or `high` |

A condition compares a property, or the number of active links of one type. Its `value` can be
replaced by `days_from_today`, so `{"property": "dueDate", "op": "lt", "days_from_today": 0}` means
"due before today". Dates use the UTC day. The operators are the same as for
[actions](DATAGRAM_ACTIONS.md).

## API

All paths start with `/api/dg/workspaces/{ws}`.

| Call | Role | Does |
|---|---|---|
| `GET /measures` | viewer | All metrics and rules with current results |
| `GET /measures/{name}` | viewer | One, with up to 200 of its objects |
| `GET /measures/suggestions` | viewer | Ideas worked out from the columns and links |
| `PUT /measures` | editor | Create one, or a new version of the one with the same `name` |
| `DELETE /measures/{name}` | editor | Delete one |

If a property that a definition uses is renamed or removed, the result is replaced by a message
saying so.

## Limits today

- A metric covers one object type. There are no ratios, formulas or trends over time.
- Results are calculated on each request by reading every object of the type. That suits tens of
  thousands of objects, not millions.
- A rule can ask for an action by itself, with a person's approval ([details](DATAGRAM_AUTOMATIONS.md)). It does not
  send email or chat messages.
- The six CashFlow checks are still separate Python code.

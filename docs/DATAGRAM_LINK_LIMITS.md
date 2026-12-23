# DataGram link limits

An editor can say how many records a link may join: an invoice has one customer, while a customer
has many invoices. DataGram then lists the records that break it, such as an invoice that two files
put on different customers.

Set it on the Ontology page, under Link types, in the "How many" column:

| Choice | Meaning |
|---|---|
| Any number | No limit. This is how every link starts |
| One Customer for each Invoice | An invoice links to at most one customer |
| One Invoice for each Customer | A customer is linked from at most one invoice |
| One to one | Both |

Without a limit, the page says what the data does so far, such as "So far: one Customer for each
Invoice". DataGram never sets a limit by itself.

## What a limit does

- **Files are never refused.** The file may be right and the limit wrong, so its links are kept and the
  records over the limit are listed with everything they link to.
- **New links are refused.** This covers a link made by hand, by an action, or by an agent's proposal
  when a person approves it. An action that creates a record is also checked when it is asked for.
- **Only current links count.** A link that ended, was undone or belongs to a deleted file does not.
- **Merging two records is allowed**, and can put the result over the limit. It is then listed.

Agents see each limit in `datagram_ontology`. The Turtle export carries it as a SHACL `maxCount`, so
exported records over the limit fail its shapes. Two links that share a name in the export carry none,
because SHACL would count them together.

A limit says "at most one". It cannot say "at least one" or "at most three".

## API

All paths start with `/api/dg/workspaces/{ws}`.

| Call | Role | Does |
|---|---|---|
| `GET /ontology` | viewer | Each link type has `one_target`, `one_source`, `over_limit`, and the most links one record has at each end |
| `PUT /ontology/links/{id}/limit` | editor | Takes `one_target` and `one_source`. Saved as an ontology version |
| `GET /ontology/links/{id}/over` | viewer | Records over the limit: the first 100, with up to 10 links each, and the total |

`one_target` means that each record at the start of the link has at most one at its end.

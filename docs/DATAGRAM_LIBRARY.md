# Libraries for developers

A developer can build a program of their own on a workspace: a script that chases late invoices, a job that fills a
report, or the server of an app. DataGram writes a library for it in Python or TypeScript, with a class for every type
of that workspace, so that an editor completes the names and a type check finds a wrong one before the program runs.

It is the counterpart of Palantir's Ontology SDK. Code: `library.py`, `client_base.py`, `client_base.ts` and
`programs.py` in `src/dragdata/datagram/`. Tests: `tests/datagram/test_library.py`.

## Start

1. An owner opens **Integrations, AI agents and programs** and downloads the library. It is one file that needs nothing else:
   Python 3.10 or later, or anything with `fetch`, such as Node 18 once the file is compiled. Node 22.6 or later can run the TypeScript file as it is, with `--experimental-strip-types`.
2. The same page gives a token. One that may propose changes can also ask for actions.
3. Put the token in `DATAGRAM_TOKEN`, not in the code. If the file does not know the address, put that in `DATAGRAM_URL` for Python, or give it as `url` in TypeScript.

```python
from datetime import date
from datagram_client import Customer, DataGram, Days, Invoice

dg = DataGram()
late = dg.objects(Invoice).where(Invoice.props.state.eq("open"), Invoice.props.due.lt(Days(0)))
print(late.count(), late.sum(Invoice.props.amount))
for invoice in late.order_by(Invoice.props.amount, descending=True).take(10):
    print(invoice.invoice_id, invoice.amount, invoice.due)

customer = dg.objects(Customer).get("C1")
if customer:
    for invoice in customer.linked(Customer.links.invoice_customer):
        print(invoice)
```

```ts
import { Customer, DataGram, Invoice, days } from "./datagram_client.ts";

const dg = new DataGram({ token: process.env.DATAGRAM_TOKEN! });
const late = dg.objects(Invoice).where(Invoice.props.state.eq("open"), Invoice.props.due.lt(days(0)));
for await (const i of late.select("amount", "due")) console.log(i.amount, i.due);
```

## What it can do

| | Python | TypeScript |
|---|---|---|
| Read all, some, one | `for x in records`, `.take(10)`, `.get("I1")`, `.page(100)` | `for await`, `.take(10)`, `.get("I1")`, `.page(100)` |
| Narrow down | `.where(...)` with `eq`, `gt`, `one_of`, `is_empty`, `like`, a day counted from today, or how many links there are | the same, in camel case |
| Follow links | `.to(Invoice.links.x)` for all, `invoice.linked(...)` for one, up to three in a row | `.to(...)`, `dg.linked(invoice, ...)` |
| Add up | `.count()`, `.sum(p)`, `.avg(p)`, `.min(p)`, `.max(p)`, `.percentile(p)`, `.different(p)` | the same |
| Groups | `.split(p, every="month").groups("sum", q)` | `.split(p, { every: "month" }).groups("sum", q)` |
| Metrics | `dg.metrics.name()` | the same |
| Functions in code | `dg.functions.name(customer=c)`, which gives a value or typed records | `dg.functions.name({ customer: c })` |
| Actions | `dg.actions.name(record, limit=5, why="...")` | `dg.actions.name(record, { limit: 5 }, { why: "..." })` |

**An action is only asked for.** It waits in the review queue, and `dg.run(id)` says what became of it. With `check_only`
the inputs and checks are tried and nothing is kept. With a `key` of your own, a program that tries again after a lost
connection does not ask twice.

**Values keep every digit.** An amount is a `Decimal` in Python and a text in TypeScript. A property is empty where the record has
no value, and also where the value is not what the type says, such as "to follow" for an amount. That text is then in
`object_unreadable` or `$unreadable`: a program can tell the two apart. A sum over amounts in several currencies is refused.

**When the types change**, download the file again. `dg.changed()` says whether it is time to. A property that was renamed
or removed gives an error with its name, never an empty value.

## What a program may see

- The token decides the workspace, and works like an agent's: it expires, an owner can revoke it at once, and it sees no
  property that is [hidden](DATAGRAM_PROPERTY_VISIBILITY.md) or [labelled](DATAGRAM_LABELS.md). The library does not contain their names either.
- A token can be for [chosen parts only](#a-token-for-chosen-parts).
- Where a label closes a whole kind of record, programs get nothing, because a sum could tell of what is closed.
- A token must not reach a browser: whoever opens the page could read it. Requests from other web pages are refused, and
  so the TypeScript library is for servers.
- Both libraries only talk to an `https://` address, or to your own computer, and follow no redirect with the token.
- Names and descriptions come from files. They are written as quoted texts or as one line of comment, and a name in code
  has only letters, digits and underscores, so a column cannot smuggle code into the file.

## A token for chosen parts

A portal for customers needs no payroll. When an owner adds a token, **For a program, and only for the parts I choose** shows
the types, actions, functions and metrics of the workspace, with nothing chosen yet. The token then opens those and nothing else, and
the list of tokens has a library with only them.

- What was not chosen is refused in the same words as what does not exist.
- A link is there only if both of its types are chosen, and for a link with details also the type of the records in between.
  Otherwise it can be neither followed nor counted.
- An action, a function or a metric that is chosen works as it was made, also where it reads other types. So does a property that is
  calculated from linked records. Choosing one is saying that its result may be known. A function that takes or gives records of a
  type that was not chosen is refused, and of the records that it looked at only those of chosen types are named.
- The address for AI agents (MCP) refuses such a token, because one question there can touch everything. An agent that writes its own
  requests to the address for programs is a program, and gets the chosen parts.
- If a function is changed later so that it takes or gives records of a type that was not chosen, the token can no longer ask it.
- The choice cannot be changed later. Add another token and revoke the first.
- It limits which types, not which records: a program with a type sees every record of it.

## Without a library

Any program that speaks HTTP can use the same address, with `Authorization: Bearer <token>`:

| | |
|---|---|
| `GET /api/dg/v1/ontology` | The types, links, actions, functions and metrics, with their ids and a version |
| `POST /api/dg/v1/objects` | `steps` (a type with conditions, then links), `ids` if the first step is only about these records, `columns`, `sort`, `size` and `after` |
| `POST /api/dg/v1/aggregate` | The same `steps`, with `aggregate`, `property` and how to split |
| `POST /api/dg/v1/functions/{name}`, `GET /api/dg/v1/metrics/{name}` | An answer |
| `POST /api/dg/v1/actions/{name}`, `GET /api/dg/v1/runs/{id}` | Ask for an action, and see what became of it |
| `GET /api/dg/v1/library/python` | The library, for a build that loads it by itself. Also `typescript` |

## Speed and limits

100,000 invoices on local PostgreSQL, on a development machine on 29 December 2026: all of them in 6.4 seconds, in pages of 1,000
that each take about as long. A total took 0.9 seconds, one record by its key 0.7, and a page in a sort order 2.2, because the
whole list is sorted each time. A page holds 1,000 records at most, and groups are shown up to 50.

Records that change while a list is read are read as they are at that moment. There is no snapshot of the whole list.

## What Palantir's SDK has and this does not

Compared with its public documentation on 29 December 2026, not in a tenant. It also has: sign-in for the people who use an app, so
that a page in the browser reads with their own rights; news of changes as they happen; one fixed view of the data while paging; interfaces, attached
files and media; sets that are joined or taken away from each other; values worked out for one query; many actions in one call; a Java library, and packages with versions in a registry.
Links between two records of the same type are here only possible where the link has details.

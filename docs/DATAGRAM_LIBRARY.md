# Libraries for developers

A developer can build a program of their own on a workspace: a script that chases late invoices, a job that fills a
report, the server of an app, or [a web page where your team signs in](#a-web-page-where-people-sign-in). DataGram writes a library for it in Python, TypeScript or Java, with a class for every type
of that workspace, so that an editor completes the names and a type check finds a wrong one before the program runs.

It is the counterpart of Palantir's Ontology SDK. Code: `library.py`, `client_base.py`, `client_base.ts`, `client_base.java`, `client_page.ts`,
`programs.py`, `packages.py`, `watching.py`, `waking.py` and `own_pages.py` in `src/dragdata/datagram/`. Tests: `tests/datagram/test_library.py`, `test_library_java.py`, `test_library_files.py`, `test_library_asks.py`, `test_library_interfaces.py`, `test_packages.py`, `test_waking.py` and `test_own_pages.py`.

## Start

1. An owner opens **Integrations, AI agents and programs** and downloads the library. It is one file that needs nothing else:
   Python 3.10 or later, Java 17 or later, or anything with `fetch`, such as Node 18 once the file is compiled. Node 22.6 or later can run the TypeScript file as it is, with `--experimental-strip-types`.
2. The same page gives a token. One that may propose changes can also ask for actions.
   A team is better served by [a package with version numbers](#a-package-with-version-numbers).
3. Put the token in `DATAGRAM_TOKEN`, not in the code. If the file does not know the address, put that in `DATAGRAM_URL` for Python and Java, or give it as `url` in TypeScript.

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

```java
import datagram.DataGramClient.DataGram;
import datagram.DataGramClient.Days;
import datagram.DataGramClient.Invoice;
import datagram.DataGramClient.Records;

DataGram dg = new DataGram();
Records<Invoice> late = dg.objects(Invoice.kind).where(Invoice.props.state.eq("open"), Invoice.props.due.lt(new Days(0)));
System.out.println(late.count() + " " + late.sum(Invoice.props.amount));
for (Invoice i : late.orderByDescending(Invoice.props.amount).take(10)) System.out.println(i.amount() + " " + i.due());
```

The [Java library](#in-java) differs a little from the other two.

## What it can do

| | Python | TypeScript |
|---|---|---|
| Read all, some, one | `for x in records`, `.take(10)`, `.get("I1")`, `.page(100)` | `for await`, `.take(10)`, `.get("I1")`, `.page(100)` |
| Narrow down | `.where(...)` with `eq`, `gt`, `one_of`, `is_empty`, `like`, a day counted from today, or how many links there are | the same, in camel case |
| Follow links | `.to(Invoice.links.x)` for all, `invoice.linked(...)` for one, up to three in a row | `.to(...)`, `dg.linked(invoice, ...)` |
| Join sets | `.union(b)`, `.intersect(b)`, `.subtract(b)`, also with several | the same |
| [A long list at one moment](#a-long-list-as-it-was-at-one-moment) | `for x in records.fixed()` | the same, with `for await` |
| Add up | `.count()`, `.sum(p)`, `.avg(p)`, `.min(p)`, `.max(p)`, `.percentile(p)`, `.different(p)` | the same |
| [Work a value out](#a-value-for-one-question) | `.work_out(Worked.number("overdue", "total(Invoice, amount)"))` | `.workOut(...)`, the same |
| Groups | `.split(p, every="month").groups("sum", q)` | `.split(p, { every: "month" }).groups("sum", q)` |
| [News of changes](#news-of-changes) | `for change in records.watch(): ...` | `const stop = records.watch((change) => ...)` |
| [Attached files](#attached-files) | `deal.contract.read()` | `await dg.read(deal.contract)` |
| Metrics | `dg.metrics.name()` | the same |
| Functions in code | `dg.functions.name(customer=c)`, which gives a value or typed records | `dg.functions.name({ customer: c })` |
| Actions | `dg.actions.name(record, limit=5, why="...")` | `dg.actions.name(record, { limit: 5 }, { why: "..." })` |

**Sets of one type can be joined.** "Customers without an open invoice" is `dg.objects(Customer).subtract(open.to(Invoice.links.x))`. What comes out is a set
like any other: it can be narrowed down, followed, added up, watched and joined again, with 20 sets at most in one question. It is worked out by
DataGram, and anew for each page of a long list.

**An interface is there like a type.** If `Party` [covers customers and suppliers](DATAGRAM_INTERFACES.md), `dg.objects(Party)` reads both under the shared names, and can be
narrowed down, split, added up, joined and watched. An action over an interface takes such a record.
An input that is a record of an interface takes one of each of its types too (in Java any record; the workspace checks it).

- `dg.objects(Customer).with_id(party.object_id)` gives the whole customer, or nothing if the party is a supplier. In TypeScript it is `dg.objects(Customer, [party.$id]).first()`.
- Its [shared links](DATAGRAM_INTERFACES.md#links-that-the-types-share) are there: `parties.to(Party.links.documents)` gives the invoices of the customers and the bills of the
  suppliers, as `Document` if the link says that it leads to that interface. A link that says nothing about where it leads is there once for each type it leads to.
- An interface has no key.
- It is left out while it needs a repair, for a token that does not open all of its types, and for a visitor of a web page who sees only some records.

**An action is only asked for.** It waits in the review queue, and `dg.run(id)` says what became of it. With `check_only`
the inputs and checks are tried and nothing is kept. With a `key` of your own, a program that tries again after a lost
connection does not ask twice.

**A file for an action** is a `NewFile`: its name and what is in it, or `NewFile.of(path)` in Python and Java. The library sends it before it asks.
An input for [several files](DATAGRAM_ACTIONS.md#several-values-and-files) takes a list of them.

```python
dg.actions.sign(deal, contract=NewFile.of("signed.pdf"), why="The buyer signed today")
```

**Several actions in one call** are all asked for, or none if one of them is refused. The error says which one.

```python
with dg.together() as many:
    dg.actions.sign(deal, contract=file, why="The buyer signed today")
    dg.actions.close(deal, why="It is signed")
print(many.runs)
```

```ts
const runs = await dg.together(() => {
  dg.actions.sign(deal, { contract: new NewFile("signed.pdf", blob) }, { why: "The buyer signed today" });
  dg.actions.close(deal, {}, { why: "It is signed" });
});
```

- 20 actions at most. "All or none" is about asking: in the review queue each of them is approved or refused by itself.
- They are done one after the other. On a web page, where an action can be done at once, a later one finds what an earlier one did.
- If two such calls change the same records in another order, one of them gets an error with the status 409 and can be sent again.
- In TypeScript the function that asks must not wait for anything, so no `await` in it.

**Values keep every digit.** An amount is a `Decimal` in Python, a `BigDecimal` in Java and a text in TypeScript. A property is empty where the record has
no value, and also where the value is not what the type says, such as "to follow" for an amount. That text is then in
`object_unreadable` or `$unreadable`: a program can tell the two apart. A sum over amounts in several currencies is refused.

**When the types change**, download the file again. `dg.changed()` says whether it is time to. A property that was renamed
or removed gives an error with its name, never an empty value.

### In Java

The file goes into `src/main/java/datagram/` as `DataGramClient.java`, and needs nothing but the JDK. What stands in the table works as in Python, with these names:

- `record.amount()` reads a property and is null where there is none. `.get("I1")` and `.first()` give an `Optional`, and `.stream()` a stream.
- `.split(p, Every.MONTH).groupsSum(q)` gives groups. There is one such method for each way to add up, so that the compiler knows what comes back.
  For a day or a time it is `.avgTime(p)` and `.percentileTime(p, 50)`.
- Sets are joined one at a time: `a.union(b).union(c)`.
- An action takes what it needs by name: `dg.actions.raiseLimit(customer).limit(5).key("mine").ask("why")`, or `.check("why")` to only try it.
  Several in one call are `dg.together("why", dg.actions.sign(deal).contract(file), dg.actions.close(deal))`, or `checkTogether` to only try them.
  A value that is missing or not one of the choices is refused by DataGram, not by the compiler.
- A function takes its inputs in order, those that can be left out last: `dg.functions.owes(customer)`.
- `for (Change<Invoice> c : late.watch())` waits in the thread that it runs in, and ends when you leave the loop or interrupt that thread.
- A time is a `Moment`, which says whether the data named an offset. A time without one is not taken for UTC.
- Import types by their name and not with `*`, because a type of yours can have the name of a class of Java, such as `Process`.

## A package with version numbers

With a file that somebody downloads again now and then, nobody knows which one a program was built with. A package has versions that
never change. An owner makes them under **Integrations, Library packages**, of the whole workspace or of chosen parts, and pip and npm install
them straight from DataGram with a token.

```sh
pip install datagram-acme --index-url https://__token__:$DATAGRAM_TOKEN@datagram.example.com/api/dg/v1/packages/python/simple/
```

```ini
# .npmrc, then: npm install @datagram/acme
@datagram:registry=https://datagram.example.com/api/dg/v1/packages/npm/
//datagram.example.com/api/dg/v1/packages/npm/:_authToken=${DATAGRAM_TOKEN}
```

```python
from datagram_acme import DataGram, Invoice
```

- **The number says what a new version means for a program.** DataGram compares it with the last one. If something is gone, or takes or
  gives something else, it is 2.0.0. If there is only something new, 1.1.0. If only texts are different, or DataGram writes the library in
  another way, 1.0.1. The owner sees the list of changes before making the version, and cannot make one where nothing is different.
- The number compares what the library names. It does not know that an action now does something else, or that a function counts differently.
- **Use `--index-url`, not `--extra-index-url`**: with the second one, pip also looks for the name in the public index, where a stranger could
  register it. The package needs no other one, so install the rest of your program in a separate step.
- The npm package is JavaScript with type declarations, for Node 18 or later. [Web pages](#a-web-page-where-people-sign-in) still use their own file.
- For Java there is a project for Maven to download, also at `/api/dg/v1/packages/java/acme/datagram-acme-1.0.0.zip`. `mvn install` puts it among
  your own packages. DataGram has no Java compiler, so it does not serve a finished one.
- **A token gets a version only while it can read everything that is named in it.** Once an owner hides a property, versions with its name are
  refused until there is a new one. A token for chosen parts needs a package with those parts or fewer.
  What no longer exists is not compared: if a hidden property was removed or renamed since, withdraw the versions that still have its old name.
- **Withdrawing** a version deletes its files, which cannot be undone. Its number is not used again. Programs that already have it go on working.
- Each download is in the audit log, with the name of the token. A workspace has 20 packages at most, and a package 50 versions that are not withdrawn.
- The name of a package cannot be changed later. A package stays until its workspace goes, but all of its versions can be withdrawn.

## News of changes

A list on a screen should follow the data without a reload, and a job should act when an invoice becomes late.

```python
for change in late.watch():             # waits, and gives each change
    for invoice in change.added:
        print("now late:", invoice)
```

```ts
const stop = late.watch(({ records }) => show(records), { onError: (e) => tell(e.message) });
```

- Each change has all `records` as they are now, and which of them were `added`, `changed` or are `gone`. The first one is what there is at
  the start, all of it as `added`.
- News usually comes within a second. What changes and changes back at once is not seen, and many changes in a row come together, about
  twice a second.
- To hear of them less often, say how often in seconds: `watch(every=60)`, `{ every: 60 }` or `watch(Duration.ofMinutes(1))`. The least is 2.
- A change to something that whoever asks may not see is not told, not even that there was one. A record that they may no longer see is `gone`.
- Up to 1,000 records can be watched at a time. For more, narrow them down. Read only the properties you need with `.select(...)`: then a change to
  another one is no news.
- While DataGram cannot be reached the library goes on trying, up to a minute apart, also before the first answer. When a token ends or a person's session is over it says so and stops.
- A browser tab in the background does not ask, and catches up once it is looked at again.
- A condition that depends on the day, a changed definition or a changed right can take a minute longer to show.

The library leaves its question open: DataGram answers it as soon as a record or a link changed in a way that the reader may see, or after
25 seconds without news, and then the library asks again. A question that is open holds no worker and no connection to the database. Before
each answer DataGram looks again at who asks and what they may see.

- 200 lists can be waited for at a time, and 20 for one token or person. Whoever comes after that hears of changes by asking every 5 seconds.
- News comes at once if the same process stored the change, as with one server. With several, changes made by another one take up to 5 seconds.
- It is an ordinary request and not a WebSocket. It needs nothing special from a proxy on the way, except that it lets an answer take 25 seconds.

### Many lists over one connection

A page or a job that follows several lists needs only one open question for up to 20 of them. It is answered as soon as one of them has news.

```python
for name, change in dg.watch({"late": late, "held": held}):
    print(name, len(change.added), "new")
```

- In TypeScript there is nothing to do: lists that one client watches share a connection, because a browser has few for one site. From the 21st on they
  need another. A list with its own `every` asks for itself.
- In Java: `for (News n : dg.watch(late, held)) n.about(late).ifPresent(change -> show(change.records()))`.
- Each list has its own changes, and only those that are different are sent.
- In TypeScript a list that can no longer be read ends alone and tells its `onError`. In Python and Java the loop ends with that error.

## Attached files

A property that holds a [file](DATAGRAM_MODELLING.md) gives its `name`, and what is in it once you ask: `bytes` in Python, `byte[]` in Java and a `Blob`
in TypeScript, 10 MB at most. Its `file_id` or `fileId` is empty where the data only names a file that nobody attached.

- Only the file that the record has now can be read. Earlier ones are for people who work in DataGram.
- Whoever may not see the record or the property does not get the file. If a [label](DATAGRAM_LABELS.md) covers a kind of content, a program gets
  no files at all, because nobody has looked for that content inside them. The same goes for the visitor of a web page who is not an owner.
- Each time one is read, it is in the audit log with the name of the token or page, and the person if there is one.
- The answer does not say what kind of file it is. A page must not show one that somebody else attached as if it were its own content.
- To attach one, [give it to an action](#what-it-can-do) that has an input for a file. Whoever approves the action can open the file first. A file is used once and
  only by the token or person that sent it. It is deleted if the action is refused, and after a day if none asked for it. 100 can wait for an action.
- An AI agent still cannot give a file to an action.

## What a program may see

- The token decides the workspace, and works like an agent's: it expires, an owner can revoke it at once, and it sees no
  property that is [hidden](DATAGRAM_PROPERTY_VISIBILITY.md) or [labelled](DATAGRAM_LABELS.md). The library does not contain their names either.
- A token can be for [chosen parts only](#a-token-for-chosen-parts).
- Where a label closes a whole kind of record, programs get nothing, because a sum could tell of what is closed.
- A token must not reach a browser: whoever opens the page could read it. Requests with a token from other web pages are refused.
  A page in a browser has [a library of its own](#a-web-page-where-people-sign-in), without a token.
- The libraries only talk to an `https://` address, or to your own computer, and follow no redirect with the token.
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

## A web page where people sign in

A page for the sales team should show each person what they may see, and nothing in it may be secret. So the page sends people to
DataGram to sign in, and then reads and acts with their rights.

1. An owner opens **Integrations, Your own web pages** and adds one: its name, the addresses that people come back to, and the
   types, actions, functions and metrics that it may use. Addresses start with `https://`, or with `http://localhost` while the page is built.
2. The list has a TypeScript library for that page. It already knows the page and its addresses.

```ts
import { DataGram, Invoice, SignIn } from "./datagram_client";

const signIn = new SignIn();
const dg = new DataGram(signIn);

const person = await signIn.ready();                 // when the page opens; finishes a sign-in that comes back
if (person) for await (const i of dg.objects(Invoice)) console.log(i.amount);
else button.onclick = () => signIn.start();          // goes to DataGram, which asks the person
```

**What a page gets** is what was chosen for it and, of that, only what the person may see. Members who see
[only some records](DATAGRAM_ROW_LIMITS.md) get only those, and as in DataGram itself no functions or actions, and only the metrics that they were
given. A property that is hidden from the person is empty and named in `$hidden`, so the page can say so and does not take it for a missing value.

**An action is done as the person.** It needs the role that it needs in DataGram, is applied at once if it needs no approval, and stands in the
history under their name, with the name of the page.

**A session lasts 12 hours at most** and ends with the tab. It also ends when the person signs out of the page, changes the password or leaves the
workspace, and when an owner changes or closes the page. Coming back to the workspace does not bring it back. Signing out of the page does not sign out of DataGram, nor the other way round.

- Any member of the workspace can sign in to its pages. Nobody else can, and they are not told that the page exists.
- People say yes to what DataGram showed them. If an owner changes the page before they answer, they are asked again.
- `start(returnTo)` takes a registered address of the site that the person is on.
- Sign-in is OAuth with PKCE. A code works once, within two minutes. Refresh tokens are replaced at each use, and one that comes back later ends the
  session. That also happens to a tab that was duplicated: it asks to sign in again.
- Browsers let a page of another site ask only if its site is registered, only at the addresses for programs, and never with DataGram's own cookie.
- The session is kept in the `sessionStorage` of the tab. A script that somebody smuggles into your page could use it as long as it lasts, so
  the page needs the same care as any page that shows company data.
- The library holds no data and no secret, but it does name the chosen types, properties and actions, and whoever opens the page can read those names.
- The server must know its public address (`DATAGRAM_PUBLIC_URL`). A workspace has 20 pages at most.
- After a change to the types, `dg.changed()` says that the library is old. It is the same for everybody, whatever each person sees.

It was tried in Chromium with a page on another port of the same computer. No company has used it yet.

## Without a library

Any program that speaks HTTP can use the same address, with `Authorization: Bearer <token>`:

| | |
|---|---|
| `GET /api/dg/v1/ontology` | The types, links, actions, functions and metrics, with their ids and a version |
| `POST /api/dg/v1/objects` | `steps` (a type with conditions, then links), `ids` if the first step is only about these records, `among` if it is only about a joined set (`{"op": "union", "sets": [...]}`, also `intersect` and `subtract`, each set with its own `steps`), `worked_out` for values of its own (each with `object_type_id`, `name`, `formula` and the `type` that you expect), `columns`, `sort`, `size` and `after`. With `fixed`, send the same question for each page, and all of them are from the moment that `as_of` in the answer says |
| `POST /api/dg/v1/watch` | The same `steps`, `ids`, `among`, `worked_out`, `columns` and `sort`. Gives a `mark` with up to 1,000 records. Send it as `seen` next time: `objects` is null if nothing changed. With `wait`, 25 at most, the answer can take so many seconds, until there is news. If `held` is false in it, ask again only after some seconds |
| `POST /api/dg/v1/watch/many` | `lists`, 20 at most, each as for `watch` with its own `seen`, and one `wait` for all. Gives `lists` in the same order. One that cannot be read has a `problem` and a `status` instead |
| `GET /api/dg/v1/objects/{type}/{record}/files/{file}` | What is in a file that the record has now. The id of the file is in the value, as `contract.pdf [at_...]` |
| `POST /api/dg/v1/aggregate` | The same `steps`, `ids`, `among` and `worked_out`, with `aggregate`, `property` and how to split |
| `POST /api/dg/v1/functions/{name}`, `GET /api/dg/v1/metrics/{name}` | An answer |
| `POST /api/dg/v1/actions/{name}`, `GET /api/dg/v1/runs/{id}` | Ask for an action, and see what became of it |
| `POST /api/dg/v1/actions/{name}/files?filename=signed.pdf` | Send a file, as the body, for an input of this action. The `value` in the answer is what the action is then given |
| `POST /api/dg/v1/batch` | `asks`, a list of actions, each with `action` and what one action takes. All are asked for, or none |
| `GET /api/dg/v1/me`, `POST /api/dg/v1/sign-out` | Only for a page: who signed in, and the end of the session |
| `GET /api/dg/v1/packages/...` | The [packages](#a-package-with-version-numbers), in the form that pip and npm ask for |
| `GET /api/dg/v1/library/python` | The library, for a build that loads it by itself. Also `typescript` and `java` |

## Speed and limits

100,000 invoices on local PostgreSQL, on a development machine on 29 December 2026: all of them in 6.4 seconds, in pages of 1,000
that each take about as long. A total took 0.9 seconds, one record by its key 0.7, and a page in a sort order 2.2, because the
whole list is sorted each time. Watching 100 of them took 0.4 seconds at first, and 0.05 each time that nothing in the workspace had changed. With four records and 200 open questions, a change on PostgreSQL reached the
first reader after 0.1 seconds and the last after 4, and another request in between took 0.1. A page holds 1,000 records at most, and groups are shown up to 50.

## A value for one question

A program often needs something about each record that is not stored, such as what a customer still owes. It can bring a formula of its own, in the language of the
[calculated properties](DATAGRAM_FORMULAS.md#what-you-can-write). Nothing is saved, and only this question knows it.

```python
from datagram_client import Customer, DataGram, Worked

owes = Worked.number("owes", 'total(Invoice, amount - first(paid, 0), state = "open")')
customers = dg.objects(Customer).work_out(owes)
for c in customers.where(owes.gt(1000)).order_by(owes, descending=True).take(10):
    print(c.object_title, owes.of(c))
print(customers.sum(owes))
```

- `Worked.number`, `.day`, `.text` and `.yes_no` (`.yesNo` in TypeScript and Java) say what the formula gives. If it gives something else the question is refused, with the reason.
- `owes.of(record)` is empty where the value cannot be known, by the [same rules](DATAGRAM_FORMULAS.md#adding-up-linked-records) as for a saved formula: unknown is not zero.
- Conditions, sorting, sums, groups, watching, joined sets and `.fixed()` take it like a property. Its name must not be that of a property.
- 10 values at most in one question, for the records of a type. An interface has none. One can use another, also over a link if the question goes there.
- **It opens nothing.** A formula that uses a hidden property is refused, or left empty for a visitor of a web page. With a token for chosen parts it can only read types and use functions that the token opens.
  A visitor who sees only some records gets no value from linked ones.
- On 30 December 2026, on the machine and invoices [above](#speed-and-limits): the total of each of 5,000 customers over 100,000 invoices took 0.5 seconds in the database's part of the work, also to sort by it or to add it up.

## A long list as it was at one moment

Records that change while a list is read page by page are read as they are at that moment. In a sort order such a record can then be missing, or come twice.
`records.fixed()` reads all pages as the list is when the first one is asked for, so an export or a total fits one moment.

- DataGram reads and sorts the list once and keeps its pages for 10 minutes, for this reader alone. After that the reading stops with an error (410), and starts again from the first page.
- 100,000 records at most, and 10 lists for each reader. The oldest makes room for a new one.
- If what the reader may see changes meanwhile, or a type does, the rest is refused (409). A record that was deleted meanwhile is still in the pages until they are gone.
- On the machine and invoices [above](#speed-and-limits), on 30 December 2026: all 100,000 in the order of their amount took 3.5 seconds in the database's part of the work, 3 of them for the first page.
  Page by page without `fixed`, each of the 100 pages takes 2. The kept pages took 5 MB.

## What Palantir's SDK has and this does not

Compared with its public documentation on 29 December 2026, not in a tenant. It also has media sets, and packages for Conda and
Maven that are ready to use.
Links between two records of the same type are here only possible where the link has details.

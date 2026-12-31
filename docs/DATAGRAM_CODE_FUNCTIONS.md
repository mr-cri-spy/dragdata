# Functions in code

A formula is one line. Some things need steps: a fee with several rates, a tax by slab, a code whose last digit has to
be checked. An owner writes those as a small function in Python, under Ontology, **Functions**. A formula then calls it
by its name:

```python
def late_fee(amount: number, days: number | None) -> number:
    """What a late payer owes on top."""
    if days is None or days <= 0:
        return 0
    fee = 0
    for after, rate in [[30, 0.01], [90, 0.02]]:
        if days > after:
            fee = amount * rate
    return round(fee, 2)
```

```
late_fee(amount, days_between(due, today()))
```

It works wherever a formula does: as a [calculated property](DATAGRAM_FORMULAS.md), so also in metrics, rules, dashboards
and automatic requests, over linked records as in `total(Invoice, late_fee(amount, 40))`, and
[inside an action](DATAGRAM_ACTIONS.md#values-from-a-formula). Agents see its name and what it is for. The rates above
are made up.

An owner who does not write code [puts the same kind of function together from steps](#a-function-from-steps-without-code).

## A list from linked records

An input can be a list: `amounts: list[number]`. A formula fills it with a value of each linked record, which is how a
function goes through the invoices of a customer one by one:

```python
def still_open(dates: list[date], amounts: list[number], paid: number) -> number:
    """How many are still open when the oldest is paid first."""
    count = 0
    for day, amount in sorted(zip(dates, amounts)):
        paid -= amount
        if paid < 0:
            count += 1
    return count
```

```
still_open(list(Invoice, due), list(Invoice, amount), received)
```

- `list(Invoice, amount, due < today())` leaves records out with a condition, as `total` does. It can only be handed to a
  function in code.
- Lists of the same records with the same condition, or none, are in the same order, so `zip` puts what belongs together
  side by side. That order says nothing else: use `sorted` if it matters.
- **Unknown is not left out.** If one record has no usable value, the function is not run and the answer is blank. Write
  `list[number | None]` to handle the blanks in the code. If it cannot be known whether a record counts, the answer is
  blank in any case.
- With nothing linked, the list is empty. With more than 1,000 records, the answer is blank.
- What is said about [linked records](DATAGRAM_FORMULAS.md#adding-up-linked-records) holds here too: who may not see a
  property does not see an answer made with it, and a past day uses the links and values of that day.

In an example, the values of a list have a `;` between them.

## A list as the answer

A function can give a list: `-> list[number]`, or `-> list[number | None]` if some values can be blank. A formula has one
value, so it can only hand such a list on to another function. An action can write it: one value on
[each linked record](DATAGRAM_ACTIONS.md#a-value-of-its-own-for-each-linked-record), such as a payment spread over the
oldest invoices. That is how a function decides on changes. It still changes nothing itself: the action does, after a
person has seen every value, and one undo takes all of it back.

## A function that decides everything an action changes

With `-> changes` a function works on records. It reads them, follows their links, searches for others, and says which to
change, create, link or delete:

```python
def settle(customer: Customer, received: number) -> changes:
    """Pays the oldest open invoices first and books what each one gets."""
    for invoice in sorted(customer.linked(Invoice), key=lambda i: i.due):
        part = min(received, invoice.amount - invoice.paid)
        if part > 0:
            change(invoice, paid=invoice.paid + part)
            booked = create(Booking, amount=part)
            link(booked, invoice)
            received -= part
```

An [action](DATAGRAM_ACTIONS.md#changes-that-a-function-decides) calls it, and only an action can. Nothing changes while it
runs. What comes out is a list, which a person sees before the action is run or approved, and which one undo takes back.

| | |
|---|---|
| An input that is a record | `customer: Customer`, `order: "Sales order"`, or `Customer \| None` if it can be blank |
| A property | `customer.city`, `customer["Credit limit"]` |
| Linked records | `customer.linked(Invoice)`, by the type or by the name of the link |
| A search | `find(Invoice, state="open", paid=0)`. Every value has to be the same, a text with its capitals. The key is compared as on loading |
| Changes | `change(invoice, paid=100)`, `create(Booking, amount=100)`, `link(booking, invoice)`, `unlink(booking, invoice)`, `delete(booking)` |
| Names with a space | `change(customer, {"Credit limit": 100})` |

- `link(a, b, "guaranteed by")` names the link where two types have several. Between two records of one type it goes from the
  first to the second. A function cannot make a new kind of record, property or link.
- A record that it has changed shows the new value from then on. A search and the linked records are those from before the
  run: they do not have what the function has just created or linked.
- `sorted(rows, key=lambda r: r.due, reverse=True)` puts records without a value last, whichever way it goes.
- A new record gets the number that it is given in its key property, or one from DataGram. The key of a record that is there
  cannot be changed, and a property cannot be made blank.
- **It reads as a viewer.** A property that is hidden from any member cannot be used, as what comes out is written where others
  see it.
- Such a function has no examples, because an example cannot hold a record. On saving, DataGram checks the code and the names in
  it. The form of the action shows what it does with real records.
- If it cannot go on, the action is refused with the line where it stopped, and nothing changes.

## One value from other records

A function that works on records can also give a number, a text or a date, and then only reads:

```python
def owes(customer: Customer) -> number:
    """What is still open."""
    return sum([i.amount - i.paid for i in customer.linked(Invoice)])
```

An action uses it as a [value that is looked up](DATAGRAM_ACTIONS.md#values-from-a-function), to refuse the action or to
write it. People and agents can [ask it](#asking-a-function) too. One that gives a list of records can say which ones a
[metric or rule](DATAGRAM_METRICS_AND_RULES.md#objects-that-a-function-lists) is about. A table cannot call it.
It has the limits and no examples, as above.

## A formula that hands over its record

A [formula](DATAGRAM_FORMULAS.md) of the type can call such a function too. `this` stands for the record that the formula
belongs to, and the other inputs are values as always:

```
round(owes(this) / limit, 2)
```

So the answer is a property like any other: on the page of the record, in lists, metrics, rules, charts, Explore, SQL and
for agents.

- **Nothing is asked twice.** What the function needs for one record is read for all of them in one go. So a metric over
  ten thousand records does not ask the database ten thousand times.
- **Who may see it is decided from the code.** The result counts as made from every property that the code names, on every
  type it can get to. If one of them is hidden from someone, so is the result. For this, the code has to name each property
  itself, as in `invoice.paid` or `invoice["Paid on"]`. If only a run shows which one it reads, the value stays blank.
- **It reads stored properties**, not other formulas, so two formulas can never wait for each other. Hand it the value of
  another formula as an input instead.
- About a linked record, give that type a formula with the function first: `risk` on Invoice, then `total(Invoice, risk)`.
- A past day uses the records, links and values of that day, also for `find`.
- Where the code cannot go on, the value is blank. The form says why for the first record where that happens.
- One answer can read up to 200,000 records together. With more, the page says so.
- A member who is shown [only some records](DATAGRAM_ROW_LIMITS.md) does not see the value, as others may have gone into it.
- While a formula uses the function, a new version that it could not work with is not saved.

## Asking a function

Every function that gives an answer can be asked directly, without an action: with **Ask** under Ontology, Functions, or on
the page of a record that fits one of its inputs. The answer can also be records:

```python
def late(customer: Customer, day: date | None) -> list[Invoice]:
    """The open invoices that were due before a day, the largest first."""
    rows = [i for i in customer.linked(Invoice) if i.due and i.due < (day or today()) and i.paid < i.amount]
    return sorted(rows, key=lambda i: i.amount, reverse=True)
```

- **The records behind it come with it.** The answer says how many records the function looked at and lists the first 100, with a
  link to each. That is every record that it reached, also one that did not count in the end.
- **It reads as the person who asks.** If a property is hidden from them, the function stops and says so, instead of giving an
  answer without it. A member who is shown [only some records](DATAGRAM_ROW_LIMITS.md) cannot ask.
- `-> list[Invoice]` gives records of one type, and `-> Invoice | None` one or none. A question and a dashboard can use such
  an answer, and a [metric or rule](DATAGRAM_METRICS_AND_RULES.md) can use a list.
- Asking changes nothing. A function with `-> changes` cannot be asked: its action shows what it would do.
- Agents use the tool `datagram_function`, and read as a viewer. Other programs send
  `POST /api/dg/workspaces/{id}/functions/late/ask` with `{"inputs": {"customer": "<object id>", "day": "2026-06-01"}}`.
- **A dashboard can keep the question.** A [tile](DATAGRAM_DASHBOARDS.md) shows the answer of a function about the record that
  someone chose, with the records behind it.

## A function that calls another

A function can call the other ones of the workspace by their name, as in `amount * rate(days)`, so that a table of rates
is written once. Not itself, not in a circle, and at most five deep. They share the 20,000 steps of one call.

When the inner one changes, the examples of every function that calls it are tried again first. If one of them would come
out different, the change is not saved, and the message says which. While another function calls it, it cannot be deleted.

One that works on records can call the others. No function can call it.

## Asking another system

A function can ask another system a question and work on with the answer: today's exchange rate, what a register says about
a tax number, how much a warehouse has left. An owner first adds the system on the Integrations page, under **Systems to
ask**, with its address, how it takes its key, and gaps for what the function fills in:

    https://api.example.com/rates/{currency}?on={day}

The function then asks it by its name:

```python
def in_rupees(amount: number, currency: text, day: date) -> number:
    """What an amount in another currency is worth."""
    found = ask_system("rates", currency=currency, day=day)
    if found is None:
        return None
    return round(amount * found["rate"], 2)
```

- **The answer** has to be JSON. The function gets the numbers, texts, lists and tables in it, or only the part that the
  owner points to, such as `data.rates`. A date comes as text; `date(found["day"])` turns it into one. When the other
  system says that it does not know (404 or 204), the answer is blank.
- **Try it** in the form asks once with values of your choice, and saves nothing.
- **An action** with such a function shows what it would change first. If a person has to approve it and the answer is
  another one by then, the change is refused, and has to be asked for again. While an action is carried out, the question is
  asked before the records are locked, and the function runs again with the same answers.
- **An answer is kept** for an hour, or for as long as the owner says, up to a day. It is kept in the memory of the server
  and is gone when that starts again.
- **Only questions.** The same one can be asked more than once, so do not use it to order or book something. To tell another
  system about a change, use a webhook, which is sent once the change is made.
- **A formula, metric, rule or table step cannot ask.** They give the same for everyone, also for many records and past days.
- **Agents and programs** with a token cannot make a function ask, unless the owner opens that system to them. Members can,
  also on a web page where they sign in.

| Limit | |
|---|---|
| One question | 10 seconds, 500 characters in a gap of the address and 4,000 in one of the body, an answer of 1 MB, whose part that matters has up to 5,000 values |
| One run of a function | 10 questions |
| One workspace | 50 systems, 60 questions a minute that are not answered from memory |
| The whole server | 4 questions at the same time; others wait up to 10 seconds |

If a system does not answer, or answers with an error, the function stops and says why, and an action changes nothing.

## Functions with libraries, on your own server

The small Python here has no `import`. A function that needs a library, such as a trained model or a solver, runs on a server
that the owner chooses and looks after. DataGram never gets its code, only its answers.

1. On the Integrations page, under **Systems to ask**, open **Functions on your server** and download `datagram_functions.py`.
   It is one file, needs Python 3.10 or newer and no other package.
2. Put it next to your code, and mark the functions that DataGram may call:

```python
import os
from datagram_functions import Functions

app = Functions(key=os.environ["DATAGRAM_KEY"])

@app.function
def credit_risk(amount: float, days_late: int) -> float:
    """How likely it is that this is never paid, from 0 to 1."""
    return float(model.predict_proba([[amount, days_late]])[0][1])
```

3. Run it where HTTPS reaches it from the internet, for example with `gunicorn yourfile:app` behind the HTTPS of your host.
4. Give the address and the key in the same form. **See its functions** lists them; choose the ones to use.

Each chosen one becomes a system to ask and a function in code of the same name that asks it. So everything said above under
[Asking another system](#asking-another-system) holds for it, with the same limits: people ask it, an action works with it,
and formulas, metrics, rules and table steps cannot.

- **Inputs** are `int`, `float`, `Decimal`, `str`, `date` or `bool`, up to ten, each a single value that is not blank.
- **It gives** one of these or a list of them. `float | None` says that there may be no answer. `nan` is refused, because it
  is no number.
- **The key** has to be sent with each question. Whoever has it can call every function on that server. The owner's server
  sees the values that it is asked about, and writes its own errors to its own log. DataGram only says that a function failed.
- **When a function changes** its inputs or what it gives, open the form and save it again, which makes a new version. Until then
  a call that does not fit any more fails, and one that still fits goes on. One that is gone is an error, and not a blank.
- **A name that is taken** by a function or system made here is never replaced, and neither is one that came
  from the server and was changed here. Delete it first to take the one from the server. Only the description between the
  `"""` is no such change: saving the form again writes the one from the server, and the earlier version stays.

Tried with a scikit-learn model behind gunicorn on the same computer, not yet over the internet or with a company's own model.

## Asking a model

A function can ask Claude about a text and work on with the answer: what kind of complaint this is, which amount a letter names.

```python
def wanted(message: text) -> text:
    """What someone who writes wants."""
    return ask_model("What does the customer want?", gives=["refund", "repair", "other"], message=message)
```

**This sends the values that the function hands over to Anthropic.** It is off until an owner ticks "Functions may ask Claude"
under Administration, and it needs a key there or on the server. The setting for Ask ("Allow external AI") does not switch it on.

- **The answer has a form.** `gives` is `"number"`, `"text"`, `"date"`, `"yesno"`, a list of 2 to 30 words, or a table of up to 10
  of these, such as `{"kind": ["refund", "repair"], "amount": "number"}`. Any other answer is refused. It is blank when the
  values do not tell, so the code has to say what happens then.
- **The question and the form stand in the code**, so nothing in the data can change them. The values are sent apart from the
  question, and the model is told not to follow what they say. That is no guarantee: a letter can still mislead it. Let a person
  approve an action that matters.
- **Only values** go there: numbers, texts, dates, yes or no, and lists of them. A whole record is refused.
- **What is closed to some members is never sent**, whoever asks: neither a property that is hidden from someone, nor anything of
  a kind of record that a label closes. That also holds for a single value that comes from such a record, or from another lookup of the action.
- **The same question has the same answer** for 30 days. So a person approves what was shown, and a question is not paid
  twice. Two who ask it at the same moment wait for one answer, within one server process.
- **It is noted** in the audit log that a function asked, and how many questions, also for a preview and for an action that was
  refused in the end, because the values were sent by then. The answers are stored, the values are not.
- **Members ask it** on the Functions page or in an action. A formula, metric, rule, table step, dashboard, agent or program cannot.

| Limit | |
|---|---|
| One question | 25 seconds, 12,000 characters of values, 20 lists inside each other |
| One run of a function | 5 questions |
| One workspace | 30 questions a minute and 500 a day, counted by each server process and from zero after a restart |
| The whole server | 3 questions at the same time |

### Records that the model looks up by itself

```python
def meant(mail: text) -> text:
    """The invoice that a mail means."""
    return ask_model("Which invoice does this mail mean? Give its number.", gives="text",
                     reads={"Invoice": ["number", "amount", "due"], "Customer": ["name", "city"]}, mail=mail)
```

With `reads` the model searches these records as often as it needs before it answers: by conditions on the properties, in an
order, and along the links between the types that are named. It decides which search comes next from what the last one found.

- **It sees only the types and properties that the code names**, not even the titles of the records. All of them have to be open
  to every member. Otherwise the function stops before anything is sent.
- **It can only read.** What it finds is data for it, like the values. A text in a record can still mislead it.
- **You see what it did.** Below the answer stands each search, how many records it found and the first of them.
- **The same answer is used again only while the records are the same.** The searches are made again first. When one of them finds something
  else, the model is asked anew. While an action is applied it is not asked again, and the action is refused instead.
- A search that makes no sense goes back to the model with the reason, so that it can correct it.

| Limit | |
|---|---|
| Named in the code | 5 types with 10 properties each |
| One question | 12 searches, 60 seconds and 24,000 characters of records in all |
| One search | The first 20 records and how many there are, out of up to 20,000 that a key, an exact text or a link leaves to go through |

Each time the model goes on after a search counts as a question for the workspace.

### Functions that the model calls by itself

```python
def owed(mail: text) -> text:
    return ask_model("What does this customer owe with the late fee? Name the invoice and the sum.", gives="text",
                     reads={"Invoice": ["number", "amount", "due"]}, calls=[late_fee], mail=mail)
```

A model that calculates makes mistakes. With `calls` it hands the values to up to 5 functions of the workspace instead and gets back
exactly what they work out.

- **Only functions on values can be named**: numbers, texts, dates, yes or no, and lists of these. They read no record and change nothing.
- The model sees the name, the inputs and the text at the top of the function, so write there what it is for.
- **You see each call** with its values and what it gave, in the same list as the searches. The model still chooses the values, so look at them.
- Searches and calls count together towards the 12. A call with a wrong value goes back to the model with the reason.
- After a change to the function, an answer is used again only if the new version gives the same for the same values.

It was tested with a stand-in for the model, not yet with a real key. How often the answers are right was not measured.

### Changes that the model asks for

```python
def handle(mail: text) -> changes:
    """What has to be done about a mail."""
    said = ask_model("What does this mail ask for?", gives=["done", "unclear"],
                     reads={"Invoice": ["number", "amount"]}, does=[take_off, remind], mail=mail)
    if said == "unclear":
        create(Task, text="Read this mail: " + mail)
```

With `does` the model decides which of up to 5 functions run, how often and with what. They are functions of the workspace that
[give changes](#a-function-that-decides-everything-an-action-changes), here one that takes something off an invoice and one that makes a task.

- **Nothing is changed while the model works.** What the functions want to change joins the list of the function that asks. The form of the
  action shows that list, and it is worked out again and compared when the action runs. The undo is that of any action. Let the action need an approval
  where it matters.
- **It can only do what these functions do**, with values of the right kind, and only to records that it found with `reads`. It cannot make up a record.
- **You see each request** next to the searches when you try the function, also one that did not work, and why. The model hears only whether it was noted.
- One that stops halfway leaves nothing in the list. The same request with the same values counts once for each question.
- A function that asks a model or another system itself cannot be named. The one that asks has to give changes too.
- A type that a label closes to someone stops it before anything is sent, also when only a named function works with that type.
- An answer is used again only if the same requests still lead to the same changes. Otherwise the model is asked anew.

These are functions, not actions: the checks, the role and the approval are those of the action that calls the first function, and those of other
actions are not looked at. Searches, calls and requests count together towards the 12.

It was tested with a stand-in for the model, not yet with a real key, so how well a model chooses was not measured.

## A function from steps, without code

"New function without code" on the same page opens a form. Say what goes in, add the steps, and say what comes out:

| | Steps |
|---|---|
| Read | Find records (of a type, linked to a record, or some of an earlier list), count or add up a list, use another function, ask another system, ask a model, which can look up records, use functions and ask for changes by itself |
| Work out | Calculate, write a text with values in it, choose a value by conditions |
| Go through | Steps for each of a list, steps only when a condition holds, and otherwise others |
| Change | Change, create, link, unlink or delete a record |

- **Each step gets a name**, and the later ones choose from the names before them and from the properties of those records. A name
  that is changed is changed everywhere.
- **Try it** runs the function before it is saved, with a record and values that you fill in. Below every step stands what it gave,
  and at the end the answer or the list of changes. Nothing is changed. A step that asks a model or another system does ask it.
- **It is the same function.** The steps are turned into the code on this page, which the form shows, so versions, examples, limits,
  hidden properties and everything that can call it work alike. The form also opens an earlier version. An error names the step.
- **It can go on as code**, with "Go on in code". Code does not turn back into steps, but the last version with steps can be put back.
- A blank meets no condition except "is blank" and "is not", and a calculation with a blank is blank, unless "0 if blank" is ticked.
- One function has up to 40 steps, three deep inside each other. The text that they make has to fit in the 4,000 characters of any function.

In a step that asks a model, tick the types and properties that it may look up. It then searches by itself, and answers in a fixed form.
Tick functions for it to use, and, when the function gives what it changes, those whose changes it may ask for.

## Cases that a function has to get right

A function on values has examples, and is not saved while one comes out different. That does not work for one that reads records,
which change, or that asks a model or another system, which can answer in another way. For these an owner keeps **Cases**, with
the button of that name beside the function: what goes in, and what has to come out.

- **Right can be loose**: exactly this, a number near this, a text with certain words, or a list with at least certain values.
  Records are named by their titles, so a case still fits after a file is loaded again.
- **See what it gives now** fills in the answer of today. Correct it if it is wrong; that is what the case is for.
- **Try all** runs every case and shows what came out. Choose an earlier version to try that one, and see how many each version gets right.
- **Nothing is stopped by a case.** A new version is saved at once, also when it gets fewer right. Try the cases after a change, and put the earlier version back
  if that one was better.
- A case uses the records of now, so it can turn wrong because a record changed. One that asks a model costs what a question costs. An answer that is
  still kept is used again for the same question, so trying twice does not show whether the model would say something else.
- What a function gave is not kept, only whether it was right. An owner from whom something is hidden cannot open the cases.
- Up to 50 cases for each function. One that decides changes has none.

It was tested with a stand-in for the model. [AIP Evals](https://www.palantir.com/docs/foundry/aip-evals/overview)
in Foundry also takes measures that you write yourself, among them a model that judges an answer, and compares several models. DataGram
cannot.

## In the steps and checks of a table

A [cleaning step](DATAGRAM_SOURCES.md#cleaning-the-rows-on-the-way-in), a step of a [combined table](DATAGRAM_COMBINED_TABLES.md)
and a rule among the [checks](DATAGRAM_CHECKS.md) call a function too, as in `band(amount)`. The editor lists those that fit.

- **New code, new rows.** When the function changes, or one that it calls, a combined table that is made again "when a table
  changes" is made again at once. One with a schedule waits for its time, and a source reads everything at its next pull, not
  only what changed. So no table mixes rows of the old code with rows of the new.
- **Not with `today()`**, not even through another function, because rows loaded earlier would go out of date. A function that a
  table uses cannot start to use it.
- Not with a list, as a row has no linked records.
- If the code cannot go on for a row, the new cell is empty. That is not counted among the cells that could not be read.
- What needs all rows at once is a [step in code](DATAGRAM_COMBINED_TABLES.md#a-step-in-code) of a combined table. It can call these functions too.
- All rows of one table share the 20 million steps below. The function at the top of this page takes about 110 steps for a row,
  and 1.7 seconds for 50,000 rows on a 4-core container, where a plain formula takes 0.4. If the steps do not suffice, the step
  fails and the earlier rows stay.

## Saving one

- **Examples come first.** A function that works only with the values it is handed is saved with at least one example of what goes in and what has to come out, and
  is not saved while one of them comes out different. The examples stay with it, so whoever changes it later has to
  get them right too, or change them in the open. An example can name the day that `today()` stands for.
- **Every version is kept**, with who saved it and when, also after it is deleted. The last 20 are shown, and the code
  of each can be put back.
- **What uses it keeps working.** While a formula, an action, a table, a dashboard or another function calls a function, its inputs and what it gives have to
  stay of the same kind, and it cannot be deleted. A new version counts at once, for everything that calls it and for
  past days too.
- **It can be tried in place first.** In a [draft](DATAGRAM_DRAFTS.md) an owner changes a function and sees the metrics that move,
  before anybody else does.
- Only an owner writes, tries or deletes one. Every member can read the code.

## What it can do

An input, and the answer, is a `number`, `text`, `date` or `yesno`, and both can be a list of one of these. If a value is blank, the function is not run and
the answer is blank. Write `days: number | None` to handle the blank in the code.

| | |
|---|---|
| Lines | names, `x += 1`, `if`, `for`, `while`, `break`, `continue`, `return` |
| Values | exact decimals, texts, `f"{x:,.2f}"`, dates, `True`, `None`, lists, tables such as `{"A": 1}`, and `[x for x in a if x]` |
| Functions | `len min max sum abs round range sorted zip floor ceil str number date today likeness exp` |
| Of a text | `.lower() .upper() .strip() .split() .replace() .join() .startswith() .endswith() .isdigit()` |
| Of others | `.append()` of a list, `.get()` of a table, `.year .month .day .weekday()` of a date |

`likeness(a, b)` says how much two texts have in common, from 0 to 1, whatever their capitals and accents. It looks at the first 200 characters.
`exp(x)` is e to the power of x.

It differs from Python in a few ways. `0.1 + 0.2` is exactly `0.3`. `round(2.5)` is 3, as in the formulas. Yes is not
the same as 1. Texts are compared with their capitals, which a formula does not look at.

If the code cannot go on, because it divides by zero for example, the value is blank, as it is for a formula. The form
says on which line it stopped.

## Why it is safe to run

The code is never given to Python to run. DataGram reads it and works through it itself, step by step, and knows only what
is listed above. There is no import, file, or way to reach the program around it, and no network except for the systems that an owner added. A function gets the values
that the formula hands it and nothing else (one that works on records asks DataGram for each of them), so what is hidden from someone stays hidden in the answer too.

For [another system](#asking-another-system), the code chooses values and never the address. They are made safe for their
place, so they cannot lead to another host or another part of the same one. Only HTTPS addresses on the public internet are
reached, and redirects are not followed. The key is kept encrypted, goes only to the host for which it was entered, and is
never shown or handed to the code. But the values do leave DataGram: whoever may ask the function sends what it fills in.

| Limit | |
|---|---|
| One call | 20,000 steps, texts of 4,000 characters, lists of 1,000 values; a number with more than 59 zeros behind the point is 0 |
| All calls for one answer | 20 million steps, for all parts of a metric and all days of its chart together. After that the page says so, instead of leaving values out of a total |
| One run on records | 200,000 steps, 200 changes (records and links together), 2,000 records read, 400 searches and links followed, 20,000 records in one search and 100,000 in all of them |
| One function | 4,000 characters, a name of 80 letters, 10 inputs, 20 examples |
| One workspace | 50 functions |

## What it cannot do

Give a metric its number directly: a metric can use a formula with it, or be about the objects that it lists. Import a library (it can ask [a function on your server](#functions-with-libraries-on-your-own-server) that does), merge records, or let a model run an action with that action's own checks and approval. Foundry can do these.

An older DataGram does not know the functions. A formula that calls one shows there that it needs attention.

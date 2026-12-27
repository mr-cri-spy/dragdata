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

## Saving one

- **Examples come first.** A function is saved with at least one example of what goes in and what has to come out, and
  is not saved while one of them comes out different. The examples stay with it, so whoever changes it later has to
  get them right too, or change them in the open. An example can name the day that `today()` stands for.
- **Every version is kept**, with who saved it and when, also after it is deleted. The last 20 are shown, and the code
  of each can be put back.
- **What uses it keeps working.** While a formula or an action calls a function, its inputs and what it gives have to
  stay of the same kind, and it cannot be deleted. A new version counts at once, for everything that calls it and for
  past days too.
- Only an owner writes, tries or deletes one. Every member can read the code.

## What it can do

An input, and the answer, is a `number`, `text`, `date` or `yesno`. If a value is blank, the function is not run and
the answer is blank. Write `days: number | None` to handle the blank in the code.

| | |
|---|---|
| Lines | names, `x += 1`, `if`, `for`, `while`, `break`, `continue`, `return` |
| Values | exact decimals, texts, `f"{x:,.2f}"`, dates, `True`, `None`, lists, tables such as `{"A": 1}`, and `[x for x in a if x]` |
| Functions | `len min max sum abs round range sorted floor ceil str number date today` |
| Of a text | `.lower() .upper() .strip() .split() .replace() .join() .startswith() .endswith() .isdigit()` |
| Of others | `.append()` of a list, `.get()` of a table, `.year .month .day .weekday()` of a date |

It differs from Python in a few ways. `0.1 + 0.2` is exactly `0.3`. `round(2.5)` is 3, as in the formulas. Yes is not
the same as 1. Texts are compared with their capitals, which a formula does not look at.

If the code cannot go on, because it divides by zero for example, the value is blank, as it is for a formula. The form
says on which line it stopped.

## Why it is safe to run

The code is never given to Python to run. DataGram reads it and works through it itself, step by step, and knows only what
is listed above. There is no import, file, network, or way to reach the program around it. A function gets the values
that the formula hands it and nothing else, so what is hidden from someone stays hidden in the answer too.

| Limit | |
|---|---|
| One call | 20,000 steps, texts of 4,000 characters, lists of 1,000 values; a number with more than 59 zeros behind the point is 0 |
| All calls for one answer | 20 million steps. After that the page says so, instead of leaving values out of a total |
| One function | 4,000 characters, 10 inputs, 20 examples |
| One workspace | 50 functions |

## What it cannot do

Read or search objects by itself, change anything, call another function in code or a web service, or use a library.
Foundry's functions can do these. Cleaning steps and combined tables cannot call a function yet. Changes to a function
do not go through a [draft](DATAGRAM_DRAFTS.md).

An older DataGram does not know the functions. A formula that calls one shows there that it needs attention.

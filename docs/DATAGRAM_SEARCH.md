# Search and ask

The search page, object lists, the graph's find box, the ask box and the `datagram_search` MCP tool
all use one function, `datagram/search.py`.

## What matches

- Every word must be found, in any order, in the object's title, key or property values. A word can
  match part of a longer one. "pune asha" finds a customer in Pune whose name contains Asha.
- "Double quotes" keep words together.
- `%` and `_` mean themselves. Capital letters do not matter, and other alphabets such as
  Devanagari are found.
- Property names are not searched, only values. The Ontology part of the search page finds types by
  their property names.
- The search page also finds words in a PDF, Word or text file that is [attached to a record](DATAGRAM_MODELLING.md#properties-that-hold-a-file),
  when all of them are in one passage. Object lists, the ask box and agents do not look there.
- The ask box looks only at titles and keys when it works out which object a question names.

## Order

1. The key or the whole title is exactly the query.
2. The title starts with the query.
3. Every word starts a word in the title.
4. Every word is in the title or the key.
5. The words are in property values.

Within a step, objects described by a file come before objects that are only mentioned, and shorter
titles come first.

## What is left out

- Rows and document text from a file that a newer version replaced, or that was deleted.
- Values the reader may not see (`DATAGRAM_PROPERTY_VISIBILITY.md`). They are excluded in the query
  itself, so counts and pages do not reveal them either.

## Typing mistakes

When nothing at all matches, the search page suggests the nearest words from object titles, and only
if that suggestion finds something. It compares spelling and uses no model.

## Speed

There is no index: the database reads the workspace's rows for each search. On a 4-core container
with local PostgreSQL 16, 50,000 customers and their 50,000 source rows, a search took between 0.2
and 0.7 seconds. The slow end is a query that finds nothing, which also looks for a suggestion.

A `pg_trgm` index was tried on 200,000 objects and left out. Without it, object searches took 0.3 to
1.1 seconds. With it, a rare word in a title or a key was found in a few milliseconds, but a two-letter
word still read every row. It does not help the search of property values, which reads each object's
JSON. The index took as much space as the objects themselves, which free database plans are short of.
Larger workspaces have not been measured.

## Limits

- It finds words, not meaning. "Vendor" does not find a supplier.
- Suggestions cover titles only, and words of four letters or more.

## Questions about numbers

The ask box answers "who owes the most", "total sales by customer in October" or "bills overdue by more than 30 days"
without a saved metric and without a model (`datagram/asked_numbers.py`). Agents get the same from `datagram_ask`.

- The question is read word by word against the names of types, columns and files, the values in text columns, and a
  short list of everyday words: customer, supplier, item, owe, paid, sold, bought.
- **Every word must mean something, or there is no number.** "Total sales in Jupiter" is not answered with the total of
  all sales. The answer names the word that was not understood.
- **Two columns can be compared**: "items below reorder level", "who is over the credit limit", "total closing qty of items below
  minimum stock". The answer names the first records with both numbers. If only the level or the limit is named, the other side is the
  quantity, or what is owed. If several columns fit, it asks which one. Records that lack one of the two numbers are not in the answer,
  and it says how many there are. Both columns must be in the same list, and such an answer cannot be kept as a metric.
- A question that only names a kind of record, such as "items below safety norm" where no column is called so, lists such records and
  says which words it found nothing for, so the list does not pass for the answer.
- What suppliers billed, as in a GSTR-2B, does not count as sales. "Total PF" finds the column PF under the heading Deductions.
- If a question can mean two things, such as two amount columns or two customers called Asha, it asks which one.
- The answer ends with how the question was read, for example "Gross total of sale records by particulars, where date
  from 2026-10-01 to 2026-10-31". Check this line: another column may be the one you meant.
- **Keep as a metric** saves it under a name of its own, so that dashboards can show it. Words such as "last month" are
  saved as the days they meant when the question was asked.
- **How a record stands can be asked**: "total of unpaid invoices", "how many tickets are open", "billable hours by employee". A
  yes-or-no column answers by its name, and a date such as `Paid on` or `Closed` by being filled in or empty, which the answer
  says. An invoice that is paid in part counts as paid if its date is filled in. "Closed in October" is asked back, as it can
  mean two dates.
  If a yes or no is missing in some records, the answer says how many. Where two dates could be meant, such as opened or closed, it asks.
- **"The most" counts records and adds up amounts**: "which client has the most tickets" counts them, and "who owes the most" adds
  up what is owed. The number of a ticket or an order is its name and is never added up. "Who took the most leave" and "how many
  days of leave did Ravi take" add up the days. "Who" is the customer or the supplier, or the employee for work, leave and sales
  made. If a list has both and the question fits either, it asks.
- **How long something took**: "average days to close a ticket", "how long does it take to deliver an order" or "which client has the
  longest time to close a ticket". The list needs one date for the beginning and one such as `Closed` or `Delivered on`. Days are
  counted by the calendar, not by working hours. Records that are open still are left out, and the answer says how many.
- **The latest and the first**: "latest invoice", "when was the last invoice to Kora" or "oldest unpaid invoice" gives the day and names
  the records of that day. Of several dates it takes the first column that is no due date, and says which. "Last paid invoice" is asked
  back, as it can mean the day of the invoice or of the payment. Records without a date are left out, and the answer says how many.
- **The most expensive and the cheapest** go by the column for a price, a cost or a budget, and never add prices up.
- **What is missing can be asked**: "clients without tickets", "how many projects have no expenses", or "clients with tickets". The
  two kinds of record have to be linked. If they are not, the answer says so instead of calling every client one without invoices.
- It works totals, averages, counts, highest and lowest out, split by one column or by day, week, month, quarter or
  year, for a period, a named value, or amounts above or below a number (also "1 lakh" and "2 crore").
- **Values of linked records count too**: "total sales by the customer's city" or "sales in Pune", where the city is a column of
  the customers and not of the sales. This is looked at only when the sales themselves do not explain a word, over one link, and
  only if no sale is linked to two customers. Sales without a known city are a group of their own, and the answer says how many were passed
  over. Such an answer cannot be kept as a metric with one click: give the type a
  [formula over the link](DATAGRAM_METRICS_AND_RULES.md#split-by-a-value-of-a-linked-record) and split by that.
- **If the link is missing, the answer says so.** "Total sales by city" with the city only in the list of customers, and nothing that links
  the two: the answer names the column of the sales whose values are customers and how many of them were found, and sends an editor to
  [Find links](DATAGRAM_MODELLING.md#links-hidden-in-the-values). It does not make the link, as equal values can be chance. Readers from whom
  something is hidden are only told that the word was not understood.
- A saved metric whose title is in the question still answers first.
- Columns and values that a reader may not see are not used and not named.

What it does not do: "not", "without" and "and"; values more than one link away; past
days ("as on 31 March" finds a saved metric only); other languages than English. "Overdue" cannot tell that a bill is
settled unless a column holds what is still pending, the day it was paid, or a yes or no for paid. Without one, the answer says so. "Owes" leaves out amounts of zero and below.

With 50,000 sales on SQLite a total took 0.1 seconds, a total by customer 0.6, and a question with a name in it, which
looks through the values of the text columns, up to 1.8. With the city or the name on 3,000 linked
customers, it took 2 to 4.5 seconds.

# How values are shown

A file says `1250.5`. People want to read ₹1,250.50. An editor chooses that once, under **Ontology**, with the eye next to
the property. Every page then shows it that way.

**Only the display changes.** What is stored, filtered, added up, compared, exported to CSV or read by SQL stays the value
from the file. Pointing at a formatted value shows it. A value that does not fit its format, such as "n/a" in an amount or
a number with more than 15 digits, is shown as it is.

| Kind | Choices |
|---|---|
| Number | With or without separators, money in a currency, percent (18 or 0.18 shown as 18%), decimals, a unit such as kg, short numbers such as 1.2M |
| Date | Day, day in full, month, how long ago |
| Any | A [colour](#colours) that depends on the value |
| Any | First on the page of a record, or at the end under **More** |

- Numbers and dates follow the reader's own country, so the same amount is ₹12,50,000.00 for a browser set to English (India).
- A date without a time zone stays the day and hour that the file says, wherever the reader is.
- A property that sources disagree on is always listed, also when it was put under More.
- What is put first also comes first in Explore and in the graph's side panel.

## Colours

A property can have up to 20 rules, such as red when a due date is before today, or amber when a total is above 10,000. They
are tried from top to bottom, and the first that fits gives the colour, so "is anything else" goes last.

| For | Rules |
|---|---|
| Any value | is, contains, starts with (capitals do not matter), is empty, is anything else |
| Numbers | is below, is above |
| Dates | is before today, is from today on within so many days. Today is the reader's own day |

Rules look at the value from the file, not at how it is shown. A colour is about one value of one record: a total, an average or
another metric is not coloured by it. A colour is never the only sign, since the value is always written there too.

## Where it is used

Record pages, the graph's side panel, Explore, dashboards, interfaces, and metrics that add up, average or pick the smallest or
largest value of the property. A count, a product or a division is another quantity, so it does not take the format.
An interface shows a property in the format that all its types agree on.

Choosing a currency does **not** convert anything, and does not check that the file is in that currency.

## Who can choose

Editors. It can be [reviewed by an owner](DATAGRAM_REVIEWED_CHANGES.md) and be part of a [draft](DATAGRAM_DRAFTS.md). A
[renamed](DATAGRAM_RENAMES.md) property keeps its format, and later files do not change it. A
[shared property](DATAGRAM_SHARED_PROPERTIES.md) has one format on every type. Someone who may not see a property is not told
its format, also not in the history or in a request that waits for review, and cannot choose it, because a colour can name a
value. When a type joins a shared property while a request waits, the request has to be made again. Agents get the bare value, and the unit or currency in `datagram_ontology`.

## Limits

- Lineage, search, reviews, the source list, SQL answers, action previews and the over-time table show the value as it is.
- A formula has no format of its own.
- A colour depends only on the value it is on. In [Foundry](https://www.palantir.com/docs/foundry/object-link-types/conditional-formatting/)
  a rule can also look at another property of the record, calculate, be turned around ("is not") or copied, and use any colour
  and alignment.
- No choice of time zone, which [Foundry has](https://www.palantir.com/docs/foundry/object-link-types/value-formatting/).

API: `PUT /api/dg/workspaces/{ws}/ontology/types/{id}/format` with `{"property": "total", "style": "currency", "currency": "INR",
"place": "first"}`, and only `{"property": "total"}` to show it as it is. `GET .../ontology/formats` lists them. Code:
`src/dragdata/datagram/formats.py` and `frontend/src/values.tsx`. Tests: `tests/datagram/test_formats.py`.

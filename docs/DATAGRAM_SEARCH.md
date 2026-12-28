# Search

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

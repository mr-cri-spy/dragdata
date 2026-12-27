# Renaming a property

Column names from files are often poor names (`amt_2`, `cust_no`). An editor can give a property a better
name under **Ontology**, with the pencil next to it. The dialog first lists what uses the property.

A rename changes the label and no value. In one transaction it updates:

- the property on the type, and on every object with its evidence and conflicts;
- every interface, metric, rule, action, dashboard and saved exploration that names it, so their results stay the same;
- each [saved query](DATAGRAM_SQL.md#inputs-and-saved-queries) in which it is certain what the name means, and it says how many need a person;
- requests and questions that are waiting for a person, which can still be approved;
- limits on who sees it, which cover the former names as well.

The type remembers the former name. A file loaded later under the old column name feeds the same property,
and metrics still find past values. Stored versions of an object are history and are not rewritten, so an
"As of" view shows the name that was in use then.

| Refused | Why |
|---|---|
| A name another property has, in any case | Two properties would become one |
| A [shared property](DATAGRAM_SHARED_PROPERTIES.md), on one type alone | It is renamed once, for every type that has it |
| `name`, unless it is the title property | It is what DataGram calls an object |
| Properties of the CashFlow, tax and document types | DataGram's own code reads them by name |

## Correcting one file

**Mappings, Rename** is about one column of one file. If no other file feeds the property, it is the same as a
rename. If another file does, only the values from this file move to the new name, and the definitions stay as
they are.

## Not covered

- Exports, webhooks and other systems that read the old name.
- An AI agent cannot rename. It can propose it as advice.

API: `POST /api/dg/workspaces/{ws}/ontology/types/{tid}/rename-property` with `{"property": "amt_2", "to": "amount"}`,
for editors. Code: `src/dragdata/datagram/renames.py`. Tests: `tests/datagram/test_renames.py`.

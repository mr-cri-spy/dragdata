# DataGram interfaces

An **interface** is one shape that several object types share. `Party` can cover customers and
suppliers, even when one file calls the phone `phone` and the other calls it `mobile_no`. One
search, question or metric about parties then reads both.

The data does not move. An interface only says which property of each type fills each shared
property, so deleting it changes no object.

## Where it works

| Place | What it does |
|---|---|
| Ontology page, Interfaces tab | Create, edit, delete, and see the objects under the shared names |
| Metrics and rules | Count, sum, split or filter over every type the interface covers |
| Actions | One action, such as "Correct the phone", changes customers and suppliers, each under its own property |
| Search and ask | "How many parties are in Pune" reads both types |
| MCP | `datagram_ontology` lists interfaces, and `datagram_search` accepts one as its `type` |
| [Library for developers](DATAGRAM_LIBRARY.md#what-it-can-do) | `dg.objects(Party)` reads every type under the shared names, in Python, TypeScript and Java |
| OWL export | The interface is a class, its types are subclasses, and their properties are subproperties |

## One interface over another

`Buyer` can extend `Party`. It then has every property of Party and can add its own, such as a credit
limit. Every type that Buyer covers also counts as a Party, and each object is counted once.

- An interface can extend up to five others. Two of them may share a property name if it is the same kind.
- Some changes to Party would break Buyer, or a metric that uses Buyer. They are refused, and the message says why.
- A type listed in both must be matched the same way. It is simpler to list it only in Buyer.
- Party cannot be deleted while Buyer extends it.
- If Party covers customers only through Buyer, Buyer cannot be deleted or stop extending Party while
  a metric, a rule or an action uses Party, or when Party would be left with no type.
- When Party has a problem, Buyer still works. The OWL export then leaves out Party and the links to it, and
  `datagram_ontology` names Party and the problem under `interfaces_to_repair`.
- Older versions of DataGram cannot read an interface that extends another, or one that lists no type
  itself. The others are stored as before.

## Links that the types share

An interface can also name links. `documents` of Party can be the invoices of a customer and the bills of
a supplier. A metric or a rule can then count them, an action can change them, and
[Explore](DATAGRAM_EXPLORE.md) and the [developer library](DATAGRAM_LIBRARY.md) can follow them, on every type at once.

```json
"links": [{"name": "documents"}],
"implementations": [
  {"object_type_id": "…", "properties": {"name": "name"},
   "links": {"documents": {"link_type_id": "lt_…", "direction": "in"}}}
]
```

- `direction` is `out` when objects of that type are the link's source, and `in` when they are its target.
- A shared link can carry three rules. Each one is left out of the stored definition when it has its usual value:

  | Rule | Usual value | Meaning |
  |---|---|---|
  | `to` | anything | The object type or interface that the link leads to. Each type's own link must lead there |
  | `one` | `false` | Each object has at most one. Each type's own link must have that [limit](DATAGRAM_LINK_LIMITS.md), which then cannot be taken away |
  | `required` | `true` | Every type must say which of its links is meant |

- Explore and the library follow a link with `to` to that type or interface. One without it is offered once for each type it
  leads to. Nobody follows one who [sees only some records](DATAGRAM_ROW_LIMITS.md), because they do not read an interface.
- A type without an optional link counts as having none of them, and an action over that link leaves the type out.
- An interface that extends two others with the same link keeps the stricter rules of both. If they lead to
  different things, that is refused.
- A condition or a linked change uses the shared name as its `link_type_id`.
- A condition on a shared link counts one direction only. For a link between two people, `boss` and `team` can
  be the two directions of the same link type.
- A linked change needs the property on the records at the end of the link. A type whose linked records do not
  have it is left out, and the Ontology page says why.
- If a property of those linked records is renamed, the action follows the new name by itself.
- A link that a metric, a rule or an action uses cannot be taken off the interface.
- If a link type is rejected, the interface reports the problem and stops answering.
- The OWL export makes the shared link a property above each type's own link, or above its inverse.
- The export also says whether a shared link is limited to one, and whether every type needs it. The limit is checked by
  the SHACL shape of each type's own link.
- An older version of DataGram that does not know shared links cannot read an interface that names one. A version that knows
  them but not their rules reads the interface and ignores the rules, so nothing enforces them there. The others are stored as before.
- A request that names a link with rules has to mention those rules, so that an old page cannot erase them.

## The suggestion

DataGram suggests `Party` when at least two types hold a name and contact details. It compares
property names against a fixed word list. No model is called, and nothing is saved until an editor
has looked at the mapping.

## API

All paths start with `/api/dg/workspaces/{ws}`.

| Call | Role | Does |
|---|---|---|
| `GET /ontology` | viewer | Includes `interfaces` with everything each one covers. `own` is what is written on the interface itself, and `problem` says why one no longer fits its types |
| `GET /objects?type_id={interface id}` | viewer | Objects of every type it covers, with the shared values in `shared` |
| `GET /ontology/interfaces/suggestion` | editor | The suggested definition, or `null` |
| `PUT /ontology/interfaces` | editor | Creates it, or saves a new version. `extends` is a list of interface ids. It may be left out, unless the saved interface extends one: then send it, or `[]` to stop extending. The same goes for `links` |
| `DELETE /ontology/interfaces/{name}` | editor | Refused while a metric, a rule or an action uses it |

```json
{
  "name": "Party",
  "properties": [
    {"name": "name", "type": "text", "required": true},
    {"name": "phone", "type": "text", "required": false}
  ],
  "implementations": [
    {"object_type_id": "…", "properties": {"name": "name", "phone": "phone"}},
    {"object_type_id": "…", "properties": {"name": "supplierName", "phone": "mobileNo"}}
  ]
}
```

A required property must be filled by every type. If a type later loses a property or is rejected,
the interface reports the problem and stops answering, rather than leaving that type out quietly.

[Limits on who can see a property](DATAGRAM_PROPERTY_VISIBILITY.md) carry over. If a shared
property reads one that a person may not see, they do not see it through the interface either.

## Actions on an interface

An [action](DATAGRAM_ACTIONS.md) can name an interface as its `object_type_id`. Its checks and edits
then use the shared names, and each type's own property is read or changed.

- A person who approves a request sees the real property, such as `mobileNo`. If the interface is
  edited so that the request would now change another property, it must be made again.
- A type that does not say which property is meant is left out, and the Ontology page says why. So
  is a type where the shared name is its identity key.
- It cannot add a new property. Add the property to the interface first.
- It can delete a record, remove a shared link, and [create a record on its own](DATAGRAM_ACTIONS.md#creating-a-record-on-its-own)
  of the type the person chooses. It cannot create a record linked to another.
- If a person may not see one of the properties on a type, they can neither run the action on that
  type nor see its requests and history there.

## Limits

- A shared link covers one link type of each object type, not several.
- A customer and a supplier that are the same company stay two objects.

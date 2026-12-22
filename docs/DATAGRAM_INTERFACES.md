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
| Search and ask | "How many parties are in Pune" reads both types |
| MCP | `datagram_ontology` lists interfaces, and `datagram_search` accepts one as its `type` |
| OWL export | The interface is a class, its types are subclasses, and their properties are subproperties |

## The suggestion

DataGram suggests `Party` when at least two types hold a name and contact details. It compares
property names against a fixed word list. No model is called, and nothing is saved until an editor
has looked at the mapping.

## API

All paths start with `/api/dg/workspaces/{ws}`.

| Call | Role | Does |
|---|---|---|
| `GET /ontology` | viewer | Includes `interfaces`, each with a `problem` when it no longer fits its types |
| `GET /objects?type_id={interface id}` | viewer | Objects of every type it covers, with the shared values in `shared` |
| `GET /ontology/interfaces/suggestion` | editor | The suggested definition, or `null` |
| `PUT /ontology/interfaces` | editor | Creates it, or saves a new version |
| `DELETE /ontology/interfaces/{name}` | editor | Refused while a metric or rule uses it |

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

## Limits

- An action still targets one object type. It cannot target an interface.
- A rule about an interface cannot use link counts, because each type has its own links.
- An interface cannot extend another interface.
- A customer and a supplier that are the same company stay two objects.

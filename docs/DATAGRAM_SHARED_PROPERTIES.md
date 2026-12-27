# Shared properties

`phone` of a customer and `mobile_no` of a supplier mean the same. A **shared property** gives them one name, one
meaning, one kind of value, one [way to show it](DATAGRAM_VALUE_FORMATS.md) and one answer to who may see it. It is changed once, for every object type that has it.
The values stay with each record, and nothing is copied.

Editors make one under **Ontology, Shared properties**. DataGram lists the names that several types already have, and a
person decides which of them mean the same.

| What is shared | What happens |
|---|---|
| Name | A type that called it something else is [renamed](DATAGRAM_RENAMES.md) when it joins. Metrics, rules, formulas, actions, saved queries and later files follow. Renaming the shared property renames it on every type, or on none when one of them refuses |
| Description | Shown on each type, given to agents, and written to the OWL export |
| Kind of value | A type whose property holds another kind cannot join. Text takes any kind, because a phone number can be read as a number in one file and as text in another. If a later file changes the kind, the page says so |
| How it is shown | The [format](DATAGRAM_VALUE_FORMATS.md) and the place on the page are the same on all of them. A type that joins takes them over |
| Who sees it | Setting a [limit](DATAGRAM_PROPERTY_VISIBILITY.md) or a [security label](DATAGRAM_LABELS.md) on one type sets it on all of them |

## Joining and leaving

- Types that join get the strictest of their limits and every label that one of them has. If that changes what people
  see on one of them, only an owner can share the property.
- A type that is taken off, or a shared property that is deleted, leaves the property on each type as it was: same
  name, same limits, same labels. Nothing hidden is shown because of it.
- A shared property cannot be renamed on one type alone. Take the type off first.
- A label cannot be taken off one of the types alone either.
- Changes can be [reviewed by an owner](DATAGRAM_REVIEWED_CHANGES.md) and be part of a [draft](DATAGRAM_DRAFTS.md). Limits
  and labels are set by owners, at once.

## Shared property or interface?

A shared property says that one property means the same on several types. An [interface](DATAGRAM_INTERFACES.md) says that
several types can be used as one, in a search, a metric or an action. An interface may match properties with different
names and does not rename them. Both can be used on the same types.

## Limits

- A label that covers a kind of content, such as phone numbers, looks at the values of each type by itself.
- Foundry can build an interface from shared properties. Here an interface names its own.
- At most 200 in a workspace, and 100 types for each.

API: `PUT /api/dg/workspaces/{ws}/ontology/shared-properties` with `{"name": "phone", "type": "text", "description": "Where to
call them", "used_by": [{"object_type_id": "...", "property": "mobile_no"}]}`, for editors. `"was": "phone"` with another
`name` renames it. `DELETE .../shared-properties/{name}` stops sharing. Code: `src/dragdata/datagram/shared_properties.py`.
Tests: `tests/datagram/test_shared_properties.py`.

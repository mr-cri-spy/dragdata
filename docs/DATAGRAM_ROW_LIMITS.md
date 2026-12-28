# Who can see an object

A workspace owner can show a member only some objects, such as a salesperson and the customers in their
region. On the Administration page, next to the member, choose **What they see**. For each object type
the owner picks all objects, or those whose property has one of the chosen values.

`PUT /api/dg/workspaces/{ws}/members/{user_id}/limit` with
`{"sees": [{"object_type_id": "...", "property": "region", "values": ["South"]}]}`.
`property: null` means all objects of the type, and `sees: null` lifts the limit.

## What a limited member gets

They get one page with a list of their objects, search in it, and the page of each object with its
values, sources and links. A link shows only if they may see the object at the other end. Another object
answers "not found", as if it did not exist.

The object's versions and merges are left out, because an undone merge leaves another object's name there.

They can also [explore](DATAGRAM_EXPLORE.md) their objects with charts and filters, go on to what is linked, compare two
sets, and look at the [graph](#explore-and-the-graph) of them.

They can open the [dashboards that an owner opened to them](DATAGRAM_DASHBOARDS.md#for-people-who-see-only-some-records), worked out from their own objects.

Everything else is closed to them, whatever their role: source files and tables, lineage,
reviews, actions, other dashboards, CashFlow, Ask, exports and every change. Pip helps them without the workspace's numbers.

- **A type that is not on the list is not shown.** So a new file or a new type stays closed until the owner adds it.
- **The value now decides.** When a customer moves to another region, they move to that region's people at
  once. An object without a value is shown to nobody who is limited by that property.
- The limit stays when the role changes, when the property is renamed, and when the member is removed and
  added again. Someone who becomes an owner sees everything.
- [Hidden properties](DATAGRAM_PROPERTY_VISIBILITY.md) stay hidden as well.

### Explore and the graph

Both work on the objects they see as if there were no others:

- **Every step stays inside.** Going from a customer to its orders, and through the records between two objects of a
  link with details, passes only over records they see. The number next to a link counts only those.
- **Nothing is said about the rest.** A kind of object they do not see is not offered, and asking for it answers the
  same as one that does not exist. A filter that counts links is refused, and a formula over linked records is not
  offered, because both would count the others too.
- **The graph is the one of now.** The graph of an earlier day is closed to them, because what they see is decided by the
  values now. The path between two objects and the exports are closed as well.

### Numbers over their own objects

The owner can also tick saved [metrics and rules](DATAGRAM_METRICS_AND_RULES.md) for them. Each one is worked
out again from the objects they see, and nothing else, and so is every metric it adds, takes away or is
divided by. Only what the owner ticks is shown, because the title of a metric can say something by itself.

- **A metric that counts links is refused**, because a count of links tells of objects they do not see. If a
  metric is changed to count links later, it stops showing a number. So does one that is made with a metric over a kind of
  object they do not see at all, because that part would count as nothing.
- They get the value, the groups and up to 50 of their objects behind it. How the metric is defined, its
  past values and its chart are left out.
- A metric that reads a property hidden from their role shows no number.

Over the API, add `"measures": ["name", ...]` to the same request. Without it, they get none.

## Groups

When several people need the same limit, such as the sales team in Pune, make a group: Administration, Members,
"New group". It has a name, its people, what they see and the numbers they get. A change to the group reaches
everyone in it. When you add someone to the workspace you can choose their group at once, so they never see
more than it does.

- **Nobody sees more because a group went away.** People you take out, and everyone in a group you delete, keep
  the limit they had, until you change it for them.
- A person is in one group at most. Giving someone a limit of their own takes them out of their group.
- An owner sees everything, so an owner cannot be put in a group.

Over the API: `GET` and `PUT /workspaces/{ws}/groups`, `DELETE /workspaces/{ws}/groups/{gid}`, and `group_id` when
adding a member.

## When a label closes a kind of record

A [security label](DATAGRAM_LABELS.md#whole-kinds-of-records) can cover every Customer, or the whole workspace. Whoever does not hold it is
treated as someone who sees only the other kinds, with all their records. The same `Rows` decides it, for owners who are kept out and for agents too.

## How it is built

- `row_limits.py` holds one `Rows` per reader, and gives the database condition that an object must meet.
- `groups.py` writes the limit of a group to each member's own row, so there is one place that decides what
  someone sees, and going back to the version before groups keeps every limit.
- The same gate that guards hidden properties closes every workspace route to a limited member, unless it is
  in `OPEN`. Those are all for reading, except for saying why they need what a [label](DATAGRAM_LABELS.md#asking-for-a-reason) covers. A new endpoint is therefore closed by default.
- `tests/datagram/test_row_limits.py` calls every workspace route as a limited member, and fails if one that
  is not in `OPEN` answers, or if a `GET` response names an object that is not theirs.

## Limits

- **Values that name other objects.** An invoice they may see still shows the name or number of its
  customer. Hide that property if it matters.
- **What a group sees is set here.** Who is in it can come from a [company directory](DATAGRAM_COMPANY_SIGN_IN.md).
- **A value is matched exactly** as it is stored.
- **At most 200 values** for one property, and the choice offers the 200 most common.
- **No past values of their numbers.** An undone merge leaves another object's values in the past, so only today is shown.
- **Agents** cannot be limited to some records. A [label on a whole kind of record](DATAGRAM_LABELS.md#whole-kinds-of-records) closes it to them.

# Object types, properties and links by hand

DataGram proposes an ontology from the files it reads. An editor can also write one down first, or add to it: an
Asset is identified by its tag, has a price, and is held by an Employee. There is no file needed for that, and a file that
comes later follows what was written.

## Writing it down

On the Ontology page:

- **New object type**: what one of them is called, its properties with their kinds, which one identifies a record
  (Key) and which one a record is called by (Title). "Assets" becomes Asset, as with a file of that name.
- **Property** on the card of a type, also of one that came from a file. The small *i* next to a property changes what it
  means, and its kind while no record has a value for it.
- **New link** under Link types: from, to, and what it says, such as *held by*. If a file about the first type
  has a column that says so, name it. Two links between the same types can each have their own column, and a link can
  lead back to the same type, such as an employee and their manager.

The kinds are text, number, whole number, date, date and time, yes or no, email, and a list of texts, numbers or dates.

Records then come from a file, or from an [action](DATAGRAM_ACTIONS.md#creating-a-record-on-its-own) that creates
one. All of this can be part of a [draft](DATAGRAM_DRAFTS.md), so that a whole model is seen before it is made, and
waits for an owner where a workspace asks for [reviewed changes](DATAGRAM_REVIEWED_CHANGES.md).

## How a file follows it

What a person wrote counts more than what the file looks like:

| Written down | What a file about that type does |
|---|---|
| The key | A column of that name identifies the rows, if its values are complete and different. If there is none, the column that DataGram takes for the key fills it in: `asset_id` becomes the tag. The same goes for `asset_id` in a file about repairs |
| A property and its kind | A column of the same name fills it in. Its values are read as that kind, so a room number written down as text stays `007`. A column such as `vat_number` is then a property, and not a link to a type Vat |
| A link and its column | The column joins the two records. What it holds has to be what identifies the other one. A column that feeds a property which not everyone may see stays a property, because a link shows its value to everyone |

A value that does not fit its kind is kept as it is in the file, and the table says how many there are and in which row the
first one is. Every mapping gives its reason, as always.

A table is about the type with its whole name, if there is one: `service_tickets` is about Service tickets, and about Ticket only
if nobody wrote that down.

Files that are here already keep how they were read. **Reprocess** on the Uploads page reads one again.

## Links hidden in the values

Office programs name the same thing differently. A sales register calls it *Vch/Bill No*, a list of dues *Ref. No.* and a ledger
*Vch No.*, so the names of the columns do not say that they belong together. The values do. **Find links** under Link types looks at
up to 400 records of each type and lists the properties whose values are what identifies the records of another type, with how many
of the values are there and some examples. Nothing is linked until an editor chooses **Link**.

- The property stays what it was, and it can be the key of its own type. So metrics and dashboards that use it go on working.
- The records that are here are linked at once, and those of later files when they are loaded, whichever of the two files comes first.
- No record is made. A receipt in a ledger has a voucher number as well, and no bill is missing because of it. A column that was
  named for a link by hand, as [above](#how-a-file-follows-it), does make the record that it names.
- Values have to be the same but for capitals and spaces. `SG/001` and `SG-001` are not, and neither are two spellings of a name.
- Short numbers such as 1, 2 and 3 are in every file, so they count only where the property and the other type share a word.
- At least two values and 30% of those looked at have to be there, or it is not suggested.
- The link follows what files say. If a person changes the value of one record, its link stays until a person changes that too.
- The values may also be those of a property that is not the key of the other type. A purchase register says *GSTIN*, and the list
  of parties is known by name but has a GSTIN too. Such a property is suggested where nearly every record has a value of its own that
  looks like a number given to one party: a GSTIN, a PAN, a phone number or an e-mail address, not a city or a postcode. It is not
  suggested for types that a link joins already. If two records have the same value, neither is linked, and a link that was there
  goes until the two are [merged](DATAGRAM_DUPLICATES.md) or the file is corrected. Of rows with dates, the one that is true today says which record has the value. Neither of the two properties can be hidden
  while the link is there.
- Deleting the link takes away what it joined, unless a person linked or unlinked records of it by hand.
- If two records are merged, files may go on using either name. When the merge is undone, each link goes to the record that its
  file names.
- A security label on the other type covers the property too, and stays on it when the link is deleted. It does not cover a
  property that is the key or the title of its own type: a due keeps its number even where the bill of that number is closed. If
  that must not be seen either, put the label on both types.
- A property that not everyone may see is neither suggested nor accepted, and one that a link goes by cannot be hidden before
  the link is deleted, because the link would show its value.

## Choosing the key later

Some files have no column that DataGram can tell is a key. Each record is then known by all that its row says, so a row that
changes in the next file becomes a new record. If a person knows which property identifies the records, they choose it at
**Identity key** on the card of the type. The files about the type are then read again, and from then on a row that changes stays
the same record.

It is refused, with the reason, when a file about the type has no column for the property, when the property is empty in any row or
the same in two (capitals make no difference), or when the file is combined from other tables. It is also refused when somebody cannot see the property, or when a person already changed, linked, merged or deleted a
record of the type by hand, because that would stay with the old records. Until its file is read again, an old
record cannot be changed by hand. The key cannot be changed afterwards. What the records
said before stays with the old ones. In a draft, or where an owner approves changes, choose **Reprocess** for the files on the
Uploads page once the change is made.

## Properties that hold a list

An asset can have several uses, and a customer several contacts. The cell `Water; Spare` then gives two values, each kept
once. The first of these that the cell has stands between its values: a new line, `;`, `|`, or a comma. So
`1,200; 30` is two numbers, and `Water, Spare` is two words. A cell such as `["Water", "Spare"]` is read as well. DataGram never
guesses that a column holds lists, so this has to be written down.

| Place | What a list does |
|---|---|
| Filters, metrics, rules and the checks of actions | *is*, *is more than* and *is one of* are true when they are for one of the values. *is not* and *is none of* are true when they are for none |
| Groups of a metric, and the charts of Explore | A record is counted under each of its values, and a metric says that the groups are then more than the whole |
| Counting different values | Counts the values, not the lists |
| `find` in a [function in code](DATAGRAM_CODE_FUNCTIONS.md) | Finds the records that have the value |
| Two files | The same values in another order are no conflict |
| OWL export | One statement for each value |
| A formula, [SQL](DATAGRAM_SQL.md), a CSV file, and a function that reads a record | One text, `Water; Spare`, or `["Pune, India"]` if a value has such a sign itself. The text is read back as the same list when a person, an action or a function writes it |

A list cannot identify a record, stand for a property of an interface or a shared property, or decide which records a member sees.
Numbers in a list are not added up.

## Properties that hold a list of groups

A customer has several contacts, each with a name, a phone number and a role. The kind **List of groups of fields** holds them in
one property: you name up to 20 fields and say whether each is a text, a number, a date, yes or no, or an email address. If the
contacts have a life of their own, say because other records are linked to them, make them a type with a link instead.

- **From a file.** The cell `Asha, 98200, buyer; Ravi, 98111, accounts` gives two groups. A new line or `;` stands between
  groups, and `|`, or else a comma, between the fields, in the order in which you named them. A cell with JSON, such as
  `[{"person": "Asha", "role": "buyer"}]`, is read by the names. A group with more than there are fields for stays as it was
  written, and the file's page says how many there are and where the first one is.
- **By hand.** The page of a record shows the groups as a table and changes them in one. An action takes the same text as a file.
  What does not fit the fields is refused, also a value of another kind, such as “soon” for a date.
- **Conditions.** In Explore, metrics and rules, a condition is about one field or about any of them. Conditions on fields of the
  same property have to be true for one and the same group: "role is buyer" and "person is Ravi" finds the customers for whom Ravi
  buys, not those with Ravi in accounts and somebody else as the buyer. "Is not" and "is empty" are then also about one group: there is
  one with another role, or without a phone number.
- **Later.** Fields can be added after the others while records hold values. One can only be taken away, or read as another kind, while there are none.

A formula, SQL, a CSV file and a function read the groups as JSON text, which is read back as the same groups. In the checks of an action, a
condition is about any of the fields. Nothing can be split by such a property or added up in it, and it has no chart. Hiding it or
putting a label on it covers all of its fields. A [label](DATAGRAM_LABELS.md) that covers salaries or phone numbers by itself also covers the
property when one of its fields is called so or holds them.

## Properties that hold a place

The kind "Place on a map" holds where something is, as the text `19.076, 72.8777` with the latitude first. A file, a person
or an action can also write `19.076 N, 72.8777 E`, `POINT(72.8777 19.076)`, GeoJSON or `{"lat": …, "lng": …}`. All are kept as
the same text. What is no place stays as it was written, and the file's page says how many there are.

- **Conditions.** "is within" takes a distance, `5 km of 19.076, 72.8777` or `500 m of …`. "is inside" takes the south-west and
  the north-east corner, `18.9, 72.7 to 19.3, 73.1`. Both work in Explore, metrics, rules and the checks of an action.
- **A map in [Explore](DATAGRAM_EXPLORE.md).** Drag it, come closer, click a mark to keep only those records, or keep only what the
  map shows. Above 250 different places, those close to each other share a mark.
- **Two columns.** With a latitude and a longitude in columns of their own, the [formula](DATAGRAM_FORMULAS.md) `concat(lat, ", ", lon)`
  gives a place that works the same way. `distance(site, "19.076, 72.8777")` gives kilometres.
- **OWL export.** A GeoSPARQL point.
- **Several places.** The kind **List of places on a map** holds the stops of a route or the branches of a shop, with `;` or a new line between
  them. A condition is true when it is for one of them, and the map counts the record at each.

The map is an outline of the coasts that comes with DataGram ([Natural Earth](https://www.naturalearthdata.com/), public
domain), so no map service learns what you look at. It has no streets, names or borders.

## Properties that hold an area or a line

The kind "Area or line on a map" holds a border or a route, such as a sales zone, a plot of land or a pipe. A file, a person or an
action writes it as WKT, `POLYGON ((72.8 18.9, 72.9 18.9, 72.9 19, 72.8 18.9))`, or as GeoJSON, both with the longitude first. The
corners of an area can also be written as places, `18.9, 72.8; 18.9, 72.9; 19, 72.9`. All are kept as WKT. An area can have holes and
several parts. What is neither stays as it was written, and the file's page says how many there are.

- **Conditions.** "touches" takes a place, two corners or another area, and finds the areas that cover the place or share a point with
  the other one: `19.076, 72.8777`. "is inside" takes two corners or an area, and wants all of it inside. "is within" takes a distance to
  a place, `5 km of 19.076, 72.8777`, and counts from the border. "is inside" with an area works for places too: the shops in a zone.
- **Formulas.** `inside(site, border)` says whether a place or an area is inside an area, `area_km2(border)` gives square kilometres, and
  `length_km(route)` the length of a line, or of the border of an area.
- **On a map** on the page of the record, and in [Explore](DATAGRAM_EXPLORE.md), where a click keeps only the records with that area.
- **OWL export.** A GeoSPARQL text.

Borders belong to an area, and two that are closer than about 10 cm are one. Sides are straight on a flat map of degrees, as in
GeoJSON, so an area over the line where the day changes has to be written in two parts.

## Properties that hold a file

A property of the kind **Attached file** holds a document or a photo, such as a signed contract. On the page of a
record, the pencil next to the property attaches a file, takes it off, and lists the earlier ones.

- A picture (JPEG, PNG, GIF or WebP, up to 5 MB) is also shown on the page of the record. DataGram looks at its first bytes, not its name,
  and only shows it to someone who may download it. Each time is in the audit log. SVG is not shown, as it can hold a program.
- The file is kept as it is, in the same private storage as the files with data, and counts towards the same
  limit. Nothing in it becomes a record, and the assistant and agents do not answer from it.
- [Search](DATAGRAM_SEARCH.md) finds the words in a PDF, Word, Markdown or plain text file, within a minute or so after it is attached,
  and leads to the record. Only the file that the record holds now is found, and only by someone who may download it. All
  words must be in one passage, such as a paragraph. The first million characters are read. A scan or a photo has no words
  to find, and the pencil next to the property says so.
- **Several files.** The kind **Several attached files** holds up to 50, such as the photos of a visit. A new one goes beside those that are
  there, also from an action, and each can be taken off by itself. All below is true for each of them.
- The property holds the name of the file and a number: `contract.pdf [at_5f0c…]`. Filters, search, exports and
  functions see that text. The number opens nothing by itself. A file is handed out only through the record that
  it was attached to, or one that this record was merged into, to someone who sees the record and the property.
  The link works for two minutes, and each one is in the audit log.
- Only attaching writes a number, on the page of the record or with [an input for a file](DATAGRAM_ACTIONS.md#several-values-and-files) of an action. Any other edit can clear the property or put back a file that
  the record had, and nothing else. If a file with data fills the property, its text is shown and there is
  nothing to download.
- Attaching is an edit like any other, so it can be undone and the earlier file comes back. For that, an earlier
  file stays until an editor deletes it for good. Its name then stays in the history.
- A member who sees only some records can download what those records hold now, and no earlier file.
- If a security label covers a kind of content, such as email addresses, only owners can download attached files,
  or find their words, because nobody checked whether the label covers what they say.
- A file never identifies a record and is never what a record is called.

## Properties that belong together

A street, a city and a PIN code are three properties of one address. On the Ontology page, **Group** on a type gives such
properties a name and an order. Each stays a property of its own: a column fills it in, a filter can ask for the city, and an
owner can hide only the street. The group adds three things.

- **One source, or sources that agree.** Without a group, a record shows the latest value of each property. If one file says "MG
  Road, Pune" and a later one only "Mumbai", that would make "MG Road, Mumbai", which nobody said. In a group, the record shows
  Mumbai and no street, and its page says what was left out. A source that says nothing else about the city than what is known
  adds to it instead. That the files disagree is still a conflict to review.
- **One edit.** The page of a record shows the group together, and changes several of its values as one edit, undone as one.
  What a person changes says nothing against the other values, which they saw. What was left out stays out: whoever changes
  Mumbai to Delhi does not get the street in Pune back. The same holds for whoever says in the review queue which city is right.
- **One meaning.** Agents are told the group of each property, and the OWL export has it as a SHACL property group.

What was true [on an earlier day](DATAGRAM_VALID_TIME.md) follows the same rule. The property that identifies a record and the one it is called by cannot
be in a group, and a property is in one group at most. Who may not see a part of a group cannot change the group, as it decides
which values a record shows. Taking a group apart deletes nothing.

## Deleting

A property, a type or a link can be deleted as long as it never held anything: no record has or had a value or a link, no
file in use has a column for it, and no metric, rule, action, formula, interface, function, dashboard, exploration or saved query uses
it. DataGram says which of these stands in the way. Nothing here deletes a value. A type with records can be rejected instead.

Who may see a property is kept when an editor deletes it, and only an owner can delete a type that has such a limit.
Otherwise, deleting and adding it again would show what an owner had hidden.

A limit or a label on a property is refused while a file in use has that column as a link: its values are what the linked
records are called, so hiding the property would hide nothing. The message names the file. Delete it, hide the property and
upload the file again, and the column is an ordinary property that only the right people see.

## API

All paths start with `/api/dg/workspaces/{ws}/ontology` and need an editor.

| Call | Does |
|---|---|
| `PUT /types` | Adds a type: `name`, `description`, `key`, `title` and `properties`, each with `name`, `type` and `description` |
| `DELETE /types/{id}` | Deletes one that never had a record |
| `PUT /types/{id}/properties` | Adds a property, or changes the one with this name |
| `DELETE /types/{id}/properties/{name}` | Deletes one that never had a value |
| `PUT /types/{id}/property-groups` | Makes a group, or changes the one with this name: `name` and `properties`, in order. With `was`, what the group had when it was opened (`[]` for a new one), it is refused if someone changed it meanwhile |
| `DELETE /types/{id}/property-groups/{name}` | Takes a group apart |
| `PUT /links` | Adds a link: `name`, `source_type_id`, `target_type_id`, `description`, and `column` of a file or `property` of the first type. With `property` the answer says how many were `linked` |
| `GET /links/suggestions` | Properties whose values identify records of another type |
| `DELETE /links/{id}` | Deletes one that never joined two records, or that only values made |

Files attached to a record are under `/api/dg/workspaces/{ws}/objects/{id}/attachments`:

| Call | Does |
|---|---|
| `POST ?property=…&filename=…&note=…` | Attaches the file in the body of the request, for editors |
| `GET` | Lists the files that the record has and had |
| `GET /{number}` | Gives a link that works for two minutes |
| `GET /{number}/picture` | Gives the picture itself, or 415 if it is none |
| `DELETE /{number}` | Deletes one for good that the record no longer has, for editors |

## Limits

- The key of a type cannot be changed to another property afterwards. It can be renamed.
- A key has one property.
- A person can add 200 properties to one type.
- Properties that belong together are not a value of their own: a function takes the street and the city, not the address. For several
  addresses, use a list of groups. A field of such a group holds one value, and no place, file or list.
- An area or a line has up to 1,000 corners, and up to 200 in a condition. A property holds one, which can have several parts. Nothing is drawn by hand on the map, DataGram does
  not check that a border does not cross itself, and "is within" is exact enough for some hundred kilometres. An area never identifies or names a record.
- An attached file has up to 10 MB, is not checked for viruses, and only a picture is shown in place: no PDF, video or sound. A file is not deleted with its record, as a deletion can be undone.
- An address is not turned into a place. Distances are along a round earth, up to half a percent off.
- A saved query in SQL cannot compare distances.
- The code is in `modelling.py`, `lists.py`, `places.py`, `areas.py`, `together.py` and `value_links.py` of `src/dragdata/datagram`, and the tests in `test_modelling.py`, `test_lists.py`, `test_groups_of_fields.py`, `test_places.py`, `test_areas.py`, `test_together.py` and `test_value_links.py`.

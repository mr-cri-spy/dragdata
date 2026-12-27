# Links with details

A customer bought a product. How many, and when? The answer is on the order line between them. A **link with
details** names that connection, and takes the properties of the records in between as its own. It works like Foundry's
[object-backed links](https://www.palantir.com/docs/foundry/object-link-types/create-link-type/) do.

## Making one

On the Ontology page, under **Link types**, editors choose **New link with details**:

1. The records in between, such as Order line. They need links to two other types.
2. Which of their links is where it starts, and which is where it leads.
3. A name that reads well between the two: Customer *bought* Product.

Nothing is copied. The link is read through the records in between each time, so a new line, a changed amount or an
undone import shows at once. Two lines for the same customer and product are two entries, each with its own details.

If a link or type it needs is rejected later, it stops working and the page says why. The rest of the ontology is not touched.
Where a workspace asks for [reviewed changes](DATAGRAM_REVIEWED_CHANGES.md), an editor's link waits for an owner.

## Where it works

| Place | What it does |
|---|---|
| Page of a record, Links | A table of what it is linked to, with up to eight details of each and the record they come from. Up to 100 entries |
| [Explore](DATAGRAM_EXPLORE.md) | A step from customers to products, or back, filtered by the details as well |
| Actions | An owner can click **Make an action to add one**. People then choose both ends and fill in the details, which creates the record in between |
| MCP | `datagram_ontology` lists them, and an object shows its own |
| OWL export | The link is an object property with a property chain over the two links, and names the class that holds its details |

The button for an action needs both links to start at the record in between, as they do when a file names the customer and
the product on each line.

## Who sees what

A detail that is hidden from a reader is not shown, and cannot be filtered by. A member limited to some objects sees
an entry only if they may see both the record in between and the one at the other end.

## Limits

- It joins two links through one type. Longer chains are walked in Explore, step by step.
- Neither link can join two records of the same type, since its ends could not be told apart. The two ends of the whole
  link may be of one type, such as an account that paid another through a transfer.
- Metrics, rules and SQL do not know it by name. They reach the same records over the two links.
- To change or remove an entry, change or remove the record in between.
- Deleting the link leaves every record as it was. A saved exploration that walks over it then says that something is gone.
- A workspace keeps up to 50.

API: `PUT /api/dg/workspaces/{ws}/ontology/detailed-links` with `name`, `through`, `from_link` and `to_link`, and
`DELETE .../ontology/detailed-links/{name}`. `GET .../ontology` lists them as `detailed_links`. In `explore`, a step names the
link and may add `details`, conditions on the records in between, and `back` to walk it the other way.

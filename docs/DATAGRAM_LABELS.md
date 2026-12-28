# Security labels

A security label, such as "Payroll" or "Personal data", decides who sees a value by what the value is, not by the
reader's role. Only the people who hold the label, and the workspace owners, see what it covers. The setting is on the
Administration page, under "Security labels".

`GET` and `PUT /api/dg/workspaces/{ws}/labels`, and `DELETE /api/dg/workspaces/{ws}/labels/{id}`, for owners. To save one, send
`{"id": null, "name": "Payroll", "kinds": ["pay", "bank"], "properties": [{"object_type_id": "...", "property": "bonus"}], "people": ["user id"]}`.

## What a label covers

- **A kind of content**: email addresses, phone numbers, postal addresses, dates of birth, identity numbers (Aadhaar,
  passport), tax numbers (PAN, GSTIN), bank accounts (IFSC, IBAN) and salaries. DataGram finds these by the name of a column and by the
  form of its values, so a column named "reference" that holds IFSC codes is covered too. An Aadhaar number is told
  from another twelve-digit number by its check digit. No AI is used.
- **Properties you choose** yourself.

**A file that comes later is covered when it is loaded.** Nobody has to remember to set it. A property that was once seen to
hold bank codes stays covered, also when the next file has other text there.

## The rules

- Someone needs **every** label that a property has. If its visibility is also limited to a role, they need that role as well.
- What is worked out from a labelled property is covered too: [calculated properties](DATAGRAM_FORMULAS.md),
  metrics, rules, dashboards, actions and the reasons for a duplicate.
- Agents, webhooks and AI services never hold a label.
- When Ask uses an external AI service, what is sent is worked out again without any label, also for an owner.
- A renamed property keeps its labels, also those found by its old name. Someone who is removed from the workspace gives theirs back.
- A label can also come with a group of the [company directory](DATAGRAM_COMPANY_SIGN_IN.md).
- If a file would name its records by a labelled property, they get their key as the name.
- With a label on a kind of content, only owners can download a file that was not read yet, or find words in one that is attached to a record.
- Every change to a label is in the audit log.

Everything in the table of [who can see a property](DATAGRAM_PROPERTY_VISIBILITY.md#what-a-limit-covers) holds for a
label as well, because both feed the same `View`. The test that calls every workspace route with every real id also runs with labels.

## Limits

- **Owners see everything**, because they decide who holds a label. In Foundry an owner can be kept out by a marking.
- **Names and keys cannot have a label**, since they name the record everywhere. If a PAN is the key of a table, the
  label's page says so.
- **Finding content is a rule, not a guarantee.** An account number in a column named "remarks" next to other text is not
  found. The label's page lists what it covers now, so check it.
- Labels are for properties. For whole records, see [who can see an object](DATAGRAM_ROW_LIMITS.md). Text inside an
  uploaded PDF or Word file is not covered.
- Going back to an older version of DataGram ignores labels.

## How it is built

`content.py` tells what a column holds, `labels.py` holds the labels, and `visibility.py` applies them.

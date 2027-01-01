# Security labels

A security label, such as "Payroll" or "Personal data", decides who sees a value by what the value is, not by the
reader's role. Only the people who hold the label, and the workspace owners, see what it covers. A label can also
[keep owners out](#keeping-owners-out), or [ask for a reason](#asking-for-a-reason) first. The setting is on the
Administration page, under "Security labels".

`GET` and `PUT /api/dg/workspaces/{ws}/labels`, and `DELETE /api/dg/workspaces/{ws}/labels/{id}`, for owners. To save one, send
`{"id": null, "name": "Payroll", "kinds": ["pay", "bank"], "properties": [{"object_type_id": "...", "property": "bonus"}], "people": ["user id"], "keepers": ["user id"], "files": ["pay.csv"], "folders": ["folder id"], "types": ["object type id"], "reason_hours": 0}`.
Without `keepers`, `files`, `folders`, `types` or `reason_hours` in the request, the ones there are stay.

## What a label covers

- **A kind of content**: email addresses, phone numbers, postal addresses, dates of birth, identity numbers (Aadhaar,
  passport), tax numbers (PAN, GSTIN), bank accounts (IFSC, IBAN) and salaries. DataGram finds these by the name of a column and by the
  form of its values, so a column named "reference" that holds IFSC codes is covered too. An Aadhaar number is told
  from another twelve-digit number by its check digit. No AI is used.
- **Properties you choose** yourself.
- **[Whole files](#whole-files)**, such as the minutes of a board meeting.
- **[Whole folders](#whole-folders)**, with every file that is or comes in them.
- **[Whole kinds of records](#whole-kinds-of-records)**, such as every Customer with its name, or the whole workspace.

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

## Whole files

A label can cover a file by its name. Whoever does not hold the label then sees that the file is there, and not what it holds:

- its rows, column profiles and findings, the text of a PDF or Word file, what is quoted from it as the reason for a link, and its download;
- **every property that the file fills**, for all records of that type. A record holds one value, whichever file it came from, so a
  property that another file fills as well is covered too. The label's page lists them.
- CashFlow as a whole, when the file feeds it, because its checks weigh all records together.

The name counts, without regard to capitals. So the next version of the file is covered before it is read, and a file can get its label before it is
there. What a version filled stays covered when a later one leaves it out, when the file is deleted, and when a column is read as another property,
also if that happened before the file got its label. (DataGram notes such changes from version 33 on.)

What stays visible: the name of the file, how many rows it has and what its columns are called, the names and keys of the records it describes and how
they are linked, and the title, author and number of pages of a document. The same content under another name is another file.

## Whole folders

Files can lie in folders, and folders in other folders, up to 8 deep. Editors make them on the Uploads page, choose one before they add
files, and move a file with the list under its timeline. A file moves by its name, so with every version of it, and the next version goes to the same place.

A label on a folder covers all files in it and in the folders inside it, exactly as if each was named under [whole files](#whole-files). A file that is uploaded to the
folder is covered before it is read.

Folders also hold [dashboards](DATAGRAM_DASHBOARDS.md#in-a-folder). The label hides these altogether: whoever does not hold it finds them in no list, and not in the map of
the data flow or the audit log either. This closes nothing else for them.

- **Putting a file in or taking it out** can close or open values. Where a label comes or goes by it, only an owner can do it, and only a keeper if the label
  [keeps owners out](#keeping-owners-out). The same holds for moving or deleting a folder. When a folder is deleted, its files go to the folder around it.
- **Anybody who can upload** can add a file with a new name to a folder with a label. This shows nothing, but it can close a property that the new file fills
  as well, for everyone who does not hold the label.
- A file with a name that is already elsewhere is moved by such an upload, or refused if this person may not move it.
- Content that is already in the workspace under another name is not stored twice. It then stays where it is, and the upload says so.
- The names of folders, and which label they have, are visible to all members except [limited](DATAGRAM_ROW_LIMITS.md) ones.

- The name of a hidden dashboard can still be guessed: a new one with the same name is refused. An owner also sees it where a function that it uses would be deleted.
- A dashboard in a folder with a label cannot be changed in a [draft](DATAGRAM_DRAFTS.md), because everybody can read a draft. A change that was already in one stays readable there.

Folders hold files, the tables that are pulled or combined, dashboards, object types, metrics and rules, and actions.

**Object types** go into a folder on the Ontology page. A label on the folder then covers the type as a [whole kind of records](#whole-kinds-of-records), just as if it was chosen
there, with all that this closes for whoever does not hold the label. Links, interfaces and shared properties lie in no folder.

**Metrics and rules** go into a folder on their own page. The label hides them like dashboards, with their names. A tile on a dashboard that shows one stays empty for whoever does not hold the
label, and nobody can make a metric or a tile from one that is hidden from them. The records it counts stay open, so this hides what is measured, not the data.

- The name of a hidden metric can be guessed in the same way as that of a dashboard. It is also written in a metric that somebody else made from it, and named to whoever tries to delete something it uses.
- An owner who does not hold the label still sees such names where they gave a metric to a member who sees only some records.
- A change to a metric that a label covers is not kept in a draft, nor for approval, because others can read those. One that was already there stays readable.

**[Actions](DATAGRAM_ACTIONS.md)** go into a folder on the Actions tab of the Ontology page, by an owner. A retired one stays in its folder, as it has a history. The label hides the action
with its name, its runs, its notes and what waits for approval. Nobody it is hidden from can use it or decide about it, agents and webhooks included. A dashboard does not offer it to them, and they cannot save that
dashboard, since that would take the action away from the others. What the action changed on a record stays there as the record's own values.

- An [automatic request](DATAGRAM_ACTIONS.md) that an owner has set up goes on. An owner from whom the action is hidden sees that there is one, but not for which action.
- The name can be guessed as above: an action of the same name is refused. It is also named to whoever tries to delete a function, a query or a property that it uses.

### The team of a folder

An owner can give a folder a team, with "Team" on the Uploads page. It counts in the folders inside it too.

- **People in the team add files there, and make and change the dashboards, object types, metrics and rules there**, also if they are viewers. They may start a failed file again and move all of these between folders of their own.
  Making, renaming and deleting folders stays with editors.
- **They can ask for a new, changed or retired action there, and an owner always decides**, also where changes are not [reviewed](DATAGRAM_REVIEWED_CHANGES.md). An action says what other people
  may do to the records, so a team does not decide it alone. Others only see that somebody asks for a change to an action. Who asked can take it back. Under a label nobody can ask, because others could read it. Only an owner moves an action.
- A label that comes after a request closes the request too. An owner who does not hold it cannot approve a draft with such a change in it, and is told why.
- **With "Nobody else changes what is in it"** other editors only read. They cannot take something out of the folder, put something in, or upload a new version of a file that lies there.
- **A team shows nobody more.** Labels and limits hold as before, and a member who sees only some records still changes nothing.
- Moving or deleting a folder so that other people may then change what is in it is for owners.
- A file that is uploaded fills the types of the whole workspace. So a team member's file can add records and new values outside the folder, as an editor's can.
- A link is changed by whoever may change the types at both its ends. Interfaces and shared properties belong to the whole workspace, so they take an editor, who may also change each type that takes part.
- Renaming a property still corrects the metrics, actions and dashboards that use it, wherever they lie. Whoever renames it is not told of those that a label hides from them, and neither is who reads the history of the ontology.
- Where an owner [approves changes](DATAGRAM_REVIEWED_CHANGES.md), those of a team wait for that too. Drafts stay with editors.
- Who leaves the workspace leaves its teams.

Code: `folders.py`. `GET` and `PUT /api/dg/workspaces/{ws}/folders`, `DELETE .../folders/{id}`, `POST .../folders/files` `.../folders/dashboards`, `.../folders/types`, `.../folders/measures` and `.../folders/actions`,
`PUT .../dashboards/{id}?folder_id=` to change and move a dashboard at once, `PUT .../ontology/types?folder_id=` `PUT .../measures?folder_id=` and `PUT .../action-types?folder_id=` to make something new in a folder, `PUT .../folders/{id}/team`, and `GET .../files?folder_id=` for the files in a folder and in those inside it.

## Whole kinds of records

A label can cover a kind of record as a whole. Whoever does not hold it is not shown that these records exist: not their names, their keys, their
links or how many there are. "The whole workspace" covers every kind, also the ones that come later.

A page that shows everything together cannot reliably leave one kind out. So a member who does not hold the label gets a smaller
workspace, the one of [someone who sees only some records](DATAGRAM_ROW_LIMITS.md):

- They read the other kinds, in lists, on their pages, in Explore and in the graph, with every saved metric that counts only those, and in the [dashboards an owner opened to them](DATAGRAM_DASHBOARDS.md#for-people-who-see-only-some-records).
- **They change nothing**, also as an editor, and files, tables, search over texts, Ask, exports and actions are closed to them.
- A property of another record that says which closed record it belongs to, such as the customer number on an order, is hidden.
- A combined table that takes its keys or names from a closed kind is closed too.
- A limit that an owner set for someone still holds. They see what both leave.

Agents never hold a label, so they get the names and links of the other kinds, the search over records, single records and what is linked
to them. Their other tools answer that a label is in the way. Webhooks tell nothing about closed records, also when a message was already waiting to be sent, an external AI service gets no summary while
a kind is closed, and mails about notes are not sent to people who see only a part.

With [keepers](#keeping-owners-out), an owner who does not hold the label gets the smaller workspace as well, and keeps Administration. To run the
workspace, they still see **what the closed kind and its properties are called** there, but no record and no value. A label that
[asks for a reason](#asking-for-a-reason) gives everything back for its hours.

What this does not hide: the same name written in a record of another kind, for example in a note or a text column. Put a label on that property as well.

## Keeping owners out

Someone can look after a label: a data protection officer for "Payroll", for example. Choose them under "Who looks after it".
From then on:

- **An owner sees what the label covers only by holding it.** This also counts for the people who look after it.
- **Only the people who look after the label see who holds it**, also in the audit log. Every owner sees who looks after it, to know whom to ask.
- Who may see only some records is shown to an owner without the values that a label hides from them.
- **Only the people who look after the label change it**: who holds it, what it covers, who else looks after it, and whether it is there
  at all. A rule for a group of the company directory cannot start to give it without them.
- They must be owners of the workspace, and one of them always stays. The last one can neither be removed nor get another role until
  they have chosen someone else.
- An owner who is kept out still runs the workspace: members, roles, groups, other labels, webhooks, agents and deleting files.
- Pages that work on all the data are closed to them: sources and their checks, combined tables, automatic requests, checked
  questions, the map of the data flow, exports of the graph, trying out a file before it is uploaded, and saving an action. CashFlow closes only when one of its own fields is covered. Another
  owner, who holds the label, does this work.
- The numbers of a change that waits for approval leave out the checked questions, and a note about a check comes without its text.
- A checked question that is asked "as an owner" is answered without what such a label covers, since no person asks it.

What this does not stop: someone who holds the label can write a value somewhere else by hand, or run an action that copies it. A label follows
calculations and combined tables, not what a person copies. Whoever runs the server can read its database. If the only person who looks after a
label leaves the company, whoever runs the server has to add another in the table `security_label_keepers`.

This is the part of Palantir's [markings](https://www.palantir.com/docs/foundry/security/markings/) where the owner role does not open what is
marked. Markings also cover folders and projects. A label here covers properties, files, folders with all that is in them, kinds of records and a workspace. Only
the last two hide that something exists, and whoever does not hold them loses the right to edit the rest, which a marking does not take.

## Asking for a reason

A label can ask why. Choose for how long a reason opens it, from 1 to 24 hours, under "Asking for a reason". From then on, those who may see
what it covers, **owners too**, do not see it until they say why they need it:

- A key at the top of the page shows how many labels are closed for you. Write a reason, and the label opens for you alone, for its hours.
  You can close it earlier. Where a page is closed because of this, its message says so.
- The people who may change the label read who opened it, when and why, for the latest 20 times. The audit log says that it was opened
  and until when, without the reason, because every member can open the log.
- Someone who may not see it is not asked, and a reason does not give it to them. Someone who loses the label loses it at once, also within the hours.
- Agents, webhooks and AI services cannot give a reason. Work that runs without a person goes on without what the label covers.

DataGram records a reason. It does not judge it, and a person can write anything. An owner who may change the label can also switch this off,
which the audit log shows. What was already on a screen or in a download when the hours ended stays there.

Palantir's [checkpoints](https://www.palantir.com/docs/foundry/checkpoints/overview/) ask for a justification at more than 60 kinds of
interaction, with prompts and answers an administrator designs. Here it is one question, about seeing what a label covers.

`GET /api/dg/workspaces/{ws}/labels/mine` lists the labels that ask you, `POST .../labels/{id}/open` with `{"reason": "..."}` opens one, and
`POST .../labels/{id}/close` closes it.

## Kinds of work

Someone who holds several labels sees everything they cover at once, and a salary can get into a customer report by accident. An owner can name
kinds of work, such as "Year-end audit", each with the labels that stay open during it, on the Administration page under "Kinds of work". People
choose one with the button at the top of the page, which then shows its name:

- **All their other labels are closed**, for owners too, until they choose again. What has no label stays open. A work with no labels closes
  all protected data, for example to share a screen.
- A choice gives nobody a label. Someone can choose only a work whose labels they may all open, and does not see the names of the others.
  A label they lose, or one that asks for a reason, is as closed during a work as without one.
- The choice counts for the person in that workspace, in every browser and in a [web page of your own](DATAGRAM_LIBRARY.md#a-web-page-where-people-sign-in),
  until they choose again. It does not end when they sign out.
- An owner can say that viewers and editors, or everyone, **must choose**. Until they do, all their labels are closed. If a work is deleted while
  somebody is in it, all their labels are closed too, until they choose again.
- Only those who look after a label can leave it open in a work. Any owner can take it out of one.
- The audit log has each choice. If the work leaves a label open that somebody looks after, only they and the person who chose read that line.

This separates what is on the screen. It does not stop someone from remembering a value, or from writing it somewhere else during another work.
The news that DataGram sends somebody by email follows their choice as well.

It is the counterpart of Palantir's [scoped sessions](https://www.palantir.com/docs/foundry/administration/configure-scoped-sessions/). Those
belong to one sign-in, can be asked for at each login, and an administrator can allow chosen groups to go without. Here the choice stays
until it is changed, and who may go without is decided by role.

`GET /api/dg/workspaces/{ws}/work/mine` lists what you can choose, and `POST .../work/choose` with `{"id": "..."}` or `{"id": null}` chooses. For
owners: `GET` and `PUT .../work`, `DELETE .../work/{id}`, and `PUT .../work/rule` with `{"must": "nobody" | "members" | "everyone"}`.

## Limits

- **Owners see everything**, unless somebody looks after the label.
- **Names and keys cannot have a label of their own**, since they name the record everywhere. If a PAN is the key of a table, the
  label's page says so. A label on the whole kind of record hides them.
- **Finding content is a rule, not a guarantee.** An account number in a column named "remarks" next to other text is not
  found. The label's page lists what it covers now, so check it.
- A label covers a kind of record, not some records of it. For those, see [who can see an object](DATAGRAM_ROW_LIMITS.md). Text inside an
  uploaded PDF or Word file is covered only by a label on that file.
- Going back to an older version of DataGram ignores labels, does not know those on whole kinds of records or in folders, forgets which work people chose, or opens those that keep owners out to every owner and those that ask for a reason without one.

## How it is built

`content.py` tells what a column holds, `labels.py` holds the labels, `folders.py` the folders and `working.py` the kinds of work, and `visibility.py` applies them.

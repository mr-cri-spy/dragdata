# DataGram scheduled pulls

An owner can have DataGram read a table from another system every hour, day or week. Set it up under
Integrations, "Scheduled pulls". It uses no paid service.

| Source | What it reads |
|---|---|
| PostgreSQL | One table or view. The owner can leave columns out |
| MySQL, MariaDB | One table or view of a database, in the same way. Days written as `0000-00-00` become empty cells, and bytes come as hexadecimal digits |
| A file on the web | A CSV, JSON or Excel file at an HTTPS address, with an optional access token |
| A storage bucket | The [newest file that fits a path](#the-newest-file-of-a-bucket), in Amazon S3, Cloudflare R2, Backblaze B2, MinIO or another store with the same protocol |
| An email | The file that one sender [attaches to mails](#a-file-that-comes-by-email), such as the daily report of a shop or a branch |
| An SFTP server | The newest file that fits a path, or every one, [as banks and couriers leave them](#a-file-on-an-sftp-server) |
| A web API | The rows that another system answers with as JSON, [page by page](#rows-from-a-web-api) |
| Google Sheet | One tab, through its share link. The sheet must be open to anyone with the link |
| Tally | Sales, orders, receipts or ledgers of a company that is [open in TallyPrime](#tally-on-the-same-computer), on the same computer only |
| A folder | Files that a program or a person leaves in [one folder of the computer](#files-in-a-folder-of-the-computer) that DataGram runs on |
| Another system | The rows that it [sends itself](#rows-that-another-system-sends), loaded within seconds or a minute |

## How a pull works

A pull is saved as a file, such as `Invoices.csv`, and loaded like an upload. Every value therefore
still leads to a file, a row and a column. Each pull replaces the one before it:

- A row that is no longer in the source leaves the graph. Its history stays.
- A row that points to another customer now has the new link only.
- What another file, a document or a person said stays.
- If nothing changed, no new file is made.

## The newest file of a bucket

Many systems leave an export in a storage bucket every night, under a new name each time. Give the address of
the store (such as `https://s3.ap-south-1.amazonaws.com`), the bucket, the path and an access key:

- A `*` in the path stands for the part that changes: `exports/orders-*.csv` fits `exports/orders-2026-12-30.csv`.
  It never stands for a `/`, so deeper folders are left out. A path without a `*` is one file.
- The file that was changed last is read, and of two from the same moment the later name. Every pull says which file
  it was, so an export that stopped coming can be seen: the pull then says that nothing changed, and names the old file.
- A file can be CSV, JSON, JSON Lines, Excel or Parquet, which its name must say, and CSV and the others can be packed as `.gz`.
- Each pull replaces the one before it. So the file must hold all rows, not only those of the last day. For a system that
  leaves only new rows, read [every file](#every-file-of-a-bucket) instead.
- The key needs to read the file, and to list the bucket only if the path has a `*`. The region is taken from the
  address of the store, or typed in where the address does not say it. A bucket with more than 20,000 files that
  begin like the path needs a longer beginning.

### Every file of a bucket

For a system that leaves one day at a time, choose "Every file, as each holds only some rows". A pull then reads all files that
fit the path and joins their rows, those of the oldest file first:

- **Columns that tell rows apart** are optional, up to three. With them, a row in a later file replaces the earlier one with the same
  values there, so an order that was paid since is there once, as it is now. Without them, or where all of them are empty, every row is kept.
- A column that only some files have is empty for the rows of the others. A file that has none of the columns stops the pull, and
  so does one without the columns that tell rows apart. An empty file is a day without rows.
  A file with lines that cannot be read stops the pull too, so that no row goes missing unseen.
- When a file is deleted from the bucket, its rows leave with the next pull.
- All of them are read again each time: 400 files at most, which together have to stay within the limits of one file for
  size and rows, and within the 3 minutes of a pull. Files whose columns differ so much that the table would be very wide
  are refused.

## A file that comes by email

Many systems can only send their report by email, as an attachment. Give the mail server (IMAP, such as `imap.gmail.com`), the user
and password of the mailbox, who sends it, and the name of the file:

- **Sent by** is one address, such as `reports@shop.com`, or `@shop.com` for anybody there. Words in the subject can be asked for too.
- A `*` in the name stands for the part that changes: `orders-*.csv` fits `orders-2027-01-02.csv`. Capitals do not matter. The kinds of
  file are those of a [bucket](#the-newest-file-of-a-bucket), also packed as `.gz`. A `.zip` is not opened.
- The newest mail with such a file is read, of the last 50 from that sender. A mail without one, such as a reply, is passed over. Every pull
  says which file it was and the day of its mail, so a report that stopped coming can be seen.
- Or choose "Every file, as each holds only some rows". Then the rows of all mails are joined, as with
  [every file of a bucket](#every-file-of-a-bucket), for 400 mails at most. All of them may have the same file name. The rows of a mail that is
  deleted or moved leave with the next pull.
- Nothing changes in the mailbox: it is opened read only, and no mail is marked as read.

**Use a mailbox that only receives such reports, not your own.** The password opens all of it, and a sender can be forged: whoever can get a
mail into that folder under the sender's name can put rows into the table. A pull that [looks wrong](#a-bad-pull-does-not-replace-good-data) is held,
but one with believable numbers is not.

Gmail needs an [app password](https://support.google.com/accounts/answer/185833), which accounts with 2-Step Verification can make. Microsoft 365 and
Outlook.com [take no passwords from other programs any more](https://learn.microsoft.com/exchange/clients-and-mobile-in-exchange-online/deprecation-of-basic-authentication-exchange-online),
so they cannot be read yet. A rule there can forward the report to another mailbox. The sender that counts is then the one that the forwarded mail shows.

## A file on an SFTP server

Banks, couriers, payment companies and older business systems often leave a file on an SFTP server every night. Give the server, the user and the
path, such as `out/orders-*.csv`:

- **First the server is confirmed.** "Check" shows the fingerprint of its key (`SHA256:...`). Compare it with the one that whoever runs the server gives
  you, and choose it. Nobody else vouches for an SFTP server, as others do for a web address. Until then neither the user nor the password is sent,
  and later a server with another key gets neither. If the key was changed on purpose, delete the source and add it again.
- **Sign in** with a password or a private key. The key has to be in the OpenSSH or PEM form and without a password of its own. A key from PuTTY has to be
  exported as an OpenSSH key first. A server that also asks for a code each time cannot be used.
- The path begins where the login starts, or at the top if it begins with a `/`. A `*`, the kinds of file, and "Every file, as each holds only some
  rows" work as for a [bucket](#the-newest-file-of-a-bucket). Capitals matter. Hidden files are passed over.
- A file that changes while it is read is left alone, and tried again five minutes later.
- Nothing on the server is changed, moved or deleted. Old files are for whoever runs it to remove.

FTP and FTPS are not supported. Plain FTP would send the password for everybody on the way to read.

## Rows from a web API

For a shop, a CRM, a payment service or your own program that has an address which lists its rows as JSON. Choose "Web API of another system" and
say, without code:

- **How the key is sent**: as a bearer token, in a header with a name of its own, as `user:password`, or as a part of the address.
- **How the next page is asked for.** The documentation of the other system says which of these it uses:

| Way | Example |
|---|---|
| Number of the page | `?page=2`. Starts at 1, or at the number that is in the address |
| Rows to skip | `?offset=100` |
| A mark in the answer | `paging.next.after` goes into `?after=` |
| An address in the answer | `links.next`, or `@odata.nextLink` |
| A value of the last row | its `id` goes into `?starting_after=` |
| A `Link` header | the address marked `rel="next"` |

- **Where the rows are**, such as `data.items`. If the answer holds only one list of rows, DataGram finds it.

"Check" reads the first two pages and shows where the rows were found. A pull reads all pages, and:

- **All pages or nothing.** If one page fails, nothing is loaded and the earlier rows stay.
- A page is asked for again when the other system says it is busy (429 or 503), after the time it names, up to five times and a minute each.
- The key goes only to the host you typed. A redirect, or a next page on another host, stops the pull.
- If a row moves to the next page while the pages are read, both pages hold it. It counts once if it has a column whose name ends with id, number or code.
  If the row itself changed in between, both are kept, and the load decides between them as between any two rows with one key.
  A row that moves to a page that was already read is missed until the next pull.
- Details inside a row become columns, such as `customer.city`. A list inside a row, such as the lines of an order, becomes a table of its own that
  carries the IDs of its row. With cleaning steps, only the rows themselves are loaded.
- At most 1,000 pages, and the limits of [one pull](#limits). Signing in with OAuth is not supported, and neither is asking with POST.

These ways were tested against a small server made for the tests. On 31 December 2026 a pull was also tried with a real API, the
public registry of RubyGems: 131 rows in several pages, and no new version when nothing had changed. The one of npm repeats its last
page after some thousand rows, and the pull stops and says so. Both went through the proxy of the test environment and need no key. No
real shop or CRM was tried.

Where no column is an ID, a column of names such as `csv-import` tells the rows apart, if there are at least 20, all different, and none
holds a space. It goes on doing so when a later pull has fewer rows. A column that is hidden from some people is never used. Without one, the file says that a row which changes becomes a new record. If a column does identify the rows, choose it as the
identity key of the type on the [Ontology page](DATAGRAM_MODELLING.md#choosing-the-key-later).

## Tally on the same computer

Only in the [program for a Windows office computer](DATAGRAM_ON_WINDOWS.md), or where `DATAGRAM_TALLY=true` is set on a computer that
runs Tally too. A DataGram on a server refuses it, and so does one in Docker, which cannot reach the Tally outside its container.

1. In TallyPrime, open the company. Under F1 (Help), *Settings*, *Advanced Configuration*, let it act as a *Server* or *Both*. The port is
   usually 9000. Tally's own pages [describe it](https://help.tallysolutions.com/xml-integration/).
2. In DataGram, add a source, choose *Tally on this computer* and press *Check*. It lists the companies that are open.
3. Choose the company, what to read and the first day, and check again to see some rows of the newest month that has any.

| What | One row is |
|---|---|
| Sales invoices | A sales voucher with its customer, amount, dates and references |
| Sales orders | A sales order, in the same way |
| Money received | A part of a receipt: one for each invoice that it pays, and one for what is left over |
| Ledgers | A ledger with its group, GSTIN, PAN, email, mobile and closing balance, and whether that is debit or credit |

- **It only reads.** DataGram sends requests to export, which are written in its code, and always to this computer. Nothing in Tally changes.
- **Kinds that the company named itself**, such as "GST Invoice" made from Sales, count as what they are made from.
- The customer of a receipt is whoever is credited in it, each with their own amount, and never the bank, also where Tally marks the bank as a party.
- Cancelled and optional vouchers are left out. A pull says how many others had no number or amount that could be read. Credit notes are not
  read, so an invoice shows its amount before them. A balance in another currency stays empty, and is not zero.
- Vouchers are asked for month by month, from the same first day each time, so that changes in old months come along. If Tally answers
  about other days than it was asked for, or the company is not open, the pull fails and the earlier data stays in use.
- Tally can be closed when a pull is due. The pull then fails, and the next one tries again. Other sources stop after 5 failures in a row, this one does not.

It follows what Tally's makers document and was tried with a stand-in that answers in those shapes, **not yet with a real TallyPrime**.
Compare the first pull with Tally's own sales register before you rely on it.

## Files in a folder of the computer

Nearly every accounting, billing or stock program can write its data to a CSV or Excel file. With the [program for
Windows](DATAGRAM_ON_WINDOWS.md), put such a file in the folder `DataGram files` in your own folder, such as
`C:\Users\asha\DataGram files`, or [choose the folder](DATAGRAM_ON_WINDOWS.md#load-files-from-a-folder) that the other program writes to.

1. Under "Scheduled pulls", add a source and choose *Files in a folder on this computer*. It lists the files that are there.
2. Choose one. If the next file will have another date or number in its name, take the name that is offered, such as `orders-*.csv`.
3. Say whether the newest file holds all rows, or each file only some. Then check, name the rows and save.

**Soon after a file comes** is the schedule at first: DataGram looks at the folder every few seconds, and loads a file once it has stayed
the same from one look to the next. Every hour, day or week works too.

- **The folder is chosen at the computer, not in the browser.** Whoever signs in can name only files inside it, and a link that leads out of it
  is not followed. Every owner of every workspace on that DataGram can read the whole folder, so keep only files in it that they may see.
- **It only reads.** Nothing in the folder is changed, moved or deleted.
- `*` stands for a part of one name, never for a folder. Capital letters make no difference. Hidden files, and those that Excel makes
  beside an open one, are passed over. CSV, JSON, Excel and Parquet files are read, also packed as `.gz`.
- A file that changes from one second to the next is still being written, and is tried again after 5 minutes. A program that stops for longer
  in the middle cannot be told from one that is done. Let it write under a name that begins with a dot, such as `.orders.csv`, and rename the
  file at the end.
- A folder that is not there, such as on a disk that is not plugged in, fails the
  pull and the earlier data stays. This source does not stop after 5 failures.
- An older copy that is put back under the name of the newest file is loaded. If the newest file is taken away, that alone loads nothing. A later pull, also the one when DataGram starts again, then reads the newest that
  is left. So leave the newest one there. When every file is read, the rows of a file that is taken away go too.
- At most 400 files are read together, and the [limits of one pull](#limits) hold for all of them.

On another computer or a server, set `DATAGRAM_FOLDER` to the folder. Do not set it where workspaces belong to different companies. Without it, this
source is not offered.

## Rows that another system sends

For a system that can call a web address, such as a shop, a form or your own program. Choose "Another system sends the
rows", name the table, and say which column is different for every row (or which two or three together). You get an address
and a token. The token is shown once.

```
curl https://your-datagram.example.com/api/dg/rows \
  -H "Authorization: Bearer dgin_..." \
  -H "Content-Type: application/json" \
  -d '{"rows": [{"order_id": "A1", "status": "open", "amount": 100}]}'
```

| Send | Does |
|---|---|
| `rows` | Adds these rows. One with the same key replaces the row before it, all of it: a column that is left out becomes empty |
| `remove` | Takes rows out, by key: `["A1"]`, or `[{"order": "A", "line": 2}]` when the key has several columns |
| `whole: true` | Says that `rows` is the entire table, so every other row leaves. There must be at least one row, and no `remove`. An empty list is refused, as it is more often a fault than a wish |

- **The answer** says how many rows were received, replaced and removed, how many there are now, and when they are loaded.
- **All or nothing.** If one row is wrong, nothing of the request is kept, and the answer (`422`) says which row it was.
- **Sending the same again does no harm.** A sender that got no answer can simply repeat the request.
- **The order counts.** If two requests change the same row, the later one wins. A sender should wait for one answer before
  it sends the next change to the same row.
- **Loading.** The first rows are loaded at once. In a table that changes now and then, later rows were in the graph
  after 4 to 9 seconds with 50 rows in the table, 5 to 19 with 5,000, and 10 to 30 with 20,000 (six changes each, 29 December,
  on a development machine with PostgreSQL). DataGram loads once a minute instead when the table was loaded 30 times in the last hour, or when
  the last pull failed or was held. A table that takes long to load waits ten times as long as that took, up to a minute. All
  that comes until then is loaded together. An owner can choose every hour, day or week instead.
- **A small change is a small load.** Only the rows that differ are written. With 5 changed rows in a table of 20,000, that
  took about 2 seconds and 34 kB of storage. It was 8 seconds and 15 MB before (29 December, on a development machine
  with PostgreSQL). Every load still reads the whole table, so a larger one takes longer.
- **Everything else on this page holds too**: cleaning, checks, holding back a bad load, CashFlow, and combined tables that
  follow.
- **Numbers** are kept as they were written, so `1.10` stays `1.10`. A cell holds one value, not a list or an object.
- **The token** can only send rows to this one table. It cannot read anything. It stops when an owner makes a new one, when
  the source is deleted, and when the person who made it is no longer an owner. It has no end date.
- **Old versions.** Only the ten newest versions keep their file. What older ones said is still in the history of the records.

One request has at most 10,000 rows and 5 MB, and one address may send 120 requests a minute unless the server is set up otherwise
(`429` says to wait). So put many rows in one request rather than one row in each. The table has the limits of one upload, and counts towards the workspace's
storage. This is not a stream processor: there are no windows over time and nothing happens between two loads.

## Cleaning the rows on the way in

Press **Cleaning** next to a source and add up to 20 steps. They run in order at every pull, before the rows are
loaded:

| Step | Does |
|---|---|
| Keep only rows where | Leaves out rows for which a [formula](DATAGRAM_FORMULAS.md) is not yes, such as `status = "open"` |
| Calculate a column | A new column, or new values for one that is there, such as `amount * 0.18` |
| Remove extra spaces | At the ends, and where there are several in a row |
| Replace values | Whole values, such as Bombay by Mumbai. Capitals do not matter |
| Fill empty cells, rename a column, leave out columns | What they say |
| Keep one row for each | The first row for each combination of the chosen columns |

**Try it** shows what each step does to the rows there are now, before anything is saved. For a database that is the
first 1,000 rows. Saving starts a pull of everything.

- What a column holds (numbers, dates, and in which order) is settled when you save. The same row therefore always
  gives the same result.
- When a cell cannot be read, the result of a formula is not known. **Keep only rows where** then leaves the row out,
  and **Calculate a column** leaves the new cell empty. Each pull says how many rows were left out and how many cells
  could not be read.
- New steps may take rows and columns away without a question. If the source itself lost a column or more than half its
  rows meanwhile, or CashFlow could use fewer than half the rows it used before, that pull is still
  [held](#a-bad-pull-does-not-replace-good-data).
- A column counts as numbers when nearly all its values are. For one that is not, write `number(amount)`.
- A formula can call a [function in code](DATAGRAM_CODE_FUNCTIONS.md#in-the-steps-and-checks-of-a-table). When its code changes, the
  next pull reads everything.
- `today()` is not allowed here, because rows loaded earlier would go out of date. Use it in a formula of the object
  type.
- If a step needs a column that is gone, the pull fails, says which step, and the earlier data stays.

## Reading only what changed

For a table in PostgreSQL, MySQL or MariaDB, an owner can choose two columns in the same window: one that changes when a row does, such as
`updated_at` or a number that goes up, and one that is different for every row. A pull then reads:

- the rows changed since the last pull, and a little before it (an hour for times, more for times without a zone, one
  day for dates, 1,000 for numbers), so that a row saved late is not missed
- the second column of every row, which shows the rows that were deleted, and those added with an old date

The changed rows are put into the last file, and the result is one whole file again. Lineage, checks and history work as
for any other pull. Everything is read again when a row was added with an old date, when the columns or steps change,
after a held pull is accepted, and once a week. The same goes for every pull while no row of a MySQL table has a real date in that column.

A row that changes while its date does not is only found by that weekly reading, or by a pull with `"everything": true`.

To join what a source brought in with other tables, or to work out totals, use a [combined table](DATAGRAM_COMBINED_TABLES.md).

## A bad pull does not replace good data

A pull is **held**, and the earlier data stays in use, when:

- the source returns no rows
- a column from the last pull is missing
- fewer than half the rows of the last pull come back
- one of your own [checks](DATAGRAM_CHECKS.md) is broken

An owner can then choose "Load it anyway", which covers that one pull. An empty result can never be
loaded. After five failures in a row the schedule stops until an owner starts it again.

## Keeping CashFlow up to date

Press **CashFlow** next to a source and say what its rows are: orders, deliveries, invoices or payments.
Columns with a familiar name are filled in. **Check** shows how many rows can be used, and why the others
cannot, before anything is saved. From then on, each good pull:

- replaces what the pull before it gave CashFlow, runs the checks and updates the graph
- says what changed, such as "1 new, 1 changed, 1 removed. Cases: 1 opened, 2 cleared"
- leaves out, and counts, a row that has no required value, or an amount or date that cannot be read.
  Nothing is loaded as zero

A pull is also held when CashFlow could use fewer than half the rows it used last time.

Good to know:

- Without a column for a unique row ID, an invoice is known by its number. The same number twice stays two
  records, so that the duplicate check can find it.
- A record imported by hand stays, unless it has the same type and ID. The same invoice imported by hand under
  another ID shows up as a possible duplicate. The window warns when CashFlow already has such records.
- Amounts and dates are read [as in an import by hand](CASHFLOW_INTELLIGENCE.md#dates-and-amounts): 03/04/2026 is
  3 April, unless another date shows that the month comes first.
- Stopping it keeps the records, or takes them out if you ask. Deleting the source keeps them.

## Safety

- A database is read in one read-only transaction, so all rows are from the same moment (in MySQL not those of an old MyISAM table). There is no place to type SQL. Use a view for a
  filter or a join, and a login that can only read.
- The server must be on the public internet and its TLS certificate must be valid. A provider that
  signs its own certificate needs its CA certificate pasted in. A database that offers no TLS is refused before the login is sent.
- Addresses are checked and pinned as for [webhooks](DATAGRAM_ACTIONS.md), also at every redirect. An
  access token is never sent on to another host. A mailbox is read over TLS only, on port 993. An SFTP server is known by the key that an owner confirmed. The secret key of a bucket is not sent at all: it signs each request,
  for one minute.
- Passwords and tokens are stored encrypted, and never shown again.
- Only owners can see or change sources. Each change and check is in the audit log.

## API

All paths start with `/api/dg/workspaces/{ws}`, and all need the owner role.

| Call | Does |
|---|---|
| `GET /sources` | Every source with its last ten pulls |
| `POST /sources/look` | Tries a connection: the tables, or the columns and five rows. Stores nothing |
| `POST /sources` | Adds one, and starts the first pull |
| `POST /sources/push` | Adds a table that another system sends rows to: `name`, `key` and `every`. Returns the token once |
| `POST /sources/{id}/token` | A new token for it. The old one stops at once |
| `PATCH /sources/{id}` | Changes the schedule: `hour`, `day`, `week` or `null`, and `arrival` where rows are sent |
| `POST /sources/{id}/pull` | Pulls now. `{"accept_changes": true}` loads a held pull, `{"everything": true}` reads all rows |
| `POST /sources/{id}/reading/preview` | What cleaning steps would do to the rows there are now. Changes nothing |
| `PUT /sources/{id}/reading` | Saves `steps`, `changed_by` and `key`, and pulls everything |
| `GET /sources/{id}/cashflow` | The columns and five rows of the last pull |
| `POST /sources/{id}/cashflow/preview` | How many rows CashFlow could use. Changes nothing |
| `PUT /sources/{id}/cashflow` | Uses the source in CashFlow, starting with the last pull |
| `DELETE /sources/{id}/cashflow` | Stops that. `?remove_records=true` also takes its records out |
| `DELETE /sources/{id}` | Stops it and deletes its password. What it loaded stays |

`POST /api/dg/rows` is not among them: it needs the token of the table, and no sign-in.

## Limits

- One pull has the limits of one upload (50,000 rows and 25 MB by default) and must finish in three
  minutes.
- The table must fit in those limits, also when only changes are read. The pull is one
  whole file, but only its changed rows are loaded (see [below](#a-newer-version-of-a-file)).
- A file on the web or in a bucket and a web API are always read whole.
- An older version of DataGram ignores cleaning steps. After going back to one, a pull is held or loads the rows as they are.
- Older versions stay in storage and count towards the workspace's quota.
- A pull runs only while DataGram is running. On a free host that sleeps, it runs after the next visit.
- To change an address or a password, delete the source and add it again with the same name.
- A private Google Sheet is not supported. That needs a Google service account.
- CashFlow takes at most 5,000 rows from one source. A larger pull fails with that message. Use a view, such as
  open invoices only.
- Reading a real Google Sheet has not been tested, because the test environment cannot reach Google.
  PostgreSQL, MariaDB 10.11 and MySQL 8.0 were tested over verified TLS against a local server, not at a provider.
- Mailboxes were tested over verified TLS against a stand-in and against a local Dovecot server, not at Gmail or another provider.
- SFTP was tested against a stand-in and against a local OpenSSH server, with a password and with keys, not at a bank or another provider.
- Buckets were tested against a local store that checks signatures (Versity S3 Gateway) and with the example that Amazon
  publishes for them, not at Amazon or another provider.

## A newer version of a file

This holds for a pull and for an upload that replaces a file. Rows that did not change are moved to the new version
instead of read again. They keep the day they were first read, and nothing is stored twice. The result is the same as
after reading everything, which the tests check.

Everything is read again when a row could mean something else: other columns, a column that is now read as another kind,
another mapping, rows with a first and last day, no column with a different value in every row, or more than half of the rows
changed. A row is also read again when it takes part in a disagreement.

Reading a file again by hand reads all of it, so its values then count as known from that day on. Deleting the newest
version also removes the values its unchanged rows had from earlier versions.

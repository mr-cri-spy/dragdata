# DataGram architecture

DataGram turns a pile of business files into one connected, explainable knowledge graph. It has a
generic **core** (ingest, discover, resolve, persist, explain) and **domain packs** that add
industry knowledge on top. The IRS tax model is the first pack.

```
 Browser (React + TS, /app/)            FastAPI process (dragdata.api:app)                    Managed services
 ─────────────────────────              ─────────────────────────────────────────            ────────────────
 drop N files ──1 init──────────────▶  /api/dg/workspaces/{ws}/uploads  (validate, quota) ─▶ Postgres: file_assets
              ◀─ presigned PUT URLs ─
 PUT bytes ─────────────2─────────────────────────────────────────────────────────────────▶ S3-compatible bucket
 finalize ──────────────3──────────▶  /files/{id}/finalize: read back, verify size+SHA-256 ─▶ ingestion_jobs (QUEUED)
 live status ◀── SSE ──4──────────── /events/stream (job_events, 0.75 s poll)
                                      Worker thread (or `python -m dragdata.datagram.worker`)
                                        claim job with a lease (conditional UPDATE, 90 s)
                                        heartbeat ─ recover expired leases ─ max 3 attempts
                                        EXTRACTING (→ HELD, if a check stops it) → PROFILING → SCHEMA_DISCOVERY → MAPPING
                                        → ENTITY_RESOLUTION → GRAPH_UPDATING → VALIDATING
                                        → COMPLETED | NEEDS_REVIEW | PARTIALLY_COMPLETED | FAILED
 graph, search, ask, lineage ◀──────  graphops / ai (deterministic) ◀─────────────────────── Postgres
 Pip companion ◀────────────────────  assistant: guide mode, or Claude (opt-in, server-side key)
```

## Modules (`src/dragdata/datagram/`)

| Module | Responsibility |
|---|---|
| `config.py` | All settings from environment variables; no secrets in code |
| `db.py` | SQLAlchemy Core schema (25 tables), `migrate()` = `create_all` + `dg_schema_migrations` version row; Postgres (psycopg3) or SQLite |
| `storage.py` | `S3ObjectStore`: hand-written SigV4 query presigning, checked against AWS's published test vector. `LocalObjectStore`: HMAC-signed tokens, for development and tests |
| `extract/` | Format detection, a zip-bomb guard, and extractors for CSV, XLSX, XLS, JSON, JSONL, PDF, DOCX, TXT, MD and Parquet. Each produces `Table`s with row locations and/or document `Block`s with page and paragraph locations |
| `profiling.py` | Column profiles: inferred kind, null rate, uniqueness, semantic tags (identifier, monetary, temporal, categorical), normalisation |
| `discovery.py` | `plan_table`: concept and type name, key and title columns, and per-column mapping (key, property, link, linked property, ignored), each **with a written rationale** |
| `pipeline.py` | Runs one file through every stage inside one graph transaction. Handles cancellation checks, reprocess clean-up, replaced files (rows and links that the newer version no longer has are retired, and return if they reappear), document mention linking, recompute, and duplicate suggestions |
| `worker.py` | Durable DB-backed job runner: leases, heartbeat thread, recovery, retries, one active job per workspace |
| `graphops.py` | Graph view (≤600 nodes by degree, as-of filter), neighbours, shortest path (NetworkX), stats, object detail, lineage, reversible merge/undo, export (JSON, GraphML) |
| `ai.py` | Deterministic natural-language "ask" (paths, counts, conflicts, neighbourhoods). An optional external summary is opt-in per workspace |
| `assistant.py` | Pip: guide tips built from workspace state, and an optional Claude chat with an encrypted per-workspace key |
| `domain_packs.py` | The IRS tax pack, which imports the 2025 snapshot with provenance. It is idempotent |
| `auth.py` | scrypt passwords, sessions stored by SHA-256 digest, login throttle, CSRF header, roles |
| `api.py` / `mount.py` | 68 routes under `/api/dg`; SPA at `/app/` with its own CSP; worker lifecycle |
| `samples.py` | Deterministic synthetic sample packs (generated, not committed) |

## Identity and resolution model

- **Stable IDs** are SHA-256 prefixes of workspace, type and normalised key: `ot_` object types, `obj_` objects, `lt_` link types, `lnk_` links. Reprocessing the same file therefore never creates duplicates.
- **Rows without a key**, such as order lines, are known by what they say. Two identical rows of one table are two objects, so totals agree with the spreadsheet. The same row in another table or file is the same object, so a second export of the same data does not count twice. The dataset's Quality tab names both cases. A file loaded before this rule has to be processed again for its identical rows to count.
- **The same columns are read the same way.** In a small file, a column such as `order_id` can be unique by chance. If it repeats in an earlier table with the same columns and the same kind of name, it is not taken as the key, unless it matches the table's name. If the earlier table was the small one, the new table's Quality tab names it, and reprocessing it puts it right. A month in a file name does not make a new type: `order_lines_feb` holds lines.
- **Every register numbers its own papers.** `Vch No.`, `Ref. No.` or `Document No` do not say what they number, and sale 12 and receipt 12 are
  two things. So the name of the file gives the type: `Sales Register` holds sales and `Receipts` holds receipts. Where such a number
  repeats, as in a list of items sold, the rows are the lines of that sale and link to it. A workspace that already has a type for these
  numbers, such as `Vch`, goes on using it. To have the registers apart there, load the files into a new workspace. Numbers that start
  from 1 again each year are not told apart: the second sale 12 updates the first, and where they differ the review queue asks.
- **What happens to somebody is a record of its own.** In a dated table of leave, payments, visits, orders and the like, the employee or
  the customer can be there only once by chance. Neither its name nor its number is taken as the key, or the leave of November would
  replace that of October. A type that is already identified that way stays so.
- **S.No identifies nothing.** A column such as `S.No`, `Sr. No.` or `Sl No` with whole numbers counts the rows of its file. It stays in the
  table, but is no key and no property. `Serial No` and `Line No` are read that way only if they run from 1 without a gap, as they can also be
  numbers of machines or parts.
- **Numbers and dates as businesses write them.** `1,25,000`, `125,000`, `Rs. 500`, `500 INR`, `3 lakh`, `1.5 crore`, `(500)` and `500-` are numbers (`5 Cr` is not, as it can be a credit). In a column where every number has the mark, `12%` is read as 0.12, as in Excel. In a column with `Dr` marks, a `Dr` is above zero and a `Cr` below it, so a total is the balance. The Quality tab says so. Otherwise such values stay text: `18%` next to `18` is not settled, and `5 Cr` without any `Dr` may mean five crore. One date with a number above 12 settles whether the day or the month comes first for its whole column. If nothing settles it, the day is read first and the Quality tab says so. A code with zeros in front, such as `007`, stays text. Values in a number column that are not numbers are counted on the Quality tab, without showing them. A property first read as text becomes a number or a date once no table in use has it as text. Files loaded before this have to be processed again.
- **Mobile numbers, bank accounts and PIN codes stay as they are written.** In a column with such a name, digits are a text and not a number, so
  9876543210 is not shown as 9,876,543,210 and nobody is offered its total. At least four in five values need as many digits as such a code has, as
  a column `Mobile` can also hold the sales of mobiles. Where a property has held such codes as numbers so far, it goes on doing so, and
  where it holds them as texts, shorter ones later are texts too. Otherwise one type would hold both.
- **Rows with totals are left out** of CSV and Excel tables, and of tables in Word and Markdown files. Otherwise every amount would count twice. Such a row starts with a word such as `Total`, `Grand Total` or `Sub-total`, or with an empty first cell, and holds only numbers besides. Without the word, all its numbers have to be the sums of the rows above. The Quality tab names each row, and says so if a last total does not match the rows. Title lines above a CSV header are skipped, and a row's line number is its line in the file, also after blank lines and values that run over several lines.
- **Tables in PDF files** are read as rows when they are drawn with lines, as in many invoices and statements. A table that goes on over several pages is one table, whether or not its names are repeated. A row cut in two by the end of a page is one row. Boxes around an address, forms and drawings are not tables. On a page without such a table, values that are lined up under their names are read as rows too, as in many bank statements. For that, each value has to stand under one name, and a column has to hold only numbers or only dates. If the columns are too close to tell apart, only the text is kept and a warning names the page. A scanned page is not read as rows. At most a minute is spent on the tables of one file, and the warnings say where it stopped. Each row keeps its page. PDF files loaded before this have to be processed again. The reader is `extract/pdf_grids.py` on top of pdfminer.six (MIT), which needs no image library.
- **Exports of office programs and banks.** An address, and lines such as "Account No :, 1234", above the column names are left out. So are lines
  of stars. A heading in two lines, such as Opening and Closing with Qty and Value under each, gives Opening Qty, Opening Value and so on. Earnings over Basic and HRA
  in a salary sheet gives Earnings Basic, and Invoice Details over Invoice number in a GSTR-2B gives Invoice number. Lines of a few words below a
  last total, such as "Prepared by", are left out. Below a
  list that starts every row with a date, a remark and what follows it is left out, and so is a line with the closing balance. The notes of the table say
  each of these. A column named in another script, such as दर, keeps its name; in SQL it is written in double quotes. Tried with made-up files in these
  shapes, not yet with exports of a real company.
- **Sheets for one month.** A line above the list such as "Salary Sheet for the month of October 2026" becomes a column Month, unless the
  rows have a date of their own. In a list that is for one month, a code that is unique does not identify a row, as it comes again next month.
  So each salary is a record of its own that is linked to the employee, November's sheet adds to October's, and totals by month and by
  employee work. A list of the employees themselves keeps its key. A sheet "as on" a day, such as stock or dues, takes the place of the
  [earlier day](DATAGRAM_VALID_TIME.md#lists-for-one-day). Limits: a corrected sheet has to replace the earlier one under the same file name, or both count, and the Quality tab
  says that another file has the same rows for the month with other numbers; and a sheet that was loaded before this
  has to be processed again.
- **A column for each month.** A sheet with Customer, Apr-26, May-26, Jun-26 and Total is read as a list with a row for each customer and month, so
  totals by month or for one quarter work. Two columns in each month, such as Qty and Value, stay two columns. Names without a year
  are read if a title or the name of the file gives the financial year, such as 2026-27, which starts in April. A column that adds the months up is left out. Empty
  cells make no row, as unknown is not zero, and a row without a number in any month is left out with a note. Each row says which column it came from. The sheet stays as it is if it has fewer than three
  months, if a month holds anything but numbers, or if there is another number, such as an opening balance, that would count once for each month.
  A sheet that was loaded before this has to be processed again. Tables in PDF and Word files are not read this way.
  A table that was [combined](DATAGRAM_COMBINED_TABLES.md) here keeps its columns, and so does what the steps and checks of a source see. The new columns are new properties:
  if the column of a month was hidden from some people, hide the new ones too after processing a file again.
- **One name.** `Employee Name` in a salary sheet and in the list of employees is one property, called as in the file that came first. A type
  that already has both keeps both.
- **Merged cells** in Excel sheets and Word tables. The words of a cell merged over several rows stand for each of them. A number stands only for the first, or it would count twice. A cell merged over several columns belongs to the first.
- **Excel sheets.** Formulas are not run: the results saved in the file are used, and the Quality tab says how many formulas have none. Years can be column names, also under a title. A sheet called Read me, Instructions, Cover, Help or similar is left out if the file has another one, and the notes say so.
- **Assertions, not overwrites.** Every value comes from a `source_assertions` row that points at its file, dataset, row or page. An object's properties are recomputed from active assertions. The latest value wins, and when sources disagree the object gets a `conflicts` entry and a review task. A load works out only the objects for which it says something new: one that already shows all that the file says stays as it is, and a new one that only one row speaks about is written with its values at once.
- **Cross-file links.** A column that holds another type's key becomes a link (`Order.customer_id → Customer`). If the target does not exist yet, a **stub** is created and filled in when its file arrives (incremental updates).
- **Linked properties.** Columns such as `account_name` next to `account_id` are attributed to the linked object, not the row's own object.
- **Fuzzy duplicates** are found with difflib on normalised titles (threshold 0.86, blocked by first three characters, distinctive titles only). They are **always** sent to review and never auto-merged. Merges store an undo payload and are fully reversible.
- **Documents** become `Document` objects. Mentions of known keys or multi-word titles become evidence-backed links, including retroactively when the mentioned object arrives later.

## Persistence

Everything durable is in Postgres: users, sessions, workspaces, batches, files, jobs, events, datasets and schema versions, the ontology and its versions, objects and object versions, links, records, assertions, document blocks, reviews, merges and audit. File bytes are in object storage. Nothing permanent is written to the container's filesystem, so a free-tier restart or redeploy loses nothing.

## Deployment shape (staging)

There is one free Render web service (Docker, Singapore) running the API, the SPA and the embedded worker. It uses Neon free Postgres plus Neon object storage in `aws-ap-southeast-1`. Browser uploads go straight to object storage through presigned URLs, so large files never pass through the API's request body. See `DATAGRAM_DEPLOYMENT_GUIDE.md`.

## Platform path

Every capability is an API first. The same core can back a dedicated worker service, a queue (Redis/Upstash), connectors (databases, Drive), more domain packs (banking, insurance, healthcare), and an SDK. Those are listed in `DATAGRAM_PRODUCTION_GAPS.md` rather than claimed.

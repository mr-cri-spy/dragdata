# DataGram vs Palantir Foundry: scorecard

As of 24 December 2026, against `main` with pull requests #126 to #175. DataGram's column comes from
reading and running the code, not from the roadmap. Foundry's column comes from Palantir's public
pages: nobody on this project has used a Foundry tenant, so nothing here is a hands-on comparison.
"Not documented" means the pages listed at the end do not mention it. It does not prove that Foundry
lacks it.

[DataGram vs the open-source tools](DATAGRAM_VS_OPEN_SOURCE.md) asks the same question about open source.

This replaces the score of 22 December and narrows and partly corrects
`DATAGRAM_VS_FABRIC_IQ_FOUNDRY.md` (18 December). It also corrects two things the earlier score said
about Foundry: Palantir does sell entity resolution, and it now has a beta that shows a dataset as it
was at an earlier version.

## Verdict

**DataGram is not more powerful than Palantir Foundry overall.** Of twelve areas, it matches seven: two
in a different way from Foundry, and five (object and link types, interfaces and shared properties, action types, and metrics, since
27 and 28 December, and entity resolution, since 31 December) in their main functions. It partly covers the other five. No area is absent any more. On 22
December it matched one, and actions, rules and metrics were missing.

**Where DataGram does something the Foundry pages read do not show:**

- Every value leads back to its file, row, column and transform, and shows which sources disagree. A joined or
  totalled row also leads back to the rows it was made from, and the first 100 are shown.
- One object's values can be read on two clocks: what was true on a day, and what was known on a day.
- Files become a typed graph with no prompt and no model call. The same file gives the same result,
  and each mapping has a written reason.
- Named metrics list the objects they used and what they left out.
- Indian receivables work out of the box: TDS, bank statements, and checks on Tally exports.
- It is free to run on one small server.

**Where Foundry is clearly ahead, and more work on free hosting will not change it soon:**

- Scale: billions of objects, against a million here, in files of about 100,000 rows.
- Pipelines: code with libraries, branches, streaming, and tables of more than 150,000 rows.
- Building any kind of application (DataGram builds one common kind, and has a library for programs on a server),
  and it runs functions with libraries itself (here they run on a server that the owner looks after).
- Security: markings on folders and projects and on the fact that something exists, and a justification asked at more than 60 kinds of interaction. Labels here cover properties, files, folders with their files, dashboards, types and metrics, and whole kinds of records, and can ask for a reason before they open.
- Branches: a [draft](DATAGRAM_DRAFTS.md) here holds changes to definitions, functions, dashboards, actions, automatic requests and combined tables,
  and shows which rows of a table would differ. Several people can work in one. A Foundry branch also keeps the data that its pipelines made, so everything after them can be tried on it.
- Agents: building, testing and running them inside the platform.
- Years of use by large customers. DataGram has not yet been run on a customer's data.

**Not tried yet:** a real company directory, a real Google Sheet, a real bank statement, and a real
app signing in through OAuth. Each is tested only against files or servers made for the tests.

## Scorecard

| # | Area | DataGram on main | Foundry | Verdict |
|---|---|---|---|---|
| 1 | Object and link types | Types, properties, keys and links are discovered from files, or [written down by hand](DATAGRAM_MODELLING.md) before there is one, and later files then follow what was written. Links that only the values show, such as a bill number that two files name differently or a GSTIN that is not the key of the party, are [suggested](DATAGRAM_MODELLING.md#links-hidden-in-the-values) for a person to accept. A property can hold [several values](DATAGRAM_MODELLING.md#properties-that-hold-a-list) or [a place](DATAGRAM_MODELLING.md#properties-that-hold-a-place), found by distance and shown on a map in Explore, [an area or a line](DATAGRAM_MODELLING.md#properties-that-hold-an-area-or-a-line), found by what is inside it or touches it, or [an attached file](DATAGRAM_MODELLING.md#properties-that-hold-a-file), kept in private storage and opened only through its record, with its words found by search and a photo shown on the page of the record. Places and files can be several in one property. A link can be limited to one record at either end, and the records that break it are listed ([details](DATAGRAM_LINK_LIMITS.md)). A link can [carry details](DATAGRAM_DETAILED_LINKS.md), such as how many and when, which are read from the records in between. A property can be renamed, and everything that uses it follows ([details](DATAGRAM_RENAMES.md)). A property can be [calculated from others](DATAGRAM_FORMULAS.md) with a formula, or added up over linked records. It can also be [a line of values over time](DATAGRAM_FORMULAS.md#values-over-time), read from linked records and drawn on the page of the record, and a rule can use its latest value. [Properties that belong together](DATAGRAM_MODELLING.md#properties-that-belong-together), such as a street and a city, are shown and changed as one, and never mixed from sources that disagree. A property can also hold [a list of groups of fields](DATAGRAM_MODELLING.md#properties-that-hold-a-list-of-groups), such as contacts with a name and a role, and conditions on them are about one and the same group. The gaps are [below](#notes-on-the-closer-calls) | One-to-one to many-to-many links, object-backed links, up to 2,000 properties per type. [Kinds](https://www.palantir.com/docs/foundry/object-link-types/base-types/) also for shapes, media, vectors, encrypted text and time series. [Structs](https://www.palantir.com/docs/foundry/object-link-types/structs-overview/) hold groups of fields, also as a list, where each condition can be met by another group | **Matching** in the main functions, with the gaps [below](#notes-on-the-closer-calls) |
| 2 | Interfaces, shared properties | Editors map several types onto one interface, such as `Party` over customers and suppliers. Search, questions, metrics, MCP and the OWL export read it, and an action can change every type it covers ([details](DATAGRAM_INTERFACES.md)). An interface can extend others, and name a link that its types share, so one metric or action, a step in Explore or a program follows it on all of them. It can say where the link must lead, that a record may have only one, and whether every type needs it. An action on it can also create a record of a chosen type, remove a shared link and delete a record. A [shared property](DATAGRAM_SHARED_PROPERTIES.md) gives several types one name, one meaning, one [way to show its values](DATAGRAM_VALUE_FORMATS.md) and one answer to who may see it, changed in one place | Both, and actions can target interfaces. A shared property also carries a value format and how prominent it is | **Matching** in the main functions, with the gaps [below](#notes-on-the-closer-calls) |
| 3 | Action types, write-back | Owners define actions with typed inputs, checks, a role and optional approval. The [form adapts](DATAGRAM_ACTIONS.md#a-form-that-adapts): inputs start with a value, are asked for only when they matter, and offer only the records that fit. One can take [several values, records or files](DATAGRAM_ACTIONS.md#several-values-and-files). A check can have [alternatives](DATAGRAM_ACTIONS.md#checks-with-alternatives), compare two inputs, and be about who asks. Every run is recorded and can be undone. Signed webhooks tell other systems. A rule can ask for an action by itself, and a person approves it ([details](DATAGRAM_AUTOMATIONS.md)). An action changes one object, its links and the [records one or two links away](DATAGRAM_ACTIONS.md#changing-linked-records), and can create a record, [linked](DATAGRAM_ACTIONS.md#creating-a-record) or [on its own](DATAGRAM_ACTIONS.md#creating-a-record-on-its-own), or [change the one that is there](DATAGRAM_ACTIONS.md#creating-or-changing-whichever-fits), [remove a link and delete a record](DATAGRAM_ACTIONS.md#removing-a-link-or-deleting-a-record), which files loaded later respect. It can take values from a record the person chooses, work out others with a [formula](DATAGRAM_ACTIONS.md#values-from-a-formula), and [tells people](DATAGRAM_ACTIONS.md#telling-people) in the app, also whoever a property names, and by an email that says something waits, where a mail server is set. It follows at most two links. One that fills in properties or deletes can run on up to [200 explored objects](DATAGRAM_ACTIONS.md#one-action-on-many-objects), with one approval and one undo | Typed parameters, rules, submission criteria, notifications, webhooks | **Matching** in the main functions, with the gaps [below](#notes-on-the-closer-calls) |
| 4 | Functions and rules | People define rules as conditions on properties, dates and link counts, and write [formulas](DATAGRAM_FORMULAS.md) over the values of one object and of the records linked to it, up to two links away. People and agents can ask with [read-only SQL](DATAGRAM_SQL.md) over the objects and links, and save a query with inputs for the team, dashboards, agents and other programs. Simple [questions about numbers](DATAGRAM_SEARCH.md#questions-about-numbers) in plain English, also by a value of a linked record, are worked out without a model, or the word that was not understood is named. A saved query can also work out a value [inside an action](DATAGRAM_ACTIONS.md#values-that-a-saved-query-works-out), to refuse it or to write it, and so can a [formula](DATAGRAM_ACTIONS.md#values-from-a-formula). It can list the objects that [a rule or metric is about](DATAGRAM_METRICS_AND_RULES.md#objects-that-a-saved-query-lists), for today only. Owners write [functions in a small part of Python](DATAGRAM_CODE_FUNCTIONS.md), saved with examples and kept by version, which formulas and other functions call. They work on the values they are handed, also on a list with a value of each linked record. An action can let one decide [what each linked record gets](DATAGRAM_ACTIONS.md#a-value-of-its-own-for-each-linked-record), such as a payment spread over the oldest invoices. One can also [decide everything that an action changes](DATAGRAM_CODE_FUNCTIONS.md#a-function-that-decides-everything-an-action-changes): it reads, searches and follows records and says which to change, create, link or delete, and a person sees the list first. Or it reads them and gives the action one value. People and agents can also [ask one](DATAGRAM_CODE_FUNCTIONS.md#asking-a-function) for a value or a list of records, and see which records it looked at, and a [dashboard](DATAGRAM_DASHBOARDS.md) can show its answer about the record someone chose. A metric or rule can be about [the records that one lists](DATAGRAM_METRICS_AND_RULES.md#objects-that-a-function-lists), up to 1,000 and for today only. A formula can [hand its record to one](DATAGRAM_CODE_FUNCTIONS.md#a-formula-that-hands-over-its-record), so what it finds out from other records is a property like any other. One can also [ask another system](DATAGRAM_CODE_FUNCTIONS.md#asking-another-system) that an owner added, such as a rate or a register, and use the answer (tried with the live registries of PyPI and RubyGems, neither of which needs a key), or [ask a model](DATAGRAM_CODE_FUNCTIONS.md#asking-a-model) about a text, with an answer in a fixed form, if an owner allows it (tested with a stand-in, not yet with a real key). An owner who does not write code puts the same functions together [from steps in a form](DATAGRAM_CODE_FUNCTIONS.md#a-function-from-steps-without-code) and sees what each step gives before saving. The model can [look up records by itself](DATAGRAM_CODE_FUNCTIONS.md#records-that-the-model-looks-up-by-itself), of the types and properties that the owner names, and [use functions of the workspace](DATAGRAM_CODE_FUNCTIONS.md#functions-that-the-model-calls-by-itself) to calculate, and each step is shown. In a function that decides changes it can also [ask for the changes of functions that the owner names](DATAGRAM_CODE_FUNCTIONS.md#changes-that-the-model-asks-for), and they only join the list that a person sees before the action runs (tested with a stand-in, not yet with a real key). Owners keep [cases that such a function has to get right](DATAGRAM_CODE_FUNCTIONS.md#cases-that-a-function-has-to-get-right) and see how many each version does, a small part of what AIP Evals can do. The model cannot run an action with that action's own checks by itself, as it can in AIP Logic. A function that needs a library, such as a trained model, runs [on a server of the owner's own](DATAGRAM_CODE_FUNCTIONS.md#functions-with-libraries-on-your-own-server), next to one file from DataGram, and is then asked like the others (tried with a scikit-learn model on one computer, not yet over the internet). DataGram does not run that code itself, as Foundry does, and formulas, metrics and rules cannot use it. Owners switch the seven CashFlow checks on or off and set their limits and ranking, with saved versions and a preview. How each check reads the records, and the tax calculations, are still Python in the repository | TypeScript and Python functions, Ontology SQL functions, no-code AIP Logic | **Partial** |
| 5 | Metrics | Named counts, sums, averages, [medians and percentiles](DATAGRAM_METRICS_AND_RULES.md#the-middle-value-and-percentiles), and splits over one object type or interface. A date is split [per hour, day, week, month, quarter or financial year](DATAGRAM_METRICS_AND_RULES.md#per-month-and-split-by-two-things), a number [in bands](DATAGRAM_METRICS_AND_RULES.md#in-bands-of-a-number) such as 30 to 60 days overdue or in steps of one width, both by [a value of a linked record](DATAGRAM_METRICS_AND_RULES.md#split-by-a-value-of-a-linked-record), and each group can be split again. The result can be [a date](DATAGRAM_METRICS_AND_RULES.md#a-date-as-the-result). Each lists the objects it used and what it left out. Each also has a value for any past day, with a chart. The app, `ask` and MCP share them. A metric can add, take away and be divided by others, with every part shown. It can multiply two properties on each object, such as quantity times price. A metric over one object type can also use a formula, such as what each customer owes over all their invoices. It has no groups per minute or per stretch of some days, shows 50 groups at a time, and is worked out anew each time, which takes about 3 seconds for a million objects | Computed through [functions](https://www.palantir.com/docs/foundry/functions/api-object-sets/) and Workshop, over up to 10,000 groups, with [ranges and approximate percentiles](https://www.palantir.com/docs/foundry/api/ontology-resources/objects/aggregate). A separate governed metric layer is not documented in the pages read | **Matching in the main functions** |
| 6 | Time | Core keeps past versions of each object by the time DataGram learned them, and metrics can be read at any past day. Files that date their rows, and lists "as on" a day such as stock or dues, also give what was true on any day, for values and links ([details](DATAGRAM_VALID_TIME.md)). Both can be combined for the values of one object, as in "what did we believe in May about March?", and in the tax pack | Edit history covers user edits only. [Time Travel](https://www.palantir.com/docs/foundry/dataset-preview/time-travel/), a beta, shows a dataset at an earlier version, compares versions and finds when a value changed. Valid time, and the past state of an object, are not documented in the pages read | **Matching**, on a different axis |
| 7 | Lineage and provenance | Every value leads to a file, a row or page, a source column and a transform. The other way round, DataGram shows what a file, type or property feeds, and what deleting a file, or uploading a new one, would change ([details](DATAGRAM_IMPACT.md)). One map shows files, combined tables, types, metrics, dashboards and actions, and what is out of date | Dataset, code and workflow lineage across the platform. Value-to-source-row tracing is not documented | **Matching**, on a different axis |
| 8 | Entity resolution | Exact keys, plus suggestions from names and shared values, with reasons, that a person approves. An owner can [merge all pairs that are nearly certain at once](DATAGRAM_DUPLICATES.md#merging-many-at-once) and take it all back. Merges can be undone. Owners say which properties count or tell two things apart, and DataGram can [learn from the decisions](DATAGRAM_DUPLICATES.md#learning-from-decisions) of people, checked on ones it has not seen. Names in nine Indian scripts are matched with Latin ones. An owner's own rule, or a model trained elsewhere and written as a function, can [judge each pair](DATAGRAM_DUPLICATES.md#a-function-of-your-own). Large types are compared in the background, at most every ten minutes. Measured on labelled pairs: 0.93 to 1.00 precision and 0.87 to 1.00 recall in lists of up to 5,000 records, and 0.97 and 0.72 in a made-up one of three million, compared in 12 minutes ([details](DATAGRAM_DUPLICATES.md)). Not yet measured on customer data | Palantir sells [entity resolution](https://www.palantir.com/foundry-entity-resolution/): continuous matching of millions of records with hashing, trained models, fuzzy matching and review by people. No accuracy figures on that page | **Matching in the main functions** ([notes](#notes-on-the-closer-calls)) |
| 9 | Access control, governance | Three roles per workspace (viewer, editor, owner), separate read and propose scopes for agents, and an audit log. A workspace can ask that an owner approves each [change to a definition](DATAGRAM_REVIEWED_CHANGES.md), after seeing which numbers it changes. Several changes, also to functions in code, dashboards, actions, automatic requests and combined tables, can be prepared together, also by several people, in a [draft](DATAGRAM_DRAFTS.md), seen in place, and made or approved in one go. Owners can limit a property to editors or owners, and agents never see it ([details](DATAGRAM_PROPERTY_VISIBILITY.md)), and can show a member, or a group of members, only some objects, such as one region's customers ([details](DATAGRAM_ROW_LIMITS.md)). A limited member reads lists, object pages, Explore, the graph, chosen metrics, and [dashboards an owner opened to them](DATAGRAM_DASHBOARDS.md#for-people-who-see-only-some-records), all over their own objects only. [Security labels](DATAGRAM_LABELS.md) such as "Payroll" show a value only to the people who hold them, and cover salaries, bank accounts or Aadhaar numbers in new files by themselves where the column's name or values tell, which owners should check. People can [sign in with a company account](DATAGRAM_COMPANY_SIGN_IN.md), whose groups give the role, the limit and the labels (not yet tried with a real directory). A label that [somebody looks after](DATAGRAM_LABELS.md#keeping-owners-out) keeps out owners too, and only that person gives it. A label can also [cover a whole file](DATAGRAM_LABELS.md#whole-files), with its text and every property it fills, or [a folder](DATAGRAM_LABELS.md#whole-folders) with every file that is or comes in it, and can [ask for a reason](DATAGRAM_LABELS.md#asking-for-a-reason) that opens it for some hours. People can choose [a kind of work](DATAGRAM_LABELS.md#kinds-of-work), or have to, during which only some of their labels stay open. On a [whole kind of record or a whole workspace](DATAGRAM_LABELS.md#whole-kinds-of-records) it hides the names too, but whoever does not hold it can then only read the rest. [A folder can have a team](DATAGRAM_LABELS.md#the-team-of-a-folder) that alone, or with the editors, changes the files, dashboards, object types and metrics in it, and asks an owner for a change to an action there. A label on it hides those dashboards, metrics and actions and closes those types. Links, interfaces and functions belong to no folder, and a team gives nobody a look at more. None of this was tried by a real company yet | Row, column and cell security, markings, [scoped sessions](https://www.palantir.com/docs/foundry/administration/configure-scoped-sessions/), roles, reviewed branches, [checkpoints](https://www.palantir.com/docs/foundry/checkpoints/overview/) that ask for a justification | **Partial** |
| 10 | Pipelines, orchestration | Uploaded files, and scheduled pulls from PostgreSQL, MySQL or MariaDB, a file on the web, a shared Google Sheet ([details](DATAGRAM_SOURCES.md)), the [newest file of a storage bucket](DATAGRAM_SOURCES.md#the-newest-file-of-a-bucket), or [every file](DATAGRAM_SOURCES.md#every-file-of-a-bucket), such as Amazon S3 (tried with a local store only), or [a file that comes by email](DATAGRAM_SOURCES.md#a-file-that-comes-by-email) (tried with a local mail server only), or [a file on an SFTP server](DATAGRAM_SOURCES.md#a-file-on-an-sftp-server) (tried with a local OpenSSH only), or [any web API that lists rows as JSON](DATAGRAM_SOURCES.md#rows-from-a-web-api), page by page and without code (tried with the live registry of RubyGems, 131 rows in several pages and without a key, not yet with a shop or CRM), or [Tally on the same computer](DATAGRAM_SOURCES.md#tally-on-the-same-computer) (tried with a stand-in only, not with a real TallyPrime), or [files in a folder of the computer](DATAGRAM_SOURCES.md#files-in-a-folder-of-the-computer), loaded soon after they arrive. Another system can also [send its rows](DATAGRAM_SOURCES.md#rows-that-another-system-sends), which are loaded within seconds while the table changes now and then, and once a minute when it changes all the time. A pull that looks wrong is held. A pull can also keep the CashFlow page up to date. An owner can add cleaning steps without code, and read only the rows that changed. [Combined tables](DATAGRAM_COMBINED_TABLES.md) join (also on [nearly the same name](DATAGRAM_COMBINED_TABLES.md#names-that-are-nearly-the-same)), stack and total tables from any source without code, follow their inputs, and lead each result row back to its source rows (the first 100 are shown). A changed table can be [prepared in a draft](DATAGRAM_DRAFTS.md#combined-tables-in-a-draft), which shows the rows that come and go, also in the tables that read it, before anything is loaded. Owners can set [checks](DATAGRAM_CHECKS.md) on pulls, combined tables and uploaded files, and a broken one stops the load, keeps the earlier rows and tells them. Steps and checks can call a [function in code](DATAGRAM_CODE_FUNCTIONS.md#in-the-steps-and-checks-of-a-table) that works on one row, and rows are made again when its code changes. A step of a combined table can be [code over whole tables](DATAGRAM_COMBINED_TABLES.md#a-step-in-code), in a small part of Python without libraries, where every row says which rows it is made from. A draft holds how tables are made, but not their data as a Foundry branch does, and there is no stream processing: rows that are sent are loaded in small batches, not one by one | Batch, incremental and streaming pipelines, with checks that can stop a build, and [more than 150 kinds of source](https://community.palantir.com/t/over-150-new-sources-are-now-available-in-data-connection/507) | **Partial**, and narrower |
| 11 | Agent interfaces | MCP server with sixteen tools, among them SQL over the objects and the functions that owners wrote, run locally or over HTTPS with a scoped token that expires or an OAuth sign-in ([tried with real clients](DATAGRAM_SEMANTIC_EXPORTS_AND_MCP.md) on one machine, not yet over a public address). Agents can fill in an action or propose a change. A person must approve before it is applied. [Checked questions](DATAGRAM_CHECKED_QUESTIONS.md) show which answers a change would break, can be asked on a schedule or after new data, and tell the owners when one breaks. They test the answer worked out from the graph, not a model's wording. Developers get a [library in Python, TypeScript or Java](DATAGRAM_LIBRARY.md) with a class for each type and interface of the workspace, to read, follow links (also those that the types of an interface share), read a list of up to 100,000 records [as it was at one moment](DATAGRAM_LIBRARY.md#a-long-list-as-it-was-at-one-moment), join sets, [work a value out for one question](DATAGRAM_LIBRARY.md#a-value-for-one-question), add up, ask functions and ask for actions, with a token that can be [for chosen types, actions, functions and metrics only](DATAGRAM_LIBRARY.md#a-token-for-chosen-parts). A [web page of your own](DATAGRAM_LIBRARY.md#a-web-page-where-people-sign-in) can use it too: members sign in, and it reads and acts with their rights. Both [hear of changes](DATAGRAM_LIBRARY.md#news-of-changes) to up to 1,000 records, usually within a second, by a question that stays open until there is news and can be about [20 lists at once](DATAGRAM_LIBRARY.md#many-lists-over-one-connection), and [read attached files](DATAGRAM_LIBRARY.md#attached-files), give files to actions, and ask for up to 20 actions in one call. The library is one file, or [a package with version numbers](DATAGRAM_LIBRARY.md#a-package-with-version-numbers) that pip and npm install from DataGram; for Java it is a project to build | Ontology MCP with OAuth that reads and executes actions, Agent SDK, Evals, AI FDE. [Ontology SDK](https://www.palantir.com/docs/foundry/ontology-sdk/overview/) in TypeScript, Python and Java, also for pages where people sign in | **Partial** |
| 12 | Scale | 20,000 rows take about 12 seconds to load and 100,000 a minute. A million made-up invoices of 5,000 customers in 20 files took 9 minutes, and the last file 30 seconds where the first took 23. With 100,000 records in one workspace, lists, search and the graph open in under half a second, a metric takes 0.1 to 0.4 seconds and Explore 0.6. With a million made-up invoices put straight into the database, a metric takes 1 to 4 seconds and a page of Explore 3 to 9, 7 to 12 with a filter on a range of numbers, or 13 to 14 when it compares two sets (measured from 28 to 30 December on a development machine with PostgreSQL). The last 30 days of a metric took about a second over 100,000 invoices that never changed and 4 to 6 over a million; records that changed, links and formulas are still read one by one for past days. A metric with a formula over linked records took 0.4 to 0.9 seconds over 100,000 invoices, and about 4 over a million of which a tenth had a customer. A metric with a formula over the record itself, or on how many links it has, took 0.2 to 0.6 seconds over 100,000 records and 2 to 5 over a million, but 2.4 over 100,000 when it adds up a formula of amounts that all differ. A newer version of a file loads only its changed rows. For rows that DataGram pulls or another system sends, 5 changed rows of 20,000 take about 2 seconds. 50,000 rows and 25 MB per file unless set higher | Tens of billions of objects per object type | **Partial**, by many orders of magnitude |

Two areas outside the requested list also matter. Foundry has an application builder (Workshop,
OSDK, Pilot). DataGram has [dashboards that a team builds itself](DATAGRAM_DASHBOARDS.md), with filters and
actions. With several pages one becomes a small application: a list, the chosen record, what is linked to it,
and an action. It has no free layout, variables or scripts. For anything else a developer can write a program with the
[library](DATAGRAM_LIBRARY.md) that DataGram makes for a workspace, or a web page where members sign in. An [Explore page](DATAGRAM_EXPLORE.md) filters objects
by clicking on charts of their values, steps to linked objects, compares two sets and keeps a page for the team, like the core of Foundry's Object Explorer. DataGram exports OWL, SHACL and OKF, while Foundry documents only
a JSON export and warns against depending on its shape.

### Notes on the closer calls

- **Object and link types (1).** Compared with Palantir's pages as read on 28 December 2026. Both sides define types, properties, keys
  and links by hand or from data, limit a link to one record at either end, put details on a link, and hold texts, numbers, dates,
  places, areas, attached files and groups of fields, also several in one property. What Foundry has and DataGram does not: a store for very long
  series such as sensor data (here a line over time is read from linked records), vectors for a search by meaning, encrypted values, video and
  other media shown in place, several areas in one property, and 2,000 properties per type (here 200 written by hand). What DataGram has and those
  pages do not show: types proposed from files without a model, and conditions that one and the same group has to meet.
  Neither side was compared by hand in a Foundry tenant.
- **Interfaces and shared properties (2).** Compared with Palantir's pages as read on 27 December 2026. Both sides define, extend and
  map interfaces, say where a shared link must lead, search through an interface, and create, change, link and delete records
  through one. Both keep a property's name, meaning, kind, value format, colours and prominence in one place for several types. What Foundry has and
  DataGram does not: colours that depend on another property, an interface built from shared properties, limits on which actions
  an interface's types must have (a beta), functions that take an interface, and thousands of types under one interface. What DataGram has and
  those pages call "in development": totals over an interface. Neither side was compared by hand in a Foundry tenant.
- **Action types (3).** Compared with Palantir's pages as read on 27 December 2026. Both sides have typed inputs, also for lists and
  files, that start with a value, are shown or required only under conditions, and offer only fitting records. Both check a request against the
  inputs, the record and who asks, also [the team they are in](DATAGRAM_ACTIONS.md#checks-with-alternatives), create, change, link and delete records, send notes and webhooks, and can undo. What
  Foundry has and DataGram does not: code with libraries that decides all changes of an action (here a function in a small part of Python does,
  up to 200, and can ask one with libraries on the owner's server for a value),
  regular expressions in checks (here a text is matched with [a shape](DATAGRAM_ACTIONS.md#what-a-text-looks-like)), and a webhook whose answer is used
  in the change. What DataGram has and was not on those pages: a request that waits for another person's approval as a
  setting of any action, and approval that always applies to agents. Neither side was compared by hand in a Foundry tenant.
- **Lineage (7).** DataGram is stronger on "which row did this number come from, and who disagreed?".
  Foundry is stronger on "what breaks downstream if I change this dataset?" across pipelines and
  code. DataGram now answers it for its own files, types and definitions, with the numbers before and after, and draws them
  on [one map](DATAGRAM_IMPACT.md#the-whole-flow-at-once). Foundry's graph also colours by permissions, schedules, build time and compute.
- **Entity resolution (8).** Compared with Palantir's product page as read on 31 December 2026. Both sides match millions of records from
  several sources, narrow down the pairs before they judge them, compare names that are written differently, take a model, are set up without code or
  with it, show why a pair was suggested, and let people decide. What Foundry has and DataGram does not: matching of streams as they arrive (here a
  long list is compared again as a whole, at most every ten minutes), tools to build features and train any model inside (here the weights
  of its own signs are learned from decisions, and another model is written as a function), and records of different types matched with
  each other. What DataGram has and that page does not show: measured accuracy, all merges of one decision taken back at once, and names in Indian scripts. The three
  million records were made up, on a development machine; free hosting has no memory for so many. Neither side was compared by hand in a Foundry tenant.
- **Time (6).** The graph's "Known at" control rolls back titles, links, merges and their undos.
  Objects from a file deleted since cannot be brought back. "True on" answers what was true on a day,
  but only from files that date their rows and from lists "as on" a day. The two combine for an object's values and links.
- **Agents (11).** Approving an agent's proposal used to change nothing. It now applies the change
  and records how to undo it.
- **Scale (12).** Measured on one 4-core container with local PostgreSQL 16, one CSV of invoices
  with nine columns that link to customers: 20,000 rows in 12 seconds and 100,000 in 60 (30 December). A newer version
  with 1% changed rows took 17 and 87 seconds, where reading it all again took 36 and 206 (measured before loading became
  quicker). A million rows in 20 files took 9 minutes and 5 GB of database, more than free databases hold. Loading 100,000 rows
  needs about 480 MB of memory, so the default limit fits a 512 MB host. Free hosting will be slower. Search ranks its
  results and takes under a second over 50,000 objects, but reads every row. Paths load up to 50,000 links into
  memory, and the graph page stops at 600 nodes.

## Does the positioning still hold?

The current line is: Foundry is modeller-first, DataGram is evidence-first, and DataGram is an
on-ramp rather than a replacement. Half of it holds.

**"Foundry needs a modeller" is no longer safe to say.** Three Palantir products weaken it:

- **HyperAuto** creates pipelines on top of SAP, Salesforce and NetSuite. Palantir lists "automated
  Ontology creation" as a feature of V1.
- **Pilot** creates object, link and action types from a prompt.
- **AI FDE** creates and edits object types, links, actions and pipelines, and submits them as a
  reviewed proposal.

If the pitch rests on "they need a modeller and we do not", a buyer who has seen AI FDE will
reject it.

**What still holds** is narrower. For *arbitrary files* (spreadsheets, PDFs, exports from systems
with no connector), DataGram gives a typed graph with no prompt and no model call. The same input
always gives the same result, and every mapping has a written reason. The pages read show no
Foundry equivalent to that written reason or to value-level row provenance. This lead rests on a
design choice, not on something hard to copy.
Helix Foundry, an open-source product, now also leads each value back to its source row or document quote, so this is not
unique in the market ([details](DATAGRAM_VS_OPEN_SOURCE.md)).

**"On-ramp into Foundry" is unproven, and weak as a sales line.** Foundry documents no OWL or RDF
import. The Turtle export therefore helps with Fabric IQ, not Foundry. The Foundry export in this
repository covers the tax graph only and has never been loaded into a tenant. Companies that can
afford Foundry also rarely need a small on-ramp. Drop this claim until a real import has been done.

**Recommended positioning:**

> DataGram shows where every number came from. Drop in the files a business already has, and get a
> connected, explained record in which each value leads back to its source row and each
> disagreement is visible.

Sell it to companies that will never buy Foundry, through one painful workflow. CashFlow
Intelligence is the right shape for that: Indian B2B suppliers using Tally, with a money outcome.
Compare DataGram with Palantir only when a buyer raises it.

## What to close, in order

Everything here extends existing code and uses free, open-source tools. Effort figures are rough
estimates for one developer.

| # | Build | Closes | How | Effort |
|---|---|---|---|---|
| 1 | **Action types, starting with applying approved proposals** (built) | 3, 11 | A table of declared actions with typed parameters (JSON Schema), required role, checks and an undo. Move the fixed edits onto it, so the web app, API and MCP share one path. An approved proposal then runs its action | 1–2 weeks |
| 2 | **Outbound write-back** (built) | 3 | Signed webhooks with an outbox table, retries and idempotency keys, always after human approval. The first use is a CashFlow follow-up that a person edits and sends | 1 week |
| 3 | **Honest "as of", then valid time** (built) | 6 | Rebuild the as-of view from `graph_object_versions`. Then add `valid_from` and `valid_to` to assertions, reusing the tax pack's model | 1–2 weeks |
| 4 | **Rules and metrics as data** (built, except that CashFlow's matching logic stays in code) | 4, 5 | Move the CashFlow checks from Python into stored definitions, evaluated in SQL with SHACL for constraints. Named metrics use the same definitions, and `ask` and MCP read them | 2 weeks |
| 5 | **Hosted MCP with scoped tokens** (built) | 9, 11 | HTTP transport and per-workspace tokens with a role and an expiry. Do this after item 1, so agents have something governed to call | 1 week |
| 6 | **Measured entity resolution** (built, Splink tried and not adopted) | 8 | Label a few hundred pairs and publish precision and recall. Then try Splink (MIT licence) as an extra source of suggestions, and keep it only if it wins | 1 week |
| 7 | **Property-level visibility** (built) | 9 | Mark properties as restricted and enforce it in one read layer used by the API, search, exports and MCP | 1–2 weeks |
| 8 | **Interfaces** (built) | 2 | Start with one, `Party`, over customers and suppliers | 1 week |
| 9 | **Scheduled pulls from Postgres and Google Sheets** (built, for shared sheets only) | 10 | Reuse the current ingest path and job table | 2 weeks |
| 10 | **Faster ingestion and search** (built, without a search index) | 12 | Bulk `COPY` into Postgres and full-text search instead of `LIKE` | 1 week |

Items 1 and 2 matter most. They turn DataGram from something people look at into something that
does work, and every later item is worth more once they exist.

**Do not chase:** code transforms, a full application builder, streaming, or billions of objects.
Those took Palantir many years, and DataGram's likely buyers do not need them. This list named a pipeline builder too,
until joins and totals without code turned out to fit the scheduled pulls that were there.

## Health check on main, 22 December 2026

`main` was **not** healthy. Its CI had failed since pull request #125 was merged on 20 December.
Pull requests #118 to #122 caused no regression: `main` passed CI after each of those merges that
triggered a run.

| Check | Result on `main` | With this pull request |
|---|---|---|
| Tests | 663 passed, 2 failed | 667 passed |
| Type checks (mypy) | 2 errors in `cashflow_ontology.py` | clean |
| Ruff, privacy scan, Foundry export and preflight | pass | pass |
| Ontology export (`ttl`, `ttl` with instances, `okf`) | all return 200, the Turtle parses and conforms to its own SHACL shapes | same |
| MCP server over stdio, PostgreSQL | all ten tools answer, another workspace's object is refused | same |

Fixed here:

1. **Wrong type names.** CashFlow types were stored as `Sales_invoice` instead of `SalesInvoice`,
   in the graph, the exports and MCP. Rebuilding the CashFlow graph repairs existing workspaces and
   leaves names chosen by an editor alone.
2. **Wrong source column in lineage.** CashFlow lineage named DataGram's internal field (`amount`)
   instead of the customer's column (`Voucher Amount`). The first failure was hiding this one.
3. **Two type errors** in the same file.
4. **MCP start-up.** Without `DATABASE_URL` the server printed a long traceback. It now says what to
   set.

5. **Approved proposals** now change the graph, and **"As of"** shows the past (both above).
6. **Second manual edit.** Editing the same property by hand twice left both values live and opened
   a false conflict. The later edit now replaces the earlier one.

Not fixed, because it needs a decision: merges to `main` while CI is failing. Branch
protection that requires the `test` job would have stopped the last one.

## Sources

Read on 22 December 2026, and Time Travel and entity resolution on 24 December, except where a cached
copy was a few days older.

- Palantir docs: [core concepts](https://www.palantir.com/docs/foundry/ontology/core-concepts),
  [platform summary](https://www.palantir.com/docs/foundry/getting-started/foundry-platform-summary-llm),
  [submission criteria](https://www.palantir.com/docs/foundry/action-types/submission-criteria),
  [actions on interfaces](https://www.palantir.com/docs/foundry/action-types/actions-on-interfaces) (title only),
  [user edit history](https://www.palantir.com/docs/foundry/object-edits/user-edit-history),
  [object security policies](https://www.palantir.com/docs/foundry/object-permissioning/object-security-policies),
  [object storage scale](https://www.palantir.com/docs/foundry/object-backend/overview),
  [data lineage](https://www.palantir.com/docs/foundry/data-lineage/overview),
  [workflow lineage](https://www.palantir.com/docs/foundry/workflow-lineage/getting-started),
  [ontology export and import](https://www.palantir.com/docs/foundry/ontology-manager/export-import)
- Palantir AI: [AI FDE](https://www.palantir.com/docs/foundry/ai-fde/overview),
  [Pilot](https://www.palantir.com/docs/foundry/pilot/overview),
  [HyperAuto](https://www.palantir.com/docs/foundry/hyperauto/overview),
  [Ontology MCP](https://palantir.com/docs/foundry/ontology-mcp/overview/),
  [AIP features](https://www.palantir.com/docs/foundry/aip/aip-features),
  announcements for [November](https://www.palantir.com/docs/foundry/announcements/2026-11) and
  [December 2026](https://www.palantir.com/docs/foundry/announcements/2026-12)
- Added on 24 December: [Time Travel](https://www.palantir.com/docs/foundry/dataset-preview/time-travel/),
  [entity resolution](https://www.palantir.com/foundry-entity-resolution/) (a product page, not documentation)
- Added on 27 December: [interfaces](https://www.palantir.com/docs/foundry/interfaces/interface-overview/),
  [shared properties](https://www.palantir.com/docs/foundry/object-link-types/shared-property-overview/) and
  [editing them](https://www.palantir.com/docs/foundry/object-link-types/edit-shared-property/)
- Community forum, not official: [entity resolution](https://community.palantir.com/t/entity-resolution-fuzzy-matching/2160),
  [RDF and OWL export](https://community.palantir.com/t/is-there-a-native-rdf-or-owl-export-for-the-ontology/7187)

Several long Palantir pages were read partly through automated summaries. Check the live page before
quoting any of this to a customer.

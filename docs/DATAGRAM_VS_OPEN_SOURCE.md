# DataGram vs the open-source tools

As of 24 December 2026. The [scorecard](DATAGRAM_VS_PALANTIR_SCORECARD.md) compares DataGram with Palantir Foundry.
This page asks a second question: for each part of Foundry, is there an open-source tool that DataGram should use, or
that a buyer could pick instead? Licences were read from each project's licence file, except where noted. The rest comes from their public
pages. None of these tools was run for this page, except Splink and DuckDB, which were tried earlier.

## In short

- **No open-source tool found here covers all of what Foundry does.** The good ones each cover one part.
- **One open-source product now competes with DataGram directly:** Helix Foundry. It also leads each value back to its
  source, so DataGram can no longer present that as something only it does.
- **DataGram uses open-source libraries, and builds the joining parts itself.** Most of the tools below are servers of
  their own, with their own users and permissions. A property hidden in DataGram would have to be hidden again in each.

## Products that aim at the same thing

| | DataGram | [Helix Foundry](https://github.com/HelixDB/helix-foundry) | [OpenFoundry](https://www.sourcepulse.org/projects/30129680) |
|---|---|---|---|
| Licence | Apache 2.0 | Apache 2.0 | AGPL 3.0 according to the linked summary, Apache 2.0 in a copy's readme |
| How types and links are made | By fixed rules, with a written reason, without an AI model | Drafted by an AI agent, reviewed by a person. Needs a model, which can be local | Modelled by people |
| Value back to its source | File, row, column and transform | Table row, or a quote in a document | Lineage is listed as a feature |
| Connectors | Files, PostgreSQL, web files, shared Google Sheets | About 40, such as Salesforce, SAP HANA, Snowflake and Slack | Not checked |
| Facts from free text in documents | Tables in them become records. Other text is kept as passages | Yes, with an AI model | Not checked |
| Changing data | Actions with checks, approval, undo and signed webhooks | Its pages say it never writes to the sources. No typed actions seen | Actions are listed as a feature |
| What was true, or known, on a past day | Both, for values and links | Two loads can be compared. No past day seen | Not checked |
| Several people with roles on your own server | Included | Yes, but the one-command local install is for one person, without sign-in | Listed as a feature |
| State | On a free test server, no customer yet | Active, with a hosted service and paid plans | Last change 7 months ago. The original repository could not be opened |

For Helix Foundry the readme, the contributors' guide and the list of its documentation pages were read. "Not seen" means those do not
mention it.

**Where Helix Foundry is ahead:** connectors, reading free text, and a company behind it. **Where DataGram is ahead:**
the same file always gives the same result at no model cost, changes go through governed actions, history works by day,
and Indian receivables (TDS, bank statements, standard Tally exports) work without setup. That last one is what to sell.

## Part by part

| Part of Foundry | Open-source tools | Licence | Decision for DataGram |
|---|---|---|---|
| Lineage and catalogue | [OpenMetadata](https://github.com/open-metadata/OpenMetadata), [DataHub](https://github.com/datahub-project/datahub), [Marquez](https://github.com/MarquezProject/marquez) | Apache 2.0 | **Built it.** OpenMetadata alone [asks for](https://docs.open-metadata.org/v2.1.x/deployment/minimum-requirements) 16 GiB of memory, and 8 GiB more for its search engine. DataGram runs in 512 MB with its default limit on rows, and needs 1 GB when that is raised |
| Pipelines | [Dagster](https://github.com/dagster-io/dagster), [dlt](https://github.com/dlt-hub/dlt) | Apache 2.0 | **Built the simple part.** dlt is the first choice when a customer needs a connector DataGram lacks, since it is a library and not a server |
| Connectors | [Airbyte](https://github.com/airbytehq/airbyte) | Elastic License 2.0 | **No.** The licence does not allow offering it to others as a hosted service that gives them a large part of its features |
| Joins over tables | DuckDB, Polars | MIT | **Not used.** DuckDB was timed and was slower than plain Python at DataGram's sizes. Polars was too large to install ([details](DATAGRAM_COMBINED_TABLES.md)) |
| Metrics | [Cube](https://github.com/cube-js/cube), [MetricFlow](https://github.com/dbt-labs/metricflow) | Apache 2.0, parts of Cube MIT | **Built it.** They measure tables. DataGram's metrics also list the objects behind a number and what was left out |
| Dashboards | [Superset](https://github.com/apache/superset), [Metabase](https://github.com/metabase/metabase) | Apache 2.0; AGPL with a commercial part | **Built a small one**, so that hidden properties, past days and actions work in it. Superset is the better choice for free exploration of large tables |
| Applications | [Appsmith](https://github.com/appsmithorg/appsmith), [Budibase](https://github.com/Budibase/budibase), [ToolJet](https://github.com/ToolJet/ToolJet) | Apache 2.0; GPL 3.0; AGPL 3.0 | **Built a small one**: pages where tiles follow a chosen record, without code or scripts. For more than that, Appsmith over DataGram's API is possible today, but would be a second server with its own users |
| Entity resolution | [Splink](https://github.com/moj-analytical-services/splink), [Zingg](https://github.com/zinggAI/zingg) | MIT; AGPL 3.0 | **Built it.** Splink was a little better on two of three test sets and worse on one, but needs settings for each kind of data ([details](DATAGRAM_DUPLICATES.md)). Try it again on a customer's data |
| Fine-grained access | [OpenFGA](https://github.com/openfga/openfga) | Apache 2.0 | **Built it.** Worth another look if access has to follow teams within teams |
| Graph storage | [TypeDB](https://github.com/typedb/typedb), [TerminusDB](https://github.com/terminusdb/terminusdb) | MPL 2.0; Apache 2.0 | **PostgreSQL is enough** until a workspace holds millions of objects |

## What this changes

1. Stop saying that value-level lineage is unique. Say instead that every value is explained, and that no AI model is
   needed for it.
2. Do not race Helix Foundry on connectors. Add one with dlt when a paying customer needs it.
3. The largest gap that open source has filled and DataGram has filled only in part is building applications.

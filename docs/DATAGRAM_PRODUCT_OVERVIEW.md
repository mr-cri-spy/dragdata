# DataGram

**Drop in the files your business already has. Get one connected, explainable picture of your
customers, orders, accounts and documents, and see exactly where every fact came from.**

## The problem

Operational knowledge is scattered across CSV exports, spreadsheets, JSON dumps, PDFs and Word
files. The same customer appears under three spellings, an order points at a customer that exists
only in another file, and nobody can say which file a number came from. Building a data warehouse
or a knowledge graph by hand takes months of data engineering.

## What DataGram does

1. **Upload many files at once.** CSV, Excel (XLSX/XLS), JSON, JSONL, PDF, Word, text, Markdown and Parquet. Each file shows its real processing stage live.
2. **Discovers the structure.** It finds entity types, their keys and titles, and the relationships between them. Every decision comes with the reason ("`Customer_ID` is unique and 100% filled, and its name matches the table"). You can rename types or correct mappings.
3. **Resolves entities across files.** The same customer in the CRM export, the orders workbook and a contract PDF becomes one object. An order that references a customer not uploaded yet is linked to a placeholder, which fills in when that file arrives.
4. **Keeps humans in control.** Near-duplicates ("Acme Corp." vs "Acme Corporation") and conflicting values (two different cities) go to a review queue. Nothing fuzzy is merged automatically, and every merge can be undone.
5. **Explains everything.** Every property links back to its file, sheet, row or page. Object history, the audit log and lineage are built in.
6. **Lets you explore and ask.** Graph explorer, neighbours, shortest path between two entities, time slider, search, and plain-English questions ("how many customers", "path between C004 and P-200").
7. **Grows incrementally.** Upload more files tomorrow and the graph updates. Reprocessing never duplicates anything.
8. **Pip, a friendly companion.** A small bird in the corner explains the product, suggests the next step based on your workspace's state, and, if you add a Claude key, helps you think about your data. It never sends your data to Claude unless you tick the box, and never sends row values. (Functions in code are apart from Pip: an owner can allow them to ask Claude about the values they are handed.)

## Generic core plus domain packs

The core knows nothing about any industry. **Domain packs** add vocabulary, rules and reference
data. The first pack is **US individual income tax (IRS 2025)**, which imports 217 rules,
calculations and form fields with 430 relationships and IRS provenance. Banking, insurance,
healthcare and logistics packs follow the same pattern.

[TDS Recovery](DATAGRAM_TDS_RECOVERY.md) is the first product built on this core for one job: it finds the tax that customers kept
back but that a business cannot claim yet, and says whom to ask and until when.

## Who it is for

- Operations and finance teams reconciling exports from several systems.
- Consultancies and system integrators onboarding a client's data quickly.
- AI teams that need a clean, explainable entity graph before adding retrieval or agents.

## Where it is going

Today, files go in and you get a graph with lineage plus an API. Next come connectors
(databases, Drive), OCR, learned entity matching and more domain packs. After that, DataGram
becomes the data foundation for Mashnu's AI agents (voice, WhatsApp, chat). Agents that answer
from a verified, explainable graph are safer and easier to trust than agents reading raw files.

The status of each capability is in the final report on PR #118. The gaps are in
`DATAGRAM_PRODUCTION_GAPS.md`.

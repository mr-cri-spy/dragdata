# DataGram CashFlow Intelligence

## Product wedge

CashFlow Intelligence is DataGram's first focused business solution: an evidence-first order-to-cash exception workflow for B2B manufacturers, industrial suppliers and distributors.

It is not positioned as a generic enterprise ontology clone. The initial business outcome is to help finance and operations teams find, explain and resolve exceptions between purchase order, sales order, delivery proof, invoice and bank receipt.

## Workflow model

The core relationship chain is:

`Customer → Purchase Order → Sales Order → Delivery / POD → Invoice / Credit Note → Payment → Reconciliation Case`

The product should preserve the source document and source-row identity at each step. A case is not considered verified cash recovery merely because a user marks the case resolved.

## First six exception classes

| Exception | Deterministic trigger | Exposure basis |
|---|---|---|
| Delivered, not invoiced | Delivery has a POD reference and sales order but no linked invoice | Delivered value |
| Overdue invoice | Invoice has an open balance, no allocated payment, and due date is before the analysis date | Open invoice balance |
| Short payment | Allocated payment is positive but lower than invoice value | Remaining invoice balance |
| PO mismatch | Invoice value differs from linked PO value by more than the configured tolerance | Absolute difference |
| Possible duplicate invoice | Same invoice number appears in multiple source records | One invoice amount, never the sum of duplicate copies |
| Unmatched receipt | Bank receipt's invoice reference does not match an invoice number in the analysed records | Receipt amount pending allocation |
| Receipt not in the bank statement | The books show a receipt whose date, and the days it needs to reach the bank (5, an owner can change it), are covered by imported bank statements, and no line fits it by reference, invoice number, or amount and date. It may be cash or another account | Receipt amount |

These are review candidates, not legal conclusions or an instruction to automatically issue invoices, collect debt, or alter accounting records.

## TallyPrime export preparation

The supported path in this release is **export from TallyPrime → upload into DataGram → review the preview → confirm import**. It does not connect to a running company or send any write request to Tally.

For a controlled test:
1. Open the intended TallyPrime company and take a normal company backup before working with exports. Use a test company or a narrow date range first.
2. For accounting transactions, open **Alt+G → Day Book** (or Gateway of Tally → Day Book), then **Alt+F2** and set the From/To period. Use **Alt+F12 (Range)** only when you need to restrict the selected transactions. Sales Order vouchers may be in a separate Sales Order register/report; export that register separately when needed.
3. From the selected report, press **Alt+E → Current**. In the Export screen choose **C (Configure)**. Set **File Format = XML (Data Interchange)**, **Type of Vouchers = All Vouchers**, and enable Narration or other voucher details only when needed for the pilot. Set the output folder and file name (for example, `DayBook.xml`), return to the Export screen, and press **E (Send)**.
4. Export a small date range containing at least one sales invoice and one receipt allocated to that invoice. If Sales Orders are used, export that register as a separate XML file. Upload each export separately and inspect every generated table before importing.
5. In DataGram CashFlow, choose **Import company records → Choose CSV / Excel / PDF / Tally XML**, select the exported `.xml` file and inspect the generated tables. Import invoices, orders and receipts as separate reviewed tables. Check the source-row references and amounts before confirming.

TallyPrime supports XML and other export formats for transactions and vouchers. Its official export guide recommends saving/closing open documents and taking a backup before exporting. The exact voucher/report configuration can vary by selected report and company setup; do not assume every company emits identical XML fields.

**Privacy for a real sample:** do not upload an entire customer company dataset for initial validation. Use a test company or the smallest date range that exercises the workflow. Before sharing any sample outside the company's approved environment, replace customer names, addresses, GSTIN/PAN, bank references, narrations and account identifiers with consistent synthetic values. Preserve the relationships between invoice references and receipt allocations so reconciliation can still be tested.

Useful TallyHelp references:
- Export Data in TallyPrime: https://help.tallysolutions.com/tally-prime/data-exchange-tally-prime/export-data-in-tally/
- Import Data FAQ (XML transaction export steps): https://help.tallysolutions.com/tally-prime/data-exchange-tally-prime/import-data-faq/
- XML Integration: https://help.tallysolutions.com/xml-integration/
- Sample XML: https://help.tallysolutions.com/sample-xml/

## Receipt-to-invoice allocation

Payment records with an `invoice_ref` matching an invoice number are grouped case-insensitively and used to calculate the invoice's allocated paid amount. The engine compares the sum of linked receipt rows with the invoice's cumulative `paid_amount` and uses the larger figure; it never adds both because exports may contain overlapping payment history, and receipt exports may be partial. Linked receipt records are included in short-payment evidence; receipts without a matching invoice remain unmatched-receipt cases.

This is a source-data reconciliation rule, not bank confirmation. A receipt voucher or allocation in Tally should still be checked against bank and ledger evidence before reporting a cash collection.

## CashFlow semantic ontology and graph

Every confirmed CashFlow import is now projected into DataGram Core's workspace-scoped ontology and property graph. The operational CashFlow tables remain the analysis write model; the graph is the connected semantic read model used by the existing Graph, Ontology, object-detail and Lineage screens.

The domain model contains these principal object types:

- **Customer**, **Purchase Order**, **Sales Order**, **Delivery** and **Proof of Delivery** for the commercial lifecycle.
- **Sales Invoice** and **Invoice Number** as separate concepts. Invoice source identity is preserved on the invoice object, while the shared invoice-number node makes duplicates visible without collapsing distinct vouchers.
- **Payment Receipt** and **Bank Reference** for receipt evidence and allocation references.
- **Source Record** as the source-row/voucher evidence anchor.
- **CashFlow Exception** as a first-class reviewable graph object with its score, exposure, status, explanation and recommendation.

Relationships are explicit and typed: a sales order has a customer and references a purchase order; a delivery fulfils an order and carries a POD reference; an invoice bills an order, references its PO and has an invoice-number identity; a receipt references an invoice number and bank reference. A receipt is linked directly to a Sales Invoice only when its invoice-number reference resolves to exactly one invoice record. Duplicate or ambiguous invoice numbers are never guessed; the receipt remains linked to the shared invoice-number identity for human reconciliation.

Every projected property assertion includes the imported source filename, original sheet/row or XML voucher row when available, record type, external record ID and mapped source column. Source Record nodes connect those assertions to business objects, while exception nodes connect to their supporting source records and affected entities. The projection is deterministic and idempotent: stable workspace/type/key identities prevent duplicate nodes; changed assertions are retained as inactive history; stale CashFlow edges are superseded; and the existing graph conflict/review mechanisms remain in control. Fuzzy names are not silently merged.

Use **CashFlow → Explore ontology graph** to inspect the connected network, **Inspect ontology model** to review the types and relationships, and **Trace source lineage** to follow a value back to the imported file and row. The editor-only POST /api/dg/workspaces/{ws}/cashflow/ontology/rebuild endpoint can rebuild the projection for records imported before this graph projection was introduced.

This is a semantic projection of the reviewed import, not a claim that the source file itself has been independently verified. A Tally receipt allocation is not proof of bank settlement; a POD reference is not the POD document; and an exception remains a review candidate until a person resolves it with adequate evidence. The projection preserves source values and links but does not infer currency when the import does not provide it.

## Dates and amounts

Dates are read as `2026-12-25`, `25/12/2026`, `25-12-2026`, `25-Dec-2026` and similar. 03/04/2026 is 3 April, unless
another date in the same column shows that the month comes first. A column that does not show its order follows the other
dates of the same sheet, and the import says when it had to assume that the day comes first.

Amounts can have a currency sign, `Rs.`, `/-` at the end, and commas in the Indian or the international style.
`Dr` and `Cr` are read too. A mark that every row has is dropped. Where only some rows have it, a `Cr` among invoices is
a credit note and a `Dr` among receipts is money paid out, so both are below zero. `5 Cr` is not read in a column of small
amounts without any `Dr`, because it may mean five crore.

An amount or date that cannot be read is never counted as zero. An import with such rows is refused, and says how many
there are and which is the first. You can then correct the file or import it without them. What the file said is kept with
the record where DataGram wrote it another way. Records imported before this change keep their old text until the file is
imported again.

## Explainable priority score

The score is a deterministic 0–100 triage score. These are the default values:

- Value: 5, 10, 20 or 30 points based on exposure bands.
- Age: up to 25 points, adding one point for each three days aged.
- Exception risk: 14–22 points by exception class.
- Evidence: up to 20 points based on the number of linked source records.

Bands are high (70+), medium (45–69) and low (below 45). The score ranks work for a human reviewer. It is not a probability of payment, a credit score, or an estimate of recoverability. The score factors are stored alongside each case.

## Changing the checks

Every member can open **Checks** on the CashFlow page. Owners can change them:

- Switch each check on or off, and set its risk points (0 to 25).
- Set the wait after a delivery, the extra days after a due date, the smallest balance worth a case,
  and the allowed difference from a purchase order.
- Set the amounts that split the value points, and where medium and high priority begin.

**See the effect** shows how many cases would open and clear before anything is saved. Each save is a
new version with its author, and earlier versions are kept. A save made from an out-of-date copy is refused.
With nothing saved, the defaults apply and give the same results as before.

How each check reads and matches the records is still fixed code. New kinds of check need a code change.

## Cases that are no longer true

Each import, each [scheduled pull](DATAGRAM_SOURCES.md#keeping-cashflow-up-to-date) and each change to the
checks runs all checks again. They also run once a day, so an invoice that passes its due date becomes a case
without a new file. If an open or in-review case is no
longer found, for example because the invoice has been paid, it becomes **Cleared** and leaves the open
total. If it is found again it reopens as the same case. Resolved and dismissed cases stay as a person
left them. The case history shows each of these steps.

## Follow-ups

**Write follow-up** on a case fills in a message from the case's own figures, without AI. An editor or
owner can change it, then copy it or send it. Sending passes the text and the case to every webhook that
accepts CashFlow follow-ups ([how webhooks work](DATAGRAM_ACTIONS.md#webhooks)). DataGram does not send email
itself, and nothing leaves until a person presses send. If an owner has hidden a CashFlow field from
viewers, sending is refused, because the message would reveal it.

## What is implemented in this first build

- Workspace-scoped database tables for normalised cash-flow records, exceptions and case events.
- Deterministic exception detection for the six classes above.
- Source filename, record ID, source sheet and row location, and relevant field evidence on every generated case.
- Workspace summary and filterable exception APIs.
- Human workflow transitions: open → in review → resolved or dismissed, with reopen support. Cases the checks no longer find become cleared.
- Audit entries and case-event notes for transitions.
- A dedicated CashFlow Intelligence UI with exposure metrics, priority breakdown, source evidence and reviewer actions.
- A canonical JSON import endpoint and advanced JSON import control for pre-mapped records.
- A guided CSV/TSV/XLSX/XLSM/XLS/PDF import wizard (a PDF needs a table drawn with lines, or values lined up under their names) that previews the file, supports multi-sheet workbooks, suggests column mappings, validates required fields and duplicate row IDs, and shows a sample before import.
- **Bank statements** as a kind of record of their own, by hand or on a schedule. Money received is matched to an invoice only if the narration names exactly one invoice number that is known, also as banks write it (`INV-2201` as `INV2201`). A number without letters counts only after the word invoice or bill. A number that the statement cut in two at the end of a line is found as well, unless it could also be another invoice. The match is worked out each time the checks run, so an invoice imported later is found too. A line with the reference and the amount of a receipt in the books is that receipt; otherwise the larger of the books and the bank counts, never their sum. A line that names several invoices is divided only if it is the exact sum of all of them, or of what is open on them, or of all of them less one rate of TDS. Any other line becomes an "Unmatched receipt" case, which mentions an invoice whose open balance is the same amount. Money paid out is left out. Statements may overlap: the same line is one record.
- **TDS**: a short payment says so if the open amount equals TDS of 0.1, 1, 2 or 10%, on the whole invoice or on the amount before 5 or 18% GST. It then asks for the TDS certificate instead of the money. The case stays open, since an equal sum is a sign and not a proof. Invoices below ₹10,000 are left out, because too many small sums would fit.
- A read-only TallyPrime XML voucher-export path for sales orders, sales invoices and receipt vouchers. The export is parsed locally by DataGram's upload endpoint, then follows the same review-and-confirm import workflow; receipt allocations are split into invoice-level payment records when Tally includes bill allocations.
- A bounded tabular preview (up to 5,000 rows per selected table) using DataGram's existing hardened extractors; source file and sheet/row location are retained on imported records.
- A synthetic Indian B2B demo scenario so the workflow can be explored without uploading real customer or bank data.

## Explicit limitations

- The demo loader creates synthetic data only. TallyPrime support in this slice is file-based XML export import, not a live connector. A PostgreSQL table, a Google Sheet or a file on the web can be read on a schedule. No live Tally gateway, Zoho Books, SAP, Oracle, bank, GST portal, email or WhatsApp connector is included.
- CSV/Excel imports map one selected table or worksheet to one record type. Tally XML exports may produce separate invoice, order and receipt tables; review and import each table separately. After confirmation, the ontology projection joins those records across imports through exact order, PO, invoice-number, customer and receipt references. Ambiguous references remain unresolved rather than being auto-merged.
- The guided mapper does not infer accounting semantics from arbitrary column names with certainty. Review all suggested mappings and preview values before import. Tally XML mapping recognises standard voucher type labels and common party-ledger and bill-allocation structures; unusual TDL/custom XML shapes may need a dedicated adapter. Files over the configured file-size limit or 5,000 rows per table are refused by the preview path.
- The importer retains source filename and sheet/row or voucher-row location in CashFlow records and projects that provenance into DataGram Core object lineage. The original uploaded binary is not yet copied into DataGram Core's file-asset evidence store.
- TallyPrime XML import is read-only and requires the user to export vouchers from TallyPrime and upload the XML file. The current slice does not connect to a running Tally instance, request data over HTTP/ODBC, or perform any Tally/ERP write.
- DataGram sends no email and creates no invoice, credit note, payment allocation or ERP change. It only passes a follow-up that a person approved to a webhook the owner connected.
- No AI model is required for detection or ranking. AI-assisted explanation and action drafting should be introduced only after source-grounded evidence and policy controls are in place.
- Marking a case resolved is a human workflow status, not proof that cash was received. Verified collection reporting needs reconciliation against bank and ledger evidence.
- The current UI is a workspace feature on top of DataGram Core; production rollout still requires the existing DataGram security, hosting, backup, observability and scale work to be completed.

## Next build sequence

1. Add downloadable canonical CSV/XLSX templates and multi-file batch mapping for sales orders, delivery challans and invoices.
2. Connect cases to DataGram graph objects and file/row lineage rather than storing evidence only inside the cash-flow case.
3. Add reconciliation matching with explicit tolerances, partial allocations, credit notes and dispute states.
4. Add role-based assignment, approvals and controlled draft communications. Any external action must require explicit approval and idempotency.
5. After validating the file-based Tally workflow with two design partners, decide whether a live TallyPrime connector is needed. Any hosted-to-local connection must use a customer-controlled secure gateway/bridge with company-level authorisation, allowlisted read operations, timeouts and audit logs; never expose the raw Tally listener directly to the public internet.
6. Measure validated outcomes: invoice cycle time, overdue balance, unmatched receipt ageing, dispute resolution time, analyst hours and bank-confirmed collections.

## Pilot measurement

A pilot should compare a defined baseline period against the same operating period after use. Report detected exposure, cases reviewed, false positives, time to resolve and bank-confirmed cash collected separately. Do not add "identified exposure" to "cash recovered".

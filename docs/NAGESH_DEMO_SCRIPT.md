# DataGram demo script (about 15 minutes)

**Audience:** Nagesh. **URL:** https://datagram-staging.onrender.com. **Data:** synthetic only.
Never upload real client, financial or taxpayer records to this staging service.

## Before the call (10 minutes ahead)

1. Open the URL once. The free tier sleeps after idle time, and the first load can take about a minute. Keep the tab open.
2. Sign in as the demo admin. The password is in the Render dashboard, under the service's Environment tab, as `DATAGRAM_BOOTSTRAP_PASSWORD`.
3. Create a fresh workspace called **Acme Group: demo** so the screen starts empty.
4. On **Uploads**, download the three sample packs (batch1, batch2, banking) and unzip them on your desktop.
5. Optional: to show Pip talking through Claude, add a key in Administration → Pip.

## 1. The problem (1 minute)

"Every company has the same mess: CRM exports, an Excel order book, a JSON catalogue, PDFs of
contracts. Same customer, three spellings. Orders that point at customers who aren't in the export
yet. Nobody can say which file a number came from. DataGram turns that pile into one connected,
explainable graph in minutes, with a human in control of every uncertain decision."

## 2. Many files at once, processed live (3 minutes)

- On **Uploads**, drag all four batch 1 files in together: `customers.csv`, `orders.xlsx`, `products.json`, `service_agreement.pdf`.
- Point at each file's rail: *stored → extracting → profiling → schema discovery → mapping → entity resolution → graph updating → validating → completed*. These are real backend stages streamed live, not an animation.
- Open **Quality**: "the workbook had a title row and a formula total row. DataGram found the real header and recorded both as extraction notes, and the PDF's text layer was read page by page." A file's timeline shows the stages it went through.

## 3. It worked out the model by itself, and explains why (2 minutes)

- **Ontology:** Customer, Order, Return, OrderLine, Product, Document. Open a mapping: "`Customer_ID` is the key because it's unique and 100% filled. `Order.Customer_ID` became a link to Customer." Every choice has a reason, and you can rename or correct it.
- **Datasets → profiles:** types, null rates, monetary and date columns detected.

## 4. One graph across all files (3 minutes)

- **Graph:** search *Acme*, then Focus. Acme Corporation is connected to its orders (from Excel), its order lines and products (from JSON), and the service agreement PDF, which mentions Acme, so DataGram linked the document to it.
- Click the customer: the **Inspector** lists the source files behind its values (customers.csv and orders.xlsx after batch 1; 4 files once batch 2 is in), and the service agreement appears as a linked document. Open **Lineage**: each value traces back to its file and row (for example city → `customers.csv` → mapping → property). "Every value is traceable."
- **Path from here** on Acme Corporation, then pick a product such as *Premium Support*: the shortest chain is highlighted. Because the service agreement mentions both, the shortest path usually runs through that document; a product the PDF does not mention shows the route through orders and order lines. The Inspector then explains every hop: which file, which row, line, page or JSON record, and which column or sentence created that link. This is the moment to say "nothing here is a guess".

## 5. Incremental update, conflicts and duplicates (3 minutes)

- Upload batch 2: `customers_update.csv`, `payments.jsonl`, `account_review_notes.docx`.
- "Order SO-5041 arrived yesterday pointing at customer C021, who didn't exist. DataGram kept a placeholder. Now C021 Vertex Robotics has arrived, and the placeholder filled itself in."
- **Review queue:**
  - *Possible duplicate: Acme Corporation / Acme Corp.*: "DataGram never merges on a guess. I decide." Click **Same entity, merge**, then show that **Undo** exists.
  - *Conflicting city for Bluefin Logistics* (Mumbai vs Ahmedabad): choose the value; the other stays as history.
- Re-upload an identical file: it is shown as **Duplicate** and nothing is double-counted.

## 6. Ask and search (1 minute)

- **Search and ask:** "orders for Acme Corporation" returns the orders with their sources. "how many customers" gives the count. The answers are deterministic and show how they were found. No data left the system.

## 7. Pip and privacy (1 minute)

- Click the bird. "Pip explains the product and suggests the next step from the workspace's state. With a Claude key it becomes a conversation. Claude sees what I type and which page I'm on; the workspace summary (type names and counts, no row values) is only shared if I tick the box."

## 8. It's a platform, not a one-off (1 minute)

- Generic core plus **domain packs**. **Integrations** → domain packs → **IRS tax 2025** imports 217 rules, calculations and fields with 430 relationships and IRS provenance (the original dragdata work).
- Banking example: upload the banking pack and show Account 1001 → Transaction 500 → Product ABC.
- "Next: database and Drive connectors, OCR, learned matching, more packs, and DataGram as the trusted data layer under Mashnu's voice and WhatsApp agents."

## If something goes wrong

- Slow first load: the free tier is waking up. Wait for it, or reload.
- A file shows FAILED: open it. The stage and reason are shown, and **Retry** is on the same row. If the upload itself failed its size or checksum check there is no Retry: upload the file again.
- Be honest about the limits: it is a staging demo on free infrastructure, with no SSO, no OCR yet, and a single region. See `DATAGRAM_PRODUCTION_GAPS.md`.

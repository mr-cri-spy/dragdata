"""Generate the synthetic DataGram demonstration files (deterministic, no real people or companies).

    python scripts/make_datagram_demo_data.py --out examples/datagram

The binary samples are generated on demand rather than committed: the repository privacy scan
refuses spreadsheets, Word files and PDFs in git, which is a rule worth keeping.

Batch 1 (upload together): customers.csv, orders.xlsx, products.json, service_agreement.pdf
Batch 2 (upload later):    customers_update.csv, payments.jsonl, account_review_notes.docx
Banking example:           accounts.csv, transactions.csv, transaction_items.json
"""
from __future__ import annotations

import csv
import io
import json
import random
import tempfile
import zipfile
from pathlib import Path

CITIES = ["Bengaluru", "Pune", "Chennai", "Hyderabad", "Mumbai", "Delhi", "Kochi", "Jaipur"]
SEGMENTS = ["Enterprise", "Mid-market", "SMB"]
FIRST = ["Asha", "Ravi", "Meera", "Arjun", "Divya", "Karan", "Nisha", "Vikram", "Leela", "Sameer", "Tara", "Rohan"]
LAST = ["Rao", "Iyer", "Menon", "Shah", "Nair", "Kapoor", "Reddy", "Das", "Pillai", "Verma"]
COMPANIES = ["Northwind Traders", "Bluefin Logistics", "Orbit Analytics", "Acme Corporation", "Lotus Health Systems",
             "Saffron Retail", "Granite Builders", "Monsoon Media", "Kestrel Energy", "Indigo Fintech",
             "Pinnacle Foods", "Coral Labs", "Summit Education", "Banyan Insurance", "Zephyr Motors",
             "Harbor Textiles", "Quartz Software", "Meridian Pharma", "Cedar Hospitality", "Aurora Telecom"]
PACKS = ("batch1", "batch2", "banking")
PRODUCTS = [("P-100", "DataGram Starter", "Software", 1200.0), ("P-200", "DataGram Enterprise", "Software", 9800.0),
            ("P-300", "Onboarding Workshop", "Services", 2500.0), ("P-400", "Premium Support", "Services", 4000.0),
            ("P-500", "Connector Pack", "Software", 1500.0), ("P-600", "Data Quality Audit", "Services", 3200.0)]


def minimal_pdf(lines: list[str]) -> bytes:
    """A small valid single-page PDF with a text layer (Helvetica), written by hand."""
    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = ["BT", "/F1 11 Tf", "50 780 Td", "14 TL"]
    for line in lines:
        stream.append(f"({esc(line)}) Tj T*")
    stream.append("ET")
    content = "\n".join(stream).encode("latin-1")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Title (Master Services Agreement - Synthetic) /Author (DataGram demo generator) >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R /Info 6 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def generate(out: Path) -> Path:
    """Write every synthetic sample pack (batch1, batch2, banking) under ``out``."""
    out = Path(out)
    (out / "batch1").mkdir(parents=True, exist_ok=True)
    (out / "batch2").mkdir(parents=True, exist_ok=True)
    (out / "banking").mkdir(parents=True, exist_ok=True)
    rnd = random.Random(19122026)

    customers = []
    for i, company in enumerate(COMPANIES, start=1):
        contact = f"{rnd.choice(FIRST)} {rnd.choice(LAST)}"
        customers.append({"Customer_ID": f"C{i:03d}", "Name": company, "Contact": contact,
                          "Email": f"{contact.split()[0].lower()}@{company.split()[0].lower()}.example",
                          "City": rnd.choice(CITIES), "Segment": rnd.choice(SEGMENTS)})
    with open(out / "batch1" / "customers.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(customers[0]))
        w.writeheader()
        w.writerows(customers)

    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Orders"
    ws.append(["Synthetic order book — FY2026"])
    ws.append([])
    ws.append(["Order_ID", "Customer_ID", "Order_Date", "Amount", "Currency", "Status"])
    orders = []
    for n in range(1, 41):
        c = customers[rnd.randrange(len(customers))]["Customer_ID"]
        amount = round(rnd.choice([1200, 2500, 3200, 4000, 9800, 1500]) * rnd.choice([1, 1, 2, 3]), 2)
        row = [f"SO-{5000 + n}", c, f"2026-{rnd.randint(1, 11):02d}-{rnd.randint(1, 28):02d}", amount, "INR",
               rnd.choice(["Fulfilled", "Fulfilled", "Open", "Invoiced"])]
        orders.append(row)
        ws.append(row)
    ws.append(["SO-5041", "C021", "2026-11-30", 2500, "INR", "Open"])  # references a customer that arrives later
    ws.cell(row=ws.max_row + 2, column=3, value="Total")
    ws.cell(row=ws.max_row, column=4, value=f"=SUM(D4:D{ws.max_row - 2})")
    returns = wb.create_sheet("Returns")
    returns.append(["Return_ID", "Order_ID", "Reason", "Refund_Amount"])
    for k, o in enumerate(rnd.sample(orders, 4), start=1):
        returns.append([f"RT-{k:03d}", o[0], rnd.choice(["Damaged", "Duplicate order", "Not required"]), o[3] / 2])
    wb.save(out / "batch1" / "orders.xlsx")

    items = []
    for o in orders:
        for pid, pname, cat, price in rnd.sample(PRODUCTS, rnd.randint(1, 2)):
            items.append({"Product_ID": pid, "Order_ID": o[0], "Product_Name": pname, "Product_Category": cat,
                          "Unit_Price": price})
    # Products as an order-line catalogue: one record per product per order.
    with open(out / "batch1" / "products.json", "w", encoding="utf-8") as fh:
        json.dump({"source": "synthetic catalogue export", "order_lines": [
            {"Order_Line_ID": f"L-{i:04d}", **it} for i, it in enumerate(items, start=1)]}, fh, indent=1)

    pdf_lines = ["MASTER SERVICES AGREEMENT (SYNTHETIC DEMONSTRATION DOCUMENT)", "",
                 "This agreement is made between DataGram Demo Services and Acme Corporation (C004),",
                 "hereinafter the Customer, effective 1 April 2026.", "",
                 "1. Scope. The Customer subscribes to DataGram Enterprise (P-200) and Premium Support (P-400).",
                 "2. Related orders. Initial purchase orders SO-5003 and SO-5017 are covered by these terms.",
                 "3. Partner. Bluefin Logistics (C002) acts as the logistics partner for on-site workshops.",
                 "4. Term. Twelve months, renewing annually unless either party gives 60 days notice.", "",
                 "All names and identifiers in this document are fictitious."]
    (out / "batch1" / "service_agreement.pdf").write_bytes(minimal_pdf(pdf_lines))

    # Batch 2: overlapping customers with changes, new customers, a near-duplicate identity.
    update = [dict(c) for c in customers[:6]]
    update[1]["City"] = "Ahmedabad"         # conflicting value for an existing customer
    update[2]["Segment"] = "Enterprise"
    update.append({"Customer_ID": "C021", "Name": "Vertex Robotics", "Contact": "Ira Sen",
                   "Email": "ira@vertex.example", "City": "Pune", "Segment": "Mid-market"})
    update.append({"Customer_ID": "C022", "Name": "Acme Corp.", "Contact": customers[3]["Contact"],
                   "Email": customers[3]["Email"], "City": customers[3]["City"], "Segment": customers[3]["Segment"]})
    with open(out / "batch2" / "customers_update.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(update[0]))
        w.writeheader()
        w.writerows(update)
    with open(out / "batch2" / "payments.jsonl", "w", encoding="utf-8") as fh:
        for k, o in enumerate(orders[:15], start=1):
            fh.write(json.dumps({"Payment_ID": f"PAY-{k:04d}", "Order_ID": o[0], "Paid_On": o[2],
                                 "Amount": o[3], "Method": rnd.choice(["UPI", "NEFT", "Card"])}) + "\n")
    import docx
    d = docx.Document()
    d.core_properties.title = "Account review notes (synthetic)"
    d.add_heading("Quarterly account review — synthetic", 1)
    d.add_paragraph("Vertex Robotics (C021) placed order SO-5041 before its customer record existed in the CRM export.")
    d.add_paragraph("Orbit Analytics (C003) moved to the Enterprise segment after renewing DataGram Enterprise.")
    t = d.add_table(rows=1, cols=3)
    t.rows[0].cells[0].text, t.rows[0].cells[1].text, t.rows[0].cells[2].text = "Customer_ID", "Risk", "Owner"
    for cid, risk, owner in [("C003", "Low", "Meera Shah"), ("C004", "Medium", "Ravi Iyer"), ("C021", "High", "Tara Das")]:
        r = t.add_row().cells
        r[0].text, r[1].text, r[2].text = cid, risk, owner
    d.save(str(out / "batch2" / "account_review_notes.docx"))

    # Banking example from the brief: Account 1001 -> Transaction 500 -> Product ABC.
    with open(out / "banking" / "accounts.csv", "w", newline="", encoding="utf-8") as fh:
        cw = csv.writer(fh)
        cw.writerow(["Account_ID", "Account_Name", "City"])
        cw.writerows([[1001, "John Smith", "Bengaluru"], [1002, "Priya Nair", "Kochi"], [1003, "Ahmed Khan", "Hyderabad"]])
    with open(out / "banking" / "transactions.csv", "w", newline="", encoding="utf-8") as fh:
        cw = csv.writer(fh)
        cw.writerow(["Transaction_ID", "Account_ID", "Account_Name", "Transaction_Date", "Channel"])
        cw.writerows([[500, 1001, "John Smith", "2026-12-01", "Branch"], [501, 1002, "Priya Nair", "2026-12-02", "Online"],
                     [502, 1001, "John Smith", "2026-12-05", "Online"]])
    with open(out / "banking" / "transaction_items.json", "w", encoding="utf-8") as fh:
        json.dump([{"Transaction_ID": 500, "Product_Code": "ABC", "Product_Name": "Fixed Deposit ABC", "Amount": 2500},
                   {"Transaction_ID": 501, "Product_Code": "XYZ", "Product_Name": "Recurring Deposit XYZ", "Amount": 1200},
                   {"Transaction_ID": 502, "Product_Code": "ABC", "Product_Name": "Fixed Deposit ABC", "Amount": 4000}],
                  fh, indent=1)
    return out




def pack_zip(pack: str) -> bytes:
    """Return one generated sample pack as a zip archive (built in a temporary folder)."""
    if pack not in PACKS:
        raise KeyError(pack)
    with tempfile.TemporaryDirectory() as tmp:
        root = generate(Path(tmp))
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for p in sorted((root / pack).iterdir()):
                zf.write(p, f"datagram-{pack}/{p.name}")
        return buf.getvalue()

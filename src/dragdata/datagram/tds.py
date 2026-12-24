"""TDS recovery: tax that customers kept back, and whether the tax credit statement shows it.

What was kept back is known from the books, or from an invoice that was paid short by exactly one rate of TDS. Each such
sum is looked for among the statement's lines of the same customer. What is left is sorted by what a person can do now:

* **missing**: the customer should have reported it by now. Ask the customer.
* **not_final**: it is reported, but the tax office does not hold the money for it yet. Ask the customer.
* **refresh**: the statement was made before the customer had to report. Download a newer one first.
* **early**: the customer's report for that quarter is not due yet. Nothing to do.
* **no_statement**: no statement of that tax year was read.
* **found**: it is there.

No AI, and nothing is guessed: sums that are equal are matched one to one, or as the whole of a quarter or a year.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from .cashflow import amount, analyse_records, rupees
from .cashflow_bank import looks_like_tds
from .tds_files import year_of

DAYS_TO_SHOW = 10  # until a report that was filed on its last day stands in the statement
ASK = ("missing", "not_final")
STATES = (*ASK, "refresh", "early", "no_statement", "found")
_STATUS = {"U": "the deposit of the tax was not found (status U)", "P": "it is provisional (status P)",
           "O": "more was claimed than was deposited (status O)"}
# What a payment is for. The codes from 1001 replaced the section numbers in tax year 2026-27.
SECTIONS = {"194C": "Contract work", "194J": "Professional or technical fees", "194I": "Rent", "194H": "Commission",
            "194Q": "Purchase of goods", "194A": "Interest", "194O": "Online marketplace", "194R": "Business benefit"}
CODES = {"1006": "194H", "1008": "194I", "1009": "194I", "1020": "194A", "1021": "194A", "1022": "194A", "1023": "194C",
         "1024": "194C", "1026": "194J", "1027": "194J", "1028": "194J", "1031": "194Q", "1033": "194R", "1034": "194R", "1035": "194O"}
_LEGAL = {"private", "pvt", "limited", "ltd", "llp", "company", "co", "the", "ms", "p", "l", "inc", "corporation", "corp"}


def section_name(code: str) -> str:
    """'1024' -> 'Contract work (194C)'."""
    plain = re.sub(r"[^0-9A-Z]", "", code.upper())
    old = CODES.get(plain, plain)
    name = next((n for k, n in SECTIONS.items() if old.startswith(k)), "")
    return f"{name} ({code}" + (f", before {old})" if old != plain else ")") if name else code


def key_of(name: str) -> str:
    """The same for 'M/s Asha Traders Pvt. Ltd.' and 'ASHA TRADERS PRIVATE LIMITED'."""
    text = re.sub(r"\bm\s*/\s*s\b", " ", name.casefold()).replace("&", " and ")
    words = re.sub(r"[^\w\s]", " ", re.sub(r"(?<=\w)\.(?=\w\b)", "", text)).split()
    kept = [w for w in words if w not in _LEGAL]
    return " ".join(kept or words)


# --------------------------------------------------------------------------- the calendar
def quarter(day: date) -> int:
    return (day.month - 4) % 12 // 3 + 1


def report_due(day: date) -> date:
    """When a customer has to report the tax it kept back on ``day``: 31 July, 31 October, 31 January, 31 May."""
    start = int(year_of(day)[:4])
    return (date(start, 7, 31), date(start, 10, 31), date(start + 1, 1, 31), date(start + 1, 5, 31))[quarter(day) - 1]


def fix_by(day: date) -> date:
    """The last day to correct that report: two years after the end of the tax year in which it was due.

    The rule of the Income-tax Act 2025, section 397(3)(f), as tax publishers explain it.
    """
    return date(int(year_of(report_due(day))[:4]) + 3, 3, 31)


def _day(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


# --------------------------------------------------------------------------- what was kept back
def kept_back(records: list[dict[str, Any]], books: list[dict[str, Any]], today: date) -> list[dict[str, Any]]:
    """Each sum of TDS that a customer kept back: from the books, and from short payments that the books do not show."""
    out = []
    same: dict[tuple[str, int], int] = defaultdict(int)
    refs = set()
    for line in books:
        out.append({"customer": line["customer"], "date": line["date"], "year": line["year"], "tds": line["tds"],
                    "invoice": line.get("invoice_ref", ""), "from": "books", "why": "",
                    "evidence": [{"file": line["file"], "at": line["at"]}]})
        same[(key_of(line["customer"]), round(line["tds"]))] += 1
        if line.get("invoice_ref"):
            refs.add(line["invoice_ref"].casefold())
    out = _settled(out)
    invoices = {str((r.get("attributes") or {}).get("invoice_number") or r.get("external_id")).strip().casefold(): r
                for r in records if r.get("record_type") == "invoice"}
    for case in analyse_records(records, today):
        if case["kind"] != "short_payment":
            continue
        record = invoices.get(case["reference"].strip().casefold())
        attrs = (record or {}).get("attributes") or {}
        why = looks_like_tds(float(amount(attrs.get("invoice_amount")) or 0), case["exposure"])
        paid_on = [d for e in case["evidence"] if (d := _day(e["fields"].get("payment_date")))]
        day = _day(attrs.get("invoice_date")) or min(paid_on, default=None)
        if not why or not day or case["reference"].strip().casefold() in refs:
            continue
        near = next((k for n in (0, -1, 1) if same[k := (key_of(case["customer"]), round(case["exposure"]) + n)] > 0), None)
        if near:  # the books have it, without the invoice number
            same[near] -= 1
            continue
        out.append({"customer": case["customer"], "date": day.isoformat(), "year": year_of(day), "tds": case["exposure"],
                    "invoice": case["reference"], "from": "short_payment", "why": why,
                    "evidence": [{"file": e["source_file"], "at": e["source_location"]} for e in case["evidence"]]})
    return out


def _settled(lines: list[dict[str, Any]], tan: bool = False) -> list[dict[str, Any]]:
    """The lines without those that a later line takes back in full."""
    gone: set[int] = set()
    waiting: dict[tuple, list[int]] = defaultdict(list)

    def key(line: dict[str, Any]) -> tuple:
        return (line["tan"], line["section"], line["date"]) if tan else (key_of(line["customer"]), line["year"])
    for i, line in enumerate(lines):
        if line["tds"] > 0:
            waiting[(*key(line), round(line["tds"], 2))].append(i)
    for i, line in enumerate(lines):
        if line["tds"] < 0 and (hit := waiting[(*key(line), round(-line["tds"], 2))]):
            gone |= {i, hit.pop()}
    return [line for i, line in enumerate(lines) if i not in gone]


# --------------------------------------------------------------------------- comparing
def _match(wanted: list[dict[str, Any]], given: list[dict[str, Any]]) -> None:
    """Gives each line in ``wanted`` the lines of the statement that show it, under ``credits``."""
    by_sum: dict[int, list[int]] = defaultdict(list)
    for j, g in enumerate(given):
        by_sum[round(g["tds"])].append(j)
    pairs = []
    for i, w in enumerate(wanted):
        for whole in (-1, 0, 1):
            for j in by_sum.get(round(w["tds"]) + whole, ()):
                g = given[j]
                if abs(g["tds"] - w["tds"]) < 1:
                    apart = abs((date.fromisoformat(g["date"]) - date.fromisoformat(w["date"])).days)
                    if apart <= 400:  # it may be reported for the next tax year, but not for any
                        pairs.append((g["year"] != w["year"], apart, i, j))
    used: set[int] = set()
    for _, _, i, j in sorted(pairs):
        if "credits" not in wanted[i] and j not in used:
            wanted[i]["credits"] = [given[j]]
            used.add(j)

    def period(line: dict[str, Any], whole_year: bool) -> tuple:
        return line["year"], 0 if whole_year else quarter(date.fromisoformat(line["date"]))
    for whole_year in (False, True):  # customers often report one sum for several invoices, or several for one
        for p in {period(w, whole_year) for w in wanted if "credits" not in w}:
            left = [w for w in wanted if "credits" not in w and period(w, whole_year) == p]
            free = [j for j, g in enumerate(given) if j not in used and period(g, whole_year) == p]
            if free and abs(sum(w["tds"] for w in left) - sum(given[j]["tds"] for j in free)) < 1:
                for w in left:
                    w["credits"] = [given[j] for j in free]
                used |= set(free)
    for j, g in enumerate(given):
        g["used"] = j in used


def _judge(item: dict[str, Any], statement: dict[str, Any] | None, today: date) -> tuple[str, str]:
    if credits := item.get("credits"):
        poor = next((c for c in credits if c["status"] not in ("", "F")), None)
        if poor:
            return "not_final", f"The statement shows it, but {_STATUS.get(poor['status'], 'its status is ' + poor['status'])}"
        if (short := sum(c["tds"] - c["deposited"] for c in credits)) >= 1:
            return "not_final", f"The statement shows it, but {rupees(short)} of the tax was not deposited"
        if credits[0]["year"] != item["year"]:
            return "found", f"The statement shows it in {credits[0]['year']}, not in {item['year']}. Check in which year to claim it"
        return "found", "" if len(credits) == 1 else f"{len(credits)} lines of the statement add up to it"
    day = date.fromisoformat(item["date"])
    due = report_due(day)
    if today <= due + timedelta(days=DAYS_TO_SHOW):
        return "early", f"The customer has until {_said(due)} to report this quarter"
    if statement is None:
        return "no_statement", f"No statement of {item['year']} has been read"
    if (_day(statement["made_on"]) or date.min) <= due + timedelta(days=DAYS_TO_SHOW):
        return "refresh", f"The statement is of {_said(_day(statement['made_on']))}, before the reports of this quarter were in"
    return "missing", "The statement has no such sum from this customer"


def _said(day: date | None) -> str:
    return f"{day.day} {day:%b %Y}" if day else "an unknown day"


def compare(records: list[dict[str, Any]], files: list[dict[str, Any]], links: dict[str, str], today: date) -> dict[str, Any]:
    """Everything the page shows. ``files`` are the rows of ``tds_files``, ``links`` says which customer a TAN is."""
    statements = {f["year"]: f for f in files if f["kind"] == "statement"}
    books = [line for f in files if f["kind"] == "books" for line in f["lines"]]
    credits = _settled([dict(line) for f in statements.values() for line in f["lines"]], tan=True)
    items = kept_back(records, books, today)

    names: dict[str, str] = {}  # one spelling per customer
    for name in [i["customer"] for i in items] + [str((r.get("attributes") or {}).get("customer") or "") for r in records]:
        if key := key_of(name):
            names.setdefault(key, name)
    said = {tan: key_of(customer) for tan, customer in links.items()}
    for tan, customer in links.items():
        if customer:
            names.setdefault(said[tan], customer)
    owner: dict[str, str | None] = {}  # TAN -> customer; "" is no customer; None is not known
    how: dict[str, str] = {}
    for c in credits:
        tan = c["tan"]
        if tan not in owner:
            same = key_of(c["name"])
            owner[tan] = said[tan] if tan in said else same if same in names else None
            how[tan] = "person" if tan in said else "name" if same in names else ""

    wanted: dict[str, list[dict[str, Any]]] = defaultdict(list)
    given: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in items:
        wanted[key_of(item["customer"])].append(item)
    for c in credits:
        if who := owner[c["tan"]]:
            given[who].append(c)
    parties: list[dict[str, Any]] = []
    for who in sorted({*wanted, *given}):
        _match(wanted[who], given[who])
        years: dict[str, dict[str, list]] = defaultdict(lambda: {"items": [], "extra": []})
        for item in wanted[who]:
            state, reason = _judge(item, statements.get(item["year"]), today)
            years[item["year"]]["items"].append({
                **{k: v for k, v in item.items() if k != "credits"}, "state": state, "reason": reason,
                "quarter": quarter(date.fromisoformat(item["date"])),
                "report_due": report_due(date.fromisoformat(item["date"])).isoformat(),
                "fix_by": fix_by(date.fromisoformat(item["date"])).isoformat(),
                "credits": [_shown(c) for c in item.get("credits", [])]})
        for c in given[who]:
            if not c["used"]:
                years[c["year"]]["extra"].append(_shown(c))
        for year, got in years.items():
            sums = {s: round(sum(i["tds"] for i in got["items"] if i["state"] == s), 2) for s in STATES}
            ask = [i for i in got["items"] if i["state"] in ASK]
            open_fix = [i["fix_by"] for i in ask if i["fix_by"] >= today.isoformat()]
            parties.append({
                "customer": names.get(who, who), "key": who, "year": year, **sums, "ask": round(sum(i["tds"] for i in ask), 2),
                "extra_sum": round(sum(c["tds"] for c in got["extra"]), 2), "too_late": len(ask) - len(open_fix),
                "fix_by": min(open_fix, default=None), "items": sorted(got["items"], key=lambda i: (STATES.index(i["state"]), i["date"])),
                "extra": got["extra"], "deductors": [{"tan": t, "how": how[t]} for t, o in owner.items() if o == who]})
    parties.sort(key=lambda p: (-p["ask"], -p["refresh"], -p["extra_sum"], p["customer"].casefold(), p["year"]))
    unknown = _unknown(credits, owner, parties)
    for p in parties:  # before writing to a customer, look whether it reports under another name
        p["maybe"] = [{"tan": u["tan"], "name": u["name"]} for u in unknown if p["ask"]
                      and p["customer"] in [m["customer"] for m in u["maybe"] if m["equal_sums"]]]
    return {"parties": parties, "unknown": unknown,
            "ignored": [{"tan": t, "name": next(c["name"] for c in credits if c["tan"] == t)} for t, o in owner.items() if o == ""],
            "customers": sorted(names.values(), key=str.casefold),
            "totals": {k: round(sum(p[k] for p in parties), 2) for k in (*STATES, "ask", "extra_sum")}}


def _shown(c: dict[str, Any]) -> dict[str, Any]:
    return {**{k: v for k, v in c.items() if k != "used"}, "section_name": section_name(c["section"])}


def _unknown(credits: list[dict[str, Any]], owner: dict[str, str | None], parties: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Customers of the statement that the books do not know by that name, with who they may be. A person decides."""
    out = []
    for tan in [t for t, o in owner.items() if o is None]:
        lines = [c for c in credits if c["tan"] == tan]
        words = set(key_of(lines[0]["name"]).split())
        sums = {round(c["tds"]) for c in lines}
        marks: dict[str, tuple[int, int]] = {}
        for p in parties:
            equal = len({round(i["tds"]) for i in p["items"] if i["state"] != "found"} & sums)
            shared = len(words & set(p["key"].split()))
            if equal or shared:
                old = marks.get(p["customer"], (0, 0))
                marks[p["customer"]] = (old[0] + equal, max(old[1], shared))
        best = sorted(marks.items(), key=lambda m: (-m[1][0], -m[1][1], m[0]))[:3]
        out.append({"tan": tan, "name": lines[0]["name"], "tds": round(sum(c["tds"] for c in lines), 2), "lines": len(lines),
                    "years": sorted({c["year"] for c in lines}),
                    "maybe": [{"customer": n, "equal_sums": e, "shared_words": s} for n, (e, s) in best]})
    return sorted(out, key=lambda u: -u["tds"])


# --------------------------------------------------------------------------- the letter
def letter(party: dict[str, Any], made_on: str | None) -> dict[str, str]:
    """What to write to a customer, from the figures alone. A person reads it, changes it and sends it."""
    new = party["year"] >= "2026-27"
    form, paper = ("Form 168", "Form 131") if new else ("Form 26AS", "Form 16A")
    seen = f" of {_said(_day(made_on))}" if made_on else ""
    text = ["Hello,"]
    for state, intro in (("missing", f"You kept back TDS on the payments below, but our {form}{seen} does not show it:"),
                         ("not_final", f"These are in our {form}{seen}, but we cannot claim them yet:")):
        items = [i for i in party["items"] if i["state"] == state]
        if not items:
            continue
        text.append(intro)
        lines = []
        for i in items:
            what = f"Invoice {i['invoice']}" if i["invoice"] else "Payment"
            line = f"- {what} of {_said(_day(i['date']))} (Q{i['quarter']}): {rupees(i['tds'], 2)}"
            if i["from"] == "short_payment":
                line += f". The payment was short by this amount, which equals {i['why']}"
            elif state == "not_final":
                line += f". {i['reason'].removeprefix('The statement shows it, but ').capitalize()}"
            lines.append(line)
        text.append("\n".join(lines))
    text.append(f"Total: {rupees(party['ask'], 2)}")
    ask = "Please check that the tax was deposited and reported in your TDS statement for that quarter, against our PAN. "
    if party["fix_by"]:
        ask += f"If something is wrong, please file a correction statement. As we understand it, the last day for {'the oldest of these' if len({i['fix_by'] for i in party['items'] if i['state'] in ASK}) > 1 else 'this'} is {_said(_day(party['fix_by']))}. "
    text.append(ask + f"Please also send us the TDS certificate ({paper}).")
    if any(i["from"] == "short_payment" and i["state"] in ASK for i in party["items"]):
        text.append("If a difference was not TDS, please tell us what it was for.")
    text.append("Thank you.")
    return {"subject": f"TDS missing in our {form} for {party['year']}: {rupees(party['ask'])}", "message": "\n\n".join(text)}


# --------------------------------------------------------------------------- made-up data
def sample(today: date) -> tuple[list[dict[str, Any]], bytes, bytes]:
    """A made-up IT services firm: its invoices and receipts, its TDS ledger, and last year's statement as the tax site writes it."""
    start = int(year_of(today)[:4]) - 1
    if today < date(start + 1, 6, 15):  # so that last year's four quarters are all reported
        start -= 1
    made = min(today, date(start + 1, 7, 10))

    def on(month: int, day: int) -> date:
        return date(start if month >= 4 else start + 1, month, day)
    records: list[dict[str, Any]] = []

    def sold(number: str, customer: str, day: date, whole: int, paid: int) -> None:
        records.append({"record_type": "invoice", "external_id": f"tds-demo:{number}", "source_file": "sales_register.xlsx", "origin": "synthetic",
                        "attributes": {"invoice_number": number, "customer": customer, "invoice_amount": whole, "invoice_date": day.isoformat(),
                                       "due_date": (day + timedelta(days=30)).isoformat(), "_source_location": {"row": len(records) + 2}}})
        records.append({"record_type": "payment", "external_id": f"tds-demo:R-{number}", "source_file": "receipts.xlsx", "origin": "synthetic",
                        "attributes": {"payment_ref": f"R-{number}", "invoice_ref": number, "customer": customer, "payment_amount": paid,
                                       "payment_date": (day + timedelta(days=40)).isoformat(), "_source_location": {"row": len(records) + 1}}})
    ledger = [["Date", "Particulars", "Vch Type", "Invoice No", "Debit", "Credit"]]

    def booked(number: str, customer: str, day: date, tds: int) -> None:
        ledger.append([f"{day:%d-%b-%Y}", customer, "Journal", number, f"{tds}.00", ""])
    # 10% on the amount before 18% GST: 5,90,000 is 5,00,000 and GST, so 50,000 is kept back.
    for number, customer, day, whole, tds, in_books in (
            ("TD-101", "Kaveri Retail Pvt Ltd", on(5, 12), 590_000, 50_000, True), ("TD-102", "Kaveri Retail Pvt Ltd", on(8, 9), 590_000, 50_000, True),
            ("TD-103", "Kaveri Retail Pvt Ltd", on(11, 14), 708_000, 60_000, True), ("TD-104", "Sahyadri Logistics LLP", on(6, 20), 354_000, 30_000, True),
            ("TD-105", "Sahyadri Logistics LLP", on(12, 3), 472_000, 40_000, False), ("TD-106", "Nilgiri Foods Limited", on(7, 25), 236_000, 20_000, True),
            ("TD-107", "Nilgiri Foods Limited", on(1, 18), 295_000, 25_000, True), ("TD-108", "Deccan Buildtech", on(2, 10), 826_000, 70_000, True)):
        sold(number, customer, day, whole, whole - tds)
        if in_books:
            booked(number, customer, day, tds)
    given = [("Kaveri Retail Private Limited", "DEMA10001K", [(on(5, 12), 500_000, 50_000, "F"), (on(8, 9), 500_000, 50_000, "F")]),
             ("SAHYADRI LOGISTICS LLP", "DEMB10002S", [(on(6, 20), 300_000, 30_000, "F")]),
             ("NILGIRI FOODS LIMITED", "DEMC10003N", [(on(7, 25), 200_000, 20_000, "F"), (on(1, 18), 250_000, 25_000, "U")]),
             ("DBT INFRA PROJECTS LIMITED", "DEMD10004D", [(on(2, 10), 700_000, 70_000, "F")]),
             ("SAMPLE BANK LIMITED", "DEME10005B", [(on(3, 31), 84_000, 8_400, "F")])]
    year = f"{start}-{(start + 1) % 100:02d}"
    text = ["File Creation Date^Permanent Account Number (PAN)^Current Status of PAN^Financial Year^Assessment Year^Name of Assessee",
            f"{made:%d-%m-%Y}^NOT A REAL PAN^Active^{year}^{start + 1}-{(start + 2) % 100:02d}^SAMPLE SOFTWARE SERVICES (MADE UP)", "",
            "^PART-I - Details of Tax Deducted at Source^",
            "Sr. No.^Name of Deductor^TAN of Deductor^^^^^Total Amount Paid / Credited(Rs.)^Total Tax Deducted(Rs.)^Total TDS Deposited(Rs.)"]
    for n, (name, tan, lines) in enumerate(given, start=1):
        text += [f"{n}^{name}^{tan}^^^^^{sum(x[1] for x in lines)}.00^{sum(x[2] for x in lines)}.00^{sum(x[2] for x in lines)}.00",
                 "^Sr. No.^Section^Transaction Date^Status of Booking^Date of Booking^Remarks^Amount Paid / Credited(Rs.)^Tax Deducted(Rs.)^TDS Deposited(Rs.)"]
        text += [f"^{k}^{'194A' if 'BANK' in name else '194J'}^{day:%d-%b-%Y}^{status}^{min(report_due(day), made):%d-%b-%Y}^-^{paid}.00^{tds}.00^{tds}.00"
                 for k, (day, paid, tds, status) in enumerate(lines, start=1)] + [""]
    text += ["^PART-II - Details of Tax Deducted at Source for 15G / 15H^",
             "Sr. No.^Name of Deductor^TAN of Deductor^^^^^Total Amount Paid / Credited(Rs.)^Total Tax Deducted(Rs.)^Total TDS Deposited(Rs.)", "^No Transactions Present^"]
    return records, "\n".join(text).encode(), "\n".join(",".join(row) for row in ledger).encode()

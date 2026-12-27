"""TDS recovery: tax that customers kept back, and whether the tax credit statement shows it.

What was kept back is known from the books, or from an invoice that was paid short by exactly one rate of TDS. Each such
sum is looked for among the statement's lines of the same customer. What is left is sorted by what a person can do now:

* **missing**: the customer should have reported it by now. Ask the customer.
* **not_final**: it is reported, but the tax office does not hold the money for it yet. Ask the customer.
* **refresh**: the statement was made before the customer had to report. Download a newer one first.
* **early**: the customer's report for that quarter is not due yet. Nothing to do.
* **unread**: lines of the statement could not be read, so it may be there. Repair the file first.
* **no_statement**: no statement of that tax year was read.
* **found**: it is there.

No AI, and nothing is guessed: sums that are equal to the rupee are matched one to one, or as the whole of a quarter or a year.
"""
from __future__ import annotations

import heapq
import math
import re
from collections import Counter, defaultdict
from datetime import date, timedelta
from functools import lru_cache
from typing import Any

from .cashflow import amount, analyse_records, rupees
from .cashflow_bank import looks_like_tds
from .tds_files import Read, year_of

DAYS_TO_SHOW = 10  # until a report that was filed on its last day stands in the statement
ASK = ("missing", "not_final")
REMIND_AFTER = 21  # days for a customer to correct its report, and for the tax site to show it
STEPS = ("remind", "write", "check", "wait", "too_late")
STATES = (*ASK, "refresh", "unread", "early", "no_statement", "found")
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


@lru_cache(maxsize=20_000)  # each line asks for it several times
def key_of(name: str) -> str:
    """The same for 'M/s Asha Traders Pvt. Ltd.' and 'ASHA TRADERS PRIVATE LIMITED'."""
    text = re.sub(r"\bm\s*/\s*s\b", " ", name.casefold()).replace("&", " and ")
    words = re.sub(r"[^\w\s]", " ", re.sub(r"(?<=\w)\.(?=\w\b)", "", text)).split()
    kept = [w for w in words if w not in _LEGAL]
    return " ".join(kept or words)


def told(name: str, got: Read) -> dict[str, Any]:
    """What a file says, for a person to look at before it is used."""
    return {"filename": name, "owner": got.owner, "years": got.years, "made_on": got.made_on, "lines": len(got.lines),
            "customers": len({line.get("tan") or key_of(line["customer"]) for line in got.lines}),
            "tds": round(sum(line["tds"] for line in got.lines), 2), "unread": got.unread[:5], "unread_count": len(got.unread),
            "notes": got.notes}


# --------------------------------------------------------------------------- the calendar
def quarter(day: date) -> int:
    return (day.month - 4) % 12 // 3 + 1


def report_due(day: date) -> date:
    """When a customer has to report the tax it kept back on ``day``: 31 July, 31 October, 31 January, 31 May."""
    start = int(year_of(day)[:4])
    return (date(start, 7, 31), date(start, 10, 31), date(start + 1, 1, 31), date(start + 1, 5, 31))[quarter(day) - 1]


def fix_by(day: date) -> date:
    """The last day to correct that report: two years after the end of the tax year in which it was due.

    The rule of the Income-tax Act 2025, section 397(3)(f). It counts from when the report was due, not from when it was filed.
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
    invoices = {str((r.get("attributes") or {}).get("invoice_number") or r.get("external_id")).strip().casefold(): r
                for r in records if r.get("record_type") == "invoice"}
    out = _settled([{"customer": line["customer"], "date": line["date"], "year": line["year"], "tds": line["tds"],
                     "invoice": line.get("invoice_ref", ""), "from": "books", "why": "",
                     "evidence": [{"file": line["file"], "at": line["at"]}]} for line in books], set(invoices))
    refs = {i["invoice"].casefold() for i in out if i["invoice"]}
    loose: dict[tuple[str, int], list[date]] = defaultdict(list)  # booked without an invoice that is known here
    for i in out:
        if i["invoice"].casefold() not in invoices:
            loose[(key_of(i["customer"]), _whole(i["tds"]))].append(date.fromisoformat(i["date"]))
    for case in analyse_records(records, today) if records else ():
        if case["kind"] != "short_payment":
            continue
        ref = case["reference"].strip().casefold()
        attrs = (invoices.get(ref) or {}).get("attributes") or {}
        why = looks_like_tds(float(amount(attrs.get("invoice_amount")) or 0), case["exposure"])
        paid_on = [d for e in case["evidence"] if (d := _day(e["fields"].get("payment_date")))]
        day = _day(attrs.get("invoice_date")) or min(paid_on, default=None)
        if not why or not day or ref in refs:
            continue
        # TDS is booked with the invoice or with the receipt, so not long before the one or after the other.
        booked = [(abs((d - day).days), n, d) for n in (0, -1, 1)
                  for d in loose.get((key_of(case["customer"]), _whole(case["exposure"]) + n), ()) if -31 <= (d - day).days <= 200]
        if booked:
            _, n, d = min(booked)
            loose[(key_of(case["customer"]), _whole(case["exposure"]) + n)].remove(d)
            continue
        out.append({"customer": case["customer"], "date": day.isoformat(), "year": year_of(day), "tds": case["exposure"],
                    "invoice": case["reference"], "from": "short_payment", "why": why,
                    "evidence": [{"file": e["source_file"], "at": e["source_location"]} for e in case["evidence"]]})
    return out


def _whole(sum_: float) -> int:
    return math.floor(sum_ + 0.5)


def _settled(lines: list[dict[str, Any]], invoices: set[str]) -> list[dict[str, Any]]:
    """Entries of the books, less what others take back: from the same invoice, else an equal sum, else the newest of the customer.

    An entry that names an invoice known here takes back nothing of another one. Any other number may be that of a credit note."""
    left = [dict(line) for line in lines]
    newest_last = sorted((x for x in left if x["tds"] > 0), key=lambda x: (not x["invoice"], x["date"]))
    backs = [{**x, "tds": -x["tds"]} for x in left if x["tds"] < 0]
    booked = {(key_of(x["customer"]), x["invoice"].casefold()) for x in newest_last}

    def key(line: dict[str, Any], same_invoice: bool, equal: bool, same_year: bool) -> tuple:
        return (key_of(line["customer"]), line["year"] if same_year else "", line["invoice"].casefold() if same_invoice else "",
                round(line["tds"], 2) if equal else 0)
    for same_invoice, equal, same_year in ((True, True, True), (True, False, True), (True, False, False), (False, True, True), (False, False, True)):
        stacks: dict[tuple, list[dict]] = defaultdict(list)
        for line in newest_last:
            if line["tds"] >= 0.01:
                stacks[key(line, same_invoice, equal, same_year)].append(line)
        for back in backs:
            number = back["invoice"].casefold()
            if not number if same_invoice else number in invoices or (key_of(back["customer"]), number) in booked:
                continue
            stack = stacks.get(key(back, same_invoice, equal, same_year), [])
            while stack and back["tds"] >= 0.01:
                part = min(back["tds"], stack[-1]["tds"])
                stack[-1]["tds"], back["tds"] = round(stack[-1]["tds"] - part, 2), round(back["tds"] - part, 2)
                stack[-1]["evidence"] = stack[-1]["evidence"] + back["evidence"]
                if stack[-1]["tds"] < 0.01:
                    stack.pop()
    return [line for line in left if line["tds"] >= 0.01]


# --------------------------------------------------------------------------- comparing
def _credits(lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The lines of the statement, less what other lines for the same customer, section and day take back."""
    left = [{**line, "less": []} for line in lines]
    of: dict[tuple, list[dict]] = defaultdict(list)
    for line in left:
        if line["tds"] > 0:
            of[(line["tan"], line["section"], line["date"])].append(line)
    for back in (line for line in left if line["tds"] < 0):
        same = [x for x in of[(back["tan"], back["section"], back["date"])] if x["tds"] >= -back["tds"] - 0.01]
        if same:
            line = min(same, key=lambda x: x["tds"])
            for k in ("tds", "deposited", "paid"):
                line[k] = round(line[k] + back[k], 2)
            line["less"].append({"file": back["file"], "at": back["at"]})
            back["tds"] = 0
    return [line for line in left if abs(line["tds"]) >= 0.01]


def _nearest(wanted: list[tuple[int, int]], given: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Pairs two lists of (day, number), the nearest days first. Neighbours on the line of days are enough to look at."""
    line = sorted([(d, 0, i) for d, i in wanted] + [(d, 1, j) for d, j in given])
    before, after = [n - 1 for n in range(len(line))], [n + 1 for n in range(len(line))]
    heap: list[tuple[int, int, int]] = []

    def look(a: int, b: int) -> None:
        if a >= 0 and b < len(line) and line[a][1] != line[b][1] and line[b][0] - line[a][0] <= 400:
            heapq.heappush(heap, (line[b][0] - line[a][0], a, b))  # it may be reported for the next tax year, but not for any
    for n in range(len(line) - 1):
        look(n, n + 1)
    gone: set[int] = set()
    out = []
    while heap:
        _, a, b = heapq.heappop(heap)
        if a in gone or b in gone:
            continue
        gone |= {a, b}
        w, g = (a, b) if line[a][1] == 0 else (b, a)
        out.append((line[w][2], line[g][2]))
        left, right = before[a], after[b]
        if left >= 0:
            after[left] = right
        if right < len(line):
            before[right] = left
        look(left, right)
    return out


def _match(wanted: list[dict[str, Any]], given: list[dict[str, Any]]) -> None:
    """Gives each line in ``wanted`` the lines of the statement that show it, under ``credits``."""
    used: set[int] = set()
    for same_year in (True, False):
        for whole in (_whole, math.floor, math.ceil):  # one side may be rounded, up or down
            groups: dict[tuple, tuple[list, list]] = defaultdict(lambda: ([], []))
            for i, w in enumerate(wanted):
                if "credits" not in w:
                    groups[(whole(w["tds"]), w["year"] if same_year else "")][0].append((date.fromisoformat(w["date"]).toordinal(), i))
            for j, g in enumerate(given):
                if j not in used:
                    groups[(whole(g["tds"]), g["year"] if same_year else "")][1].append((date.fromisoformat(g["date"]).toordinal(), j))
            for ws, gs in groups.values():
                for i, j in _nearest(ws, gs) if ws and gs else ():
                    wanted[i]["credits"] = [given[j]]
                    used.add(j)

    for whole_year in (False, True):  # customers often report one sum for several invoices, or several for one
        for p in {_period(w, whole_year) for w in wanted if "credits" not in w}:
            left = [w for w in wanted if "credits" not in w and _period(w, whole_year) == p]
            free = [j for j, g in enumerate(given) if j not in used and _period(g, whole_year) == p]
            if free and abs(sum(w["tds"] for w in left) - sum(given[j]["tds"] for j in free)) < 1:
                for w in left:
                    w["credits"] = [given[j] for j in free]
                used |= set(free)
    for j, g in enumerate(given):
        g["used"] = j in used


def _period(line: dict[str, Any], whole_year: bool) -> tuple:
    return line["year"], 0 if whole_year else quarter(date.fromisoformat(line["date"]))


def _problem(credits: list[dict[str, Any]]) -> str:
    """Why lines of the statement cannot be claimed yet."""
    if poor := next((c["status"] for c in credits if c["status"] not in ("", "F")), None):
        return _STATUS.get(poor, f"its status is {poor}")
    short = sum(c["tds"] - c["deposited"] for c in credits)
    return f"{rupees(short)} of the tax was not deposited" if short >= 1 else ""


def _judge(item: dict[str, Any], statement: dict[str, Any] | None, today: date) -> tuple[str, str]:
    if credits := item.get("credits"):
        if problem := _problem(credits):
            return "not_final", f"The statement shows it, but {problem}"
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
    if statement["unread"]:
        n = statement["unread"]
        return "unread", f"The statement does not show it, but {n:,} {'line' if n == 1 else 'lines'} of the file could not be read. Repair the file first"
    return "missing", "The statement has no such sum from this customer"


def _said(day: date | None) -> str:
    return f"{day.day} {day:%b %Y}" if day else "an unknown day"


def compare(records: list[dict[str, Any]], files: list[dict[str, Any]], links: dict[str, str], today: date) -> dict[str, Any]:
    """Everything the page shows. ``files`` are the rows of ``tds_files``, ``links`` says which customer a TAN is."""
    statements = {f["year"]: f for f in files if f["kind"] == "statement"}
    books = [line for f in files if f["kind"] == "books" for line in f["lines"]]
    credits = _credits([line for f in statements.values() for line in f["lines"]])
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
    other: dict[str, list[dict[str, str]]] = defaultdict(list)
    for u in unknown:
        for m in u["maybe"]:
            if m["equal_sums"]:
                other[m["customer"]].append({"tan": u["tan"], "name": u["name"]})
    for p in parties:  # before writing to a customer, look whether it reports under another name
        p["maybe"] = other[p["customer"]] if p["ask"] else []
    called = {c["tan"]: c["name"] for c in credits}
    return {"parties": parties, "unknown": unknown,
            "ignored": [{"tan": t, "name": called[t]} for t, o in owner.items() if o == ""],
            "customers": sorted(names.values(), key=str.casefold),
            "totals": {k: round(sum(p[k] for p in parties), 2) for k in (*STATES, "ask", "extra_sum")}}


def _shown(c: dict[str, Any]) -> dict[str, Any]:
    return {**{k: v for k, v in c.items() if k != "used"}, "section_name": section_name(c["section"]), "problem": _problem([c])}


def _unknown(credits: list[dict[str, Any]], owner: dict[str, str | None], parties: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Customers of the statement that the books do not know by that name, with who they may be. A person decides."""
    sums: dict[tuple, set[str]] = defaultdict(set)  # sums, and totals of a quarter or a year, that are still looked for
    words: dict[str, set[str]] = defaultdict(set)
    for p in parties:
        for word in p["key"].split():
            words[word].add(p["customer"])
        for key in _sums([i for i in p["items"] if i["state"] != "found"]):
            sums[key].add(p["customer"])
    lines: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for c in credits:
        if owner[c["tan"]] is None:
            lines[c["tan"]].append(c)
    out = []
    for tan, own in lines.items():
        keys = _sums(own)
        equal = Counter(n for key in keys if len(key) == 1 for n in sums.get(key, ()))
        for n in {n for key in keys if len(key) > 1 for n in sums.get(key, ())} - set(equal):
            equal[n] = 1
        shared = Counter(n for word in set(key_of(own[0]["name"]).split()) for n in words.get(word, ()))
        best = sorted({*equal, *shared}, key=lambda n: (-equal[n], -shared[n], n))[:3]
        out.append({"tan": tan, "name": own[0]["name"], "tds": round(sum(c["tds"] for c in own), 2), "lines": len(own),
                    "years": sorted({c["year"] for c in own}), "problem": _problem(own),
                    "maybe": [{"customer": n, "equal_sums": equal[n], "shared_words": shared[n]} for n in best]})
    return sorted(out, key=lambda u: -u["tds"])


def _sums(lines: list[dict[str, Any]]) -> set[tuple]:
    """The sums by which lines can be matched: each one, and the total of several in a quarter or a year."""
    out: set[tuple] = {(_whole(line["tds"]),) for line in lines}
    for whole_year in (False, True):
        total: dict[tuple, list[float]] = defaultdict(list)
        for line in lines:
            total[_period(line, whole_year)].append(line["tds"])
        out |= {(*p, n) for p, t in total.items() for n in (math.floor(sum(t)), math.ceil(sum(t)))}  # less than a rupee apart share one
    return out


# --------------------------------------------------------------------------- what to do next
def _asked_for_all(party: dict[str, Any], asked: float) -> bool:
    return party["ask"] < asked + 1


def next_step(party: dict[str, Any], made_on: str | None, asked: tuple[date, float] | None, today: date) -> tuple[str, date | None]:
    """What to do about a customer now, and from which day. ``asked`` is the day of the last letter and its sum.

    A reminder needs a statement that was made after the customer had time to correct. An older one cannot show that it did."""
    if not party["ask"]:
        return "", None
    if not party["fix_by"]:
        return "too_late", None
    if asked is None or not _asked_for_all(party, asked[1]):  # never asked, or more is missing since
        return "write", None
    again = asked[0] + timedelta(days=REMIND_AFTER)
    if today < again:
        return "wait", again
    return ("remind" if (_day(made_on) or date.min) >= again else "check"), None


def same_until(party: dict[str, Any], today: date) -> date:
    """The last day on which this customer's figures and next step stay as they are, if no file and no letter is added."""
    changes = [date.fromisoformat(party["next_on"])] if party["next_on"] else []
    for i in party["items"]:
        changes += [date.fromisoformat(i["report_due"]) + timedelta(days=DAYS_TO_SHOW + 1), date.fromisoformat(i["fix_by"]) + timedelta(days=1)]
    return min((d for d in changes if d > today), default=date.max) - timedelta(days=1)


# --------------------------------------------------------------------------- the letter
def letter(party: dict[str, Any], made_on: str | None, asked: tuple[date, float] | None = None, company: str = "") -> dict[str, str]:
    """What to write to a customer, from the figures alone. A person reads it, changes it and sends it."""
    new = party["year"] >= "2026-27"
    form, paper = ("Form 168", "Form 131") if new else ("Form 26AS", "Form 16A")
    seen = f" of {_said(_day(made_on))}" if made_on else ""
    again = asked is not None and _asked_for_all(party, asked[1])
    text = ["Hello,"]
    if asked and again:
        text.append(f"This is a reminder of our letter of {_said(asked[0])}.")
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
    text.append("Thank you." + (f"\n\nFor {company}" if company else ""))
    return {"subject": f"{'Reminder: ' if again else ''}TDS missing in our {form} for {party['year']}: {rupees(party['ask'])}", "message": "\n\n".join(text)}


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
    text = ["^Form 26AS^", "",
            "File Creation Date^Permanent Account Number (PAN)^Current Status of PAN^Financial Year^Assessment Year^Name of Assessee^Address Line 1^Statecode^Pin Code",
            f"{made:%d-%m-%Y}^NOT A REAL PAN^Active^{year}^{start + 1}-{(start + 2) % 100:02d}^SAMPLE SOFTWARE SERVICES (MADE UP)^^^", "",
            "^PART-I - Details of Tax Deducted at Source^",
            "Sr. No.^Name of Deductor^TAN of Deductor^^^^^Total Amount Paid / Credited(Rs.)^Total Tax Deducted(Rs.)^Total TDS Deposited(Rs.)"]
    for n, (name, tan, lines) in enumerate(given, start=1):
        text += [f"{n}^{name}^{tan}^^^^^{sum(x[1] for x in lines)}.00^{sum(x[2] for x in lines)}.00^{sum(x[2] for x in lines)}.00^",
                 "^Sr. No.^Section^Transaction Date^Status of Booking^Date of Booking^Remarks^Amount Paid / Credited(Rs.)^Tax Deducted(Rs.)^TDS Deposited(Rs.)"]
        text += [f"^{k}^{'194A' if 'BANK' in name else '194J'}^{day:%d-%b-%Y}^{status}^{min(report_due(day), made):%d-%b-%Y}^-^{paid}.00^{tds}.00^{tds}.00^"
                 for k, (day, paid, tds, status) in enumerate(lines, start=1)] + [""]
    paid_in_all, tds_in_all = (sum(x[1] for *_, lines in given for x in lines), sum(x[2] for *_, lines in given for x in lines))
    text += [f"^Gross Total Across Deductor(s)^^^^^^{paid_in_all}.00^{tds_in_all}.00^{tds_in_all}.00^", "",
             "^PART-II - Details of Tax Deducted at Source for 15G / 15H^",
             "Sr. No.^Name of Deductor^TAN of Deductor^^^^^Total Amount Paid / Credited(Rs.)^Total Tax Deducted(Rs.)^Total TDS Deposited(Rs.)", "^No Transactions Present^"]
    return records, "\n".join(text).encode(), "\n".join(",".join(row) for row in ledger).encode()

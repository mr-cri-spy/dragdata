"""Questions about numbers that nobody has saved a metric for: "who owes the most", "total sales by customer in October".

The question is read word by word against the names and the values of the workspace. It is answered only if every word
of it means something here, because a total that quietly leaves out "in Pune" looks as right as the true one. Otherwise
the answer names the words that were not understood. What was read is always said with the number, and a person can
keep it as a metric. No model is called.
"""
from __future__ import annotations

import re
import secrets
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import Decimal
from time import monotonic
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import db as T
from . import formulas as F
from . import graphops as G
from . import interfaces as I
from . import linked as L
from . import measures as M
from . import value_links
from .actions import ActionError, _number, compare
from .profiling import tokens
from .visibility import View

FIRST = 5  # groups that are said; the table has the others
MAX_TEXTS = 12  # properties in which a name from the question is looked for
NUMBERS = ("integer", "decimal")
TOO_MUCH = 10 ** 18  # no amount is that large, and a database could not compare it

ADD = {"total", "sum", "overall", "altogether"}
MEAN = {"average", "avg", "mean"}
MOST = {"most", "highest", "biggest", "largest", "top", "best", "maximum", "max"}
LEAST = {"least", "fewest", "lowest", "smallest", "minimum", "min"}
EACH = {"by", "per", "each", "every", "wise"}
EVERY = {"day": "day", "daily": "day", "week": "week", "weekly": "week", "month": "month", "monthly": "month",
         "quarter": "quarter", "quarterly": "quarter", "year": "year", "yearly": "year"}
# Words without which a question means the same. "Not", "and" and "without" are not among them.
SMALL = {"the", "a", "an", "of", "for", "to", "in", "on", "is", "are", "was", "were", "what", "which", "who", "whom", "show", "me", "list",
         "all", "does", "do", "did", "has", "have", "had", "from", "there", "please", "get", "give", "tell", "how", "much", "many", "number",
         "count", "we", "us", "our", "i", "my", "s", "so", "far", "now", "currently", "still", "been", "be", "it", "with", "at", "money",
         "records", "record", "than", "that", "rs", "inr", "where", "whose"}
OWE = {"owe", "owes", "owed", "owing", "pending", "outstanding", "unpaid", "due", "dues"}
OWED = {"pending", "outstanding", "due", "unpaid", "receivable", "payable", "open", "owed", "balance"}
# What people say, and the kinds of record that they mean by it.
SAYS = {**dict.fromkeys(("sold", "sell", "selling", "turnover", "revenue", "billed", "invoiced"), {"sale", "invoice", "order"}),
        **dict.fromkeys(("bought", "buy", "buying", "purchased"), {"purchase"}),
        **dict.fromkeys(("received", "receive", "collected", "collection"), {"receipt"}),
        **dict.fromkeys(("paid", "pay", "pays"), {"receipt", "payment"}),
        **dict.fromkeys(("spent", "spend"), {"expense", "payment"}),
        **dict.fromkeys(("bill", "bills"), {"bill", "invoice"}),
        **dict.fromkeys(("sale", "sales"), {"invoice"})}
SELLING = {"sold", "sell", "selling", "turnover", "revenue", "billed", "invoiced", "sale", "sales"}
BUYER, SELLER = {"customer", "client", "buyer", "debtor"}, {"supplier", "vendor", "seller", "creditor"}
ANYONE = {"party", "particular", "ledger"}
STAFF = {"employee", "staff", "assignee", "salesman", "salesperson", "engineer", "technician", "worker", "driver", "executive", "agent", "member"}
# Who did it is no customer, and the verb says nothing else: "who took the most leave", "how many hours did Ravi work". Elsewhere such a word can be
# part of a name or a status, as in "Work From Home" or "how many leaves are taken".
_DID = re.compile(r"\b(who (?:(?:has|have|had) )?|(?:did|does|do|has|have|had) (?!been\b)(?:[^?]*? )?)(took|takes?|taken|work(?:s|ed)?|log(?:s|ged)?|spen[dt]s?)\b"
                  r"(?=\s*(?:[?.!,]|$|the|most|least|fewest|more|less|over|above|below|under|in|on|at|for|this|last|since|during|between|from|with|by|per|each|every|as)(?:\W|$))")
TIME = {"day", "hour"}
AWAY = {"leave", "absence", "holiday"}  # its days are not worked
GOODS = {"item", "product", "good", "material", "article"}
FILE_WORDS = {"register", "report", "list", "sheet", "export", "data", "statement", "of", "wise", "all", "file", "xlsx", "csv", "xls", "table"}
NO_MONEY = {"tax", "gst", "cgst", "sgst", "igst", "vat", "tds", "cess", "discount", "rate", "price", "percent", "percentage", "limit", "round",
            "off", "opening", "closing", "balance", "days", "qty", "quantity", "id", "no", "number", "paid", "pending", "outstanding"}
MONEY = {"total": 4, "amount": 4, "gross": 3, "grand": 3, "value": 2, "net": 1, "taxable": -1}
ABOVE_NAMES = {"earning", "deduction", "allowance", "tax", "amount", "detail"}  # in a heading of two lines, over Basic, PF or Central Tax
CURRENCY = {"rs", "inr", "rupee", "rupees"}  # "Budget (Rs.)" is the budget
# What a date tells by being there: an invoice with "Paid on" is paid, and a ticket without "Closed" is open.
DONE = {w: {w} for w in ("paid", "closed", "resolved", "completed", "delivered", "returned", "cleared")}
NOT_YET = {"open": {"closed", "resolved", "completed"}, "unpaid": {"paid"}, "unresolved": {"resolved"}, "incomplete": {"completed"},
           "undelivered": {"delivered"}, "uncleared": {"cleared"}}
ENDS = {"close": "closed", "resolve": "resolved", "complete": "completed", "deliver": "delivered", "return": "returned", "clear": "cleared", "pay": "paid"}
_TAKES = re.compile(r"\b(?:how (?:many days|long|much time)|(?:the )?(?:number of )?(?:days|time))\s+(?:(?:does|do|did) (?:it|we|they) take |(?:it|we|they) (?:takes?|took) |taken )?to (" + "|".join(ENDS) + r")\b")
# "The latest invoice", "last order of Kora", "when was the first visit": the day, and which record it is. "Last week" is a time, and "last 3" a number.
_NEWEST = re.compile(r"\b(?:(latest|newest|most recent|last)|(oldest|earliest|first))\b(?! (?:\d|few|week|month|quarter|half|year|day|time|financial|fy|name)s?\b|\s*$)")
# "The most expensive project" and "the cheapest item" are about a price, a cost or a budget.
_DEAR = re.compile(r"\b(?:(most expensive|costliest|priciest|dearest)|(least expensive|cheapest))\b")
DEAR = {"price", "cost", "mrp", "budget", "charge", "fare", "fee", "rent"}
COUNTED = {"quantity": "qty", "units": "qty", "pieces": "qty", "qty": "qty"}

_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")
_MONTH = "|".join(f"{m}|{m[:3]}" for m in _MONTHS) + "|sept"
_BIG = {"lakh": 100_000, "lakhs": 100_000, "lac": 100_000, "crore": 10_000_000, "crores": 10_000_000, "thousand": 1_000, "k": 1_000, "million": 1_000_000}
_ABOVE = re.compile(r"\b(?:by )?(above|over|more than|greater than|exceeding|at least|below|under|less than|at most)\s+(?:rs\.?\s*|inr\s*|₹\s*)?"
                    r"(\d[\d,]*(?:\.\d+)?)(?:\s*(lakhs?|lac|crores?|thousand|k|million)\b)?(\s*days?\b)?")
_OPS = {"above": "gt", "over": "gt", "more than": "gt", "greater than": "gt", "exceeding": "gt", "at least": "gte",
        "below": "lt", "under": "lt", "less than": "lt", "at most": "lte"}
# "Below reorder level": another column of the same record instead of a number.
_BESIDE = re.compile(r"\b(?:" + "|".join([*_OPS, "higher than", "lower than", "exceeds?", "beyond"]) + r")\b")
_BESIDE_OPS = {**_OPS, "higher than": "gt", "exceed": "gt", "exceeds": "gt", "beyond": "gt", "lower than": "lt"}
# "Clients without invoices", "which customers have no orders", "how many projects have tickets": whether anything is linked.
_LINKED = re.compile(r"(.+?) (?:(?:that |who |which )?(?:(?:do|does|did) not have|don't have|doesn't have|have no|has no|had no|having no)|without|with no)(?: any| a| an)? ([^\W\d_]+)"
                     r"|(.+?) (?:(?:that |who |which )?(?:have|has)|with)(?: any| a| an)? ([^\W\d_]+)")
LEADS = {"the", "its", "their", "a", "an", "of", "own"}  # can stand between "below" and the name of the column
LIMITS = {"minimum", "min", "maximum", "max"}  # right after it, these belong to a name such as Minimum Stock
# What is meant by it when only the other side is named: stock against a level, and what is owed against a limit.
AGAINST = (({"level", "reorder", "safety", *LIMITS}, {"qty", "quantity", "stock", "closing", "balance", "available", "hand"}), ({"limit"}, OWED))


@dataclass
class _Asked:
    """What the question asks, before it is known what it is about."""
    words: list[str]  # in order, without what is read already
    most: bool = False
    least: bool = False
    top: int | None = None
    add: bool = False
    mean: bool = False
    counts: bool = False
    owes: bool = False
    overdue: bool = False
    late: int = 0  # by more than so many days
    doing: str = ""  # what somebody did, such as took or worked
    many: str = ""  # the word after "most", "fewest" or "how many": what there are many of
    compare: tuple[str, int | float] | None = None
    since: date | None = None
    before: date | None = None
    period: str = ""
    beside: tuple[str, int, int] | None = None  # how a column is compared with another, and where the words for that stand
    until: str = ""  # "days to close a ticket": what ends the days that are asked for
    newest: str = ""  # the word for the latest or the first one
    newest_is: str = ""  # max or min
    dear: bool = False  # by what it costs
    plain: bool = True  # more is asked than that comparison


@dataclass
class _Read:
    """The question as it is understood for one type of record."""
    about: I.Target
    score: int
    definition: dict = field(default_factory=dict)
    unread: list[str] = field(default_factory=list)
    either: str = ""  # why it can mean two things
    notes: list[str] = field(default_factory=list)
    having: tuple[str, int | float] | None = None  # which groups are meant
    over: dict[str, _Over] = field(default_factory=dict)  # by name, the values of linked records that it can use
    beyond: int = 0  # how many records have the latest or the first day
    days: dict[str, str] = field(default_factory=dict)  # by name, the formula of the days that something took
    beside: dict[str, tuple[str, str, tuple[str, str]]] = field(default_factory=dict)  # by name, a comparison of two columns, the same in words, and the two


@dataclass(frozen=True)
class _Over:
    """A property of the one record that each of these is linked to, such as the city of the customer of a sale."""
    name: str  # what it is called among the properties of a record
    type_id: str
    type_name: str
    prop: str
    formula: str


def _one(word: str) -> str:
    return I.singular(word) if len(word) > 3 and not word.endswith("ss") else word


def _words(name: str) -> list[str]:
    """The words of a name. "Party's Name" is kept as ``partySName``."""
    words = [w for w in tokens(re.sub(r"([A-Z])([A-Z][a-z])", r"\1 \2", name)) if w != "s"]
    return [w for w in words if w not in CURRENCY] or words


def _names(name: str) -> set[str]:
    return {_one(w) for w in _words(name)}


def _plainly(name: str) -> str:
    return " ".join(_words(name))


def _told_by(props: Iterable[dict], words: set[str]) -> list[str]:
    """The dates that say when it was paid, closed or the like, such as ``paidOn`` or ``closed``."""
    return [p["name"] for p in props if p.get("type") in M.DATED and set(_words(p["name"])) - {"on", "at", "date", "time", "day"} in [{w} for w in words]]


def _flags(props: Iterable[dict]) -> dict[str, str]:
    """The yes-or-no columns by what they are called."""
    return {_plainly(p["name"]): p["name"] for p in props if p.get("type") == "boolean"}


# --------------------------------------------------------------------------- what is asked
def _month(text: str) -> int:
    return next(i for i, m in enumerate(_MONTHS, 1) if m.startswith(text[:3]))


def _first(year: int, month: int) -> date:
    return date(year + (month - 1) // 12, (month - 1) % 12 + 1, 1)


def _period(q: str, today: date) -> tuple[date | None, date | None, str]:
    """The days that a question is about, from the first until before the last, and the question without them."""
    for pattern, days in (
            (r"\b(?:in |for |during )?(?:fy|financial year) ?(20\d\d) ?[-/] ?(?:20)?(\d\d)\b",
             lambda m: (date(int(m[1]), 4, 1), date(int(m[1]) + 1, 4, 1)) if (int(m[1]) + 1) % 100 == int(m[2]) else None),
            (rf"\b(?:in |for |during |of )?({_MONTH}),? (20\d\d)\b", lambda m: (_first(int(m[2]), _month(m[1])), _first(int(m[2]), _month(m[1]) + 1))),
            (rf"\b(?:in|for|during) ({_MONTH})\b",
             lambda m: (lambda y: (_first(y, _month(m[1])), _first(y, _month(m[1]) + 1)))(today.year - (_month(m[1]) > today.month))),
            (r"\b(?:in |for |during )?(?:the )?(?:last|past) (\d{1,3}) days\b", lambda m: (today - timedelta(int(m[1]) - 1), today + timedelta(1))),
            (r"\b(?:in |for |during )?this month\b", lambda m: (_first(today.year, today.month), _first(today.year, today.month + 1))),
            (r"\b(?:in |for |during )?last month\b", lambda m: (_first(today.year - (today.month == 1), (today.month - 2) % 12 + 1), _first(today.year, today.month))),
            (r"\b(?:in |for |during )?this year\b", lambda m: (date(today.year, 1, 1), date(today.year + 1, 1, 1))),
            (r"\b(?:in |for |during )?last year\b", lambda m: (date(today.year - 1, 1, 1), date(today.year, 1, 1))),
            (r"\b(?:for )?today\b", lambda m: (today, today + timedelta(1))),
            (r"\b(?:for )?yesterday\b", lambda m: (today - timedelta(1), today)),
            (r"\b(?:in|for|during) (20\d\d)\b", lambda m: (date(int(m[1]), 1, 1), date(int(m[1]) + 1, 1, 1)))):
        if (m := re.search(pattern, q)) and (found := days(m)):
            return *found, q[:m.start()] + " " + q[m.end():]
    return None, None, q


def _asked(question: str, today: date) -> _Asked | None:
    """None for a question that does not ask for a number, which is then answered as before."""
    q = re.sub(r"[’']", "'", question.casefold())
    q = re.sub(r"\b(?:(?:has|have|had|did|do|does|is|are) ?(?:not|n't)(?: yet)?|not|never) (?:yet )?(?:been )?(?:paid|pay|settled)\b(?: yet)?|\byet to (?:be paid|pay)\b", " owes ", q)
    q = re.sub(r"\bpast (?:its |their )?due(?: date)?\b|\bover-due\b", " overdue ", q)
    a = _Asked([])
    a.since, a.before, q = _period(q, today)
    if m := _TAKES.search(q):
        a.until = m[1]
        q = q[:m.start()] + " " + q[m.end():]
        q = re.sub(r"\blongest\b", " highest ", re.sub(r"\bshortest\b", " lowest ", q))
    if m := _DEAR.search(q):
        a.dear = True
        q = q[:m.start()] + (" highest " if m[1] else " lowest ") + q[m.end():]
    q = re.sub(r"\b(?:came|comes?|coming) (?=(?:in )?(?:from|through|via)\b)", " ", q)  # leads that came from a fair are those of the fair
    if (m := _DID.search(q)) and (not m[2].startswith("spen") or re.search(r"\b(?:hours?|days?)\b", q)):  # what was spent otherwise is money
        a.doing, q = m[2], q[:m.start(2)] + " " + q[m.end(2):]
    if m := _ABOVE.search(q):
        exact = Decimal(m[2].replace(",", "")) * _BIG.get(m[3] or "", 1)  # a float would change a long number
        if exact >= TOO_MUCH:
            return None
        n: int | float = int(exact) if exact == int(exact) else float(exact)
        if m[4]:
            if "overdue" not in q or _OPS[m[1]] != "gt" or n > 36_500 or n != int(n):
                return None
            a.late = int(n)
        else:
            a.compare = (_OPS[m[1]], n)
        q = q[:m.start()] + " " + q[m.end():]
    a.counts = bool(re.search(r"\b(?:how many|number of|count of)\b", q))
    if m := re.search(r"\b(?:most|fewest|least|how many|number of|count of)\s+([^\W\d_]+)", q):
        a.many = m[1]
    much = bool(re.search(r"\bhow much\b", q))
    if m := re.search(r"\btop (\d{1,2})\b|\b(\d{1,2}) (?=(?:" + "|".join(MOST | LEAST) + r")\b)", q):
        a.top = int(m[1] or m[2])
        q = q[:m.start()] + (" top " if m[1] else " ") + q[m.end():]
    recent = bool(re.search(r"\bmost recent\b", q))
    each = False
    beside = None if a.compare or a.late else _BESIDE.search(q)
    for found in re.finditer(r"[^\W_]+(?:[./&][^\W_]+)*", q):
        w = found[0]
        if beside and beside.start() <= found.start() < beside.end():
            start = a.beside[1] if a.beside else len(a.words)
            a.beside = (_BESIDE_OPS[beside[0]], start, len(a.words) + 1)
            a.words.append(w)
            continue
        if beside and a.beside and w in LIMITS and set(a.words[a.beside[2]:]) <= SMALL | LEADS:
            a.words.append(w)
            continue
        a.add, a.mean = a.add or w in ADD, a.mean or w in MEAN
        a.most, a.least = a.most or w in MOST and not (recent and w == "most"), a.least or w in LEAST
        each = each or w in EACH or w in EVERY
        a.owes, a.overdue = a.owes or w in OWE, a.overdue or w == "overdue"
        if w not in ADD | MEAN | MOST | LEAST and w != "overdue":
            a.words.append(w)
    if a.most and a.least or a.mean and a.add or a.top == 0:
        return None
    if a.until and not (a.add or a.most or a.least):
        a.mean = True  # how long it takes is how long it takes on average
    wants = a.add or a.mean or a.most or a.least or much or each or a.owes or a.overdue or a.since or a.compare
    if (m := _NEWEST.search(q)) and not (a.add or a.mean or a.most or a.least or much or each or a.counts or a.compare or a.beside or a.until) \
            and not {"who", "whom", "and", "or"} & set(a.words):
        a.newest, a.newest_is, wants = m[0].split()[-1], "max" if m[1] else "min", True
        gone = m[0].split()
        a.words = [w for w in a.words if w not in gone and w != "when"]
    a.plain = bool(wants or a.counts)
    return a if a.plain or a.beside else None


# --------------------------------------------------------------------------- what it is about
def _pick(props: Iterable[dict], words: set[str], floor: float = -1) -> list[str]:
    """The property that one of the words names, rather its name than its number. Several if they fit as well, as a billing and a shipping city do."""
    marks = {"id", "no", "number", "code", "gstin", "uin", "phone", "email", "type", "city", "address"} - words
    fits = [(("name" in (n := _names(p["name"]))) * 2 - len(n & marks) * 3 - len(n) / 10, p["name"])
            for p in props if _names(p["name"]) & words and p.get("type") not in (*NUMBERS, *M.DATED)]
    best = max((f[0] for f in fits), default=floor)
    return [name for fit, name in fits if fit == best] if best > floor else []


def _money(props: list[dict]) -> list[str]:
    """The column that holds what a record is worth, or several that could be."""
    worth = {p["name"]: sum(MONEY.get(w, 0) for w in n) for p in props
             if p.get("type") in NUMBERS and not (n := _names(p["name"])) & NO_MONEY and n & MONEY.keys()}
    return [k for k, v in worth.items() if v == max(worth.values())]


def _kin(one: str) -> set[str]:
    """What else a column with these is called: the customer of a sale is a party or a particular in many exports."""
    return BUYER | ANYONE if one in BUYER else SELLER | ANYONE if one in SELLER else BUYER | SELLER | ANYONE if one == "party" else GOODS if one in GOODS else {one}


def _over_links(conn: Connection, ws: str, row: dict, view: View) -> dict[str, _Over]:
    """The text properties of linked records, where no record of this type is linked to two: then there is one value to tell."""
    types, links = G._type_map(conn, ws), list(G._link_type_map(conn, ws).values())
    every, out = L.ends(types, links, row["id"]), {}
    said = {(n["link"], n["type_id"]): n["use"] for n in L.names(every)}  # links to two types can have the same name
    own, k = {p["name"] for p in row["properties"]}, T.links.c
    for e in every:
        if (e.link, e.type_id) not in said or e.type_id in view.closed:
            continue
        mine = k.source_id if e.own == "source" else k.target_id
        if conn.execute(sa.select(mine).where(k.workspace_id == ws, k.link_type_id == e.link_type_id, k.status == "active")
                        .group_by(mine).having(sa.func.count() > 1).limit(1)).first():
            continue
        alone = sum(x.type_id == e.type_id for x in every) == 1
        lead = re.sub(r"\W", "", e.type_name if alone else e.link)
        for p in types[e.type_id]["properties"]:
            prop = p["name"]
            if p.get("type") not in ("text", None) or view.hides(e.type_id, prop):
                continue
            full = lead[:1].lower() + lead[1:] + prop[:1].upper() + prop[1:]
            short = prop if alone and _names(e.type_name) <= _names(prop) else full
            if name := next((n for n in (short, full) if n not in own and n not in out), None):
                out[name] = _Over(name, e.type_id, e.type_name, prop, f"value_of({said[e.link, e.type_id]}, {L.written(prop)})")
    return out


def _in_full(a: _Asked, props: list[dict]) -> tuple[list[str], set[str]]:
    """A property of several words that "by billing city" names in full, and the words that do."""
    found = [(len(name), p["name"], a.words[i:i + len(name)]) for p in props if p.get("type") not in (*NUMBERS, *M.DATED)
             and len(name := [_one(w) for w in _words(p["name"])]) > 1
             for i in range(1, len(a.words)) if a.words[i - 1] in EACH | {"which", "what"} and [_one(w) for w in a.words[i:i + len(name)]] == name]
    _, prop, words = max(found, default=(0, "", []))
    return [prop] if prop else [], set(words)


def _spelled(a: _Asked, over: dict[str, _Over]) -> tuple[list[str], set[str]]:
    """The values that "by customer city", "by the customer's city" or "by city of the customer" can name, and the words that do."""
    words = [w for w in a.words if w not in ("the", "our", "s")]
    for i in range(len(words)):
        if i and words[i - 1] not in EACH | {"which", "what"}:
            continue
        here = [_one(w) for w in words[i:i + 6]]
        found: list[tuple[str, int]] = []
        for o in over.values():
            what, whose = [_one(w) for w in _words(o.prop)], [_one(w) for w in _words(o.type_name)]
            owners = [whose, *([x] for x in (_kin(whose[0]) & (BUYER | SELLER) if len(whose) == 1 and whose[0] in BUYER | SELLER else ()))]
            found += [(o.name, len(x)) for y in owners for x in (y + what, [*what, "of", *y]) if here[:len(x)] == x]
        if found:
            size = max(n for _, n in found)
            return sorted({name for name, n in found if n == size}), set(words[i:i + size])
    return [], set()


def _two_columns(a: _Asked, props: list[dict], taken: set[str]) -> tuple[str, str, set[int], str] | None:
    """The two columns that "qty below reorder level" compares, the places of the words that say so, and why it can mean several things."""
    assert a.beside is not None
    op, start, end = a.beside
    numbers = [p["name"] for p in props if p.get("type") in NUMBERS]
    lead = 0
    while end + lead < len(a.words) and a.words[end + lead] in LEADS:
        lead += 1
    after = [_one(w) for w in a.words[end + lead:end + lead + 5]]
    right: list[str] = []
    size = 0
    for n in range(len(after), 0, -1):
        words = after[:n]
        if right := [p for p in numbers if [_one(w) for w in _words(p)] == words] or [p for p in numbers if set(words) <= _names(p)]:
            size = n
            break
    if not right:
        return None
    if len(right) > 1:
        return "", "", set(), " or ".join(map(_plainly, right[:3]))
    others = [p for p in numbers if p != right[0]]
    before = [i for i in range(start) if a.words[i] not in SMALL]
    said = set(range(start, end + lead + size))

    def counted(words: Iterable[str]) -> list[str]:
        return [COUNTED.get(w, _one(w)) for w in words]

    fits_best: list[tuple[tuple[int, bool], str]] = []  # the longest name, and as it is written rather than "quantity" for qty
    for p in others:
        its, ends = _words(p), [a.words[i] for i in before[-len(_words(p)):]]
        if counted(its) == counted(ends):
            fits_best.append(((len(its), [_one(w) for w in its] == [_one(w) for w in ends]), p))
    best = max((fit for fit, _ in fits_best), default=None)
    named = [p for fit, p in fits_best if fit == best]
    if len(named) > 1:
        return "", "", set(), " or ".join(map(_plainly, named[:3]))
    if named:
        rest = set(counted(a.words[i] for i in before[:-len(_words(named[0]))]))
        # "Total closing qty below reorder level" asks for the total of that column too. "Total amount of items with closing qty below
        # reorder level" does not, as it names what to add up before.
        other = rest & MONEY.keys() or any(set(counted(_words(p))) <= rest | {"total"} for p in numbers)
        if other or not (a.add or a.mean or a.most or a.least):
            said |= set(before[-len(_words(named[0])):])
        return named[0], right[0], said, ""
    limits, usual = next(((name, mine) for name, mine in AGAINST if _names(right[0]) & name), (set(), set()))
    fits = [p for p in others if _names(p) & usual and not _names(p) & limits] or others
    if not fits:
        return None
    return fits[0], right[0], said, "" if len(fits) == 1 else f"{' or '.join(map(_plainly, fits[:3]))} compared with {_plainly(right[0])}"


def _read(a: _Asked, t: I.Target, row: dict, files: set[str], view: View, over: dict[str, _Over] | None = None) -> _Read | None:
    """How the question reads if it is about this type, or None if nothing in it is."""
    props = [p for p in t.properties if not t.hides(view, p["name"])]
    own = _names(t.name)
    over = over or {}
    beyond = [{"name": o.name, "type": "text"} for o in over.values()]
    r, score = _Read(t, 0, over=over), 0
    figures = [p for p in props if p.get("type") in NUMBERS and p["name"] != row["key_property"]]  # the number of a ticket is its name and no amount
    two = _two_columns(a, props, own) if a.beside else None
    conditions: list[dict] = []
    if a.beside and not two and not a.plain:
        return None
    if two and a.beside:
        op = a.beside[0]
        mine, other, said_so, r.either = two
        a = replace(a, words=[w for i, w in enumerate(a.words) if i not in said_so])
        score += 4
        if mine:
            sign = {"gt": ">", "gte": ">=", "lt": "<", "lte": "<="}[op]
            long = f"{mine}{SIGNS[op].title().replace(' ', '')}{other[:1].upper()}{other[1:]}"[:100]  # a condition takes 120
            name, again = long, 1
            while any(p["name"] == name for p in t.properties):
                again += 1
                name = f"{long}{again}"
            r.beside[name] = (f"if({L.written(mine)} {sign} {L.written(other)}, 'yes', 'no')", f"{_plainly(mine)} is {SIGNS[op]} {_plainly(other)}", (mine, other))
            conditions.append({"property": name, "op": "eq", "value": "yes"})
    left = list(a.words)
    used: set[str] = set()

    def take(words: Iterable[str]) -> None:
        nonlocal left
        gone = set(words)
        left = [w for w in left if w not in gone]

    # The kind of record, by its own name, by what its files are called, or by what people say for it.
    asked = {w: {_one(w)} | SAYS.get(w, set()) for w in left}
    if own & AWAY and a.doing[:3] in ("wor", "log"):
        return None
    if {"who", "whom"} & set(left) and not {"we", "i", "us"} & set(left):  # who bought is a customer, and whom we bought from is not
        asked |= {w: SAYS["sold"] for w in left if w in ("bought", "buy", "buys")}
    columns = {x for p in t.properties for x in _names(p["name"])}
    if columns & SELLER and not columns & BUYER:  # the invoices of suppliers, as in a GSTR-2B, are no sales
        asked |= {w: {_one(w)} for w in asked if w in SELLING}
    named = [w for w, means in asked.items() if means & (own | files)]
    if own <= {_one(w) for w in named}:
        score += 5
    elif own <= {x for w in named for x in asked[w]}:
        score += 4
    elif any(asked[w] & files for w in named):
        score += 3
    elif named:
        score += 1
    # A number that the question names, all of its name.
    number, best = None, 0
    plain = {x for w in a.words for x in (_one(w), COUNTED.get(w, _one(w)))} | ({"total"} if a.add else set())
    for p in figures:
        words = _names(p["name"])
        if words <= plain and len(words) > best and words != {"total"}:
            number, best = p["name"], len(words)
    if number is None:  # "total PF" is the column PF that stands under Deductions
        parts_of = [p["name"] for p in figures if (n := _names(p["name"])) - plain <= ABOVE_NAMES
                    and n & plain - ABOVE_NAMES - MONEY.keys() and n - plain]
        number = parts_of[0] if len(parts_of) == 1 else None
    about = own <= {x for w in named for x in asked[w]}
    if a.newest and (not about or any(a.newest in _words(p["name"]) for p in props)):
        return None
    if a.dear and number is None:
        could = [p["name"] for p in figures if _names(p["name"]) & DEAR]
        number = could[0] if could else None
        if len(could) > 1:
            r.either = f"{' or '.join(map(_plainly, could[:3]))} of a {_plainly(t.name)}"
    if number is None and about and own & AWAY and any(w == _one(w) for w in named):  # "the most leave" is the most days of it, and "the most leaves" the number of them
        lasts = [p["name"] for p in figures if (n := _names(p["name"]) - own - {"no", "of", "number", "total"}) and n <= TIME]
        number = lasts[0] if len(lasts) == 1 and not a.counts else None
    many = _one(COUNTED.get(a.many, a.many))
    if a.counts and number and many in _names(number) and a.many not in named:  # "how many days of leave" are added up
        a = replace(a, counts=False, add=True)
    elif (a.most or a.least) and a.many in named and about and a.many != _one(a.many) and a.many not in SELLING and not (number and _names(number) & plain - own):
        a, number = replace(a, counts=True), None  # "the most tickets"
    if number and not a.counts:
        score += 2
        used |= {w for w in left if _one(COUNTED.get(w, w)) in _names(number)}
    notes: list[str] = []
    began = ended = ""
    counted = [p["name"] for p in figures if a.until in (n := _names(p["name"])) and n & {*TIME, "time"}] if a.until else []
    if counted:  # a column of its own says it, such as Days to close
        number = counted[0]
        score += 4
    elif a.until:
        done = _told_by(props, {ENDS[a.until]})
        starts = [p["name"] for p in props if p.get("type") in M.DATED and p["name"] not in done and "due" not in _names(p["name"])]
        if not done or not starts:
            return None
        began, ended = starts[0], done[0]
        if len(done) > 1 or len(starts) > 1:
            r.either = f"the days {'until' if len(done) > 1 else 'since'} {' or '.join(map(_plainly, (done if len(done) > 1 else starts)[:3]))}"
        number = f"days from {_plainly(began)} to {_plainly(ended)}".title().replace(" ", "")
        number = number[0].lower() + number[1:]
        while any(p["name"] == number for p in t.properties):
            number += "2"
        r.days[number] = f"days_between({L.written(began)}, {L.written(ended)})"
        notes.append("Days by the calendar, so the same day is 0")
        score += 4
    falls_due = None
    if a.owes or a.overdue:
        owed = [p["name"] for p in figures if _names(p["name"]) & OWED]
        due = next((p["name"] for p in props if p.get("type") in M.DATED and "due" in _names(p["name"])), None)
        # "Due in October" is about the day when it is due. "Pending in October" is about what was sold then.
        falls_due = due if "due" in a.words and (a.since or a.newest or any(w in EVERY for w in a.words)) else None
        flag = None if owed else _flags(props).get("paid")
        settled = [] if owed or flag else _told_by(props, DONE["paid"])
        if a.owes and not (owed or falls_due or settled or flag) or a.overdue and not due:
            return None
        if owed:
            left_of = number if number in owed else owed[0]
            conditions.append({"property": left_of, "op": "gt", "value": 0})
            if len(owed) > 1 and number not in owed:
                r.either = f"{' or '.join(_plainly(p) for p in owed[:3])} of a {_plainly(t.name)}"
            if number is None or _names(number) <= MONEY.keys():
                number = left_of  # the amount of what is overdue is what is left of it, but its GST is its GST
        if a.overdue:
            conditions.append({"property": due, "op": "lt", "days_from_today": -a.late})
        if flag:
            conditions.append({"property": flag, "op": "eq", "value": False})
        elif settled:
            conditions.append({"property": settled[0], "op": "is_empty"})
            if len(settled) > 1:
                r.either = " or ".join(map(_plainly, settled[:3]))
        elif not owed:
            notes.append("Those that are settled already are not left out")
        score += 4
        used |= {w for w in left if w in OWE}
    # What it is split by.
    split: dict[str, Any] = {}
    when = next((p["name"] for p in props if p.get("type") in M.DATED and "due" not in _names(p["name"])), None)
    if falls_due:
        when = falls_due
    elif began:
        said_of = [x for x in (began, ended) if (set(_words(x)) - {"on", "at", "date", "time", "day"}) & set(left)]
        when = said_of[0] if said_of else began
        used |= set(_words(when)) & set(left)
        if len(said_of) != 1 and (a.since or any(w in EVERY for w in a.words)):
            r.either = f"{_plainly(began)} or {_plainly(ended)} in that time"
    elif a.overdue and a.since and when:
        r.either = f"{_plainly(when)} or {_plainly(due or '')} in that time"
    ranks = a.most or a.least
    each = [w for w in left if w in EACH]
    parts = [w for w in left if w in EVERY]
    who = "who" in a.words or "whom" in a.words
    listed = bool(two) and number is None and not (a.add or a.mean or ranks)  # the records themselves are asked for
    told = False  # whether "by" and its name ask for the split
    spelled, words_of = _in_full(a, props)
    if not spelled:
        spelled, words_of = _spelled(a, over)
    if spelled:
        split = {"group_by": spelled[0]}
        used |= words_of
        if len(spelled) > 1:
            r.either = " or ".join(_plainly(x) for x in spelled[:3])
    elif parts and when:
        split = {"group_by": when, "group_every": EVERY[parts[0]]}
        used |= set(parts)
    elif a.newest:
        pass  # one of all of them
    elif each or ranks or a.owes or who:
        # After "which" or "top" comes what to split by, and after "by" too, unless it is what to count: "top 5 customers by sales".
        places = [i + 1 for i, w in enumerate(a.words) if w in ("which", "what")] + ([0, 1] if ranks or a.owes else [])
        said = [a.words[i] for i in places if i < len(a.words)] + [a.words[i + 1] for i, w in enumerate(a.words[:-1]) if w in EACH]
        said += [w for w in a.words if _one(w) in BUYER | SELLER | ANYONE | GOODS]
        after = [b for w, b in zip(a.words, a.words[1:]) if w in EACH]
        if listed:  # "which items are below their level by godown": the items are what is counted
            said = after + said
        for w in said:
            one = _one(w)
            kin = _kin(one)
            if w in SMALL or w in EACH or w in used or asked.get(w, {one}) & own and own <= asked.get(w, {one}):
                continue
            by = _pick(props, {one}) or _pick(props, kin) or _pick(props, {one}, -99)
            if not by and (by := _pick(beyond, {one}) or _pick(beyond, kin) or _pick(beyond, {one}, -99)):
                same = [n for n, o in over.items() if one in _names(o.prop)]
                if len({over[n].formula.split(",")[0] for n in same}) > 1:
                    r.either = " or ".join(_plainly(n) for n in same[:3])
            if by:
                split, told = {"group_by": by[0]}, w in after
                used.add(w)
                if len(by) > 1:
                    r.either = " or ".join(map(_plainly, by[:3]))
                break
        else:  # "the biggest sale", "which customer owes the most" of the customers themselves
            own_name = row["title_property"] or row["key_property"]
            itself = any(own <= asked.get(w, set()) for i, w in enumerate(a.words) if i and a.words[i - 1] in EACH)  # net pay by employee, of employees
            if (ranks or a.owes or itself) and named and not who and len(own) == 1 and own_name in {p["name"] for p in props}:
                split = {"group_by": own_name}
        if not split and who:
            others, staff = BUYER | SELLER | ANYONE, _pick(props, STAFF) or _pick(beyond, STAFF)
            by = _pick(props, others) or _pick(beyond, others)
            if a.doing or {"sold", "spent"} & set(a.words) and staff:
                by = staff
            elif not a.owes and not set(a.words) & {"bought", "buy", "buys"}:
                by += staff
            if by:
                split = {"group_by": by[0]}
            if len(by) > 1:
                r.either = " or ".join(map(_plainly, by[:3]))
    if each and split:
        used |= set(each)
    if listed and split and not (a.counts or parts or spelled or told):
        split = {}
    elif who and not split:
        return None
    # What is worked out.
    how = "count"
    if two or split and each:  # the items below their level, or the value of the items by godown: what each row is about anyway
        used |= {w for w in left if _one(w) in BUYER | SELLER | ANYONE | GOODS and _pick(props, _kin(_one(w)))}
    if a.counts and a.many in named and (a.most or a.least) and not split:
        return None
    if a.newest:
        if when is None:
            return None
        r.definition = {"aggregate": a.newest_is, "property": when}
    elif a.counts or listed:
        r.definition = {"aggregate": "count"}
    else:
        if number is None:
            could = _money(figures)
            if len(could) > 1:
                r.either = f"{' or '.join(_plainly(p) for p in could[:3])} of a {_plainly(t.name)}"
            number = could[0] if could else None
        if number is None and (a.add or a.mean or ranks or not split or a.compare):
            return None
        how = "count" if number is None else "avg" if a.mean else "sum" if split and not ((r.days or a.dear) and ranks) or not ranks else "max" if a.most else "min"
        if how == "sum" and number and M.running(number, row["properties"]):
            return None  # a balance after each entry: adding these up means nothing, also for who may not see the debits
        r.definition = {"aggregate": how, **({"property": number} if number else {})}
        used |= {w for w in left if w in ("amount", "value", "worth")}
    if a.top and not split:
        return None
    if a.compare:
        on = number or next(iter(_money(figures)), None)
        if split and how == "sum" and (who or a.owes or "which" in a.words):
            r.having = a.compare  # "customers who owe more than a lakh" is about what each owes in all
        elif split or on is None:
            r.either = "an amount of each record or the total of each group"
        else:
            conditions.append({"property": on, "op": a.compare[0], "value": a.compare[1]})
    if a.since and a.before:
        if when is None:
            return None
        conditions += [{"property": when, "op": "gte", "value": a.since.isoformat()}, {"property": when, "op": "lt", "value": a.before.isoformat()}]
    if not score:
        return None
    take(used | set(named) | SMALL)
    r.definition |= {**split, "conditions": conditions}
    r.score, r.unread, r.notes = score, left, notes
    return r


# --------------------------------------------------------------------------- names in the question
def _within(small: list[str], big: list[str]) -> bool:
    return any(big[i:i + len(small)] == small for i in range(len(big) - len(small) + 1))


def _named(conn: Connection, ws: str, r: _Read, question: str, view: View, until: float | None) -> _Read:
    """Words that are left can be a value, such as a customer or a city. Then only the records with it count."""
    spoken, split = tokens(question.casefold()), r.definition.get("group_by")
    texts = [(p["name"], r.about.id, p["name"]) for p in r.about.properties
             if p.get("type") in ("text", None) and not r.about.hides(view, p["name"]) and p["name"] != split][:MAX_TEXTS]
    texts += [(o.name, o.type_id, o.prop) for o in r.over.values() if o.name != split][:MAX_TEXTS]
    left = [x for w in r.unread for x in tokens(w)]
    whole: dict[str, dict[str, set[str]]] = {}  # property -> the words of a value -> how it is written
    part: dict[str, set[str]] = {}
    for prop, about, there in texts:
        if until is not None and monotonic() > until:
            return r
        d = M.MeasureDefinition(kind="metric", name="values", title="Values", object_type_id=about, group_by=there)
        for g in M.current(conn, ws, d, view, every_group=True)["groups"]:
            words = tokens(str(g["group"] or "").casefold())
            if not words or not set(words) & set(left):
                continue
            if _within(words, spoken):
                whole.setdefault(prop, {}).setdefault(" ".join(words), set()).add(g["group"])
            elif _within(left, words):
                part.setdefault(prop, set()).add(g["group"])
    conditions = list(r.definition["conditions"])
    while left:
        found = [(len(k.split()), prop, k) for prop, values in whole.items() for k in values if set(k.split()) & set(left)]
        if not found:
            break
        size, prop, k = max(found, key=lambda f: (f[0], f[1] not in r.over, f))  # a value of its own goes before one of a linked record
        if same := sorted({_plainly(p) for n, p, other in found if n == size and p != prop and other == k and (p in r.over) == (prop in r.over)}):
            return replace(r, unread=[], either=f"{k.title()} as {' or '.join([_plainly(prop), *same])}")
        conditions.append(_is(prop, whole[prop][k]))
        left = [w for w in left if w not in k.split()]
        whole[prop].pop(k)
    if left and len(left) == len([x for w in r.unread for x in tokens(w)]) and part:
        values = sorted({v for p in part.values() for v in p})
        if len({v.casefold() for v in values}) > 1 or len(part) > 1:
            return replace(r, unread=[], either=" or ".join(values[:4]) if len(values) > 1 else f"{values[0]} as {' or '.join(_plainly(p) for p in part)}")
        conditions.append(_is(next(iter(part)), set(values)))
        left = []
    mine: dict[str, list[str]] = {}
    for c in conditions:
        if c["op"] == "in":
            mine.setdefault(c["property"], []).append(c["value"][0])
    if two := next((v for v in mine.values() if len(v) > 1), None):  # no record is of two customers
        return replace(r, unread=[], either=" or ".join(sorted(two)))
    return replace(r, unread=[w for w in r.unread if set(tokens(w)) & set(left)], definition={**r.definition, "conditions": conditions})


def _stated(r: _Read, question: str, view: View) -> _Read:
    """Words that are left can say how a record stands: billable by a yes or no, and open or closed by whether a date is there."""
    if r.either or not r.unread:
        return r
    props = [p for p in r.about.properties if not r.about.hides(view, p["name"])]
    flags, left, conditions = _flags(props), list(r.unread), list(r.definition["conditions"])
    dated = any(c["op"] == "gte" and isinstance(c.get("value"), str) for c in conditions) or _newest(r)
    for w in r.unread:
        found = _told_by(props, DONE.get(w) or NOT_YET.get(w) or set())
        prop = flags.get(w) or flags.get(w[2:] if w[:2] in ("in", "un") else "")
        if found and dated and w in DONE or len(found) > 1 and not prop:  # "closed in October" can be about the day when it was closed
            return replace(r, unread=[], either=" or ".join([_plainly(x) for x in found[:3]] + (["another date"] if len(found) == 1 else [])))
        if prop:
            non = w in flags and bool(re.search(rf"\bnon[\s-]*{re.escape(w)}\b", question.casefold()))  # of this word and no other
            conditions.append({"property": prop, "op": "eq", "value": w in flags and not non})
            left = [x for x in left if x != w]
            if non and "non" in left:
                left.remove("non")
        elif found:
            conditions.append({"property": found[0], "op": "is_set" if w in DONE else "is_empty"})
            left = [x for x in left if x != w]
    return replace(r, unread=left, definition={**r.definition, "conditions": conditions})


def _is(prop: str, values: set[str]) -> dict:
    return {"property": prop, "op": "in", "value": sorted(values)}


def _newest(r: _Read) -> bool:
    return any(p["name"] == r.definition.get("property") and p.get("type") in M.DATED for p in r.about.properties)


# --------------------------------------------------------------------------- the answer
def _title(r: _Read) -> str:
    d, kind = r.definition, _plainly(r.about.name)
    if _newest(r):
        return f"{'Latest' if d['aggregate'] == 'max' else 'Earliest'} {_plainly(d['property'])} of {kind} records"
    how = {"sum": "total", "avg": "average", "max": "highest", "min": "lowest"}.get(d["aggregate"])
    text = f"{how} {_plainly(d['property'])} of {kind} records" if how else f"number of {kind} records"
    text = text.replace("total total ", "total ").replace("total gross total", "gross total").replace("total grand total", "grand total")
    if d.get("group_every"):
        text += f" per {d['group_every']}"
    elif d.get("group_by"):
        text += f" by {_plainly(d['group_by'])}"
    return text[0].upper() + text[1:]


SIGNS = {"gt": "above", "gte": "at least", "lt": "below", "lte": "at most"}


def _only(r: _Read) -> Iterator[str]:
    cs = r.definition["conditions"]
    dated = [c for c in cs if c["op"] in ("gte", "lt") and isinstance(c.get("value"), str)]
    if dated:
        last = date.fromisoformat(dated[1]["value"]) - timedelta(1)
        yield f"{_plainly(dated[0]['property'])} from {dated[0]['value']} to {last.isoformat()}"
    for c in cs:
        if c in dated:
            continue
        name = _plainly(c["property"])
        if c["property"] in r.beside:
            yield r.beside[c["property"]][1]
        elif c["op"] == "in":
            yield f"{name} is {c['value'][0]}"
        elif c["op"] in ("is_set", "is_empty"):
            yield f"{name} is {'filled in' if c['op'] == 'is_set' else 'empty'}"
        elif isinstance(c.get("value"), bool):
            yield f"{name} is {'yes' if c['value'] else 'no'}"
        elif "days_from_today" in c:
            yield f"{name} is before today" if not c["days_from_today"] else f"{name} is more than {-c['days_from_today']} days ago"
        else:
            yield f"{name} is {SIGNS[c['op']]} {c['value']:,}"
    if r.having:
        yield f"this total is {SIGNS[r.having[0]]} {r.having[1]:,}"


def _sorted(conn: Connection, ws: str, reads: list[_Read], question: str, view: View, until: float | None) -> list[_Read]:
    """The readings that fit best first, with the values that the question names."""
    best = sorted(reads, key=lambda r: (len(r.unread), -r.score))[:6]
    told = [_stated(_named(conn, ws, r, question, view, until), question, view) if r.unread and not r.either else r for r in best]
    return sorted(told, key=lambda r: (len(r.unread), -r.score))


def _without(conn: Connection, ws: str, r: _Read, view: View) -> list[str]:
    """How many records a condition on a linked record or a yes or no passes over because nothing is known of it: they may belong in the number."""
    out: list[str] = []

    def unsure(c: dict) -> bool:
        return c.get("property") in r.over or isinstance(c.get("value"), bool)

    others = [c for c in r.definition["conditions"] if not unsure(c)]
    for c in r.definition["conditions"]:
        if unsure(c):
            d = M.MeasureDefinition(kind="metric", name="without", title="Without", object_type_id=r.about.id, aggregate="count",
                                    conditions=[*others, {"property": c["property"], "op": "is_empty"}])  # type: ignore[list-item]
            if n := M.current(conn, ws, d, view)["value"]:
                out.append(f"{n} more {_plainly(r.about.name)} record(s) have no {_plainly(c['property'])}, so they are not in it")
            others = [*others, c]  # one without either is told once
    for name in r.beside:
        rest = [c for c in r.definition["conditions"] if c["property"] != name and c["property"] not in r.over]
        d = M.MeasureDefinition(kind="metric", name="without", title="Without", object_type_id=r.about.id, aggregate="count",
                                conditions=[*rest, {"property": name, "op": "is_empty"}])  # type: ignore[list-item]
        if n := M.current(conn, ws, d, view)["value"]:
            out.append(f"{n} more {_plainly(r.about.name)} record(s) lack one of the two numbers, so they are not in it")
    return out


def _without_names(question: str, r: _Read) -> tuple[str, list[str]]:
    """The question without the values that it names, and their words."""
    q, words = question.casefold(), []
    for c in r.definition["conditions"]:
        for v in c["value"] if c["op"] == "in" else ():
            said = tokens(str(v).casefold())
            if said and (m := re.search(r"(?<![^\W_])" + r"[\W_]+".join(map(re.escape, said)) + r"(?![^\W_])", q)):
                q, words = q[:m.start()] + " " + q[m.end():], words + said
                break
    return q, words


def _meant(a: _Asked) -> tuple:
    return a.most, a.least, a.add, a.mean, a.owes, a.overdue, a.since, a.before, a.newest


def answer(conn: Connection, ws: str, question: str, view: View, until: float | None = None) -> dict | None:
    """The number, or what was not understood. None if the question is not about a number or not about anything here."""
    if linked := _with_or_without(conn, ws, question, view, until):
        return linked
    a = _asked(question, T.now().date())
    return _answer(conn, ws, question, a, view, until) if a else None


def _with_or_without(conn: Connection, ws: str, question: str, view: View, until: float | None) -> dict | None:
    """Which records have another record linked to them, or none. None if the question does not name two types in that way."""
    m = _LINKED.fullmatch(re.sub(r"[’']", "'", question.casefold()).strip(" ?.!"))
    if not m:
        return None
    lack, whom, what = m[1] is not None, m[1] or m[3], _one(m[2] or m[4])
    types = {i: t for i, t in G._type_map(conn, ws).items() if t["status"] != "rejected" and i not in view.closed}
    others = [t for t in types.values() if _names(t["name"]) == {what}]
    words = [w for w in tokens(whom) if w not in SMALL]
    about = [t for t in types.values() if _names(t["name"]) <= {_one(w) for w in words}]
    if len(others) != 1 or len(about) != 1 or others == about or not (t := I.target(conn, ws, about[0]["id"])):
        return None
    mine, other = _plainly(about[0]["name"]), _plainly(others[0]["name"])
    plan = ["Read the question against the names and values in this workspace"]
    links = [lt["id"] for lt in G._link_type_map(conn, ws).values()
             if lt["status"] != "rejected" and {lt["source_type_id"], lt["target_type_id"]} == {about[0]["id"], others[0]["id"]}]
    if not links:
        return {"answer": f"I cannot tell, because {mine} and {other} records are not linked to each other. If they belong together, someone who may edit "
                          "can link them with “Find links” under Link types. Then ask again.", "plan": plan}
    if not lack and len(links) > 1:  # with any of them, which conditions that all have to hold cannot say
        return None
    r = _Read(t, 5, {"aggregate": "count", "conditions": []}, [w for w in words if _one(w) not in _names(about[0]["name"])])
    r = _stated(_named(conn, ws, r, question, view, until), question, view) if r.unread else r
    if r.either or r.unread:
        return None
    only = [*_only(r), f"{'no' if lack else 'at least one'} {other} record is linked"]
    reading = f"{_title(r)}, where {' and '.join(only)}"
    r.definition["conditions"] += [{"link_type_id": i, "op": "is_empty" if lack else "is_set"} for i in links]
    d = M.MeasureDefinition(kind="metric", name=f"asked_linked_{secrets.token_hex(8)}", title=reading if len(reading) <= 120 else reading[:117] + "...",
                            object_type_id=t.id, **r.definition)
    try:
        result = M.current(conn, ws, d, view, sample=50)
        r.notes += _without(conn, ws, r, view)
    except ActionError:
        return None
    counts = bool(re.search(r"\b(?:how many|number of|count of)\b", question.casefold()))
    return _told(_Asked([], counts=counts), r, d, reading, result, [] if counts else _called(conn, r, result.get("objects", []), view))


def _answer(conn: Connection, ws: str, question: str, a: _Asked, view: View, until: float | None, again: bool = False) -> dict | None:
    files: dict[str, set[str]] = {}
    for tid, name in conn.execute(sa.select(T.datasets.c.object_type_id, T.datasets.c.name).where(
            T.datasets.c.workspace_id == ws, T.datasets.c.object_type_id.is_not(None), T.datasets.c.id.not_in(view.tables or [""]))):
        files.setdefault(tid, set()).update(_names(name.rsplit(".", 1)[0]) - FILE_WORDS)
    about = [(row, t) for row in G._type_map(conn, ws).values() if row["id"] not in view.closed and (t := I.target(conn, ws, row["id"]))]
    reads = [r for row, t in about if (r := _read(a, t, row, files.get(t.id, set()), view))]
    first = max(reads, key=lambda r: r.score, default=None)
    if a.counts and not any(r.unread or r.definition["conditions"] or r.definition.get("group_by") or r is first and r.definition["aggregate"] != "count" for r in reads):
        return None  # "how many customers" is counted elsewhere, with those that are only referred to
    reads = _sorted(conn, ws, reads, question, view, until)
    if not reads or reads[0].unread and not reads[0].either:  # then it can be about a linked record, such as the city of the customer
        wider = [r for row, t in about if (over := _over_links(conn, ws, row, view)) and (r := _read(a, t, row, files.get(t.id, set()), view, over))]
        wider = [r for r in _sorted(conn, ws, wider, question, view, until) if r.either or not r.unread]
        reads = wider or reads
    if not reads:
        return None
    r = reads[0]
    if a.newest and (r.unread and not r.either or any(a.newest in tokens(str(v).casefold()) for c in r.definition["conditions"] if c["op"] == "in" for v in c["value"])):
        return None  # "orders of First Flight" are those of a company
    same = [x for x in reads[1:] if (len(x.unread), x.score) == (len(r.unread), r.score)]
    if r.unread and not r.either and (until is None or monotonic() < until) and (missing := _not_linked(conn, ws, question, a, about, files, view, until)):
        return {"answer": missing, "plan": ["Read the question against the names and values in this workspace", "Look for records that belong together and are not linked"]}
    if r.unread and r.score < 3:
        return None
    if r.unread and not r.either:
        words = ", ".join(f"“{w}”" for w in dict.fromkeys(r.unread) if w not in EACH) or f"“{question.strip()}”"
        return {"answer": f"I did not work this out, because I do not know what {words} {'mean' if ',' in words else 'means'} for {_plainly(r.about.name)} records. "
                          "Use the names of types, columns and values as they are in your files.", "plan": ["Read the question against the names and values in this workspace"]}
    if same and not r.either:
        r.either = " or ".join(f"{_plainly(x.about.name)} records" for x in (r, *same[:2]))
    rest, called = _without_names(question, r)
    if called and not again:  # "orders for Total Supplies" asks for orders and not for a total
        b = _asked(rest, T.now().date())
        if b is None:
            return None
        if _meant(b) != _meant(a):
            b.words += called
            return _answer(conn, ws, question, b, view, until, again=True)
    if r.either:
        return {"answer": f"I did not work this out, because it can mean {r.either}. Say which one.", "plan": ["Read the question against the names and values in this workspace"]}
    title, only = _title(r), list(_only(r))
    reading = title + (f", where {' and '.join(only)}" if only else "")
    own = secrets.token_hex(8)  # so that keeping it never replaces a metric, also not one that was kept from this question and changed since
    d = M.MeasureDefinition(kind="metric", name=f"asked_{M._slug(title)[:32].rstrip('_')}_{own}", title=reading if len(reading) <= 120 else reading[:117] + "...",
                            object_type_id=r.about.id, **r.definition)
    lent = {n: r.over[n].formula for n in d.properties() if n in r.over} | {n: f for n, (f, _, _) in r.beside.items()} | r.days
    try:
        with F.also({r.about.id: lent}):
            result = M.current(conn, ws, d, view, sample=0 if d.group_by else 50, every_group=bool(d.group_by))
            r.notes += _without(conn, ws, r, view)
        if a.newest and result["value"]:  # which records have that day
            only_it = {"property": d.property, "op": "gte" if d.aggregate == "max" else "lte", "value": result["value"]}
            those = M.MeasureDefinition(kind="metric", name="newest", title="Newest", object_type_id=r.about.id, conditions=[*r.definition["conditions"], only_it])  # type: ignore[list-item]
            with F.also({r.about.id: lent}):
                found = M.current(conn, ws, those, view, sample=50)
            result["objects"], r.beyond = found.get("objects", []), found["value"]
        named = _called(conn, r, result.get("objects", []), view) if r.beside or a.newest else []
    except ActionError:
        return None
    return _told(a, r, d, reading, result, named)


def _not_linked(conn: Connection, ws: str, question: str, a: _Asked, about: list[tuple[dict, I.Target]], files: dict[str, set[str]], view: View,
                until: float | None) -> str | None:
    """Which link is missing, if the question could be read with one that the values speak for, such as sales by city where only the
    list of customers has the city. The link is for a person to make, as equal values can be chance. That values are equal can tell
    something of a hidden one, so this is only for those from whom nothing is hidden."""
    if view:
        return None
    by_id, reads = {row["id"]: row for row, _ in about}, []
    hints = [s for s in value_links.suggestions(conn, ws) if s["source_type_id"] in by_id and s["target_type_id"] in by_id]
    for row, t in about:
        for s in hints:
            if s["source_type_id"] != row["id"]:
                continue
            kind, own = by_id[s["target_type_id"]], {p["name"] for p in row["properties"]}
            lead, over = re.sub(r"\W", "", kind["name"]), {}
            for p in kind["properties"]:
                name = lead[:1].lower() + lead[1:] + p["name"][:1].upper() + p["name"][1:]
                if p.get("type") in ("text", None) and name not in own:
                    over[name] = _Over(name, kind["id"], kind["name"], p["name"], "")
            if over and (r := _read(a, t, row, files.get(t.id, set()), view, over)):
                reads.append((r, s))
    for r, s in sorted(reads, key=lambda x: (len(x[0].unread), -x[0].score))[:3]:
        r = _named(conn, ws, r, question, view, until) if r.unread and not r.either else r
        said = [str(r.definition.get("group_by") or ""), *(str(c["property"]) for c in r.definition["conditions"])]
        used = sorted({n for n in said if n in r.over})
        if used and not r.unread and not r.either:
            mine, other, asked = _plainly(s["source"]), _plainly(s["target"]), _plainly(r.over[used[0]].prop)
            return (f"I cannot work this out yet: only {other} records have “{asked}”, and {mine} records are not linked to them. They seem to belong together, as "
                    f"{s['found']} of {s['looked_at']} values of “{_plainly(s['property'])}” that I looked at name a {other} record. "
                    "Someone who may edit can link them with “Find links” under Link types. Then ask again.")
    return None


def _called(conn: Connection, r: _Read, nodes: list[dict], view: View) -> list[str]:
    """The first records by name, each with the two numbers if any were compared, as far as its own file gives them."""
    nodes, two = nodes[:FIRST], next((x[2] for x in r.beside.values()), ())
    texts = [p["name"] for p in r.about.properties if p.get("type") in ("text", None) and not r.about.hides(view, p["name"])]
    held = {o.id: o.properties or {} for o in conn.execute(sa.select(T.objects.c.id, T.objects.c.properties).where(
        T.objects.c.id.in_([n["id"] for n in nodes])))}
    out = []
    for n in nodes:
        props, name = held.get(n["id"], {}), n["title"]
        if str(name).startswith("row:"):  # a row of a list in which nothing names it
            name = ", ".join([str(props[t]) for t in texts if props.get(t)][:3]) or name
        numbers = [_number(props.get(p)) for p in two]
        out.append(f"{name} ({M._shown(M._plain(numbers[0]))}, {_plainly(two[1])} {M._shown(M._plain(numbers[1]))})" if two and None not in numbers else str(name))
    return out


def _told(a: _Asked, r: _Read, d: M.MeasureDefinition, reading: str, result: dict, named: list[str]) -> dict:
    groups: list[dict] = result.pop("groups", [])
    kind = _plainly(r.about.name)
    if not result["objects_used"]:
        text = f"There is none: no {kind} record fits."
    elif d.group_by:
        ranks = a.most or a.least or not d.group_every
        rows = [g for g in groups if g["value"] is not None]
        every = len(rows)
        if r.having:
            groups = rows = [g for g in rows if compare(g["value"], *r.having)]
        if ranks:
            rows = [*(x for x in rows if x["group"] is not None), *(x for x in rows if x["group"] is None)]
            rows.sort(key=lambda g: (g["group"] is None, (_number(g["value"]) or 0) * (1 if a.least else -1)))
            groups = rows
        shown = rows[:a.top or FIRST] if ranks else rows[-(a.top or FIRST):]
        said = [f"{'(without one)' if g['group'] is None else g['group']}: {M._shown(g['value'])}" for g in shown]
        lead = ("Least first. " if a.least else "Most first. ") if ranks and len(rows) > 1 else ""
        more = f" and {len(rows) - len(shown)} more" if len(rows) > len(shown) else ""
        whole = f" All together {M._shown(result['value'])}, from {result['objects_used']} {kind} record(s)." if d.aggregate in ("sum", "count") and not r.having else ""
        if r.having:
            whole = f" {len(rows)} of {every} have that much." if r.having[0] in ("gt", "gte") else f" {len(rows)} of {every} have so little."
        text = f"{lead}{'; '.join(said)}{more}.{whole}" if rows else whole.strip()
    elif d.aggregate == "count":
        text = f"{M._shown(result['value'])} {kind} record(s)."
        if not a.counts and named:
            more = result["objects_used"] - len(named)
            text = f"{text[:-1]}: {'; '.join(named)}{f' and {more} more' if more > 0 else ''}."
    elif a.newest and named:
        others = r.beyond - len(named)
        text = f"{result['value'].replace('T', ' ')}: {'; '.join(named)}{f' and {others} more' if others > 0 else ''}."
    else:
        text = f"{M._shown(result['value'])}, from {result['objects_used']} {kind} record(s)."
    lost = sum(v for k, v in result["left_out"].items() if k != "referenced_only")
    notes = [*([f"{lost} were left out because their {'date is missing or cannot be read' if a.newest else 'value is missing or not a number'}"] if lost else []), *([result["warning"]] if result["warning"] else []), *r.notes]
    return {"answer": f"{text} Read as: {reading}." + "".join(f" {n}." for n in notes), "nodes": result.pop("objects", []),
            "plan": ["Read the question against the names and values in this workspace", f"Work out: {reading}"],
            "worked_out": {"definition": d.model_dump(mode="json"), "object_type": r.about.name, "reading": reading, "can_keep": not r.having and not r.beside and not r.days and not r.over.keys() & d.properties(), "split_by": _plainly(d.group_by) if d.group_by else None,
                           "value": result["value"], "objects_used": result["objects_used"], "groups": groups[:M.MAX_GROUPS], "groups_hidden": max(0, len(groups) - M.MAX_GROUPS)}}

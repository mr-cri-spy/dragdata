"""Column profiling, type inference and value normalisation.

Missing stays missing: blanks and null markers become ``None``, never zero. Numbers parsed
from text keep their original string in the record's raw data for lineage.
"""
from __future__ import annotations

import datetime as dt
import functools
import re
from collections import Counter
from decimal import Decimal, InvalidOperation

from . import areas, content, places

NULL_MARKERS = {"", "null", "none", "nan", "n/a", "na", "-", "--", "#n/a", "nil", "undefined"}
CURRENCY = {"$": "USD", "€": "EUR", "£": "GBP", "₹": "INR", "¥": "JPY"}
CURRENCY_WORDS = {"rs": "INR", "inr": "INR", "usd": "USD", "eur": "EUR", "gbp": "GBP"}
_MONEY = r"(?:[$€£₹¥]|(?:rs\.?|inr|usd|eur|gbp)(?![a-z]))"
# 125,000 and 1,25,000 are the same number: lakh and crore put a comma after every two digits.
_NUM = re.compile(rf"^(?P<open>\()?\s*(?P<sign>[-+])?\s*{_MONEY}?\s*(?P<sign2>[-+])?\s*"
                  r"(?P<n>(?:\d{1,3}(?:,\d{3})+|\d{1,2}(?:,\d{2})+,\d{3}|\d+)(?:\.\d+)?)(?:\s*/[-=])?"  # 5,000/- as on bills
                  rf"(?:\s*{_MONEY})?(?P<after>-)?\s*(?P<close>\))?$", re.I)
_MONEY_WORD = re.compile(r"(?<![a-z])(rs|inr|usd|eur|gbp)(?![a-z])", re.I)
_MARKED = re.compile(r"^(.*[\d)/=-])\s*\(?(%|dr|cr)\.?\)?$", re.I)  # 18% and 1,200.00 Dr
_PADDED = re.compile(r"0\d+")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
_URL = re.compile(r"^https?://\S+$", re.I)
_DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%Y/%m/%d", "%d-%m-%Y", "%m-%d-%Y", "%d.%m.%Y", "%d/%m/%y",
                 "%m/%d/%y", "%d-%m-%y", "%m-%d-%y", "%d %b %Y", "%b %d, %Y", "%d-%b-%Y", "%d-%b-%y", "%d %b %y",
                 "%d %B %Y", "%B %d, %Y", "%Y%m%d")
_DATETIME_FORMATS = ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M",
                     "%Y-%m-%d %H:%M")
_CLOCKS = ("%H:%M:%S", "%H:%M", "%I:%M:%S %p", "%I:%M %p")
_DATE_LIKE = re.compile(r"^(\d{1,4}[-/. ]\w|[a-z]{3,9} \d|\d{8}$)", re.I)
_DAY_MONTH = re.compile(r"^(\d{1,2})[-/.](\d{1,2})[-/.](?:\d{4}|\d{2})(?!\d)")
_BOOL = {"true": True, "false": False, "yes": True, "no": False, "y": True, "n": False}
ID_SUFFIXES = ("id", "number", "num", "no", "code", "key", "ref", "uuid", "sku")
MONEY_WORDS = ("amount", "price", "cost", "total", "revenue", "balance", "salary", "fee", "payment",
               "value", "spend", "budget", "income", "tax", "discount")

AMOUNTS = {*MONEY_WORDS, "amt", "sales", "sale", "count", "qty", "quantity", "sold", "units", "stock", "charges", "charge", "bill", "bills"}
CODE = "code"  # the mark of a column of digits that are a code


def norm_name(name: str) -> str:
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(name))
    return re.sub(r"[^a-z0-9]+", "", s.lower())


def tokens(name: str) -> list[str]:
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(name))
    return [t for t in re.split(r"[^a-zA-Z0-9]+", s.lower()) if t]


def is_null(value) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and value != value:
        return True
    return isinstance(value, str) and value.strip().lower() in NULL_MARKERS


# Not "Cr", which is a credit in most books.
_BIG = {"lakh": 100_000, "lakhs": 100_000, "lac": 100_000, "lacs": 100_000, "crore": 10_000_000, "crores": 10_000_000}


def parse_number(value) -> Decimal | None:
    """A number as people write it: 1,25,000 or 125,000 or 1.25 lakh, with a currency, and (500), -500 or 500- below zero."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            return Decimal(str(value))
        except InvalidOperation:
            return None
    if not isinstance(value, str):
        return None
    text = value.strip()
    m = _NUM.match(text)
    if not m and text[:1] in "0123456789.₹+-rRiI":
        count, _, word = text.rpartition(" ")
        if not count:  # 3lakh
            count = text.rstrip("acehkloprsACEHKLOPRS")
            word = text[len(count):]
        if (big := _BIG.get(word.lower())) and (many := _NUM.match(count.strip())) and not (many["after"] or many["open"]):
            n = parse_number(count)
            return None if n is None else n * big
    if not m or bool(m["open"]) != bool(m["close"]):
        return None
    signs = [x for x in (m["sign"], m["sign2"], m["after"], m["open"]) if x]
    if len(signs) > 1:
        return None
    d = Decimal(m["n"].replace(",", ""))
    return -d if signs and signs[0] != "+" else d


def marked_as(values) -> str | None:
    """What the marks behind the numbers of a column mean: "percent", "dr_cr", or None if that is not certain.

    A column mixing 18% with 18 is not settled, since they would be 0.18 and 18. Dr and Cr need a Dr somewhere,
    because "5 Cr" may mean five crore, and an amount without a mark next to them has to be zero.
    """
    seen, bare = set(), False
    for v in values:
        if is_null(v):
            continue
        m = _MARKED.match(v.strip()) if isinstance(v, str) else None
        if m:
            seen.add("percent" if m[2] == "%" else m[2].lower())
        elif parse_number(v) != 0:
            bare = True
        if bare:
            return None
    return "percent" if seen == {"percent"} else "dr_cr" if "dr" in seen and "percent" not in seen else None


def read_number(value, mark: str | None = None) -> Decimal | None:
    """A number in a column with these marks. 18% is 0.18, as in Excel. A Dr is above zero and a Cr below it."""
    m = _MARKED.match(value.strip()) if mark and isinstance(value, str) else None
    if not m:
        return parse_number(value)
    n = parse_number(m[1])
    if n is None or (m[2] == "%") != (mark == "percent"):
        return None
    if mark == "dr_cr" and (n < 0 or "+" in m[1]):
        return None  # (20) Cr and +20 Cr have two signs, which may mean either side
    return n / 100 if mark == "percent" else -n if m[2].lower() == "cr" else n


def parse_date(value, month_first: bool = False) -> str | None:
    """03/04/2026 is 3 April, unless ``month_first``. A day above 12 is a day, wherever it stands."""
    if isinstance(value, (dt.date, dt.datetime)):
        return value.isoformat()
    if not isinstance(value, str):
        return None
    s = value.strip()
    # Only text that looks like a date is tried, so most text costs nothing.
    if len(s) < 6 or len(s) > 32 or not _DATE_LIKE.match(s):
        return None
    return _parse_date_text(s, month_first)


@functools.lru_cache(maxsize=20_000)
def _parse_date_text(s: str, month_first: bool = False) -> str | None:
    """Cached: each value is parsed for the profile and again for the graph, and dates repeat."""
    for fmt in _DATETIME_FORMATS:
        try:
            return dt.datetime.strptime(s.rstrip("Z"), fmt).isoformat()
        except ValueError:
            pass
    formats = sorted(_DATE_FORMATS, key=lambda f: not f.startswith("%m")) if month_first else _DATE_FORMATS
    for fmt in formats:
        try:
            return dt.datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    if ":" in s and s[:4].isdigit():
        try:
            return dt.datetime.fromisoformat(s).isoformat()  # with a time zone, as databases write it
        except ValueError:
            return None
    day, space, clock = s.partition(" ")
    if space and ":" in clock:
        found = _parse_date_text(day, month_first) if _DATE_LIKE.match(day) else None
        for fmt in _CLOCKS if found else ():
            try:
                return f"{found}T{dt.datetime.strptime(clock.strip(), fmt).time().isoformat()}"
            except ValueError:
                pass
    return None


def day_month_order(values) -> str | None:
    """What a column of dates like 03/04/2026 shows about its order: "day", "month", "both", or "unknown".

    One value with a number above 12 settles it for the whole column. None if no value is written that way.
    """
    first = second = seen = False
    for v in values:
        m = _DAY_MONTH.match(v.strip()) if isinstance(v, str) else None
        if m:
            a, b = int(m[1]), int(m[2])
            seen = seen or a != b
            first, second = first or (a > 12 >= b), second or (b > 12 >= a)
    if first or second:
        return "both" if first and second else "day" if first else "month"
    return "unknown" if seen else None


def read_dates(values, order: str | None = None) -> dict[str, str | None]:
    """Each value as a day. What one value shows about the order of day and month holds for the whole column."""
    texts = {str(v).strip() for v in values if not is_null(v)}
    found = day_month_order(texts)
    month_first = (order if found == "unknown" else found) == "month"
    return {t: _read_day(t, month_first) for t in texts}


def _read_day(text: str, month_first: bool) -> str | None:
    try:
        return dt.datetime.fromisoformat(text).date().isoformat()  # with a time or a time zone, as databases write it
    except ValueError:
        return (parse_date(text, month_first) or "")[:10] or None


def id_concept(column: str) -> str | None:
    """'Customer_ID' -> 'customer'; 'ID' -> None. Used for key and foreign-key discovery."""
    toks = tokens(column)
    if len(toks) >= 2 and toks[-1] in ID_SUFFIXES:
        return singular(" ".join(toks[:-1]))
    n = norm_name(column)
    for suffix in ("id", "number", "code"):
        if n.endswith(suffix) and len(n) > len(suffix) + 2 and len(toks) == 1:
            return singular(n[: -len(suffix)])
    return None


# "Mobile No" and "PIN code" describe the row. They do not refer to a Mobile or a PIN object.
CONTACT_WORDS = {"phone", "mobile", "cell", "telephone", "tel", "fax", "whatsapp", "contact", "pin", "zip", "postal", "post"}


def is_id_like(column: str) -> bool:
    toks = tokens(column)
    if len(toks) > 1 and toks[-1] != "id" and toks[-2] in CONTACT_WORDS:
        return False
    return bool(toks) and (toks[-1] in ID_SUFFIXES or norm_name(column) in {"id", "key", "uuid", "sku"})


ALIASES = {"acct": "account", "cust": "customer", "prod": "product", "txn": "transaction",
           "trans": "transaction", "emp": "employee", "inv": "invoice", "ord": "order", "org": "organization",
           "dept": "department", "vendor": "vendor", "supplier": "supplier", "client": "client"}


def singular(phrase: str) -> str:
    words = phrase.split()
    if not words:
        return phrase
    w = words[-1]
    if w.endswith("ies") and len(w) > 4:
        w = w[:-3] + "y"
    elif w.endswith(("sses", "xes", "ches", "shes")):
        w = w[:-2]
    elif w.endswith("s") and not w.endswith(("ss", "us", "is")) and len(w) > 3:
        w = w[:-1]
    w = ALIASES.get(w, w)
    return " ".join(words[:-1] + [w])


NOISE = {"data", "export", "list", "table", "sheet", "sheet1", "master", "file", "batch", "new", "updated",
         "update", "updates", "latest", "final", "corrected", "revised", "amended", "copy", "raw", "dump", "extract", "report", "q1", "q2", "q3",
         "q4", "v1", "v2", "v3", "synthetic", "sample", "demo", "test", "dataset", "records", "record", "info",
         "details", "detail", "all", "full", "part", "of", "the", "and"}


_MONTHS = {w for m in ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
                       "november", "december") for w in (m, m[:3])} | {"sept"}


def table_concept(name: str, whole: bool = False) -> str:
    """What the rows of a table are, by its name: customer for ``big customers``, or big customer if ``whole``."""
    toks = [t for t in tokens(name.replace("/", " ")) if not t.isdigit() and t not in NOISE
            and not re.fullmatch(r"(19|20)\d\d|\d+[a-z]?|[a-z]\d+", t)]
    if not toks:
        return "record"
    toks = [t for t in toks if len(t) > 1 or not t.isascii()] or toks  # a sheet called B2B does not hold Bs
    toks = [t for t in toks if t not in _MONTHS] or toks  # order_lines_feb holds lines, as order_lines_jan does
    return " ".join([*(toks[:-1] if whole else []), singular(toks[-1])])


def pascal(concept: str) -> str:
    return "".join(w.capitalize() for w in concept.split()) or "Record"


def infer_kind(values: list, mark: str | None = None) -> str:
    nonnull = [v for v in values if not is_null(v)]
    if not nonnull:
        return "empty"
    n = len(nonnull)
    counts = Counter()
    if any(isinstance(v, str) and _PADDED.fullmatch(v.strip()) for v in nonnull):
        return "text"  # 007 is a code, and as a number it would lose its zeros
    for v in nonnull[:2000]:
        if isinstance(v, bool) or (isinstance(v, str) and v.strip().lower() in _BOOL):
            counts["boolean"] += 1
        elif isinstance(v, int) or (isinstance(v, str) and re.fullmatch(r"[-+]?\d+", v.strip())):
            counts["integer"] += 1
        elif read_number(v, mark) is not None:
            counts["decimal"] += 1
        elif parse_date(v):
            counts["datetime" if "T" in parse_date(v) else "date"] += 1
        elif isinstance(v, str) and _EMAIL.match(v.strip()):
            counts["email"] += 1
        elif isinstance(v, str) and _URL.match(v.strip()):
            counts["url"] += 1
        else:
            counts["text"] += 1
    sample_n = min(n, 2000)
    kind, c = counts.most_common(1)[0]
    if kind in ("integer", "decimal") and counts["integer"] + counts["decimal"] >= 0.95 * sample_n:
        return "decimal" if counts["decimal"] else "integer"
    if c >= 0.95 * sample_n:
        return kind
    return "mixed" if len(counts) > 1 and c < 0.8 * sample_n else kind


def is_code(column: str, values: list, held: bool = False) -> bool:
    """Whether digits are a code by the name of their column, such as a mobile number, a bank account, an Aadhaar number or a PIN code.

    Nobody adds them up, and as a number 9876543210 is shown as 9,876,543,210. The name alone does not settle it: a column Mobile can
    hold the sales of mobiles, so nearly all values need as many digits as such a code has, and no comma, sign or fraction. How many
    digits does not matter where the property already holds such codes as texts (``held``).
    """
    words = set(tokens(column))
    if words & AMOUNTS:
        return False
    if words & {"pin", "zip", "pincode", "zipcode", "postcode"} or "code" in words and words & {"post", "postal"}:
        least, most = 4, 10
    elif content.by_name(column) & {"phone", "bank", "identity"}:
        least, most = 8, 20
    else:
        return False
    texts = [whole(v) for v in values if not is_null(v)]
    return all(re.fullmatch(r"\d+", t) for t in texts) and (held or sum(least <= len(t) <= most for t in texts) >= 0.8 * len(texts))


def whole(value) -> str:
    """The digits of a whole number, as a spreadsheet can hold 9876543210 as 9876543210.0. Anything else as it is written."""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def profile_column(name: str, values: list, code: bool | None = None) -> dict:
    """``code`` says whether the property holds digits as texts or as numbers so far. Without it the column decides."""
    total = len(values)
    nonnull = [v for v in values if not is_null(v)]
    mark = marked_as(values)
    kind = infer_kind(values, mark)
    if code is not False and kind in ("integer", "decimal") and is_code(name, nonnull, bool(code)):
        kind, mark = "text", CODE
    as_str = [whole(v) if mark == CODE else str(v).strip() for v in nonnull]
    distinct = len(set(as_str))
    top = Counter(as_str).most_common(5)
    prof: dict = {
        "name": name, "type": kind, "count": total, "nulls": total - len(nonnull),
        "null_rate": round((total - len(nonnull)) / total, 4) if total else 0.0,
        "distinct": distinct, "uniqueness": round(distinct / len(nonnull), 4) if nonnull else 0.0,
        "top_values": [{"value": v, "count": c} for v, c in top],
        "samples": as_str[:5],
    }
    if mark == CODE:
        prof["mark"] = mark
    if kind in ("integer", "decimal"):
        if mark:
            prof["mark"] = mark
        nums = [read_number(v, mark) for v in nonnull]
        nums_f = [float(x) for x in nums if x is not None]
        if nums_f:
            prof.update(min=min(nums_f), max=max(nums_f), mean=round(sum(nums_f) / len(nums_f), 4))
        if odd := [i for i, v in enumerate(values, start=1) if not is_null(v) and read_number(v, mark) is None]:
            prof["unread"] = {"count": len(odd), "first_row": odd[0]}
    if kind in ("date", "datetime"):
        prof["day_month"] = day_month_order(nonnull)
        month_first = prof["day_month"] == "month"
        dates = sorted(d for d in (parse_date(v, month_first) for v in nonnull) if d)
        if dates:
            prof.update(min=dates[0], max=dates[-1])
    lower = norm_name(name)
    symbols = Counter(CURRENCY[sym] for v in as_str for sym in CURRENCY if sym in v)
    if kind in ("integer", "decimal"):
        symbols.update(CURRENCY_WORDS[m[1].lower()] for v in as_str if (m := _MONEY_WORD.search(v)))
    semantic = []
    if is_id_like(name):
        semantic.append("identifier")
    if kind in ("integer", "decimal") and mark != "percent" and (any(w in lower for w in MONEY_WORDS) or symbols or mark):
        semantic.append("monetary")
        if symbols:
            prof["currency"] = symbols.most_common(1)[0][0]
        elif "currency" not in prof:
            prof["currency"] = None  # unknown stays unknown
    if kind in ("date", "datetime"):
        semantic.append("temporal")
    if kind == "text" and distinct <= max(12, 0.2 * max(len(nonnull), 1)) and len(nonnull) >= 5:
        semantic.append("categorical")
    if kind == "email":
        semantic.append("contact")
    prof["semantic"] = semantic + [f"holds:{k}" for k in sorted(content.by_values(nonnull))]
    return prof


def normalize_value(value, kind: str, month_first: bool = False, mark: str | None = None):
    """Typed value for graph properties; ``None`` for missing. Raw value is kept elsewhere."""
    if is_null(value):
        return None
    if kind == "text" and mark == CODE:
        return whole(value)
    if kind == "integer":
        n = read_number(value, mark)
        return int(n) if n is not None and n == n.to_integral_value() else (str(value).strip() if n is None else float(n))
    if kind == "decimal":
        n = read_number(value, mark)
        return float(n) if n is not None else str(value).strip()
    if kind == "boolean":
        if isinstance(value, bool):
            return value
        return _BOOL.get(str(value).strip().lower(), str(value).strip())
    if kind in ("date", "datetime"):
        return parse_date(value, month_first) or str(value).strip()
    if kind == places.KIND:
        return places.read(value)
    if kind == areas.KIND:
        return areas.read(value)
    if isinstance(value, str):
        return re.sub(r"\s+", " ", value.strip())
    return value


def normalize_key(value) -> str | None:
    """Stable identity form of a key value: '1001', '1001.0' and ' 1001 ' are the same key."""
    if is_null(value):
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    s = re.sub(r"\s+", " ", str(value).strip())
    if re.fullmatch(r"\d+\.0+", s):
        s = s.split(".")[0]
    return s.casefold()


def quality_findings(columns: list[dict], key_column: str | None, rows: int, history: bool = False) -> list[dict]:
    out = []
    for c in columns:
        if c["null_rate"] > 0.2 and rows >= 5:
            out.append({"severity": "warning", "column": c["name"], "code": "HIGH_NULL_RATE",
                        "message": f"{c['null_rate']:.0%} of values are missing"})
        if c["type"] == "mixed":
            out.append({"severity": "warning", "column": c["name"], "code": "MIXED_TYPES",
                        "message": "Values have inconsistent types"})
        if c.get("unread"):
            out.append({"severity": "warning", "column": c["name"], "code": "NOT_A_NUMBER",
                        # The value itself stays out: this message is shown to people who may not see the column.
                        "message": f"{c['unread']['count']} value(s) are not numbers and are left out of totals. "
                                   f"The first is in row {c['unread']['first_row']} of the table"})
        if c.get("mark") == "percent":
            out.append({"severity": "info", "column": c["name"], "code": "PERCENT",
                        "message": "Percentages are kept as parts of one, as Excel does, so 18% is 0.18"})
        if c.get("mark") == "dr_cr":
            out.append({"severity": "info", "column": c["name"], "code": "DR_AND_CR",
                        "message": "Amounts marked Dr are above zero and amounts marked Cr below it, so a total is the balance"})
        if c.get("day_month") == "both":
            out.append({"severity": "warning", "column": c["name"], "code": "MIXED_DATE_ORDER",
                        "message": "Some dates have the day first and others the month first. Where both are possible, "
                                   "the day was read first, so 03/04 is 3 April"})
        if c.get("day_month") == "unknown":
            out.append({"severity": "info", "column": c["name"], "code": "DATE_ORDER_ASSUMED",
                        "message": "No date shows whether the day or the month comes first. The day was read first, "
                                   "so 03/04 is 3 April"})
    if key_column:
        kc = next((c for c in columns if c["name"] == key_column), None)
        if kc and not history and kc["distinct"] < kc["count"] - kc["nulls"]:
            out.append({"severity": "error", "column": key_column, "code": "DUPLICATE_KEYS",
                        "message": f"{kc['count'] - kc['nulls'] - kc['distinct']} repeated key value(s); "
                                   "rows with the same key were merged into one object"})
        if kc and kc["nulls"]:
            out.append({"severity": "error", "column": key_column, "code": "MISSING_KEYS",
                        "message": f"{kc['nulls']} row(s) have no key and were kept as records only"})
    return out

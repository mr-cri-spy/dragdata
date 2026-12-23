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

NULL_MARKERS = {"", "null", "none", "nan", "n/a", "na", "-", "--", "#n/a", "nil", "undefined"}
CURRENCY = {"$": "USD", "€": "EUR", "£": "GBP", "₹": "INR", "¥": "JPY"}
_NUM = re.compile(r"^\(?[-+]?[$€£₹¥]?\s*[-+]?(\d{1,3}(,\d{3})+|\d+)(\.\d+)?\)?$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
_URL = re.compile(r"^https?://\S+$", re.I)
_DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%Y/%m/%d", "%d-%m-%Y", "%d %b %Y", "%b %d, %Y",
                 "%d-%b-%Y", "%Y%m%d")
_DATETIME_FORMATS = ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M",
                     "%Y-%m-%d %H:%M")
_BOOL = {"true": True, "false": False, "yes": True, "no": False, "y": True, "n": False}
ID_SUFFIXES = ("id", "number", "num", "no", "code", "key", "ref", "uuid", "sku")
MONEY_WORDS = ("amount", "price", "cost", "total", "revenue", "balance", "salary", "fee", "payment",
               "value", "spend", "budget", "income", "tax", "discount")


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


def parse_number(value) -> Decimal | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            return Decimal(str(value))
        except InvalidOperation:
            return None
    if not isinstance(value, str):
        return None
    s = value.strip()
    if not _NUM.match(s):
        return None
    neg = s.startswith("(") and s.endswith(")")
    s = re.sub(r"[()$€£₹¥,\s+]", "", s)
    try:
        d = Decimal(s)
    except InvalidOperation:
        return None
    return -d if neg else d


def parse_date(value) -> str | None:
    if isinstance(value, (dt.date, dt.datetime)):
        return value.isoformat()
    if not isinstance(value, str):
        return None
    s = value.strip()
    # Every known format contains digits, so most text needs no parsing.
    if len(s) < 6 or len(s) > 32 or not any(c.isdigit() for c in s):
        return None
    return _parse_date_text(s)


@functools.lru_cache(maxsize=20_000)
def _parse_date_text(s: str) -> str | None:
    """Cached: each value is parsed for the profile and again for the graph, and dates repeat."""
    for fmt in _DATETIME_FORMATS:
        try:
            return dt.datetime.strptime(s.rstrip("Z"), fmt).isoformat()
        except ValueError:
            pass
    for fmt in _DATE_FORMATS:
        try:
            return dt.datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    return None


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
         "update", "updates", "latest", "final", "copy", "raw", "dump", "extract", "report", "q1", "q2", "q3",
         "q4", "v1", "v2", "v3", "synthetic", "sample", "demo", "test", "dataset", "records", "record", "info",
         "details", "detail", "all", "full", "part", "of", "the", "and"}


_MONTHS = {w for m in ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
                       "november", "december") for w in (m, m[:3])} | {"sept"}


def table_concept(name: str) -> str:
    toks = [t for t in tokens(name.replace("/", " ")) if not t.isdigit() and t not in NOISE
            and not re.fullmatch(r"(19|20)\d\d|\d+[a-z]?|[a-z]\d+", t)]
    if not toks:
        return "record"
    toks = [t for t in toks if t not in _MONTHS] or toks  # order_lines_feb holds lines, as order_lines_jan does
    return singular(toks[-1])


def pascal(concept: str) -> str:
    return "".join(w.capitalize() for w in concept.split()) or "Record"


def infer_kind(values: list) -> str:
    nonnull = [v for v in values if not is_null(v)]
    if not nonnull:
        return "empty"
    n = len(nonnull)
    counts = Counter()
    for v in nonnull[:2000]:
        if isinstance(v, bool) or (isinstance(v, str) and v.strip().lower() in _BOOL):
            counts["boolean"] += 1
        elif isinstance(v, int) or (isinstance(v, str) and re.fullmatch(r"[-+]?\d+", v.strip())):
            counts["integer"] += 1
        elif parse_number(v) is not None:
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


def profile_column(name: str, values: list) -> dict:
    total = len(values)
    nonnull = [v for v in values if not is_null(v)]
    kind = infer_kind(values)
    as_str = [str(v).strip() for v in nonnull]
    distinct = len(set(as_str))
    top = Counter(as_str).most_common(5)
    prof: dict = {
        "name": name, "type": kind, "count": total, "nulls": total - len(nonnull),
        "null_rate": round((total - len(nonnull)) / total, 4) if total else 0.0,
        "distinct": distinct, "uniqueness": round(distinct / len(nonnull), 4) if nonnull else 0.0,
        "top_values": [{"value": v, "count": c} for v, c in top],
        "samples": as_str[:5],
    }
    if kind in ("integer", "decimal"):
        nums = [parse_number(v) for v in nonnull]
        nums_f = [float(x) for x in nums if x is not None]
        if nums_f:
            prof.update(min=min(nums_f), max=max(nums_f), mean=round(sum(nums_f) / len(nums_f), 4))
    if kind in ("date", "datetime"):
        dates = sorted(d for d in (parse_date(v) for v in nonnull) if d)
        if dates:
            prof.update(min=dates[0], max=dates[-1])
    lower = norm_name(name)
    symbols = Counter(sym for v in as_str for sym in CURRENCY if sym in v)
    semantic = []
    if is_id_like(name):
        semantic.append("identifier")
    if kind in ("integer", "decimal") and (any(w in lower for w in MONEY_WORDS) or symbols):
        semantic.append("monetary")
        if symbols:
            prof["currency"] = CURRENCY[symbols.most_common(1)[0][0]]
        elif "currency" not in prof:
            prof["currency"] = None  # unknown stays unknown
    if kind in ("date", "datetime"):
        semantic.append("temporal")
    if kind == "text" and distinct <= max(12, 0.2 * max(len(nonnull), 1)) and len(nonnull) >= 5:
        semantic.append("categorical")
    if kind == "email":
        semantic.append("contact")
    prof["semantic"] = semantic
    return prof


def normalize_value(value, kind: str):
    """Typed value for graph properties; ``None`` for missing. Raw value is kept elsewhere."""
    if is_null(value):
        return None
    if kind == "integer":
        n = parse_number(value)
        return int(n) if n is not None and n == n.to_integral_value() else (str(value).strip() if n is None else float(n))
    if kind == "decimal":
        n = parse_number(value)
        return float(n) if n is not None else str(value).strip()
    if kind == "boolean":
        if isinstance(value, bool):
            return value
        return _BOOL.get(str(value).strip().lower(), str(value).strip())
    if kind in ("date", "datetime"):
        return parse_date(value) or str(value).strip()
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

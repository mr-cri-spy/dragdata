"""CSV, Excel and Parquet extraction."""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import json
import re
import warnings
from collections import Counter
from collections.abc import Iterable
from decimal import Decimal

from ..profiling import AMOUNTS, id_concept, infer_kind, is_code, is_id_like, is_null, marked_as, norm_name, parse_date, parse_number, read_number, table_concept, tokens
from . import Extraction, ExtractionError, Table, check_zip_safety, unique_headers

ENCODINGS = ("utf-8-sig", "utf-16", "cp1252", "latin-1")


_MONEY = r"(?:rs\.?|inr|usd|eur|gbp|[₹$€£¥])"
_TOTAL = re.compile(rf"(?:(?:grand|sub|net|overall)[\s-]*)?totals?\s*(?:\(?{_MONEY}\)?)?\s*:?", re.I)
_CURRENCY = re.compile(_MONEY, re.I)


def _numbers(row: dict, marks: dict[str, str | None]) -> dict[str, Decimal]:
    return {c: n for c, v in row.items() if (n := read_number(v, marks.get(c))) is not None}


def leave_out_totals(table: Table) -> Table:
    """Take out rows that add up the ones above, or every amount would count twice. The table's notes say which.

    Such a row starts with a word such as "Total", and the rest is numbers. Without the word, all its numbers have to be the
    sums of at least two rows, and its empty first cell the only one. Above the last row, one number has to be the sum, as in a list a "Total" can be a value.
    """
    def start(row: dict) -> str:
        return next((str(v).strip() for v in row.values() if not is_null(v)), "")

    listed = [r for r in table.rows if not _TOTAL.fullmatch(start(r))]  # a total is often written without the Dr of the rows above
    marks = {c: marked_as([r.get(c) for r in listed]) for c in table.columns}
    near = {c: Decimal("0.0001" if m == "percent" else "0.01") for c, m in marks.items()}
    group: Counter = Counter()  # since the last subtotal
    whole: Counter = Counter()
    kept: list[int] = []
    left: list[tuple[int, bool]] = []
    gaps = False  # a row above has an empty first cell too, so an empty one says nothing
    for i, row in enumerate(table.rows):
        numbers = _numbers(row, marks)
        first = start(row)
        named = bool(_TOTAL.fullmatch(first))
        last = i == len(table.rows) - 1
        if kept and (numbers or (named and last)) and (named or is_null(row.get(table.columns[0]))) and not any(
                c not in numbers and not is_null(v) and not _CURRENCY.fullmatch(str(v).strip())
                for c, v in row.items() if not (named and str(v).strip() == first)):
            adds_up = [any(abs(n - sums[c]) <= near.get(c, Decimal("0.01")) for sums in (group, whole)) for c, n in numbers.items()]
            if (named and (any(adds_up) or last)) or (
                    not named and not gaps and len(kept) > 1 and all(adds_up) and any(numbers.values())):
                left.append((i, any(adds_up) or not numbers))
                group = Counter()
                continue
        kept.append(i)
        gaps = gaps or is_null(row.get(table.columns[0]))
        group.update(numbers)
        whole.update(numbers)
    if not left:
        return table

    def place(i: int) -> str:
        where = table.locations[i]
        if "page" in where:
            return f"Row {where['row']} of a table on page {where['page']}"
        return f"Row {where['row']}" if "row" in where else f"Line {where['line']}"

    for i, right in left[:5]:
        table.notes.append(f"{place(i)} holds totals and was left out, so that nothing is counted twice" + (
            "" if right else ". Its numbers are not the sums of the rows above it, so check the file"))
    if len(left) > 5:
        table.notes.append(f"{len(left) - 5} more row(s) with totals were left out")
    table.rows, table.locations = [table.rows[i] for i in kept], [table.locations[i] for i in kept]
    return table


_REMARK = re.compile(r"\*.*|(?:\S+\s+){3,}\S+|end\s+of\s+\S+", re.I | re.S)  # a sentence, or what is marked as a note
_CLOSING = re.compile(r"closing\s+balance\s*:?", re.I)


def leave_out_footer(table: Table) -> Table:
    """Take out what stands below a list that starts every row with a date, such as a statement of a bank: a remark alone on its line
    with all that follows it, and the closing balance, which is no entry. The table's notes say so."""
    first = table.columns[0]
    dated = [i for i, r in enumerate(table.rows) if not is_null(r.get(first)) and parse_date(r[first])]
    if len(table.columns) < 4 or not dated or 2 * len(dated) < dated[-1] + 1:
        return table
    kept = dated[-1] + 1
    below: list[int] = []
    for i in range(kept, len(table.rows)):
        filled = [str(v).strip() for v in table.rows[i].values() if not is_null(v)]
        if len(filled) == 1 and not is_null(table.rows[i].get(first)) and read_number(filled[0]) is None and _REMARK.fullmatch(filled[0]):
            table.notes.append(f"{len(table.rows) - i} line(s) below the list were left out, from \"{filled[0][:60]}\" on")
            break
        if filled and _CLOSING.fullmatch(filled[0]) and is_null(table.rows[i].get(first)):
            table.notes.append("The line with the closing balance was left out, because it is no entry")
            continue
        below.append(i)
    keep = [*range(kept), *below]
    table.rows, table.locations = [table.rows[i] for i in keep], [table.locations[i] for i in keep]
    return table


def leave_out_signatures(table: Table) -> Table:
    """Take out the lines below a last total that hold only a few words, such as "Prepared by" and "Checked by" under a salary sheet."""
    few = max(1, len(table.columns) // 3)

    def filled(row: dict) -> list[str]:
        return [str(v).strip() for v in row.values() if not is_null(v)]

    total = next((i for i in range(len(table.rows) - 1, 0, -1) if (f := filled(table.rows[i])) and _TOTAL.fullmatch(f[0])), None)
    below = table.rows[total + 1:] if total else []
    if not below or any(len(filled(r)) <= few for r in table.rows[:total]) or any(
            len(f := filled(r)) > few or any(read_number(v) is not None or parse_date(v) for v in f) for r in below):
        return table
    assert total is not None
    table.notes.append(f"{len(below)} line(s) below the total were left out, because they hold only a few words")
    table.rows, table.locations = table.rows[:total + 1], table.locations[:total + 1]
    return table


_MONTH_NAMES = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_A_MONTH = re.compile(r"(?<![a-z])(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|"
                      r"nov(?:ember)?|dec(?:ember)?)[\s,.'’/-]*(20\d\d|\d\d)(?!\d)", re.I)
_MONTH_WORD = re.compile(r"jan(uary)?|feb(ruary)?|mar(ch)?|apr(il)?|may|june?|july?|aug(ust)?|sept?(ember)?|oct(ober)?|nov(ember)?|dec(ember)?")
_FOR_MONTH = re.compile(r"\b(?:for|month)\b", re.I)
_LIFE = {"birth", "joining", "leaving", "exit", "expiry"}  # dates of a person or a thing, not of the row


def keep_month(table: Table, above: list) -> Table:
    """A line above the names such as "Salary sheet for the month of October 2026" says of every row what no column says. Without it, the
    sheet of November would read as news about the same rows. So it becomes a column, unless the rows have a date or a month of their own."""
    lines = [" ".join(str(c) for c in row if not is_null(c)) for row in above]
    said = {(int(y) % 100, _MONTH_NAMES.index(m[:3].lower()) + 1) for line in lines if _FOR_MONTH.search(line) for m, y in _A_MONTH.findall(line)}
    named = [_said_words([c]) for c in table.columns]
    if len(said) != 1 or not table.rows or any(n & {"date", "dt", "month", "period"} and not n & _LIFE for n in named):
        return table
    (year, month), = said
    table.columns = ["Month", *table.columns]
    table.rows = [{"Month": f"20{year:02}-{month:02}-01", **r} for r in table.rows]
    table.notes.append(f"Each row has the month that is written above the list, {month:02}/20{year:02}")
    return table


_MONTHS_ISO = re.compile(r"(20\d\d)-(0[1-9]|1[0-2])(?:-01(?:[T ]00:00:00)?)?(?=$|[\s/_-])")
_YEARS = re.compile(r"(?<!\d)(20\d\d)\s*[-/–]\s*(?:20)?(\d\d)(?![\d/-])")
_SUM = re.compile(r"(?:grand\s+|sum\s+)?total\b[\s:/_-]*", re.I)
_COUNTING = {"nos", "sr", "sl", "hsn", "sac", "gstin"}  # with an id or a code, these are numbers that are no amounts
_LASTING = {"customer", "client", "buyer", "debtor", "supplier", "vendor", "seller", "creditor", "party", "ledger", "item", "product", "employee"}
_PIECES = {"qty", "quantity", "quantities", "units", "pieces", "pcs"}
MIN_MONTHS = 3


def _month_of(name: str, years: tuple[int, int] | None) -> tuple[str, str] | None:
    """The month in which a column name starts, and what else it says, as in "Apr-26 Qty". ``years`` is the financial year of the
    sheet, for names that leave the year out. A number after it makes the name a day, such as 2026-04-15 or April 15, 2026."""
    found = _month_in(name, years)
    return None if found is None or found[1].lstrip(" ,.'’")[:1].isdigit() else found


def _month_in(name: str, years: tuple[int, int] | None) -> tuple[str, str] | None:
    if m := _MONTHS_ISO.match(name):
        return f"{m[1]}-{m[2]}-01", name[m.end():].strip(" /_-")
    if m := _A_MONTH.match(name):
        n = _MONTH_NAMES.index(m[1][:3].lower()) + 1
        return f"20{int(m[2]) % 100:02}-{n:02}-01", name[m.end():].strip(" /_-")
    word = re.match(r"[A-Za-z]+(?![A-Za-z])", name)
    if years and word and _MONTH_WORD.fullmatch(word[0].lower()):
        n = _MONTH_NAMES.index(word[0][:3].lower()) + 1
        return f"{years[0] if n > 3 else years[1]}-{n:02}-01", name[word.end():].strip(" /_-.")
    return None


def _no_amount(column: str, values: list) -> bool:
    """Whether the numbers in it only name or count something, so that they may stand on several rows. Mobile Revenue is an amount."""
    words = _said_words([column])
    return is_id_like(column) or is_code(column, values) or bool(words & _COUNTING) and not words & AMOUNTS


def _whose(column: str, kind: str) -> set[str]:
    """What a column names: the customer in Customer, Customer ID and Customer Name, and the ID of a list is that of its own rows."""
    words = tokens(column)
    name = {table_concept(" ".join(words[:-1]))} if len(words) > 1 and words[-1] == "name" else set()
    return {table_concept(column), *name, *({id_concept(column) or ""} if is_id_like(column) else ()), *({kind} if norm_name(column) in ("id", "code") else ())}


def months_to_rows(table: Table, above: list, max_rows: int) -> Table:
    """A sheet with a column for each month, such as Customer, Apr-26, May-26, Jun-26 and Total, says the same as a list with a row for each
    customer and month, and only from that can a total by month or of one quarter be worked out. Nothing is changed where that could be
    wrong: fewer than three months, a month that is no number, or another number whose meaning would change if it stood on every row."""
    lines = [" ".join(str(c) for c in row if not is_null(c)) for row in above]
    spans = {(int(a), int(a) // 100 * 100 + int(b)) for text in (*lines, table.name) for a, b in _YEARS.findall(text)}
    spans = {(a, b) for a, b in spans if b == a + 1}
    years = next(iter(spans)) if len(spans) == 1 else None
    found = {c: m for c in table.columns if (m := _month_of(c, years))}
    months = list(dict.fromkeys(m for m, _ in found.values()))
    parts = list(dict.fromkeys(p for _, p in found.values()))
    if len(months) < MIN_MONTHS or not table.rows or len({(m, p.lower()) for m, p in found.values()}) < len(found) or len(found) != len(months) * len(parts):
        return table
    # Each part of a month under one name, and that is no name of another column.
    others = [c for c in table.columns if c not in found]
    amounts = "Quantity" if _said_words([*lines, table.name]) & _PIECES else "Value"
    called = {p: p or amounts for p in parts}
    if {"month", *(n.lower() for n in called.values())} & {c.lower() for c in others} or len({n.lower() for n in called.values()}) < len(called):
        return table
    marks = {c: marked_as([r.get(c) for r in table.rows]) for c in table.columns}
    if any(not is_null(r.get(c)) and read_number(r[c], marks[c]) is None for r in table.rows for c in found):
        return table
    for p in parts:  # April in percent and May without the sign are no one column: 10% is 0.1, and next to 0.1 it is a text
        both = [(r.get(c), marks[c]) for c in found if found[c][1] == p for r in table.rows if not is_null(r.get(c))]
        mark = marked_as([v for v, _ in both])
        if any(read_number(v, mark) != read_number(v, own) for v, own in both):
            return table
    sums = []
    for c in others:
        held = [r for r in table.rows if not is_null(r.get(c))]
        numbers = sum(read_number(r[c], marks[c]) is not None for r in held)
        if numbers and 2 * numbers >= len(held):  # a word such as "pending" between the amounts does not make them less of an amount
            part = next((p for p in parts if _SUM.match(c) and _SUM.sub("", c, count=1).strip().lower() == p.lower()), None)
            if part is not None and numbers == len(held) and all(abs((read_number(r[c], marks[c]) or 0) - sum((read_number(r.get(m), marks[m]) or 0 for m in found if found[m][1] == part), Decimal(0)))
                                        <= Decimal("0.01") * len(months) for r in held):
                sums.append(c)
            elif not _no_amount(c, [r[c] for r in held]):
                return table
    if len(table.rows) * len(months) > max_rows:
        table.notes.append("The sheet has a column for each month and was read as it is, because a row for each month would be too many rows")
        return table
    at = {(found[c][0], found[c][1]): c for c in found}
    keep = [c for c in others if c not in sums]
    rows: list[dict] = []
    locations: list[dict] = []
    empty = 0
    for row, where in zip(table.rows, table.locations):
        told = [x for x in months if any(not is_null(row.get(at[x, p])) for p in parts)]
        empty += not told
        for x in told:
            rows.append({**{c: row.get(c) for c in keep}, "Month": x, **{called[p]: row.get(at[x, p]) for p in parts}})
            locations.append({**where, "column": ", ".join(at[x, p] for p in parts)})
    if not rows:
        return table
    for c in keep:  # the type of a column is told by its first values, and these can all be amounts though most of the sheet has none
        now = [r[c] for r in rows]
        if infer_kind(now, marked_as(now)) in ("integer", "decimal") and not _no_amount(c, [v for v in now if not is_null(v)]):
            return table
    # A row of "Sales by customer" is no customer now, or there would be one for every month.
    kind = table_concept(table.name)
    kept = {kind} & _LASTING | {x for c in keep for x in _whose(c, kind)}
    if kind in kept:
        before = table_concept(re.split(r"\bby\b", table.name, maxsplit=1, flags=re.I)[0])
        table.about = before if before not in kept | {"record"} else f"{kind} month"
    table.columns = [*keep, "Month", *called.values()]
    table.rows, table.locations = rows, locations
    table.notes.append(f"The sheet has a column for each of {len(months)} months, and each month was read as a row of its own" + (
        f". {', '.join(sums)} was left out, because it adds them up" if sums else ""))
    if empty:
        table.notes.append(f"{empty} row(s) hold no number in any month and were left out, as they say nothing of a month")
    return table


_AS_ON = re.compile(r"\bas\s+(?:on|at|of)\b(?:\s+date)?[\s:\-]*(\d{4}-\d\d-\d\d|\d{1,2}(?:st|nd|rd|th)?[\s./-]*(?:\d{1,2}|[a-z]{3,9})[\s.,'’/-]*\d{2,4}"
                    r"|[a-z]{3,9}\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4})(?!\d)", re.I)
_OWED = {"outstanding", "outstandings", "pending", "overdue", "receivable", "receivables", "payable", "payables", "ageing", "aging", "unpaid"}
_STANDS = {*_OWED, "due", "dues", "stock", "stocks", "inventory", "balance", "balances", "closing"}
_EVENT = {"date", "dt"}  # of something that happened, unless it is in a person's life or still to come


_CAMEL = re.compile(r"(?<=[a-z])(?=[A-Z])")
_ORDINAL = re.compile(r"(?<![^\W_])\d{1,2}(?:st|nd|rd|th)(?![^\W_])", re.I)


def _said_words(texts: list[str]) -> set[str]:
    """Also of a name such as PostingDate, in which only the capitals tell the words apart."""
    return set(re.findall(r"[a-z]+", _CAMEL.sub(" ", " ".join(texts)).lower()))


def _one_day(text: str) -> str | None:
    """Titles write a day in more ways than columns do, as in 31st Oct'26 or October 31, 2026."""
    parts = re.findall(r"\d+|[a-z]+", re.sub(r"(?<=\d)(?:st|nd|rd|th)\b", "", text.lower()))
    if len(parts) != 3:  # 31102026, or a number that is no day, as in "Stock as of 12500"
        return None
    if not re.fullmatch(r"\d{4}", parts[0]):
        first, second, year = parts
        if first.isalpha():
            first, second = second, first
        parts = [f"20{year}" if len(year) == 2 else year, second, first]
    return parse_date("-".join(p[:3].title() if p.isalpha() else p.zfill(2) for p in reversed(parts)))


def _nothing(row: Iterable) -> bool:
    """A total of zero with no row above it: nobody owes anything."""
    first, *rest = [str(v).strip() for v in row if not is_null(v)] or [""]
    return bool(_TOTAL.fullmatch(first)) and all(read_number(v) == 0 for v in rest)


def _only_names(rows: list) -> int | None:
    """The last row, if nothing but the column names stands below lines such as "Ageing as on 30-Nov-2026". On that day nobody owed anything.
    A total of zero can follow."""
    rows = rows[:-1] if 1 < len(rows) < 17 and _nothing(rows[-1]) else rows
    filled = [[str(c) for c in r if c is not None and str(c).strip()] for r in rows[:16]]
    if not 1 < len(rows) < 16 or len(filled[-1]) < 2 or not _names(rows[-1]) or any(len(f) > 1 for f in filled[:-1]):
        return None
    return len(rows) - 1 if any(_one_day(m) for f in filled[:-1] for m in _AS_ON.findall(f[0])) else None


def keep_day(table: Table, above: list) -> Table:
    """A line above the names such as "Ageing as on 31-Oct-2026" says that the list tells how things stood on that day, and the next one
    takes its place. Only a list of what is owed, in stock or left is read so. A register or a statement "as on" a day tells
    what happened until then, and that stays true."""
    lines = [" ".join(str(c) for c in row if not is_null(c)) for row in above]
    found = {d for line in lines for m in _AS_ON.findall(line) if (d := _one_day(m))}
    if len(found) != 1:
        return table
    names = [_said_words([c]) for c in table.columns]
    titles = _said_words([*lines, table.name])
    said = titles | set().union(*(n for n in names if not n & _EVENT))
    happened = any(n & _EVENT and not n & {*_LIFE, "due"} for n in names)
    booked = any(n & {"debit", "credit", "withdrawal", "withdrawals", "deposit", "deposits", "narration"} for n in names)
    if not said & (_OWED if happened else _STANDS) or (happened and booked):
        return table
    table.as_on = str(found.pop())[:10]
    if len(table.rows) == 1 and _nothing(table.rows[0].values()):
        table.rows, table.locations = [], []
    lasting = [*lines, table.name, table.part, *table.columns]  # the name of an only sheet is not in the name of the table
    words = [w for t in lasting for w in re.findall(r"[^\W\d_]+", _A_MONTH.sub(" ", _ORDINAL.sub(" ", _AS_ON.sub(" ", t))).lower()) if not _MONTH_WORD.fullmatch(w)]
    table.series = hashlib.sha256(json.dumps(words, ensure_ascii=False).encode()).hexdigest()[:32]
    table.notes.append(f"The list tells how things stood on {table.as_on}. A later list of the same kind takes its place, and this day can still be asked for")
    return table


def _finished(table: Table, above: list, max_rows: int, as_is: bool) -> Table:
    table = leave_out_totals(leave_out_signatures(leave_out_footer(table)))
    return keep_day(keep_month(table if as_is else months_to_rows(table, above, max_rows), above), above)


def decode_text(data: bytes) -> tuple[str, str]:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16"), "utf-16"
    for enc in ENCODINGS:
        if enc == "utf-16":
            continue
        try:
            return data.decode(enc), enc
        except UnicodeDecodeError:
            continue
    raise ExtractionError("ENCODING", "Could not decode the text")


# A first line with every name in quotes and a comma between them leaves nothing to guess. One name alone can also be a title.
# It is a name if the line below is one value in quotes too, or if nothing in it needs quotes: who still wrote them, wrote them for a name.
_NAME = r'"(?:[^"]|"")*+"'
_ALL_QUOTED = re.compile(rf'{_NAME}(?:(?:,{_NAME})++\r?(?:\n|\Z)|\r?(?:\n?\Z|\n{_NAME}\r?(?:\n|\Z)))|"[^",;\t|\r\n]*"\r?\n(?!")')

_TITLE = re.compile(rf'{_NAME}\r?\n')


def extract_csv(data: bytes, filename: str, max_rows: int, as_is: bool = False) -> Extraction:
    text, encoding = decode_text(data)
    if "\x00" in text:
        raise ExtractionError("CORRUPT_FILE", "The file contains binary data, not delimited text")
    sample = text[:20000]
    delimiter = "\t" if filename.lower().endswith(".tsv") else ","
    if not filename.lower().endswith(".tsv") and _ALL_QUOTED.match(text):
        delimiter = ","
    else:
        title = _TITLE.match(sample)
        for part in (sample, sample[title.end():]) if title else (sample,):  # a title in quotes on the first line has no say
            try:
                delimiter = csv.Sniffer().sniff(part, delimiters=",;\t|").delimiter
                break
            except csv.Error:
                pass
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    numbered = []
    start = 1  # the line a row starts on: a quoted value can run over several lines
    for i, row in enumerate(reader):
        if i > max_rows + 1:
            raise ExtractionError("RESOURCE_LIMIT", f"More than {max_rows} rows")
        if any(c.strip() for c in row) and not _is_line(row):
            numbered.append((start, row))
        start = reader.line_num + 1
    if not numbered:
        raise ExtractionError("EMPTY_FILE", "No rows found")
    h = _below_title([r for _, r in numbered], 0)
    names, values, notes = _heading([r for _, r in numbered], h)
    header = unique_headers(names)
    out = Extraction(metadata={"encoding": encoding, "delimiter": delimiter})
    rows, locs = [], []
    ragged = 0
    for line_no, raw in numbered[values:]:
        if len(raw) != len(header):
            ragged += 1
        if len(raw) > len(header):
            extra = raw[len(header):]
            raw = raw[:len(header)]
            if any(e.strip() for e in extra):
                out.warnings.append(f"Line {line_no}: {len(extra)} extra value(s) kept as _overflow")
                over: dict[str, str | None] = dict(zip(header, raw))
                over["_overflow"] = "|".join(extra)
                rows.append(over)
                locs.append({"line": line_no})
                continue
        rows.append({h: (raw[i] if i < len(raw) else None) for i, h in enumerate(header)})
        locs.append({"line": line_no})
    if ragged:
        out.warnings.append(f"{ragged} row(s) had a different number of fields than the header")
    columns = header + (["_overflow"] if any("_overflow" in r for r in rows) else [])
    name = filename.rsplit(".", 1)[0]
    out.tables.append(_finished(Table(name=name, part="", columns=columns, rows=rows, locations=locs, notes=notes),
                                [r for _, r in numbered[:h]], max_rows, as_is))
    return out


def _names(row) -> bool:
    """Whether a row can be column names: words, and years such as 2024 or several months beside them. Excel holds a month as its first day."""
    cells = [c for c in row if not is_null(c)]
    years = [c for c in cells if re.fullmatch(r"(19|20)\d\d", str(c).strip())]
    months = [c for c in cells if _MONTHS_ISO.fullmatch(str(c).strip())]
    if len({str(c) for c in months}) >= MIN_MONTHS and len({str(c) for c in months}) == len(months):
        years += months
    return len(cells) > len(years) and all(
        c in years or (isinstance(c, str) and parse_number(c) is None and not parse_date(c)) for c in cells)


_LINE = re.compile(r"[*=_.-]{3,}")


def _is_line(row) -> bool:
    """Whether a row only draws a line, as some statements do around their column names."""
    cells = [str(c).strip() for c in row if c is not None and str(c).strip()]
    return bool(cells) and all(_LINE.fullmatch(c) for c in cells)


def _under_labels(rows: list, start: int) -> int:
    """The row with the column names below an address and lines such as "Account No :, 1234", however few rows the list has.
    Otherwise ``start``."""
    for n, row in enumerate(rows[start:start + 40], start):
        filled = [c for c in row if c is not None and str(c).strip()]
        if len(filled) < 4:
            continue
        above = [[str(c).strip() for c in r if c is not None and str(c).strip()] for r in rows[start:n]]
        pairs = [r for r in above if len(r) > 1]
        # A label and its value, or several such pairs. Column names can end in a colon too, and then more of them follow.
        labels = [r for r in pairs if len(r) % 2 == 0 and all(a.endswith((":", ":-")) or b.startswith(":") for a, b in zip(r[::2], r[1::2]))]
        fits = n + 1 < len(rows) and _names(row) and not _names(rows[n + 1]) and sum(c is not None and bool(str(c).strip()) for c in rows[n + 1]) >= 3
        return n if fits and (2 * len(labels) >= len(pairs) if pairs else n - start <= 15) else start
    return start


def _two_lines(top, below, values) -> list | None:
    """The column names of a heading in two lines, such as Opening and Closing, each over Qty and Value. None if it is no such heading."""
    def words(row) -> list[str]:
        return ["" if c is None else str(c).strip() for c in row]

    a, b = words(top), words(below)
    a, b = [x + [""] * (max(len(a), len(b)) - len(x)) for x in (a, b)]
    if sum(map(bool, a)) < 2 or not _names(top) or not _names(below) or _names(values):
        return None
    group, out = "", []
    parts: dict[str, list[str]] = {}
    for over, under in zip(a, b):
        if over:
            group = over if under and under != over else ""  # with nothing below, it is the name of one column
        if under and group:
            parts.setdefault(group, []).append(under)
        # "Invoice Details" over "Invoice number" says nothing that "Invoice number" does not
        repeats = group and under and {*group.lower().split()} & {*under.lower().split()} and b.count(under) == 1 and under not in a
        out.append(f"{group} {under}" if group and under and not repeats else under or over)
    # Two groups with the same name in both are no chance. Nor are lines that fit together: each name of the upper one stands over several
    # names, or over nothing, and both occur. Anything less can be a title, such as "Period, Jan 2026", or names above a record.
    wide = [set(p) for p in parts.values() if len(p) > 1]
    alone = [c for c, under in zip(a, b) if c and under in ("", c)]
    fits = wide and len(wide) == len(parts) and alone and all(out) and all(len(p) == len({*p}) for p in parts.values()) and not any(
        over and under and over != under and i + 1 < len(a) and a[i + 1] for i, (over, under) in enumerate(zip(a, b)))
    return out if fits or any(p & q for i, p in enumerate(wide) for q in wide[:i]) else None


def _heading(rows: list, h: int) -> tuple[list, int, list[str]]:
    """The column names if row ``h`` holds them or a part of them, where the values start, and what to tell about it."""
    for top in (h - 1, h):
        if top >= 0 and top + 2 < len(rows) and (names := _two_lines(rows[top], rows[top + 1], rows[top + 2])):
            return names, top + 2, [*([f"{top} line(s) above the header were treated as titles"] if top else []),
                                    "The column names were put together from two lines"]
    return list(rows[h]), h + 1, [f"{h} line(s) above the header were treated as titles"] if h else []


def _below_title(rows: list, start: int) -> int:
    """The row with the column names, if ``start`` is only a title. A title such as "Period, Jan 2026" ends early."""
    if (last := _only_names(rows)) is not None:
        return last
    found = _by_width(rows, start)
    return found if found != start else _under_labels(rows, start)


def _by_width(rows: list, start: int) -> int:
    ends = [max((i for i, c in enumerate(row, start=1) if c is not None and str(c).strip()), default=0) for row in rows[:50]]
    usual = Counter(ends).most_common(1)[0][0]
    if ends[start] >= usual:
        return start
    # It is too short. It is a title if a full line of names follows, with values under it.
    below = next((n for n in range(start + 1, len(ends[:15])) if ends[n] >= usual), len(rows))
    return below if below + 1 < len(rows) and _names(rows[below]) and not _names(rows[below + 1]) else start


def _cell(value):
    if isinstance(value, dt.datetime):
        return value.isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, dt.time):
        return value.isoformat()
    return value


def _header_index(rows: list[tuple]) -> int:
    for i, row in enumerate(rows[:15]):
        filled = [c for c in row if c is not None and str(c).strip() != ""]
        if len(filled) >= 2 and (all(isinstance(c, str) for c in filled) or _names(row)):
            return _below_title(rows, i)
    for i, row in enumerate(rows[:15]):
        if any(c is not None and str(c).strip() != "" for c in row):
            return _under_labels(rows, i)
    return 0


_EXPLAINS = {"readme", "instruction", "instructions", "help", "cover", "coverpage", "aboutthisfile", "howtouse", "disclaimer", "guidelines"}


def leave_out_explanations(tables: list[Table]) -> list[Table]:
    """A sheet called Read me or Instructions tells about the others, and its lines are no records. A file with nothing else keeps it."""
    told = [t for t in tables if re.sub(r"[^a-z]", "", t.part.lower()) in _EXPLAINS]
    if not told or len(told) == len(tables):
        return tables
    rest = [t for t in tables if t not in told]
    rest[0].notes.append(f"Not read as a list, because the name says that it explains the file: {', '.join(t.part for t in told)}")
    return rest


def extract_xlsx(data: bytes, filename: str, max_rows: int, as_is: bool = False) -> Extraction:
    check_zip_safety(data)
    import openpyxl

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            values_wb = openpyxl.load_workbook(io.BytesIO(data), read_only=False, data_only=True)
            formula_wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=False)
        except Exception as exc:  # openpyxl raises many types for malformed packages
            raise ExtractionError("CORRUPT_FILE", f"Could not read workbook: {type(exc).__name__}") from exc
    out = Extraction(metadata={"sheets": values_wb.sheetnames})
    if filename.lower().endswith(".xlsm"):
        out.warnings.append("Macro-enabled workbook: macros were not executed or extracted")
    stem = filename.rsplit(".", 1)[0]
    for ws in values_wb.worksheets:
        if ws.sheet_state != "visible":
            out.warnings.append(f"Sheet {ws.title!r} is hidden; extracted anyway")
        formulas = empty = 0
        fws = formula_wb[ws.title]
        for row, results in zip(fws.iter_rows(values_only=True), ws.iter_rows(values_only=True)):
            for c, result in zip(row, results):
                if isinstance(c, str) and c.startswith("="):
                    formulas += 1
                    empty += result is None
            if formulas > 100000:
                break
        merged = len(ws.merged_cells.ranges)
        spread = {}  # words of a merged cell stand for all its rows; a number does not, or it would count twice
        for area in ws.merged_cells.ranges:
            value = ws.cell(area.min_row, area.min_col).value
            if area.max_row > area.min_row and area.max_row - area.min_row < max_rows and isinstance(
                    value, str) and value.strip() and parse_number(value) is None:
                spread.update({(n, area.min_col - 1): value for n in range(area.min_row + 1, area.max_row + 1)})
        numbered = []
        for excel_row, row in enumerate(ws.iter_rows(values_only=True), start=1):
            if excel_row > max_rows + 20:
                raise ExtractionError("RESOURCE_LIMIT", f"Sheet {ws.title!r} has more than {max_rows} rows")
            if any(c is not None and str(c).strip() != "" for c in row) and not _is_line(row):
                numbered.append((excel_row, tuple(spread.get((excel_row, i), c) for i, c in enumerate(row)) if spread else row))
        if not numbered:
            continue
        h = _header_index([r for _, r in numbered])
        names, values, notes = _heading([r for _, r in numbered], h)
        header = unique_headers(names)
        table_rows = [{header[i]: _cell(r[i]) if i < len(r) else None for i in range(len(header))}
                      for _, r in numbered[values:]]
        locs = [{"sheet": ws.title, "row": n} for n, _ in numbered[values:]]
        if formulas:
            notes.append(f"{formulas} formula cell(s): cached values used, formulas not executed")
        if empty:
            notes.append(f"{empty} formula cell(s) have no saved result and were read as empty. Open the file in Excel or "
                         "LibreOffice, save it, and load it again")
        if merged:
            notes.append(f"{merged} merged range(s): words stand for every row of the range, numbers only for its first")
        out.tables.append(_finished(Table(
            name=f"{stem} / {ws.title}" if len(values_wb.worksheets) > 1 else stem, part=ws.title, columns=header,
            rows=table_rows, locations=locs, notes=notes), [r for _, r in numbered[:h]], max_rows, as_is))
    if not out.tables:
        raise ExtractionError("EMPTY_FILE", "The workbook has no data")
    out.tables = out.tables if as_is else leave_out_explanations(out.tables)
    return out


def extract_xls(data: bytes, filename: str, max_rows: int, as_is: bool = False) -> Extraction:
    import xlrd

    try:
        book = xlrd.open_workbook(file_contents=data, on_demand=True)
    except Exception as exc:
        raise ExtractionError("CORRUPT_FILE", f"Could not read .xls workbook: {type(exc).__name__}") from exc
    out = Extraction(metadata={"sheets": book.sheet_names()})
    stem = filename.rsplit(".", 1)[0]
    for sheet in book.sheets():
        if sheet.nrows > max_rows + 20:
            raise ExtractionError("RESOURCE_LIMIT", f"Sheet {sheet.name!r} has more than {max_rows} rows")
        rows = []
        for r in range(sheet.nrows):
            vals = []
            for c in range(sheet.ncols):
                cell = sheet.cell(r, c)
                if cell.ctype == xlrd.XL_CELL_DATE:
                    try:
                        vals.append(xlrd.xldate.xldate_as_datetime(cell.value, book.datemode).isoformat())
                    except Exception:
                        vals.append(cell.value)
                elif cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                    vals.append(None)
                else:
                    vals.append(cell.value)
            rows.append((r + 1, tuple(vals)))
        rows = [(n, r) for n, r in rows if any(c is not None and str(c).strip() != "" for c in r) and not _is_line(r)]
        if not rows:
            continue
        h = _header_index([r for _, r in rows])
        names, values, notes = _heading([r for _, r in rows], h)
        header = unique_headers(names)
        table_rows = [{header[i]: r[i] if i < len(r) else None for i in range(len(header))} for _, r in rows[values:]]
        locs = [{"sheet": sheet.name, "row": n} for n, _ in rows[values:]]
        out.tables.append(_finished(Table(
            name=f"{stem} / {sheet.name}" if book.nsheets > 1 else stem, part=sheet.name, columns=header,
            rows=table_rows, locations=locs, notes=notes), [r for _, r in rows[:h]], max_rows, as_is))
    if not out.tables:
        raise ExtractionError("EMPTY_FILE", "The workbook has no data")
    out.tables = out.tables if as_is else leave_out_explanations(out.tables)
    return out


def extract_parquet(data: bytes, filename: str, max_rows: int) -> Extraction:
    try:
        import pyarrow.parquet as pq  # optional dependency: pip install dragdata[parquet]
    except ImportError as exc:
        raise ExtractionError("UNSUPPORTED_FORMAT",
                              "Parquet support is not installed on this server (optional 'parquet' extra)") from exc
    try:
        table = pq.read_table(io.BytesIO(data))
    except Exception as exc:
        raise ExtractionError("CORRUPT_FILE", f"Could not read Parquet: {type(exc).__name__}") from exc
    if table.num_rows > max_rows:
        raise ExtractionError("RESOURCE_LIMIT", f"More than {max_rows} rows")
    columns = unique_headers(table.column_names)
    rows = [{columns[i]: _cell(v) for i, v in enumerate(r.values())} for r in table.to_pylist()]
    out = Extraction(metadata={"schema": str(table.schema)})
    out.tables.append(Table(name=filename.rsplit(".", 1)[0], part="", columns=columns, rows=rows,
                            locations=[{"row": i + 1} for i in range(len(rows))]))
    return out

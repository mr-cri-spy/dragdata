"""Reading a tax credit statement (Form 26AS, Form 168 from tax year 2026-27), and the TDS that the books show.

Both are read by the names of their columns, wherever they stand, since a statement holds many small tables one below the
other: each customer with its totals, then the lines of that customer. The text file that the tax site gives has ``^``
between its cells. Only the part about ordinary TDS is used. A line that cannot be read is reported, never left out in
silence. The PAN and the address in a statement are not kept.
"""
from __future__ import annotations

import csv
import io
import re
import warnings
import zipfile
import zlib
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import PurePosixPath
from typing import Any

from .cashflow import amount
from .extract import ExtractionError, check_zip_safety
from .extract.tabular import decode_text
from .profiling import read_dates as _dates

MAX_LINES = 20_000
MAX_ROWS = 100_000
MAX_ZIPPED = 25 * 1024 * 1024  # what the file inside a zip may be, unpacked
TAN = re.compile(r"[A-Z]{4}\d{5}[A-Z]")
PAN = re.compile(r"[A-Z]{5}\d{4}[A-Z]", re.I)  # also inside a longer word: a name hidden too often does no harm
_PART = re.compile(r"part[\s-]*([a-h]\d?|[ivx]+)\b", re.I)
_OTHER_PARTS = re.compile(r"15\s*g|15\s*h|\b121\b|immovable|virtual|landlord|tenant|seller|buyer|proviso|194\s*-?\s*(?:ia|ib|m|b|r|s)\b|collected|lower", re.I)
_ALL_PARTIES = re.compile(r"(?:gross|grand)\s+total\b", re.I)  # "Gross Total Across Deductor(s)", below the last customer

# The names a column goes by, without spaces, marks and currency.
_STATEMENT = {
    "name": {"nameofdeductor", "deductorname", "nameofthedeductor", "deductor"},
    "tan": {"tanofdeductor", "tan", "tannumber", "deductortan", "tanofthedeductor"},
    "section": {"section", "sectioncode", "paymentcode", "sectionpaymentcode", "naturecode"},
    "date": {"transactiondate", "dateofpaymentcredit", "dateofpayment", "dateofcredit", "dateofpaymentorcredit"},
    "status": {"statusofbooking", "bookingstatus", "status"},
    "booked_on": {"dateofbooking", "bookingdate"},
    "paid": {"amountpaidcredited", "amountpaid", "amountcredited", "amountpaidorcredited"},
    "tds": {"taxdeducted", "tdsdeducted", "taxdeductedatsource"},
    "deposited": {"tdsdeposited", "taxdeposited"},
}
_BOOKS = {
    "date": {"date", "voucherdate", "vchdate", "invoicedate", "billdate", "transactiondate"},
    "customer": {"customer", "customername", "party", "partyname", "particulars", "nameofdeductor", "deductor", "deductorname", "ledger"},
    "tds": {"tdsamount", "tds", "taxdeducted", "tdsdeducted", "tdsreceivable", "debit", "debitamount", "amount"},
    "back": {"credit", "creditamount"},
    "invoice_ref": {"invoicenumber", "invoiceno", "invoice", "invoiceref", "billno", "billnumber", "againstinvoice", "refno"},
}
_ABOUT = {"year": {"financialyear", "taxyear"}, "made_on": {"filecreationdate", "dateoffilecreation", "dataupdatedtill"},
          "owner": {"nameofassessee", "assesseename", "nameoftaxpayer"}}
_UPDATED = re.compile(r"data\s+updated\s+till\W*(\d\S*)", re.I)  # above the table in some copies
_NOT_A_PARTY = re.compile(r"(?:(?:opening|closing)\s*balance|(?:grand\s*)?totals?|carried\s*over|brought\s*forward)\s*:?", re.I)


@dataclass
class Read:
    """The lines of one file, and everything about it that a person should see before it is used."""
    lines: list[dict[str, Any]] = field(default_factory=list)
    years: list[str] = field(default_factory=list)  # that the file speaks for, also if it has no line for one
    made_on: str | None = None
    owner: str = ""
    unread: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    titles: list[str] = field(default_factory=list)  # what stands above the table of a ledger, such as the company


def year_of(day: date) -> str:
    """The Indian tax year of a day: April to March."""
    start = day.year if day.month >= 4 else day.year - 1
    return f"{start}-{(start + 1) % 100:02d}"


def _plain(cell: Any) -> str:
    text = re.sub(r"\((?:rs\.?|inr|₹)\)|\brs\.?|₹|\binr\b", "", str(cell or "").casefold())
    return re.sub(r"[^a-z0-9]", "", text)


def _said(cell: Any) -> str:
    if isinstance(cell, datetime | date):
        return cell.isoformat()[:10]
    return "" if cell is None else str(cell).strip()


def unzip(name: str, data: bytes, password: str) -> tuple[str, bytes]:
    """The one table in a zip file, as the tax site gives it, with its own name. The password is used here and nowhere kept."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as box:
            inside = [i for i in box.infolist() if i.filename.lower().endswith((".txt", ".csv", ".tsv", ".xlsx", ".xlsm"))
                      and not i.filename.startswith("__MACOSX/")]
            if len(inside) != 1:
                raise ExtractionError("UNSUPPORTED", "The zip file holds " + (
                    "more than one table. Open it and choose one file" if inside else "no text, Excel or CSV file"))
            it, locked = inside[0], bool(inside[0].flag_bits & 1)
            if it.file_size > MAX_ZIPPED:
                raise ExtractionError("RESOURCE_LIMIT", "The file inside the zip file is too large")
            if it.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED) or it.flag_bits & 0x40:  # also AES, which Python cannot open
                raise ExtractionError("UNSUPPORTED", "This kind of zip file cannot be opened here. Open it yourself and choose the file inside it")
            if locked and not password:
                raise ExtractionError("PASSWORD", "The zip file has a password")
            try:
                with box.open(it, pwd=password.encode() if locked else None) as f:
                    out = f.read(MAX_ZIPPED + 1)
            except (RuntimeError, zipfile.BadZipFile, zlib.error, EOFError) as exc:
                if locked:  # a wrong password may also show only as damaged content
                    raise ExtractionError("PASSWORD", "The password does not open the zip file") from exc
                raise
    except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, OSError, ValueError) as exc:
        raise ExtractionError("CORRUPT_FILE", "The zip file is damaged") from exc
    if len(out) > MAX_ZIPPED:
        raise ExtractionError("RESOURCE_LIMIT", "The file inside the zip file is too large")
    return it.filename.replace("\\", "/").rsplit("/", 1)[-1], out


def open_file(kind: str, filename: str, data: bytes, password: str = "") -> tuple[str, Read]:
    """A file as a person chose it, also a zip. The tax site puts the PAN in the name of the file. It is not kept, here or in the lines."""
    name = PAN.sub("PAN", PurePosixPath(filename.replace("\\", "/")).name)
    if name.lower().endswith(".zip"):
        name, data = unzip(name, data, password)
        name = PAN.sub("PAN", name)[:300]
    got = (read_statement if kind == "statement" else read_books)(name, data)
    if not got.years and not got.unread:
        raise ExtractionError("NO_TDS", "The file has no line with TDS, and does not say which tax year it is for")
    return name, got


def _rows(name: str, data: bytes) -> Iterator[tuple[dict[str, Any], list[Any]]]:
    """Every row of a file with its place."""
    low = name.lower()
    if low.endswith((".xlsx", ".xlsm")):
        check_zip_safety(data)
        import openpyxl

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            try:
                book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
            except Exception as exc:  # openpyxl raises many types for malformed packages
                raise ExtractionError("CORRUPT_FILE", "This workbook could not be opened") from exc
            try:
                for sheet in book.worksheets:
                    sheet.reset_dimensions()
                    for n, row in enumerate(sheet.iter_rows(values_only=True), start=1):
                        yield {"sheet": sheet.title, "row": n}, list(row)
            except Exception as exc:  # a sheet is parsed only while it is read
                raise ExtractionError("CORRUPT_FILE", "A sheet of this workbook could not be read") from exc
            finally:
                book.close()
        return
    if not low.endswith((".txt", ".csv", ".tsv")):
        raise ExtractionError("UNSUPPORTED", "Choose the statement as text (.txt), Excel (.xlsx) or CSV. A PDF is not read here, "
                              "because an amount in the wrong column would not be noticed")
    text, _ = decode_text(data)
    if "\x00" in text:
        raise ExtractionError("CORRUPT_FILE", "The file holds binary data, not text")
    if text.count("^") > max(5, text.count("\n") // 2):
        for n, line in enumerate(text.splitlines(), start=1):
            yield {"line": n}, line.split("^")
        return
    reader = csv.reader(io.StringIO(text), delimiter="\t" if low.endswith(".tsv") or text.count("\t") > text.count(",") else ",")
    try:
        start = 1
        for row in reader:
            yield {"line": start}, row
            start = reader.line_num + 1
    except csv.Error as exc:
        raise ExtractionError("CORRUPT_FILE", "The rows of this file could not be read") from exc


def _columns(row: list[Any], names: dict[str, set[str]]) -> dict[str, int]:
    """Which cell of a row of headings is which. A name that is used twice counts where it stands first."""
    out: dict[str, int] = {}
    for i, cell in enumerate(row):
        plain = _plain(cell)
        for key, known in names.items():
            if plain and key not in out and (plain in known or plain.removeprefix("total") in known):
                out[key] = i
                break
    return out


def _at(row: list[Any], columns: dict[str, int], key: str) -> Any:
    i = columns.get(key)
    return row[i] if i is not None and i < len(row) else None


def _place(where: dict[str, Any]) -> str:
    return f"row {where['row']} of sheet {where['sheet']}" if "sheet" in where else f"line {where['line']}"


def _year(text: Any) -> str | None:
    m = re.fullmatch(r"(20\d\d)\s*-\s*(?:20)?(\d\d)", _said(text))
    return f"{m[1]}-{m[2]}" if m and (int(m[1]) + 1) % 100 == int(m[2]) else None


def _read_days(out: Read, lines: list[dict[str, Any]], *keys: str) -> None:
    """Dates are settled together, since one date may show which of the others' numbers is the month."""
    days = _dates([line[k] for line in lines for k in keys if line.get(k)])
    for line in lines:
        wrong = []
        for k in keys:
            said = line.get(k)
            line[k] = days.get(said) if said else None
            if said and not line[k] and said.strip("- "):
                wrong.append(said)
        if not line[keys[0]]:
            out.unread.append(f"{_place(line['at'])}: no date" if not wrong else f"{_place(line['at'])}: the date {wrong[0][:30]}")
        else:
            line["year"] = year_of(date.fromisoformat(line[keys[0]]))
            out.lines.append(line)


class _Totals:
    """Compares the lines that were read with the totals that the statement prints, so that a misread file does not go unnoticed.

    A total counts every line, whatever its status, and a line that takes back an earlier one counts as less. A total is compared
    only with lines that have such an amount: an amount that is not there is not zero.
    """
    KEYS = {"tds": "tax deducted", "deposited": "TDS deposited", "paid": "amount paid"}

    def __init__(self, out: Read) -> None:
        self.out, self.agreed, self.compared, self.whole, self.told = out, 0, 0, True, True
        self.every: list[dict[str, Decimal]] = []  # the amounts of each line
        self.read: list[dict[str, Decimal]] = []  # those of this customer
        self.open: tuple[dict[str, Any], dict[str, Decimal]] | None = None

    def _printed(self, cells: list[Any], heads: dict[str, int]) -> dict[str, Decimal]:
        """The amounts stand last, in the order of their headings. Counting cells would go wrong where empty ones are left out."""
        names = sorted((k for k in self.KEYS if k in heads), key=heads.__getitem__)
        found = [n for c in cells if _said(c) and (n := amount(c)) is not None]
        return dict(zip(names, found, strict=True)) if names and len(found) == len(names) else {}

    def _compare(self, where: dict[str, Any], printed: dict[str, Decimal], lines: list[dict[str, Decimal]], whose: str) -> None:
        self.compared += 1
        for k, what in self.KEYS.items():
            if k not in printed:
                continue
            if any(k not in line for line in lines):
                self.told = False
                continue
            total = sum((line[k] for line in lines), Decimal(0))
            if abs(printed[k] - total) >= 1:
                self.out.unread.append(f"{_place(where)}: the total {what} is {printed[k]:,.2f}, but the lines of {whose} add up to {total:,.2f}")
                return
        self.agreed += 1

    def customer(self, where: dict[str, Any], cells: list[Any], heads: dict[str, int]) -> None:
        self.close()
        if printed := self._printed(cells, heads):
            self.open = (where, printed)
        else:
            self.told = False
        self.read = []

    def line(self, numbers: dict[str, Decimal]) -> None:
        self.every.append(numbers)
        self.read.append(numbers)

    def unread(self) -> None:
        """A line that is reported by itself. It is not reported again as a difference."""
        self.open, self.whole = None, False

    def close(self) -> None:
        if self.open:
            self._compare(*self.open, self.read, "this customer")
        self.open = None

    def all_customers(self, where: dict[str, Any], cells: list[Any], heads: dict[str, int]) -> None:
        self.close()
        if not (printed := self._printed(cells, heads)):
            self.told = False
            self.out.notes.append("The total of all customers could not be compared with the lines")
        elif self.whole and self.compared == self.agreed:
            self._compare(where, printed, self.every, "all customers")

    def note(self) -> None:
        """Said only if every total could be compared, and every line is used."""
        if self.compared and self.compared == self.agreed and self.whole and self.told and not self.out.unread:
            self.out.notes.append("The lines add up to the totals that the statement shows")


def _finish(out: Read, what: str) -> Read:
    if len(out.lines) > MAX_LINES:
        raise ExtractionError("RESOURCE_LIMIT", f"The file has more than {MAX_LINES:,} {what}")
    out.years = sorted({*out.years, *(line["year"] for line in out.lines)})
    return out


def read_statement(name: str, data: bytes) -> Read:
    """The TDS lines of a tax credit statement."""
    out = Read()
    found: list[dict[str, Any]] = []
    left: Counter = Counter()
    heads: dict[str, int] = {}  # the columns of the lines below, or of one customer with its totals
    about: dict[str, int] = {}
    who = tan = ""
    part, use, seen_table, used_part = "", True, False, False
    none_deducted = 0
    totals = _Totals(out)
    total_heads: dict[str, int] = {}  # they stand above the first customer only
    for n, (where, row) in enumerate(_rows(name, data)):
        if n > MAX_ROWS:
            raise ExtractionError("RESOURCE_LIMIT", f"The file has more than {MAX_ROWS:,} rows")
        said = [_said(c) for c in row]
        if not any(said):
            continue
        filled = [c for c in said if c]
        if not out.made_on and (told := next((m[1] for c in filled[:3] if (m := _UPDATED.match(c))), None)):
            out.made_on = next(iter(_dates([told]).values()), None)
            continue
        if len(filled) <= 2 and (m := _PART.match(filled[0].lstrip("^ "))):
            text = " ".join(filled)
            use = bool(re.search(r"deducted\s+at\s+source", text, re.I)) and not _OTHER_PARTS.search(text)
            used_part = used_part or use
            total_heads = {}
            totals.close()
            part, heads, who, tan = f"Part {m[1].upper()}", {}, "", ""
            continue
        if about:
            out.owner = out.owner or _said(_at(row, about, "owner"))[:200]
            if year := _year(_at(row, about, "year")):
                out.years.append(year)
            if made := _said(_at(row, about, "made_on")):
                out.made_on = next(iter(_dates([made]).values()), None)
            about = {}
            continue
        if "year" in (top := _columns(row, _ABOUT)) and not heads:
            about = top
            continue
        columns = _columns(row, _STATEMENT)
        if len(columns) >= 3 and ("tds" in columns or "deposited" in columns):
            heads, seen_table = columns, True
            if "date" not in columns:
                total_heads = columns
            if "tan" in columns:
                totals.close()
                who = tan = ""
            continue
        if not heads:
            continue
        if not use:
            left[part] += "date" in heads
            continue
        if any(_ALL_PARTIES.match(c) for c in filled[:2]) and not any(TAN.fullmatch(c.upper()) for c in filled):
            totals.all_customers(where, row, total_heads or heads)
            continue
        if "date" not in heads:  # a customer and its totals
            if (hit := next((i for i, c in enumerate(said) if TAN.fullmatch(c.upper())), None)) is not None:
                tan, who = said[hit].upper(), _said(_at(row, heads, "name"))
                totals.customer(where, row[hit + 1:], heads)
            continue
        own = next((c.upper() for c in said if TAN.fullmatch(c.upper())), "")
        if own and "tan" not in heads:  # the next customer, without headings of its own
            words = [c for c in filled if TAN.fullmatch(c.upper()) is None and amount(c) is None]
            tan, who = own, words[0] if words else ""
            totals.customer(where, row[said.index(next(c for c in said if c.upper() == own)) + 1:], total_heads)
            continue
        if own:
            tan, who = own, _said(_at(row, heads, "name"))
        elif "tan" in heads and (named := _said(_at(row, heads, "name"))) and named != who:
            tan, who = "", named  # another customer, and its TAN is left out or misspelt
        cells = {k: _said(_at(row, heads, k)) for k in ("section", "date", "status", "booked_on")}
        numbers = {k: amount(_at(row, heads, k)) for k in ("paid", "tds", "deposited") if k in heads}
        if not cells["date"] and (len(filled) <= 2 or any(_NOT_A_PARTY.fullmatch(c) for c in filled)):
            continue  # a remark or a total
        if (bad := [k for k, v in numbers.items() if v is None]) or not tan:
            out.unread.append(f"{_place(where)}: " + (f"no {'tax' if bad[0] != 'paid' else 'amount'} that can be read" if bad else "no TAN of the customer"))
            totals.unread()
            continue
        totals.line(numbers)
        tds = float(numbers.get("tds", numbers.get("deposited")) or 0)
        deposited = float(numbers.get("deposited", numbers.get("tds")) or 0)
        if not tds and not deposited:
            none_deducted += 1
            continue
        found.append({"tan": tan, "name": who[:200], "section": cells["section"][:20], "date": cells["date"],
                      "status": cells["status"][:1].upper().strip("-"), "booked_on": cells["booked_on"],
                      "paid": float(numbers.get("paid") or 0), "tds": tds, "deposited": deposited, "file": name, "at": where})
    if not seen_table and not used_part:
        raise ExtractionError("NO_TABLE", "No table with a TAN, a date and the tax deducted was found. Download the statement as text "
                              "from the tax site, or use a table with these columns")
    totals.close()
    _read_days(out, found, "date", "booked_on")
    totals.note()
    if none_deducted:
        out.notes.append(f"{none_deducted:,} {'line' if none_deducted == 1 else 'lines'} without any tax left out")
    if lost := [p for p, k in left.items() if k]:
        out.notes.append(f"{', '.join(lost)} of the statement is not about ordinary TDS and was left out")
    if other := sorted({line["year"] for line in out.lines} - set(out.years)) if out.years else []:
        out.notes.append(f"Some lines have a date in {', '.join(other)}. They stay with the year of this statement")
        for line in out.lines:
            line["year"] = line["year"] if line["year"] in out.years else out.years[0]
    return _finish(out, "lines")


def read_books(name: str, data: bytes) -> Read:
    """The TDS that the books show as kept back: a ledger such as TDS Receivable, or any list with a customer, a date and an amount."""
    out = Read()
    found: list[dict[str, Any]] = []
    heads: dict[str, int] = {}
    for n, (where, row) in enumerate(_rows(name, data)):
        if n > MAX_ROWS:
            raise ExtractionError("RESOURCE_LIMIT", f"The file has more than {MAX_ROWS:,} rows")
        said = [_said(c) for c in row]
        if not any(said):
            continue
        columns = _columns(row, _BOOKS)
        if {"date", "customer", "tds"} <= set(columns):
            heads = columns
            continue
        if not heads:
            out.titles += [c[:200] for c in said if c][:10 - len(out.titles)]
            continue
        who = _said(_at(row, heads, "customer"))
        if who.casefold() in ("to", "by"):  # Tally writes "To" in a cell of its own
            who = said[heads["customer"] + 1] if heads["customer"] + 1 < len(said) else ""
        who = re.sub(r"^(?:To|By)\s+", "", who)
        money, back = _said(_at(row, heads, "tds")), _said(_at(row, heads, "back"))
        if _NOT_A_PARTY.fullmatch(who) or not (money or back) or (not who and not _said(_at(row, heads, "date"))):
            continue
        got = amount(money) if money else amount(back)
        if got == 0 and back and money:  # a ledger may write 0.00 on the other side
            got, money = amount(back), ""
        if got is None or not who:
            out.unread.append(f"{_place(where)}: " + ("no customer" if not who else f"the amount {(money or back)[:30]}"))
            continue
        if got:
            found.append({"customer": who[:200], "date": _said(_at(row, heads, "date")), "tds": float(got if money else -got),
                          "invoice_ref": _said(_at(row, heads, "invoice_ref"))[:120], "file": name, "at": where})
    if not heads:
        raise ExtractionError("NO_TABLE", "No table with a date, a customer and the TDS amount was found")
    _read_days(out, found, "date")
    return _finish(out, "rows")

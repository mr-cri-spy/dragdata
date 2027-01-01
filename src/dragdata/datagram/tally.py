"""Reading TallyPrime directly, when it is open on the same computer as DataGram.

Tally answers XML requests on a port of its own computer, usually 9000, once its owner has turned that on. The requests here are those
that its makers document (https://help.tallysolutions.com/sample-xml/): the Day Book of some days, and a collection of companies,
ledgers or voucher types.

* **It only asks.** Every request is an ``Export`` that is written here. Nobody can type one, so nothing in Tally can change.
* **Only this computer.** The address is always 127.0.0.1, and only the program for an office computer turns this on
  (``DATAGRAM_TALLY``). A server on the internet refuses it, or somebody could look with it for what runs inside there.
* **One company, by its name.** Tally would else answer about whichever is open, and one company's rows would replace another's.
* **Days that were not asked for are refused.** A Tally that overlooks the dates must not pass for a year without sales.
"""
from __future__ import annotations

import http.client
import re
import socket
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any
from xml.etree.ElementTree import Element
from xml.sax.saxutils import escape

from defusedxml import ElementTree as ET

from . import db as T
from . import sources as S
from . import tally_xml as X
from .config import Settings

OFF = "Tally can only be read by the DataGram program on the same computer. See docs/DATAGRAM_ON_WINDOWS.md"
MAX_MONTHS = 120
SALES, ORDERS, RECEIPTS = "Sales", "Sales Order", "Receipt"  # what Tally calls them, whatever a company has named its own kinds
COLUMNS = {
    "sales": ["Invoice Number", "Tally Voucher ID", "Customer", "Invoice Amount", "Invoice Date", "Due Date", "Order Reference", "PO Reference"],
    "orders": ["Order ID", "Order Reference", "Tally Voucher ID", "Customer", "PO Reference", "PO Amount", "Order Date"],
    "receipts": ["Payment ID", "Payment Reference", "Invoice Reference", "Tally Voucher ID", "Customer", "Payment Amount", "Payment Date",
                 "Bank Reference"],
    "ledgers": ["Ledger", "Group", "Closing Balance", "Balance Side", "GSTIN", "PAN", "Email", "Mobile", "Tally Ledger ID"],
}
_KINDS = {"sales": SALES, "orders": ORDERS, "receipts": RECEIPTS}
_NOT_A_CHARACTER = re.compile(rb"&#(x[0-9a-fA-F]+|[0-9]+);")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


class _TooLong(Exception):
    """The answer is larger than what is read at once."""


# --------------------------------------------------------------------------- asking
def _day(d: date) -> str:
    return f"{d.day}-{_MONTHS[d.month - 1]}-{d.year}"  # as Tally documents it, and not in the language of this computer


def _request(kind: str, name: str, company: str = "", days: tuple[date, date] | None = None, tdl: str = "") -> bytes:
    said = "<SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>"
    if company:
        said += f"<SVCURRENTCOMPANY>{escape(company)}</SVCURRENTCOMPANY>"
    if days:
        said += f'<SVFROMDATE TYPE="Date">{_day(days[0])}</SVFROMDATE><SVTODATE TYPE="Date">{_day(days[1])}</SVTODATE>'
    return (f"<ENVELOPE><HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST><TYPE>{kind}</TYPE><ID>{name}</ID></HEADER>"
            f"<BODY><DESC><STATICVARIABLES>{said}</STATICVARIABLES>{tdl}</DESC></BODY></ENVELOPE>").encode()


def _collection(what: str, fields: str, company: str = "", days: tuple[date, date] | None = None) -> bytes:
    name = f"DataGram {what}"
    return _request("Collection", name, company, days, f'<TDL><TDLMESSAGE><COLLECTION NAME="{name}" ISMODIFY="No"><TYPE>{what}</TYPE>'
                                                       f"<FETCH>{fields}</FETCH></COLLECTION></TDLMESSAGE></TDL>")


def _readable(m: re.Match[bytes]) -> bytes:
    n = int(m[1][1:], 16) if m[1][:1] == b"x" else int(m[1])
    return m[0] if n in (9, 10, 13) or 32 <= n <= 0xD7FF or 0xE000 <= n <= 0xFFFD or 0x10000 <= n <= 0x10FFFF else b""


def _parsed(body: bytes) -> Element:
    """Tally marks some built-in names with a character that XML does not allow, and a company's own fields with a prefix that it does not
    always explain. Neither is a reason to refuse the rest."""
    body = re.sub(rb"<(/?)UDF:", rb"<\1UDF_", _NOT_A_CHARACTER.sub(_readable, body))
    try:
        root = ET.fromstring(body)
    except Exception as exc:
        raise S.SourceError("Tally's answer could not be read as XML") from exc
    if X._tag(root) != "ENVELOPE":
        raise S.SourceError("The program on that port does not answer like Tally")
    wrong = next((t for n in root.iter() if X._tag(n) == "LINEERROR" and (t := (n.text or "").strip())), "")
    head = next((n for n in root if X._tag(n) == "HEADER"), None)
    if wrong or head is not None and X._direct_text(head, {"STATUS"}) == "0":
        raise S.SourceError(f"Tally refused: {wrong[:200]}" if wrong else "Tally refused the request")
    return root


class _Open:
    """Tally on this computer, asked one question after the other."""

    def __init__(self, c: S.Tally, settings: Settings) -> None:
        self.port, self.most = c.port, 2 * settings.max_file_bytes  # XML says much more than the rows that come out of it
        self.until = T.now() + timedelta(seconds=S.MAX_SECONDS)

    def ask(self, request: bytes) -> Element:
        left = (self.until - T.now()).total_seconds()
        if left <= 0:
            raise S.SourceError(f"Tally took longer than {S.MAX_SECONDS // 60} minutes. Start from a later day")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=left)
        wire: list[socket.socket | None] = [None]

        def cut() -> None:
            if (sock := conn.sock or wire[0]) is not None:
                sock.shutdown(socket.SHUT_RDWR)
        try:
            with S._deadline(cut, left):
                conn.request("POST", "/", body=request, headers={"content-type": "text/xml;charset=utf-8", "accept-encoding": "identity"})
                wire[0] = conn.sock
                r = conn.getresponse()
                if r.status != 200:
                    raise S.SourceError(f"The program on port {self.port} answered {r.status}, which Tally does not")
                body = r.read(self.most + 1)
                if r.length and len(body) <= self.most:
                    raise S.SourceError("Tally's answer ended before it was complete")
        except ConnectionRefusedError as exc:
            raise S.SourceError(f"Nothing answers on port {self.port}. Open Tally, and let it act as a server on that port") from exc
        except (OSError, http.client.HTTPException) as exc:
            raise S.SourceError(f"Could not ask Tally ({type(exc).__name__})") from exc
        finally:
            conn.close()
        if len(body) > self.most:
            raise _TooLong
        return _parsed(body)

    def items(self, what: str, fields: str, company: str = "", days: tuple[date, date] | None = None) -> list[Element]:
        try:
            root = self.ask(_collection(what, fields, company, days))
        except _TooLong as exc:
            raise S.SourceError("Tally's answer is too long") from exc
        return [n for n in root.iter() if X._tag(n) == what.upper() and (n.get("NAME") or len(n))]  # not a count of them in the heading

    def companies(self) -> list[str]:
        return sorted({name for n in self.items("Company", "Name") if (name := _name(n))})

    def vouchers(self, company: str, first: date, last: date) -> list[Element]:
        try:
            root = self.ask(_request("Data", "DayBook", company, (first, last)))
        except _TooLong as exc:
            if first == last:
                raise S.SourceError(f"Tally's answer about {first.isoformat()} alone is too long") from exc
            half = first + (last - first) // 2
            return self.vouchers(company, first, half) + self.vouchers(company, half + timedelta(days=1), last)
        found = [n for n in root.iter() if X._tag(n) == "VOUCHER"]
        for v in found:
            day = X._iso_date(X._direct_text(v, {"DATE"}))
            if not day or not first.isoformat() <= day <= last.isoformat():
                raise S.SourceError(f"Tally was asked for {first.isoformat()} to {last.isoformat()} and answered about {day or 'no day at all'}, "
                                    "so its answer cannot be trusted")
        return found


def _name(n: Element) -> str:
    return (n.get("NAME") or X._direct_text(n, {"NAME"})).strip()


def _yes(n: Element, *names: str) -> bool:
    return X._direct_text(n, set(names)).casefold() in ("yes", "true", "1")


# --------------------------------------------------------------------------- rows
def _months(first: date, last: date) -> list[tuple[date, date]]:
    out = []
    while first <= last:
        end = min(last, (first.replace(day=1) + timedelta(days=32)).replace(day=1) - timedelta(days=1))
        out.append((first, end))
        first = end + timedelta(days=1)
    return out


def _base_kinds(tally: _Open, company: str) -> dict[str, str]:
    """What each kind of voucher is at bottom. Companies make their own, such as "GST Invoice" from Sales."""
    above = {_name(n): X._direct_text(n, {"PARENT"}) for n in tally.items("VoucherType", "Name, Parent", company)}
    out = {}
    for name in above:
        at, seen = name, {name}
        while (up := above.get(at)) and up not in seen:
            at = up
            seen.add(at)
        out[name.casefold()] = at
    return out


def _vouchers(tally: _Open, c: S.Tally, today: date, most: int, some: int = 0) -> list[dict[str, Any]]:
    """All of them, or those of the newest months until there are ``some``, to show what they look like."""
    wanted, base = _KINDS[c.what], _base_kinds(tally, c.company)
    rows: list[dict[str, Any]] = []
    c._left = 0
    months = _months(c.since, today)
    for first, last in reversed(months) if some else months:
        ours = []
        for v in tally.vouchers(c.company, first, last):
            named = X._direct_text(v, {"VOUCHERTYPENAME"}) or v.get("VCHTYPE", "").strip()
            if base.get(named.casefold(), named).casefold() != wanted.casefold():
                continue
            if v.get("ACTION", "").casefold() in ("cancel", "delete") or _yes(v, "ISCANCELLED", "ISDELETED") or _yes(v, "ISOPTIONAL"):
                continue  # an optional voucher is not in the books
            if (said := next((n for n in v if X._tag(n) == "VOUCHERTYPENAME"), None)) is not None:
                said.text = wanted
            v.set("VCHTYPE", wanted)
            ours.append(v)
        invoices, orders, payments, _ = X._voucher_rows(ours, max(most, len(ours)))
        made = {"sales": invoices, "orders": orders, "receipts": payments}[c.what]
        c._left += len(ours) - len({r["_source_voucher_row"] for r in made})
        rows += made
        if some and len(rows) >= some:
            break
        if len(rows) > most:
            raise S.SourceError(f"Tally has more than {most:,} rows since {c.since.isoformat()}. Start from a later day")
    return rows


def _ledgers(tally: _Open, c: S.Tally, today: date, most: int, some: int = 0) -> list[dict[str, Any]]:
    rows = []
    found = tally.items("Ledger", "Name, Parent, ClosingBalance, PartyGSTIN, IncomeTaxNumber, Email, LedgerMobile, GUID", c.company, (c.since, today))
    if len(found) > most:
        raise S.SourceError(f"Tally has more than {most:,} ledgers")
    for n in found:
        try:
            balance: Decimal | None = Decimal(X._direct_text(n, {"CLOSINGBALANCE"}).replace(",", "") or "0")
        except InvalidOperation:
            balance = None  # in another currency. Unknown, and not zero
        rows.append({"Ledger": _name(n), "Group": X._direct_text(n, {"PARENT"}), "Closing Balance": "" if balance is None else X._money(abs(balance)),
                     "Balance Side": "Debit" if balance and balance < 0 else "Credit" if balance else "",  # Tally writes a debit with a minus
                     "GSTIN": X._direct_text(n, {"PARTYGSTIN"}), "PAN": X._direct_text(n, {"INCOMETAXNUMBER"}), "Email": X._direct_text(n, {"EMAIL"}),
                     "Mobile": X._direct_text(n, {"LEDGERMOBILE"}), "Tally Ledger ID": X._direct_text(n, {"GUID"})})
    return rows


def _rows(c: S.Tally, settings: Settings, some: int = 0) -> list[list[str]]:
    today = T.now().date() + timedelta(days=1)  # it can be tomorrow here already, as this is the day in London
    if c.since > today or len(_months(c.since, today)) > MAX_MONTHS:
        raise S.SourceError(f"Choose a first day within the last {MAX_MONTHS // 12} years")
    tally = _Open(c, settings)
    if c.company not in (there := tally.companies()):
        raise S.SourceError(f"The company {c.company!r} is not open in Tally. " + (f"Open now: {', '.join(there)[:200]}" if there else "No company is open"))
    rows = (_ledgers if c.what == "ledgers" else _vouchers)(tally, c, today, settings.max_rows_per_file, some)
    return [[str(r.get(n, "")) for n in COLUMNS[c.what]] for r in rows]


def read(c: S.Tally, settings: Settings) -> tuple[bytes, str]:
    if not settings.tally:
        raise S.SourceError(OFF)
    if not c.company:
        raise S.SourceError("Choose a company")
    body = S.as_csv(COLUMNS[c.what], _rows(c, settings))
    if len(body) > settings.max_file_bytes:  # it could be saved and then not be opened
        raise S.SourceError("The rows are too large for one file. Start from a later day")
    return body, "csv"


def look(c: S.Tally, settings: Settings) -> dict:
    """The companies that are open, or some rows of the one that was chosen."""
    if not settings.tally:
        raise S.SourceError(OFF)
    if not c.company:
        if not (there := _Open(c, settings).companies()):
            raise S.SourceError("Tally answers, but no company is open in it")
        return {"companies": there}
    return {"columns": COLUMNS[c.what], "rows": [[v[:200] for v in r] for r in _rows(c, settings, 5)[:5]]}

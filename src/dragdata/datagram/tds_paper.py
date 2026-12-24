"""The working paper of TDS recovery: an Excel file for the client's folder, with each sum, its result and its source."""
from __future__ import annotations

import io
import re
from datetime import date
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import tds

STATE_WORDS = {"missing": "Not reported", "not_final": "Reported, not final", "refresh": "Download a newer statement",
               "unread": "Not seen, but the file has lines that cannot be read",
               "early": "Not due yet", "no_statement": "No statement read", "found": "Found"}
STEP_WORDS = {"write": "Write to the customer", "wait": "Wait for the customer", "check": "Download a newer statement",
              "remind": "Send a reminder", "too_late": "The last day to correct is over"}
_RUPEES = r"[>=10000000]##\,##\,##\,##0.00;[>=100000]##\,##\,##0.00;##,##0.00"  # 12,34,567.00
_NOT_IN_A_CELL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _day(text: str | None) -> date | None:
    return date.fromisoformat(text[:10]) if text else None


def _place(sources: list[dict[str, Any]]) -> str:
    return "; ".join(e["file"] + "".join(f", {k} {v}" for k, v in (e["at"] or {}).items()) for e in sources)


def _sheet(book: Workbook, name: str, widths: dict[str, int], rows: list[tuple]) -> None:
    sheet = book.create_sheet(name)
    _write(sheet, 1, tuple(widths))
    for n, width in enumerate(widths.values(), start=1):
        sheet.column_dimensions[get_column_letter(n)].width = width
        top = sheet.cell(1, n)
        top.font, top.fill = Font(bold=True), PatternFill("solid", fgColor="E8EDF5")
    for n, row in enumerate(rows, start=2):
        _write(sheet, n, row)
    sheet.freeze_panes = "B2"
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(widths))}{len(rows) + 1}"


def _write(sheet: Any, n: int, row: tuple) -> None:
    for k, value in enumerate(row, start=1):
        if value is None or value == "":
            continue
        cell = sheet.cell(n, k)
        if isinstance(value, str):
            cell.value = _NOT_IN_A_CELL.sub(" ", value)[:32_000]
            cell.data_type = "s"  # a name that begins with = stays a name
            cell.alignment = Alignment(vertical="top", wrap_text=len(value) > 40)
        else:
            cell.value = value
            cell.alignment = Alignment(vertical="top")
            if isinstance(value, date):
                cell.number_format = "dd-mmm-yyyy"
            elif isinstance(value, float):
                cell.number_format = _RUPEES


def workbook(client: str, got: dict[str, Any], today: date) -> bytes:
    """``got`` is the report that the page shows."""
    book = Workbook()
    first = book.active
    first.title = "Summary"
    parties = got["parties"]
    rows: list[tuple] = [("TDS Recovery",), ("Client", client), ("Made on", today), (),
                         ("Result", "TDS"), *((words, float(got["totals"][state])) for state, words in STATE_WORDS.items()),
                         ("To ask customers for", float(got["totals"]["ask"])), ("In the statement, not in the books", float(got["totals"]["extra_sum"])),
                         ("Customer not known", float(sum(u["tds"] for u in got["unknown"]))), (),
                         ("File", "TDS", "Kind", "Tax year", "As of", "Lines", "Lines left out"),
                         *((f["source_file"], float(f["tds"]), "Tax credit statement" if f["kind"] == "statement" else "TDS in the books", f["year"],
                            _day(f["made_on"]), f["lines"], f["unread"]) for f in got["files"]), (),
                         ("This is a comparison of files, and not tax advice. The last day to correct follows the two-year rule of the "
                          "Income-tax Act 2025. Check it before you rely on it.",)]
    for n, row in enumerate(rows, start=1):
        _write(first, n, row)
        if row and row[0] in ("TDS Recovery", "Result", "File"):
            for k in range(1, len(row) + 1):
                first.cell(n, k).font = Font(bold=True, size=14 if n == 1 else 11)
    for column, width in zip("ABCDEFG", (44, 18, 22, 12, 14, 10, 14), strict=True):
        first.column_dimensions[column].width = width

    _sheet(book, "To ask", {"Customer": 34, "Tax year": 10, "Ask for": 16, "Last day to correct": 19, "TAN": 14, "Last asked": 14, "Asked for": 16,
                            "Times asked": 12, "Next": 30, "Not before": 14}, [
        (p["customer"], p["year"], float(p["ask"]), _day(p["fix_by"]), " ".join(d["tan"] for d in p["deductors"]),
         *((_day(p["asked"][0]["asked_at"]), float(p["asked"][0]["amount"])) if p["asked"] else (None, None)), len(p["asked"]),
         STEP_WORDS[p["next"]], _day(p["next_on"])) for p in parties if p["ask"]])
    _sheet(book, "All sums", {"Customer": 34, "Tax year": 10, "Quarter": 9, "Date": 14, "Invoice": 16, "TDS": 16, "Result": 26, "Why": 50, "Known from": 30,
                              "Last day to correct": 19, "TAN": 14, "Status": 8, "Source": 60}, [
        (p["customer"], p["year"], f"Q{i['quarter']}", _day(i["date"]), i["invoice"], float(i["tds"]), STATE_WORDS[i["state"]], i["reason"],
         "Books" if i["from"] == "books" else f"Short payment: {i['why']}", _day(i["fix_by"]) if i["state"] in tds.ASK else None,
         " ".join(sorted({c["tan"] for c in i["credits"]})), " ".join(sorted({c["status"] for c in i["credits"]})),
         _place([*i["evidence"], *(e for c in i["credits"] for e in (c, *c["less"]))])) for p in parties for i in p["items"]])
    _sheet(book, "Not in the books", {"Customer": 34, "Tax year": 10, "Date": 14, "TDS": 16, "For": 36, "Problem": 44, "TAN": 14, "Status": 8, "Source": 50}, [
        (p["customer"], p["year"], _day(c["date"]), float(c["tds"]), c["section_name"], c["problem"], c["tan"], c["status"], _place([c, *c["less"]]))
        for p in parties for c in p["extra"]])
    _sheet(book, "Customer not known", {"Name in the statement": 34, "TAN": 14, "Tax years": 18, "TDS": 16, "Lines": 8, "May be": 50}, [
        (u["name"], u["tan"], " ".join(u["years"]), float(u["tds"]), u["lines"], ", ".join(m["customer"] for m in u["maybe"])) for u in got["unknown"]])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()

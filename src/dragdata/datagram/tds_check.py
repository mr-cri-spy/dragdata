"""TDS recovery for one company without an account. This runs in the browser of the person, not on a server.

The page loads Python as WebAssembly and these same rules (``check_site.py``), so a client's file never leaves the computer.
Only the standard library and openpyxl are there: nothing imported from here may need more. A test runs it that way.
"""
from __future__ import annotations

import base64
import json
from datetime import date
from typing import Any

from . import tds, tds_shape
from .extract import ExtractionError
from .tds_files import Read, open_file

MAX_BYTES = 25 * 1024 * 1024


class Check:
    """The files of one visit. Closing the page forgets them."""

    def __init__(self) -> None:
        self.files: list[dict[str, Any]] = []
        self.links: dict[str, str] = {}
        self.owner = ""
        self.looked: tuple[str, str, Read] | None = None  # the file that a person is asked about

    def look(self, kind: str, filename: str, data: bytes, password: str = "") -> dict[str, Any]:
        self.looked = None
        if not data:
            raise ExtractionError("EMPTY_FILE", "The file is empty")
        if len(data) > MAX_BYTES:
            raise ExtractionError("RESOURCE_LIMIT", "The file is larger than 25 MB")
        name, got = open_file(kind, filename, data, password)
        self.looked = (kind, name, got)
        other = self.owner if kind == "statement" and got.owner and self.owner and tds.key_of(got.owner) != tds.key_of(self.owner) else ""
        return {**tds.told(name, got), "other_owner": other, "replaces": [
            {"id": f["id"], "year": f["year"], "source_file": f["source_file"], "lines": len(f["lines"])}
            for f in self.files if f["kind"] == kind and f["year"] in got.years and f["origin"] != "synthetic"]}

    def take(self, today: str, made_on: str = "") -> None:
        """Use the file that was looked at last."""
        if self.looked is None:
            raise ExtractionError("NO_FILE", "Choose a file first")
        kind, name, got = self.looked
        if not got.years:
            raise ExtractionError("NO_TDS", "The file has no line that can be read")
        if kind == "statement" and not got.made_on:
            if not made_on:
                raise ExtractionError("NO_DAY", "The statement does not say on which day it was made. Say when it was downloaded")
            if made_on > today:
                raise ExtractionError("NO_DAY", "The day of the statement is in the future")
            got.made_on = made_on
        if any(f["origin"] == "synthetic" for f in self.files):
            self.__init__()  # type: ignore[misc]  # the example goes as a whole
        self._keep(kind, name, got, "imported")

    def _keep(self, kind: str, name: str, got: Read, origin: str) -> None:
        self.files = [f for f in self.files if f["kind"] != kind or f["year"] not in got.years]
        self.files += [{"id": f"{kind}|{year}", "kind": kind, "year": year, "source_file": name, "origin": origin, "made_on": got.made_on,
                        "lines": [line for line in got.lines if line["year"] == year], "unread": len(got.unread)} for year in got.years]
        self.files.sort(key=lambda f: (f["year"], f["kind"]), reverse=True)
        if kind == "statement" and got.owner:
            self.owner = got.owner
        self.looked = None

    def drop(self, id: str) -> None:
        self.files = [f for f in self.files if f["id"] != id]
        if not any(f["kind"] == "statement" for f in self.files):
            self.owner, self.links = "", {}

    def link(self, tan: str, customer: str | None = None) -> None:
        """Which customer a TAN is. Empty: no customer. None: take back what was said."""
        self.links.pop(tan, None)
        if customer is not None:
            self.links[tan] = customer.strip()

    def example(self, today: str) -> None:
        self.__init__()  # type: ignore[misc]
        _, statement, ledger = tds.sample(date.fromisoformat(today))
        for kind, name, data in (("statement", "form-26as-example.txt", statement), ("books", "tds-receivable-example.csv", ledger)):
            self._keep(kind, *open_file(kind, name, data), "synthetic")

    def report(self, today: str) -> dict[str, Any]:
        now = date.fromisoformat(today)
        out = tds.compare([], self.files, self.links, now)
        for p in out["parties"]:
            p["next"], on = tds.next_step(p, self._made_on(p["year"]), None, now)
            p |= {"asked": [], "put_right": 0, "next_on": on.isoformat() if on else None}
        return {**out, "owner": self.owner, "invoices": 0, "files": [
            {**f, "lines": len(f["lines"]), "tds": round(sum(line["tds"] for line in f["lines"]), 2)} for f in self.files]}

    def _made_on(self, year: str) -> str | None:
        return next((f["made_on"] for f in self.files if f["kind"] == "statement" and f["year"] == year), None)

    def letter(self, key: str, year: str, today: str) -> dict[str, Any]:
        party = next((p for p in self.report(today)["parties"] if p["key"] == key and p["year"] == year and p["ask"]), None)
        if party is None:
            raise ExtractionError("NOTHING", "There is nothing to ask of this customer now")
        return {**tds.letter(party, self._made_on(year), None, self.owner), "maybe": party["maybe"]}

    def paper(self, today: str) -> str:
        from .tds_paper import workbook  # openpyxl is slow to load, and not everybody wants the paper

        return base64.b64encode(workbook(self.owner or "Not named in the files", self.report(today), date.fromisoformat(today))).decode()

    def layout(self, kind: str, filename: str, data: bytes, password: str = "") -> str:
        return tds_shape.layout(kind, filename, data, password)


CALLS = ("look", "take", "drop", "link", "example", "report", "letter", "paper", "layout")


def call(check: Check, name: str, args: str, data: bytes | None = None) -> str:
    """One question of the page, as JSON in and out."""
    try:
        if name not in CALLS:
            raise ValueError(name)
        given = json.loads(args)
        return json.dumps({"value": getattr(check, name)(**given, **({"data": data} if data is not None else {}))}, default=str, allow_nan=False)
    except ExtractionError as exc:
        return json.dumps({"code": exc.code, "error": exc.message})
    except Exception as exc:  # shown to the person, who alone has the file. The words of the error may hold a part of it
        return json.dumps({"code": "FAILED", "error": f"This did not work ({type(exc).__name__}). Get the layout of the file, so that it can be repaired"})

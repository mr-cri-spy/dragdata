"""The free TDS check: the rules that run in the browser, and what the server allows that page to do."""
from __future__ import annotations

import io
import json
import subprocess
import sys
import zipfile
from datetime import date

import openpyxl
import pytest
from fastapi.testclient import TestClient

from dragdata.datagram import check_site, mount, tds
from dragdata.datagram.extract import ExtractionError
from dragdata.datagram.tds_check import Check, call
from dragdata.datagram.tds_shape import hide, layout

TODAY = "2026-12-24"


def _ask(check, name, data=None, **args):
    got = json.loads(call(check, name, json.dumps(args), data))
    assert "error" not in got, got
    return got["value"]


def _loaded():
    _, statement, ledger = tds.sample(date.fromisoformat(TODAY))
    check = Check()
    for kind, name, data in (("statement", "26as.txt", statement), ("books", "ledger.csv", ledger)):
        _ask(check, "look", data, kind=kind, filename=name)
        _ask(check, "take", today=TODAY)
    return check


def test_the_rules_run_with_nothing_but_what_the_page_gets(tmp_path):
    """The browser has no pydantic, no SQLAlchemy and nothing else of the server."""
    zipfile.ZipFile(io.BytesIO(check_site.rules()[0])).extractall(tmp_path)
    code = f"""if True:
        import sys, json
        sys.path.insert(0, sys.argv[1])
        from dragdata.datagram.tds_check import Check, call
        c = Check()
        for name, more in (("example", {{}}), ("paper", {{}}), ("report", {{}})):
            got = json.loads(call(c, name, json.dumps({{"today": "{TODAY}", **more}})))
            assert "error" not in got, got
        print(got["value"]["totals"]["ask"])"""
    done = subprocess.run([sys.executable, "-I", "-S", "-c", code, str(tmp_path)], capture_output=True, text=True, timeout=60)
    assert (done.returncode, done.stdout.strip()) == (0, "155000.0"), done.stderr


def test_one_company_from_its_files_to_the_letter():
    check = _loaded()
    got = _ask(check, "report", today=TODAY)
    assert (got["totals"]["ask"], got["owner"][:15], len(got["files"])) == (155_000, "SAMPLE SOFTWARE", 2)
    _ask(check, "link", tan="DEMD10004D", customer="Deccan Buildtech")
    got = _ask(check, "report", today=TODAY)
    assert got["totals"]["ask"] == 85_000 and [p["next"] for p in got["parties"] if p["ask"]] == ["write", "write"]
    party = got["parties"][0]
    said = _ask(check, "letter", key=party["key"], year=party["year"], today=TODAY)
    assert "TD-103" in said["message"] and "SAMPLE SOFTWARE" in said["message"]
    _ask(check, "link", tan="DEMD10004D")
    assert _ask(check, "report", today=TODAY)["totals"]["ask"] == 155_000


def test_a_file_is_used_only_after_a_look_and_with_its_day():
    head = "Name of Deductor,TAN of Deductor,Transaction Date,Tax Deducted\n"
    check = Check()
    with pytest.raises(ExtractionError):
        check.take(TODAY)
    check.look("statement", "a.csv", (head + "Asha,DEMA10001K,02-May-2025,100\n").encode())
    for wrong in ("", "2026-12-25"):
        with pytest.raises(ExtractionError):
            check.take(TODAY, wrong)
    check.take(TODAY, "2026-07-10")
    again = check.look("statement", "b.csv", (head + "Asha,DEMA10001K,02-May-2025,200\n").encode())
    assert [r["source_file"] for r in again["replaces"]] == ["a.csv"]
    check.take(TODAY, "2026-07-11")
    assert [f["source_file"] for f in check.files] == ["b.csv"]


def test_the_example_goes_with_the_first_real_file_and_another_company_is_told():
    check = Check()
    check.example(TODAY)
    statement = tds.sample(date.fromisoformat(TODAY))[1]
    check.look("statement", "real.txt", statement.replace(b"SAMPLE SOFTWARE SERVICES", b"REAL FIRM"))
    check.take(TODAY)
    assert [(f["source_file"], f["origin"]) for f in check.files] == [("real.txt", "imported")]
    assert check.look("statement", "other.txt", statement)["other_owner"].startswith("REAL FIRM")


def test_a_fault_does_not_show_the_contents_and_only_known_questions_are_answered():
    got = json.loads(call(Check(), "__init__", "{}"))
    assert got["code"] == "FAILED" and json.loads(call(Check(), "report", '{"today": "Asha 123"}'))["error"].count("Asha") == 0


def test_an_amount_beyond_all_numbers_is_told_and_not_answered_as_infinity():
    check = Check()
    ledger = b"Date,Customer,TDS Amount\n2025-05-02,Asha,1e400\n2025-05-02,Bina,100\n"
    assert "1e400" in json.dumps(_ask(check, "look", ledger, kind="books", filename="l.csv"))
    _ask(check, "take", today=TODAY)
    assert [line["tds"] for line in check.files[0]["lines"]] == [100.0]
    check.files[0]["lines"][0]["tds"] = float("inf")
    assert "Infinity" not in call(check, "report", json.dumps({"today": TODAY}))


# ------------------------------------------------------------------ the layout without the contents
@pytest.mark.parametrize("text,said", [
    ("Asha Traders, 02-May-2025, 1,250.00", "Aaa Aaa, 99-Mon-9999, 9,999.99"), ("Name of Deductor", "Name of Deductor"),
    ("DEMA10001K", "<TAN>"), ("xx ABCDE1234F.txt", "Aaa <PAN>.Aaa"), ("abcde1234f", "<PAN>"), ("194J", "194J"),
    ("Tax Deducted at Source for 15G / 15H", "Tax Deducted at Source for 15G / 15H"), ("123456789012", "9999+"), ("आशा", None), ("", "")])
def test_what_is_hidden(text, said):
    assert hide(text) == said if said is not None else "आ" not in hide(text)


def test_the_layout_names_nobody():
    _, statement, ledger = tds.sample(date.fromisoformat(TODAY))
    book = openpyxl.Workbook()
    for row in (["Date", "Party Name", "TDS Amount"], [date(2025, 5, 2), "Asha Secret", 98765.5], ["soon", "Bina Concealed", 98765.5]):
        book.active.append(row)
    book.active.title = "Asha"
    out = io.BytesIO()
    book.save(out)
    for kind, name, data in (("statement", "Kaveri ABCDE1234F.txt", statement), ("books", "l.csv", ledger), ("books", "l.xlsx", out.getvalue()),
                             ("statement", "x.txt", b"Asha^Secret\n"), ("statement", "x.pdf", b"%PDF Asha")):
        said = layout(kind, name, data)
        for secret in ("kaveri", "sahyadri", "sample", "asha", "secret", "bina", "concealed", "abcde", "dema1", "98765", "50000", "td-101", "soon"):
            assert secret not in said.casefold(), (name, secret, said)
    assert "Transaction Date | Status of Booking" in layout("statement", "a.txt", statement)
    assert "<a date> | Aaa Aaa | <a number>" in layout("books", "l.xlsx", out.getvalue())


# ------------------------------------------------------------------ the page
def test_the_page_is_open_but_may_send_nothing(dg, tmp_path, monkeypatch):
    (tmp_path / "assets").mkdir()
    (tmp_path / "tds-check.html").write_text("<p>check")
    (tmp_path / "assets" / "tds-check-worker-abc.js").write_text("1")
    (tmp_path / "assets" / "index-abc.js").write_text("1")
    monkeypatch.setattr(mount, "APP_DIR", tmp_path)
    client = TestClient(dg.app)  # nobody is signed in
    page = client.get("/app/tds-check")
    assert page.status_code == 200 and "connect-src 'none'" in page.headers["content-security-policy"]
    for other in ("/app/tds-check.html", "/app/assets/%2e%2e/tds-check.html"):
        assert client.get(other).headers["content-security-policy"] == page.headers["content-security-policy"], other
    worker = client.get("/app/assets/tds-check-worker-abc.js").headers["content-security-policy"]
    assert "connect-src 'self'" in worker and "'wasm-unsafe-eval'" in worker
    assert "wasm" not in client.get("/app/assets/index-abc.js").headers["content-security-policy"] + page.headers["content-security-policy"]
    rules = client.get("/app/tds-check/rules.zip")
    assert rules.content[:2] == b"PK"
    assert client.get("/app/tds-check/rules.zip", headers={"if-none-match": f"W/{rules.headers['etag']}"}).status_code == 304
    assert client.post("/app/tds-check", content=b"x").status_code == 405

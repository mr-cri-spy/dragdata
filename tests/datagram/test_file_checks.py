"""Checks on uploaded files: a bad new version is held before it replaces a good one."""
from __future__ import annotations

import io

import openpyxl
import pytest
import sqlalchemy as sa

from dragdata.datagram import assistant as A
from dragdata.datagram import db as T
from dragdata.datagram import file_checks as FC

from .test_sources import H, Work

HEAD = "invoice_id,customer_id,amount,status\n"
GOOD = (HEAD + "I1,C1,10,open\nI2,C1,20,paid\nI3,C2,30,open\n").encode()
BAD = (HEAD + "I1,C1,11,open\nI2,,-20,paid\nI3,C2,30,open\n").encode()
FILLED = {"kind": "filled", "column": "customer_id"}
POSITIVE = {"kind": "rule", "formula": "amount >= 0"}


@pytest.fixture
def w(dg):
    return Work(dg)


def _put(w, body, name="invoices.csv", client=None):
    """Upload, load, and return the file as the list shows it."""
    fid = w.dg.upload(w.ws, [(name, body)], client)[0]["file_id"]
    return _file(w, fid)


def _file(w, fid):
    return next(f for f in w.call("GET", "files")["items"] if f["id"] == fid)


def _table(w, fid, part=None):
    return next(d["id"] for d in w.call("GET", "datasets")["items"] if d["file_id"] == fid and (part is None or part in d["name"]))


def _save(w, fid, *checks, status=200, part=None, client=None, **more):
    return w.call("PUT", f"datasets/{_table(w, fid, part)}/checks", {"checks": list(checks), **more}, status, client)


def _amounts(w):
    with w.dg.rt.engine.connect() as conn:
        return {r.title: r.properties["amount"] for r in conn.execute(sa.select(T.objects).where(
            T.objects.c.workspace_id == w.ws, T.objects.c.status == "active")) if "amount" in (r.properties or {})}


def _editor(w):
    client = w.dg.new_user("e@example.com")
    w.call("POST", "members", {"email": "e@example.com", "role": "editor"})
    return client


def _notes(w, client=None):
    return w.call("GET", "notices", client=client)["items"]


# --------------------------------------------------------------------------- holding
def test_a_bad_new_version_is_held_and_the_earlier_one_stays_in_use(w):
    a = _put(w, GOOD)
    _save(w, a["id"], FILLED, POSITIVE)
    before = _amounts(w)
    b = _put(w, BAD)
    assert b["status"] == "HELD" and b["error"] == "Held: 1 row without customer_id. 1 row that breaks a rule. The earlier version is still in use"
    assert _file(w, a["id"])["status"] == "COMPLETED" and _amounts(w) == before
    c = _put(w, GOOD + b"I4,C2,5,open\n")  # the corrected file replaces the good one, not the held one
    assert c["status"] == "COMPLETED" and _file(w, a["id"])["status"] == "SUPERSEDED" and len(_amounts(w)) == 4


def test_the_same_bad_file_again_is_checked_again(w):
    a = _put(w, GOOD)
    _save(w, a["id"], FILLED)
    assert [_put(w, BAD)["status"] for _ in range(2)] == ["HELD", "HELD"]


def test_a_check_that_warns_loads_the_file_and_says_so(w):
    a = _put(w, GOOD)
    _save(w, a["id"], {**FILLED, "then": "warn"})
    b = _put(w, BAD)
    assert b["status"] == "COMPLETED" and _file(w, a["id"])["status"] == "SUPERSEDED"
    events = w.call("GET", f"files/{b['id']}")["events"]
    assert events[-1]["message"].endswith("A check found something: 1 row without customer_id")
    assert [n["title"] for n in _notes(w)] == ["invoices.csv: a check found something"]


def test_an_owner_can_load_it_anyway_and_an_editor_cannot(w):
    editor = _editor(w)
    a = _put(w, GOOD)
    _save(w, a["id"], FILLED)
    b = _put(w, BAD, client=editor)
    w.call("POST", f"files/{b['id']}/load-anyway", {}, 403, editor)
    w.call("POST", f"files/{b['id']}/retry", {}, 200, editor)  # an editor can have it checked again
    w.dg.drain()
    assert _file(w, b["id"])["status"] == "HELD"
    w.call("POST", f"files/{b['id']}/load-anyway", {})
    w.dg.drain()
    b = _file(w, b["id"])
    assert b["status"] == "COMPLETED" and b["error"] is None and _file(w, a["id"])["status"] == "SUPERSEDED"
    w.call("POST", f"files/{b['id']}/load-anyway", {}, 409)
    assert _put(w, BAD + b"I9,,1,open\n")["status"] == "HELD"  # that yes was for one file


def test_a_held_file_is_not_loaded_over_a_newer_one(w):
    a = _put(w, GOOD)
    _save(w, a["id"], FILLED)
    b = _put(w, BAD)
    _put(w, GOOD + b"I4,C2,5,open\n")
    for path in ("load-anyway", "retry"):
        assert "newer version" in w.call("POST", f"files/{b['id']}/{path}", {}, 409)["detail"]


def test_a_file_in_use_that_is_read_again_only_says_what_is_broken(w):
    a = _put(w, BAD)
    _save(w, a["id"], FILLED)
    w.call("POST", f"files/{a['id']}/reprocess", {})
    w.dg.drain()
    assert _file(w, a["id"])["status"] == "COMPLETED" and len(_amounts(w)) == 3
    assert "A check that stops was broken: 1 row without customer_id" in w.call("GET", f"files/{a['id']}")["events"][-1]["message"]


def test_a_column_that_is_gone_holds_the_file(w):
    a = _put(w, GOOD)
    _save(w, a["id"], FILLED)
    assert "There is no column 'customer_id'" in _put(w, b"invoice_id,amount,status\nI1,1,open\n")["error"]


# --------------------------------------------------------------------------- which files
@pytest.mark.parametrize("files, name, fits", [
    ("invoices.csv", "Invoices.csv", True), ("invoices.csv", "invoices2.csv", False), ("invoices*.csv", "invoices jan.csv", True),
    ("invoices*.csv", "old invoices.csv", False), ("in.oices.csv", "invoices.csv", False), ("*", "x", True)])
def test_only_a_star_is_special(files, name, fits):
    assert FC.covers(files, name) is fits


def test_one_set_of_checks_for_a_file_that_is_new_every_month(w):
    a = _put(w, GOOD, "invoices jan.csv")
    _save(w, a["id"], FILLED, files="invoices*.csv")
    b = _put(w, BAD, "invoices feb.csv")
    assert b["error"] == "Held: 1 row without customer_id. Nothing was loaded"
    assert _put(w, BAD, "other.csv")["status"] == "COMPLETED"
    march = _put(w, (HEAD + "I7,C1,1,open\n").encode(), "invoices mar.csv")
    got = w.call("GET", f"datasets/{_table(w, march['id'])}/checks")
    assert got["files"] == "invoices*.csv" and got["filename"] == "invoices mar.csv" and [c["kind"] for c in got["checks"]] == ["filled"]
    _save(w, march["id"], files="invoices*.csv")  # none left: the one set is gone, not a second one made
    assert w.dg.count(T.file_checks) == 0


def test_names_that_do_not_fit_or_say_nothing_are_refused(w):
    a = _put(w, GOOD)
    assert "does not fit" in _save(w, a["id"], FILLED, files="customers*.csv", status=422)["detail"]
    assert "more closely" in _save(w, a["id"], FILLED, files="*.*", status=422)["detail"]
    _save(w, a["id"], {"kind": "filled", "column": "nope"}, status=422)


def test_each_sheet_has_its_own_checks(w):
    def book(**sheets):
        wb, out = openpyxl.Workbook(), io.BytesIO()
        wb.remove(wb.active)
        for name, body in sheets.items():
            ws = wb.create_sheet(name)
            for line in body.decode().strip().split("\n"):
                ws.append([v or None for v in line.split(",")])
        wb.save(out)
        return out.getvalue()
    people = b"customer_id,name\nC1,Asha\nC2,Ravi\n"
    a = _put(w, book(Invoices=GOOD, Customers=people), "books.xlsx")
    _save(w, a["id"], FILLED, part="Invoices")
    assert w.call("GET", f"datasets/{_table(w, a['id'], 'Customers')}/checks")["checks"] == []
    assert _put(w, book(Invoices=BAD, Customers=people), "books.xlsx")["status"] == "HELD"
    assert "The file has no table 'Invoices'" in _put(w, book(Bills=GOOD, Customers=people), "books.xlsx")["error"]
    assert _put(w, book(Invoices=GOOD, Customers=people + b"C3,Mira\n"), "books.xlsx")["status"] == "COMPLETED"


def test_what_a_source_pulls_keeps_the_checks_of_the_source(w):
    sid = w.add()
    w.pull(GOOD)
    did = next(d["id"] for d in w.call("GET", "datasets")["items"])
    assert "checks" not in w.call("GET", f"datasets/{did}")["dataset"]
    w.call("PUT", f"datasets/{did}/checks", {"checks": [FILLED]}, 422)
    assert w.call("GET", f"sources/{sid}/checks")["checks"] == []


# --------------------------------------------------------------------------- what people see
def test_owners_and_the_uploader_get_a_note_without_values(w):
    editor = _editor(w)
    a = _put(w, GOOD)
    _save(w, a["id"], {"kind": "one_of", "column": "status", "values": ["open", "paid"]}, {"kind": "rule", "formula": "amount < 1000"})
    _put(w, (HEAD + "I1,C1,5000,void\n").encode(), client=editor)
    for client in (None, editor):
        (note,) = _notes(w, client)
        assert note["place"] == "uploads" and note["title"] == "invoices.csv was held" and note["text"].startswith("Held: 1 row with an unknown status")
        assert "1000" not in note["text"] and "void" not in note["text"] and "paid" not in note["text"]
    w.call("GET", f"datasets/{_table(w, a['id'])}/checks", expect=403, client=editor)
    assert "checks" not in w.call("GET", f"datasets/{_table(w, a['id'])}", client=editor)["dataset"]


def test_the_dataset_says_how_its_checks_went(w):
    a = _put(w, GOOD)
    did = _table(w, a["id"])
    assert w.call("GET", f"datasets/{did}")["dataset"]["checks"] is None
    _save(w, a["id"], FILLED, POSITIVE)
    _put(w, BAD)
    got = w.call("GET", f"datasets/{did}")["dataset"]["checks"]
    assert (got["count"], got["broken"]) == (2, 2) and got["checked_at"]


def test_a_preview_says_that_the_file_would_be_held(w):
    a = _put(w, GOOD)
    _save(w, a["id"], FILLED)

    def preview(body):
        r = w.dg.client.post(f"/api/dg/workspaces/{w.ws}/uploads/preview?filename=invoices.csv", content=body, headers=H)
        assert r.status_code == 200, r.text
        return r.json()
    assert preview(BAD)["held"] == "1 row without customer_id" and "held" not in preview(GOOD + b"I4,C2,5,open\n")
    assert w.dg.count(T.notices) == 0


def test_checks_go_with_the_last_file_they_are_for(w):
    a = _put(w, GOOD, "invoices jan.csv")
    b = _put(w, (HEAD + "I7,C1,1,open\n").encode(), "invoices feb.csv")
    _save(w, a["id"], FILLED, files="invoices*.csv")
    w.call("DELETE", f"files/{a['id']}")
    assert w.dg.count(T.file_checks) == 1
    w.call("DELETE", f"files/{b['id']}")
    assert w.dg.count(T.file_checks) == 0


def test_a_held_file_is_not_counted_as_being_processed(w):
    a = _put(w, GOOD)
    _save(w, a["id"], FILLED)
    _put(w, BAD)
    with w.dg.rt.engine.connect() as conn:
        assert [j.state for j in conn.execute(sa.select(T.jobs.c.state).order_by(T.jobs.c.created_at))] == ["COMPLETED", "HELD"]
        got = A.workspace_summary(conn, w.ws)
    assert got["processing"] == 0 and got["files_needing_review"] == 1

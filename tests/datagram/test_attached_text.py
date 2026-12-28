"""A search finds the words in the file that a record holds, for the people who may open it."""
from __future__ import annotations

import io

import docx
import pytest
import sqlalchemy as sa

from dragdata.datagram import attached_text as X
from dragdata.datagram import db as T
from dragdata.datagram.samples import minimal_pdf
from dragdata.datagram.storage import StorageError

from .test_attached import _set, w  # noqa: F401
from .test_combine import hide

DEED = minimal_pdf(["Lease of the shop", "A penalty of two percent applies"])


def _read(w):  # noqa: F811
    n = 0
    while X.read_one(w.dg.rt.engine, w.dg.rt.store):
        n += 1
        assert n < 20
    return n


def _find(w, q="penalty", client=None):  # noqa: F811
    return [(f["title"], f["property"], f["filename"]) for f in w.get(f"search?q={q}", client)["attached"]]


def _words(w, key="D1"):  # noqa: F811
    return {a["filename"]: a["words"] for a in w.get(f"objects/{w.d[key]}/attachments")["items"]}


def _word():
    d, out = docx.Document(), io.BytesIO()
    d.add_paragraph("Delivery in Pune")
    t = d.add_table(2, 2)
    for cell, text in zip([c for r in t.rows for c in r.cells], ["Item", "Rate", "Teak door", "4500"]):
        cell.text = text
    d.save(out)
    return out.getvalue()


def test_a_word_in_a_pdf_leads_to_its_record(w):  # noqa: F811
    w.attach(name="lease.pdf", body=DEED)
    assert _find(w) == [] and _words(w) == {"lease.pdf": "waiting"}
    assert _read(w) == 1 and _read(w) == 0
    assert _find(w) == [("Asha", "contract", "lease.pdf")] and _words(w) == {"lease.pdf": "read"}
    hit = w.get("search?q=PENALTY two")["attached"][0]
    assert hit["location"]["page"] == 1 and "penalty of two" in hit["text"] and hit["object_id"] == w.d["D1"]
    assert _find(w, "penalty sofa") == [] and w.get("search?q=penalty")["did_you_mean"] is None


def test_word_text_and_tables(w):  # noqa: F811
    w.attach(name="order.docx", body=_word())
    w.attach("D2", name="note.txt", body="Nur für Büro\n\nkeys with the guard\x07".encode())
    _read(w)
    assert _find(w, "teak 4500") == _find(w, "delivery") == [("Asha", "contract", "order.docx")]
    assert _find(w, "guard") == [("Ravi", "contract", "note.txt")]


def test_a_table_of_one_row_and_a_total_are_words_too(w):  # noqa: F811
    d, out = docx.Document(), io.BytesIO()
    d.add_table(1, 1).rows[0].cells[0].text = "Possession in June"
    t = d.add_table(4, 2)
    for cell, text in zip([c for r in t.rows for c in r.cells], ["Item", "Rate", "Teak", "100", "Pine", "50", "Total", "150"]):
        cell.text = text
    d.save(out)
    w.attach(name="terms.docx", body=out.getvalue())
    w.attach("D2", name="terms.md", body=b"| Item | Rate |\n|---|---|\n| Teak | 100 |\n| Pine | 60 |\n| Total | 160 |\n")
    _read(w)
    assert _find(w, "possession") == _find(w, "total 150") == [("Asha", "contract", "terms.docx")]
    assert _find(w, "total 160") == [("Ravi", "contract", "terms.md")]


def test_files_that_no_record_holds_do_not_crowd_out_the_one_it_holds(w, monkeypatch):  # noqa: F811
    monkeypatch.setattr(X, "MOST_FILES", 1)
    first = w.attach(name="first.txt", body=b"penalty one")
    for n in range(3):
        w.attach(name=f"later{n}.txt", body=b"penalty %d" % n)
    _set(w, first["value"])
    _read(w)
    assert _find(w) == [("Asha", "contract", "first.txt")]


@pytest.mark.parametrize("name, body, state", [
    ("photo.jpg", b"\xff\xd8", "other"), ("broken.pdf", b"nothing", "failed"), ("empty.txt", b" ", "no words"), ("bad.docx", b"PK\x03\x04", "failed")])
def test_what_has_no_words(w, name, body, state):  # noqa: F811
    w.attach(name=name, body=body)
    assert _read(w) == 1 and _words(w) == {name: state} and _read(w) == 0


def test_only_the_file_that_the_record_holds_now(w):  # noqa: F811
    old = w.attach(name="old.pdf", body=DEED)
    w.attach(name="new.txt", body=b"no fine at all")
    _read(w)
    assert _find(w) == [] and _find(w, "fine") == [("Asha", "contract", "new.txt")]
    _set(w, old["value"])
    assert _find(w) == [("Asha", "contract", "old.pdf")]
    _set(w, None)
    w.call("DELETE", f"objects/{w.d['D1']}/attachments/{old['id']}")
    with w.dg.rt.engine.connect() as conn:
        assert not conn.execute(sa.select(T.attached_passages).where(T.attached_passages.c.attached_id == old["id"])).all()


def test_a_number_written_elsewhere_finds_nothing(w):  # noqa: F811
    at = w.attach(name="lease.pdf", body=DEED)
    w.dg.upload(w.ws, [("deals.csv", f"deal_id,label,city,contract\nD2,Ravi,Goa,{at['value']}\n".encode())])
    _read(w)
    assert _find(w) == [("Asha", "contract", "lease.pdf")]


def test_who_may_not_open_it_does_not_find_it(w):  # noqa: F811
    w.attach(name="lease.pdf", body=DEED)
    _read(w)
    ed, vi = w.member("ed@example.test", "editor"), w.member("vi@example.test", "viewer")
    assert _find(w, client=ed) == _find(w, client=vi) == _find(w) != []
    hide(w, "Deal", "contract")
    assert _find(w, client=vi) == [] and _find(w) != []


def test_a_label_on_a_kind_of_content_covers_the_words(w):  # noqa: F811
    w.attach(name="lease.pdf", body=DEED)
    _read(w)
    ed = w.member("ed@example.test", "editor")
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.labels.insert().values(id="lb_1", workspace_id=w.ws, name="Personal", kinds=["email"], created_at=T.now()))
    assert _find(w, client=ed) == [] and _find(w) != []


def test_a_renamed_property_and_a_deleted_record(w):  # noqa: F811
    w.attach(name="lease.pdf", body=DEED)
    _read(w)
    w.call("POST", f"ontology/types/{w.t}/rename-property", {"property": "contract", "to": "deed"})
    assert _find(w) == [("Asha", "deed", "lease.pdf")]
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.objects.update().where(T.objects.c.id == w.d["D1"]).values(status="deleted"))
    assert _find(w) == []


def _later(w):  # noqa: F811
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.attached_readings.update().values(started_at=T.now() - 2 * X.AGAIN))


def test_a_file_that_stops_the_program_is_given_up(w, monkeypatch):  # noqa: F811
    w.attach(name="lease.pdf", body=DEED)

    def stop(*_):
        raise SystemExit
    monkeypatch.setattr(X, "passages", stop)
    for _ in range(X.TRIES):
        with pytest.raises(SystemExit):
            _read(w)
        assert X.read_one(w.dg.rt.engine, w.dg.rt.store) is None, "not at once"
        _later(w)
    _read(w)
    assert _words(w) == {"lease.pdf": "failed"}


def test_storage_that_does_not_answer_is_asked_again(w, monkeypatch):  # noqa: F811
    w.attach(name="lease.pdf", body=DEED)
    with monkeypatch.context() as m:
        def down(*_):
            raise StorageError("down")
        m.setattr(w.dg.rt.store, "read", down)
        for _ in range(X.TRIES + 2):
            X.read_one(w.dg.rt.engine, w.dg.rt.store)
            _later(w)
    _read(w)
    assert _find(w) != []


def test_long_text_is_cut_between_words(monkeypatch):
    parts = X._pieces("word " * 1000)
    assert all(len(p) <= X.PASSAGE and p.endswith("word") for p in parts) and " ".join(parts).split() == ["word"] * 1000
    assert X._pieces("x" * 4001) == ["x" * 2000, "x" * 2000, "x"] and X._pieces("") == []
    monkeypatch.setattr(X, "MAX_CHARS", 10)
    assert [t for _, t in X.passages("txt", b"one two\n\nthree four", "a.txt")] == ["one two", "thr"]

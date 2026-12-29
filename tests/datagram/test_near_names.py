"""Joining tables by names that are written nearly alike."""
from __future__ import annotations

import random
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from dragdata.datagram import combine as X
from dragdata.datagram import near_names as N
from dragdata.datagram.near_names import Names

from .test_combine import hide, w  # noqa: F401

LISTED = ["Asha Traders", "Asha Textiles", "Blue Mart", "Kohinoor Enterprises", "Suresh Rao", "Ramesh Kumar", "Unit 12 Foods",
          "Lakshmi Steel Pune", "Lakshmi Steel Surat", "Sunita Devi", "Mehta & Sons"]


@pytest.mark.parametrize("written, is_", [
    ("ASHA TRADERS PVT LTD", "Asha Traders"), ("M/s. Asha Traders (P) Ltd.", "Asha Traders"), ("Asha Tradres", "Asha Traders"),
    ("Asha Trading Co", "Asha Traders"), ("Kohinur Ent", "Kohinoor Enterprises"), ("Rao Suresh", "Suresh Rao"), ("Bluee Mart", "Blue Mart"),
    ("आशा ट्रेडर्स", "Asha Traders"), ("Sunita  devi", "Sunita Devi"), ("Mehta and Sons", "Mehta & Sons"),
    # what must not be taken
    ("Asha Mehta Traders", None), ("Asha Foods", None), ("Ram Kumar", None), ("Unit 13 Foods", None), ("Usha Traders", None),
    ("Lakshmi Steel", None), ("Lakshmi Steel Nashik", None), ("Traders", None), ("", None), ("Pvt Ltd", None), ("...", None)])
def test_one_name_for_another(written, is_):
    assert Names(LISTED).find(written)[0] == ([is_] if is_ else [])


def test_when_several_fit_none_is_taken():
    names = Names(["Kohinoor Agencies", "Kohinuur Agencies", "Rao Suresh Kumar", "Kumar Suresh Rao", "Om Foods", "OM FOODS LTD"])
    assert names.find("Kohinur Agencies") == ([], True)
    assert names.find("Suresh Kumar Rao") == ([], True)
    assert names.find("om foods") == (["Om Foods", "OM FOODS LTD"], False), "one name written in two ways"


def test_one_that_fits_as_well_is_never_left_out():
    many = ["Robert Trading", "Roert Traders", *(f"Robert Alpha{i}" for i in range(199)), *(f"Other{i} Traders" for i in range(199))]
    assert Names(many).find("Robert Traders") == ([], True)
    assert Names([f"Suresh {'abcdefghijklmnopqrst'[i % 20]}{'abcdefghijklmnopqrst'[i // 20]}x" for i in range(400)]).find("Suresh") == ([], True), "too many to look at"


def test_no_like_word_is_missed():
    """Every word that counts as the same is found, whatever differs, as if each had been compared."""
    names = N.Names(["Bhandrashekar Traders", "Chandrashekar Traders"])
    assert names.find("Chandrashekhar Traders") == ([], True)
    pick = random.Random(7)
    base = ["".join(pick.choice("aeiourstnmlkhp") for _ in range(pick.randint(3, 16))) for _ in range(60)] + ["traders", "enterprises", "services"]

    def changed(x):
        for _ in range(pick.randint(0, 3)):
            i = pick.randrange(len(x) + 1)
            x = x[:i] + pick.choice(["", "a", "r", "h", x[i:i + 1] * 2]) + x[i + pick.randint(0, 1):]
        return x
    listed = {y for x in base for y in (x, *(changed(x) for _ in range(12))) if y}
    names = N.Names(listed)
    alike = 0
    for x in [changed(pick.choice(base)) or "x" for _ in range(400)]:
        found = names._like(x)
        assert found == {y for y in names.holding if N._same(x, y)}, x
        alike += len(found)
    assert alike > 1000, "the test compares something"


def test_what_is_remembered_has_a_limit():
    names = N.Names(f"Suresh{a} Depot{i}" for a in ("", "h") for i in range(2_000))
    names.room = 10_000
    for a in "abcdefghij":
        assert names.find(f"Suresh{a} Unknown") == ([], False)
    assert sum(map(len, names.known.values())) <= 10_000


def test_long_texts_take_no_time():
    import time
    long, start = "ab" * 10_000, time.perf_counter()
    names = Names([f"{long} Traders", " ".join(f"word{i}" for i in range(4000))])
    assert names.find(f"{long}c Traders") == ([], False) and names.find(f"{long} Traders")[0] == [f"{long} Traders"]
    assert names.find(" ".join(f"word{i}" for i in range(3999))) == ([], False)
    assert time.perf_counter() - start < 5


def test_measured():
    sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
    from measure_duplicates import joined
    row = joined("test", 1500)
    assert row["precision"] >= 0.99 and row["recall"] >= 0.9, row


BANK = b"entry,payer,city,received\nE1,ASHA TRADERS PVT LTD,Pune,500\nE2,Asha Traders,Pune,100\nE3,Blu Mart,Surat,40\nE4,Nobody Known,Pune,7\nE5,Kohinur Stores,Pune,9\nE6,,Pune,3\n"
PARTIES = b"party_id,party,place\nP1,Asha Traders,Pune\nP2,Blue Mart,Pune\nP3,Kohinoor Stores,Pune\nP4,Kohinuur Stores,Pune\n"
NEAR = {"op": "join", "table": {"file": "parties.csv"}, "on": [{"left": "payer", "right": "party", "nearly": True}], "take": ["party_id"], "how": "matched by"}


@pytest.fixture
def b(w):  # noqa: F811
    w.dg.upload(w.ws, [("bank.csv", BANK), ("parties.csv", PARTIES)])
    return w


def test_a_join_by_nearly_the_same_name(b):
    seen = b.look(NEAR, table={"file": "bank.csv"})
    assert [(r[0], *r[4:]) for r in seen["rows"]] == [("E1", "P1", "nearly the same"), ("E2", "P1", "same"), ("E3", "P2", "nearly the same"),
                                                     ("E4", "", ""), ("E5", "", "several fit"), ("E6", "", "")]
    note = seen["steps"][0]
    assert (note["matched"], note["near"], note["open"]) == (3, 2, 1)
    assert note["pairs"] == [["ASHA TRADERS PVT LTD", "Asha Traders"], ["Blu Mart", "Blue Mart"]]
    b.make(NEAR, name="Received", table={"file": "bank.csv"})
    src = next(s for s in b.call("GET", "sources")["items"] if s["name"] == "Received")
    assert "2 rows were matched by nearly the same name. 1 was left open" in str(src["runs"][0])
    _, rows = b.table("Received")
    e1 = next(r for r in rows if r["data"]["entry"] == "E1")
    assert {x["file"] for x in b.call("GET", f"records/{e1['id']}/origins")["items"]} == {"bank.csv", "parties.csv"}


def test_other_columns_have_to_be_the_same(b):
    also = {**NEAR, "on": [{"left": "city", "right": "place"}, *NEAR["on"]]}
    assert [r[4] for r in b.look(also, table={"file": "bank.csv"})["rows"]] == ["P1", "P1", "", "", "", ""]
    left = {**NEAR, "keep": "unmatched", "take": [], "how": ""}
    assert [r[0] for r in b.look(left, table={"file": "bank.csv"})["rows"]] == ["E4", "E5", "E6"]


def test_what_a_near_join_refuses(b, monkeypatch):
    numbers = {**NEAR, "on": [{"left": "received", "right": "party", "nearly": True}]}
    assert "have to be names" in str(b.look(numbers, table={"file": "bank.csv"}, expect=422))
    assert "payer" in str(b.look({**NEAR, "how": "payer"}, table={"file": "bank.csv"}, expect=422))
    assert "already" in str(b.look({**NEAR, "how": "Party_id"}, table={"file": "bank.csv"}, expect=422))
    monkeypatch.setattr(X, "MAX_NEAR", 2)
    assert "different names" in str(b.look(NEAR, table={"file": "bank.csv"}, expect=422))
    for wrong in ({**NEAR, "on": NEAR["on"] * 2}, {**NEAR, "on": [{"left": "payer", "right": "party"}]}, {**NEAR, "keep": "unmatched", "take": []}):
        with pytest.raises(ValidationError):
            X.Tables.model_validate({"table": {"file": "bank.csv"}, "steps": [wrong]})


def test_what_a_hidden_name_matched_is_hidden(b):
    hide(b, "Party", "place")
    also = {**NEAR, "on": [{"left": "city", "right": "place"}, *NEAR["on"]]}
    assert {"party_id", "matched by"} <= set(b.look(also, table={"file": "bank.csv"})["hidden"])

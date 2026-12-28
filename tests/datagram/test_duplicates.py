"""Duplicate suggestions: accurate on labelled pairs, explained, and quiet when unsure."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from dragdata.datagram import duplicates
from dragdata.datagram.duplicates import Matcher, alike, comparable, words

from .test_actions import Client

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from measure_duplicates import grade, large, titles_only, trade  # noqa: E402


@pytest.mark.parametrize("split", ["dev", "test"])
def test_accuracy_does_not_fall(split):
    d = trade(split)
    now = grade({(m.a, m.b) for m in Matcher(d.records).matches()}, d.truth)
    before = grade(titles_only(d.records), d.truth)
    assert now["precision"] >= 0.92 and now["recall"] >= 0.8
    assert now["f1"] > before["f1"]


def test_in_a_long_list_two_records_may_share_only_common_things(monkeypatch):
    d = large("dev", 4000)
    monkeypatch.setattr(duplicates, "MAX_BLOCK", 6)  # as if the list were ten times as long
    before = grade({(m.a, m.b) for m in Matcher(d.records).matches()}, d.truth)
    monkeypatch.setattr(duplicates, "LARGE", 4000)
    now = grade({(m.a, m.b) for m in Matcher(d.records).matches()}, d.truth)
    print(before, now)
    assert now["recall"] >= before["recall"] + 0.05 and now["precision"] >= 0.9


def _pair(a, b, others=()):
    m = Matcher([("1", *a), ("2", *b), *((f"o{i}", *o) for i, o in enumerate(others))])
    return next((x for x in m.matches() if (x.a, x.b) == ("1", "2")), None)


def test_a_shared_phone_finds_a_different_spelling_and_says_why():
    m = _pair(("Asha Traders", {"phone": "+91 98765 43210", "city": "Pune"}),
              ("M/s Aasha Trading", {"phone": "09876543210", "city": "Pune"}))
    assert m and "Same phone" in m.reasons and "Same city" in m.reasons and m.probability > 0.5


def test_the_same_name_in_another_place_with_other_numbers_is_not_suggested():
    assert _pair(("Asha Traders", {"phone": "9876543210", "city": "Pune", "gstin": "27ABCDE1234F1Z5"}),
                 ("Asha Traders", {"phone": "9123456780", "city": "Delhi", "gstin": "07PQRST9876K1Z2"})) is None


def test_a_common_city_and_trade_word_are_not_enough():
    assert _pair(("Asha Traders", {"city": "Pune"}), ("Balaji Traders", {"city": "Pune"})) is None


def test_a_rare_name_twice_is_suggested_without_other_evidence():
    assert _pair(("Kohinoor Plastics Pvt Ltd", {}), ("KOHINOOR PLASTICS", {}))


def test_values_are_compared_in_one_form():
    assert comparable("+91-98765 43210") == comparable("098765 43210") == "9876543210"
    assert comparable(5000.0) is None and comparable(True) is None and comparable(None) is None and comparable("12") is None
    assert comparable("Café Déjà") == "cafe deja"
    assert words("M/s The Asha Traders (P) Ltd.") == ["asha", "traders", "p"] and words("The Co") == ["the", "co"]
    assert alike("traders", "trader") and alike("ent", "enterprises") and not alike("pune", "delhi") and not alike("1234", "1235")


def test_odd_input_does_not_break_it():
    records = [("1", "", {}), ("2", "", {"x": ""}), ("3", "???", {"x": [1], "y": {"a": 1}}), ("4", "अशा ट्रेडर्स", {"city": "पुणे"}),
               ("5", "अशा ट्रेडर्स", {"city": "पुणे"})]
    assert ("4", "5") in {(m.a, m.b) for m in Matcher(records).matches()}
    assert Matcher([]).matches() == []


def test_a_reviewer_sees_the_reasons_and_can_merge(dg):
    w = Client(dg)
    dg.upload(w.ws, [("more.csv", b"customer_id,name,city,phone\nC7,Kohinoor Plastics,Pune,9876543210\n"
                                  b"C8,Kohinor Plastic Pvt Ltd,Pune,+91 98765 43210\nC9,Royal Motors,Pune,9123456780\n")])
    tasks = [r for r in w.get("reviews")["items"] if r["kind"] == "duplicate"]
    task = next(t for t in tasks if "Kohinoor" in t["title"])
    assert "Same phone" in task["payload"]["reasons"] and "phone" in task["payload"]["shared_properties"]
    assert not any("Royal" in t["title"] for t in tasks)
    w.call("POST", f"reviews/{task['id']}/resolve", {"decision": "approve"})

"""How duplicates are found: what owners say about properties, what decisions teach, and names in Indian scripts."""
from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T
from dragdata.datagram import matching, pipeline
from dragdata.datagram.duplicates import Matcher, Tuning, fit, latin, sounds, words

from .test_actions import Client

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from measure_duplicates import grade, judged, outlets, taught  # noqa: E402, F401


# --------------------------------------------------------------------------- the model
@pytest.mark.parametrize("split", ["dev", "test"])
def test_twenty_decisions_teach_that_a_shared_phone_says_little(split):
    before, after = taught(outlets(split), 20)
    assert after["learned"] and after["precision"] >= 0.85 > before["precision"] + 0.2
    assert after["recall"] >= before["recall"] - 0.01


def test_what_does_not_help_is_not_used():
    clear = [(20.0, ["name:same", "same:phone"], True)] * 12 + [(1.0, ["name:part"], False)] * 2
    few = matching.lesson(clear, 0.5)
    assert not few["helps"] and few["weights"] == {} and (few["same"], few["different"]) == (12, 2)
    mixed = [(3.0, ["name:same"], bool(i % 2)) for i in range(20)]  # nothing tells them apart
    assert not matching.lesson(mixed, 0.5)["helps"]


def test_decisions_can_take_a_pair_away_and_never_add_one():
    a, b = ("1", "Asha Traders", {"city": "Pune"}), ("2", "Balaji Traders", {"city": "Pune"})
    assert Matcher([a, b], tuning=Tuning(learned={"any": 50.0, "same:city": 50.0})).matches() == []
    a, b = ("1", "Asha Traders", {"phone": "9876543210"}), ("2", "Asha Trader", {"phone": "9876543210"})
    assert Matcher([a, b]).matches() and Matcher([a, b], tuning=Tuning(learned={"same:phone": -9.0})).matches() == []
    m, = Matcher([a, b], tuning=Tuning(learned={"same:phone": 1.0})).matches()
    assert m.reasons[-1] == "Earlier decisions speak for it" and m.bits == Matcher([a, b]).matches()[0].bits


def test_a_sign_seen_once_teaches_nothing():
    assert "same:gstin" not in fit([(3.0, ["same:gstin"], False), (3.0, ["same:phone"], True), (3.0, ["same:phone"], True)])


def test_a_property_can_not_count_or_tell_two_things_apart():
    a = ("1", "Kohinoor Plastics", {"phone": "9876543210", "gstin": "27ABCDE1234F1Z5"})
    b = ("2", "Kohinoor Plastics", {"phone": "9876543210", "gstin": "07PQRST9876K1Z2"})
    m, = Matcher([a, b]).matches()
    assert m.signs == ["name:same", "same:phone", "different:gstin"]
    assert Matcher([a, b], tuning=Tuning(identify=frozenset({"gstin"}))).matches() == []
    typo = ("2", "Kohinoor Plastics", {"phone": "9876543210", "gstin": "27ABCDE1234F1Z6"})
    assert Matcher([a, typo], tuning=Tuning(identify=frozenset({"gstin"}))).matches(), "one wrong letter is no other number"
    m, = Matcher([a, b], tuning=Tuning(ignore=frozenset({"gstin"}))).matches()
    assert m.signs == ["name:same", "same:phone"]


@pytest.mark.parametrize("written, said", [
    ("अशा ट्रेडर्स", "Asha Traders"), ("कोहिनूर प्लास्टिक्स", "Kohinoor Plastics"), ("गणेश मोटर्स", "Ganesh Motors"),
    ("లక్ష్మీ ట్రేడర్స్", "Lakshmi Traders"), ("ஸ்ரீ கிருஷ்ணா", "Sri Krishna"), ("ગણેશ મોટર્સ", "Ganesh Motors"),
    ("ಶ್ರೀ ವೆಂಕಟೇಶ್ವರ", "Sri Venkateshwara"), ("পদ্মা ফুডস", "Padma Foods"), ("ਗੁਰਪ੍ਰੀਤ ਸਿੰਘ", "Gurpreet Singh"), ("മലബാർ", "Malabar")])
def test_a_name_in_an_indian_script_is_found_next_to_its_latin_spelling(written, said):
    others = [(f"o{i}", n, {}) for i, n in enumerate(["Royal Motors", "Deccan Foods", "Narmada Traders", "Swastik Plastics"])]
    found = {(m.a, m.b) for m in Matcher([("1", written, {}), ("2", said, {}), *others]).matches()}
    assert found == {("1", "2")}


def test_latin_letters_and_other_scripts_stay_as_they_are():
    assert latin("Café 東京 Мир") == "Café 東京 Мир" and latin("") == ""
    assert latin("९८७६५") == "98765" and words("राम") == ["ram"] and words("రామ") == ["rama"]
    assert sounds("kohinur") == sounds("kohinoor") and sounds("asha") != sounds("isha")
    long = "क" * 50_000
    assert len(latin(long)) < 200_000


# --------------------------------------------------------------------------- in a workspace
OUTLETS = "outlet_id,label,phone,address\n" + "".join(
    f"{n}{k},{name} {name[::-1].title()}{' Pvt Ltd' * k},98765432{n:02d},{n * 7 + k * (40 if n % 2 else 0) + 1} {'MG Road' if n % 2 == 0 or k == 0 else 'Temple Street'}\n"
    for n, name in enumerate("Kohinoor,Meenakshi,Saraswati,Venkateshwara,Chamundi,Rajdhani,Himalaya,Godavari,Narmada,Vaishnavi,Triveni,Malabar,Swastik,Annapurna,"
                             "Mahavir,Navrang".split(","), 10) for k in (0, 1))


@pytest.fixture()
def w(dg):
    s = Client(dg)
    dg.upload(s.ws, [("outlets.csv", OUTLETS.encode())])
    s.outlet = next(t["id"] for t in s.get("ontology")["object_types"] if t["name"].lower().startswith("outlet"))
    s.at = f"ontology/types/{s.outlet}/matching"
    return s


def _open(w):
    return {t["id"]: t for t in w.get("reviews")["items"] if t["kind"] == "duplicate" and any(o["type"].lower().startswith("outlet") for o in t["objects"])}


def _look(w):
    """What the worker does on its own, at once."""
    for _ in range(200):
        matching.look_one(w.dg.rt.engine)
        if not w.get(w.at)["looking"]:
            return w.get(w.at)
        time.sleep(0.05)
    raise AssertionError("nobody looked")


def _decide(w, tasks, same):
    for t in tasks:
        w.call("POST", f"reviews/{t['id']}/resolve", {"decision": "approve" if same(t) else "reject"})


def _same_place(t):
    return "different:address" not in t["payload"]["signs"]


def test_decisions_teach_and_the_open_questions_follow(w):
    tasks = list(_open(w).values())
    assert len(tasks) == 16 and all({"bits", "signs"} <= t["payload"].keys() for t in tasks)
    assert w.get(w.at)["lesson"]["same"] == 0
    first = sorted(tasks, key=lambda t: t["title"])[:12]
    _decide(w, first, _same_place)
    told = w.get(w.at)
    assert told["lesson"]["same"] + told["lesson"]["different"] == 12 and not told["learn"] and told["looked"] is None
    w.call("PUT", w.at, {"learn": True})
    seen = _look(w)
    assert seen["lesson"]["helps"] and seen["lesson"]["missed"] == 0
    left = _open(w)
    rest = [t for t in tasks if t not in first]
    assert {t["id"] for t in rest if _same_place(t)} == set(left), "the same address stays a question, another one does not"
    assert seen["looked"]["closed"] == len(rest) - len(left) > 0 and seen["looked"]["added"] == 0
    # Without it they are asked again, and what people decided is not.
    w.call("PUT", w.at, {})
    assert _look(w)["looked"]["added"] == len(rest) - len(left)
    assert set(_open(w)) == {t["id"] for t in rest}


def test_it_is_learned_again_after_a_few_more_decisions(w):
    w.call("PUT", w.at, {"learn": True})
    _look(w)
    tasks = sorted(_open(w).values(), key=lambda t: t["title"])
    _decide(w, tasks[:4], _same_place)
    with w.dg.rt.engine.connect() as conn:
        row = matching._row(conn, w.ws, w.outlet)
        assert row["look_at"] is None and row["learned"]["same"] == 0
    _decide(w, tasks[4:5], _same_place)
    _look(w)
    with w.dg.rt.engine.connect() as conn:
        learned = matching._row(conn, w.ws, w.outlet)["learned"]
        assert learned["same"] + learned["different"] == 5 and not learned["helps"]


def test_new_files_follow_the_settings(w):
    w.call("PUT", w.at, {"identify": ["address"], "ignore": ["phone"], "ask": "likely"})
    _look(w)
    assert all(_same_place(t) for t in _open(w).values())
    before = set(_open(w))
    w.dg.upload(w.ws, [("outlets_2.csv", b"outlet_id,label,phone,address\n901,Zenith Plywood,9123456780,5 Station Road\n902,Zenith Plywood,9123456780,88 Market Yard\n"
                                         b"903,Apex Glass,9123456781,6 Station Road\n904,Apex Glass,9000000000,6 Station Road\n")])
    new = [t["title"] for i, t in _open(w).items() if i not in before]
    assert len(new) == 1 and "Apex Glass" in new[0]


def test_a_rename_is_followed(w):
    _decide(w, sorted(_open(w).values(), key=lambda t: t["title"])[:12], _same_place)
    w.call("PUT", w.at, {"learn": True, "identify": ["phone"]})
    _look(w)
    w.call("POST", f"ontology/types/{w.outlet}/rename-property", {"property": "phone", "to": "telephone"})
    w.call("POST", f"ontology/types/{w.outlet}/rename-property", {"property": "address", "to": "street"})
    told = w.get(w.at)
    assert told["identify"] == ["telephone"] and any(x["sign"].endswith(":street") for x in told["lesson"]["weights"])
    with w.dg.rt.engine.connect() as conn:
        assert "different:street" in matching.tuning(conn, w.ws, w.outlet).learned


def test_what_is_refused(w):
    assert "cannot be compared" in w.call("PUT", w.at, {"ignore": ["nothing"]}, 422)["detail"]
    assert "cannot both" in w.call("PUT", w.at, {"ignore": ["phone"], "identify": ["phone"]}, 422)["detail"]
    w.call("PUT", w.at, {"ask": "always"}, 422)
    w.call("GET", "ontology/types/ot_nobody/matching", None, 404)
    ed = w.member("ed@example.org", "editor")
    w.call("GET", w.at, None, 403, ed)
    w.call("PUT", w.at, {}, 403, ed)


def test_a_look_that_never_finished_is_done_again_and_a_change_meanwhile_wins(w, monkeypatch):
    engine = w.dg.rt.engine
    w.call("PUT", w.at, {"ignore": ["phone"]})
    _look(w)
    with engine.begin() as conn:
        conn.execute(T.matching.update().values(lease_until=T.now() - matching.LEASE, look_at=None))
    assert w.get(w.at)["looking"]
    _look(w)
    real = pipeline.comparable_rows

    def slow(conn, tid):
        monkeypatch.setattr(pipeline, "comparable_rows", real)
        rows = real(conn, tid)
        w.call("PUT", w.at, {"identify": ["phone"]})
        return rows
    monkeypatch.setattr(pipeline, "comparable_rows", slow)
    older = {"ask": "sure", "ignore": ["phone", "address"]}
    w.call("PUT", w.at, older)
    before = w.get(w.at)["looked"], set(_open(w))
    assert matching.look_one(engine), "one look, with the older settings"
    assert (w.get(w.at)["looked"], set(_open(w))) == before, "it said nothing"
    told = _look(w)
    assert (told["identify"], told["ask"], told["ignore"]) == (["phone"], "likely", [])
    kept, still = told["looked"]["suggested"], set(_open(w))
    w.call("PUT", w.at, older)
    assert _look(w)["looked"]["suggested"] < kept and set(_open(w)) < still, "what the older look found was not kept"


def test_a_look_that_lost_its_turn_keeps_nothing(w, monkeypatch):
    _look(w)
    real = pipeline.comparable_rows

    def slow(conn, tid):  # longer than its lease, so another worker does the same look and is done first
        monkeypatch.setattr(pipeline, "comparable_rows", real)
        rows = real(conn, tid)
        with w.dg.rt.engine.begin() as other:
            other.execute(T.matching.update().values(lease_until=T.now() - matching.LEASE))
        assert matching.look_one(w.dg.rt.engine)
        with w.dg.rt.engine.begin() as other:
            other.execute(T.matching.update().values(looked={"at": T.now().isoformat(), "by": "the other"}))
        return rows
    monkeypatch.setattr(pipeline, "comparable_rows", slow)
    w.call("PUT", w.at, {"ask": "sure"})
    assert matching.look_one(w.dg.rt.engine)
    with w.dg.rt.engine.connect() as conn:
        assert conn.execute(sa.select(T.matching.c.looked)).scalar()["by"] == "the other"


def test_a_large_type_is_compared_after_the_file_and_not_for_every_file(w, monkeypatch):
    monkeypatch.setattr(pipeline, "COMPARED_AT_ONCE", 1)
    was = set(_open(w))
    more = "outlet_id,name,phone,address,town\n%s,%s,%s,7 Hill Road,Pune\n"
    first = (more % ("Z1", "Kohinoor Plastics", "9123451234")) + "Z2,Kohinor Plastics,9123451234,7 Hill Road,Pune\n"
    w.dg.upload(w.ws, [("outlets-2.csv", first.encode())])
    done = _look(w)
    new = set(_open(w)) - was
    assert [_open(w)[i]["title"] for i in new] == ["Possible duplicate: Kohinoor Plastics / Kohinor Plastics"] or len(new) == 1
    assert done["looked"]["compared"] > 2 and done["ask"] == "likely"
    w.dg.upload(w.ws, [("outlets-3.csv", (more % ("Z3", "Zenith Motors", "9000011111")).encode())])
    w.dg.upload(w.ws, [("outlets-4.csv", (more % ("Z4", "Zenyth Motors", "9000011111")).encode())])
    with w.dg.rt.engine.connect() as conn:
        due = conn.execute(sa.select(T.matching.c.look_at)).scalar()
    due = due.replace(tzinfo=due.tzinfo or T.now().tzinfo)
    assert due > T.now() + matching.REST / 2 and matching.look_one(w.dg.rt.engine) is None and len(_open(w)) == len(was) + 1
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.matching.update().values(look_at=T.now()))
    _look(w)
    assert len(_open(w)) == len(was) + 2


def test_a_reader_who_may_not_see_a_property_gets_no_sign_of_it(w):
    w.call("PUT", f"ontology/types/{w.outlet}/visibility", {"property": "phone", "visible_to": "owner"})
    ed = w.member("ed@example.org", "editor")
    tasks = [t for t in w.get("reviews", ed)["items"] if t["kind"] == "duplicate" and t["id"] in _open(w)]
    assert tasks and all("signs" not in t["payload"] and "phone" not in str(t["payload"]) for t in tasks)


def test_a_hindi_ledger_meets_an_english_one(dg):
    s = Client(dg)
    dg.upload(s.ws, [("parties.csv", "party_id,label,town\n1,कोहिनूर प्लास्टिक्स,पुणे\n2,Kohinoor Plastics Pvt Ltd,Pune\n3,Royal Motors,Delhi\n".encode())])
    found = [t["payload"]["reasons"] for t in s.get("reviews")["items"] if t["kind"] == "duplicate" and "कोहिनूर" in t["title"]]
    assert found == [["Same name in another script", "Same town"]]


def test_only_what_would_be_asked_counts_as_spared():
    decided = [(3.3, ["name:same"], True) if i % 4 == 3 else (0.0, ["name:same"], False) for i in range(12)]
    told = matching.lesson(decided, 0.9)
    assert told["spared"] == 0 and not told["helps"]


def test_decisions_about_another_type_leave_no_less_to_learn_from(w, monkeypatch):
    _decide(w, sorted(_open(w).values(), key=lambda t: t["title"])[:12], _same_place)
    w.dg.upload(w.ws, [("people.csv", b"person_id,person_name,phone\n1,Asha Verma,9123456780\n2,Asha Verma,9123456780\n3,Ravi Rao,9123456781\n4,Ravi Rao,9123456781\n")])
    others = [t for t in w.get("reviews")["items"] if t["kind"] == "duplicate" and t["id"] not in _open(w)]
    assert others
    _decide(w, others, lambda t: False)
    monkeypatch.setattr(matching, "LAST", 12)
    lesson = w.get(w.at)["lesson"]
    assert lesson["same"] + lesson["different"] == 12


def _while_looking(w, monkeypatch, do):
    real = pipeline.comparable_rows

    def slow(conn, tid):
        monkeypatch.setattr(pipeline, "comparable_rows", real)
        rows = real(conn, tid)
        do()
        return rows
    monkeypatch.setattr(pipeline, "comparable_rows", slow)


def test_a_rename_during_a_look_is_followed_too(w, monkeypatch):
    _decide(w, sorted(_open(w).values(), key=lambda t: t["title"])[:12], _same_place)
    _while_looking(w, monkeypatch, lambda: w.call("POST", f"ontology/types/{w.outlet}/rename-property", {"property": "address", "to": "street"}))
    w.call("PUT", w.at, {"learn": True})
    _look(w)
    with w.dg.rt.engine.connect() as conn:
        learned = matching.tuning(conn, w.ws, w.outlet).learned
    assert "different:street" in learned and not any("address" in x for x in learned)


def test_a_question_about_a_record_that_changed_during_a_look_stays(w, monkeypatch):
    task = next(iter(_open(w).values()))
    a = task["payload"]["object_ids"][0]
    w.call("PUT", w.at, {})
    _look(w)

    def fix():
        with w.dg.rt.engine.begin() as conn:
            conn.execute(T.objects.update().where(T.objects.c.id == a).values(updated_at=T.now()))
    _while_looking(w, monkeypatch, fix)
    w.call("PUT", w.at, {"ignore": ["phone", "address"], "ask": "sure"})
    _look(w)
    assert task["id"] in _open(w) and len(_open(w)) < 16


def test_a_record_cannot_change_between_the_last_check_and_closing_its_question(w, monkeypatch):
    engine = w.dg.rt.engine
    if engine.dialect.name != "postgresql":
        pytest.skip("SQLite lets only one write at a time")
    task = next(iter(_open(w).values()))
    a = task["payload"]["object_ids"][0]
    real, tried = matching._changed_at, []

    def change(oid):
        with engine.begin() as other:
            other.execute(sa.text("SET LOCAL lock_timeout = '200ms'"))
            other.execute(T.objects.update().where(T.objects.c.id == oid).values(updated_at=T.now()))

    def then(conn, ids, hold=False):
        if not hold:
            return real(conn, ids, hold)
        with engine.begin() as busy:  # a load that is still writing this one
            busy.execute(T.objects.update().where(T.objects.c.id == a).values(updated_at=T.objects.c.updated_at))
            found = real(conn, ids, hold)
        assert a not in found
        for oid in sorted(found)[:1]:
            with pytest.raises(sa.exc.OperationalError):
                change(oid)
            tried.append(oid)
        return found
    monkeypatch.setattr(matching, "_changed_at", then)
    w.call("PUT", w.at, {"ignore": ["phone", "address"], "ask": "sure"})
    assert matching.look_one(engine)
    assert tried and task["id"] in _open(w) and len(_open(w)) < 16


def test_a_question_about_a_held_record_is_looked_at_again(w, monkeypatch):
    """Whoever holds the record can be done with it without a change, and then nothing else would lead to another look."""
    _look(w)
    was = set(_open(w))
    real = matching._changed_at
    monkeypatch.setattr(matching, "_changed_at", lambda conn, ids, hold=False: {} if hold else real(conn, ids))
    w.call("PUT", w.at, {"ask": "sure", "ignore": ["phone", "address"]})
    assert matching.look_one(w.dg.rt.engine)
    assert set(_open(w)) == was, "nobody could look at these records again"
    with w.dg.rt.engine.connect() as conn:
        due = conn.execute(sa.select(T.matching.c.look_at)).scalar()
    assert due is not None and due.replace(tzinfo=due.tzinfo or T.now().tzinfo) > T.now() + matching.REST / 2
    monkeypatch.setattr(matching, "_changed_at", real)
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.matching.update().values(look_at=T.now()))
    _look(w)
    assert set(_open(w)) < was

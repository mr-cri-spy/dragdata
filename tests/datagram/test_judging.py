"""A function of the owners judges pairs of records that may be the same thing."""
from __future__ import annotations

import pytest

from dragdata.datagram import matching, small_python
from dragdata.datagram.duplicates import JUDGED, Judge, Matcher, Tuning

from .test_matching import _look, _open, _same_place, grade, judged, outlets, w  # noqa: F401

PLACE = '''def same_place(address_1: text, address_2: text) -> number:
    """The number of the house says which outlet it is."""
    if address_1.split()[0] == address_2.split()[0]:
        return 1
    return -40
'''
CHANCE = PLACE.replace("return 1\n", "return 0.97\n").replace("return -40", "return 0.02")
KNOWN = [{"given": ["1 MG Road", "1 MG Rd"], "gives": 1}]


def _save(w, code, examples, replaces=0):  # noqa: F811
    return w.call("PUT", "functions", {"code": code, "examples": examples, "replaces": replaces})


def _reasons(w):  # noqa: F811
    return {t["title"]: t["payload"]["reasons"] for t in _open(w).values()}


# --------------------------------------------------------------------------- the model
def test_a_model_of_ones_own_beats_the_evidence_where_a_shared_phone_misleads():
    d = outlets("test")
    before = grade({(m.a, m.b) for m in Matcher(d.records).matches()}, d.truth)
    after = grade(judged(d), d.truth)
    assert before["precision"] < 0.7 and after["precision"] >= 0.95 and after["recall"] >= before["recall"]


def _with(says, decides=False, **more):
    asked = []

    def ask(a, b):
        asked.append((a, b))
        return says
    a = ("1", "Kohinoor Plastics", {"phone": "9876543210", "limit": 5.5, "gstin": "27ABCDE1234F1Z5"})
    b = ("2", "Kohinoor Plastics", {"phone": "9876543210", "limit": 7.0, "gstin": "07PQRST9876K1Z2"})
    m = Matcher([a, b], tuning=Tuning(judge=Judge("mine", decides, frozenset({"limit"}), ask), **more)).matches()
    return (m[0] if m else None), asked


def test_what_a_function_says_counts():
    plain, asked = _with(None)
    assert asked == [({"limit": 5.5}, {"limit": 7.0})], "amounts too, and nothing it did not ask for"
    assert plain.judged == "" and not any(s.startswith("own") for s in plain.signs)
    more, _ = _with(3.0)
    assert more.bits == pytest.approx(plain.bits + 3) and more.reasons[-1] == more.judged == "mine speaks for it" and more.signs[-1] == "own:for"
    assert _with(500.0)[0].bits == pytest.approx(plain.bits + JUDGED)
    assert _with(-40.0)[0] is None
    assert _with(0.0)[0].judged == ""


def test_a_function_can_say_how_likely_it_is():
    m, _ = _with(0.75, decides=True)
    assert m.probability == pytest.approx(0.75) and m.judged == "mine says 75%" and m.signs[-1] == "own:for"
    assert _with(0.4, decides=True)[0] is None and _with(0.4, decides=True, sure=0.3)[0].signs[-1] == "own:against"
    assert _with(7.0, decides=True)[0].probability > 0.99
    assert _with(1.0, decides=True, identify=frozenset({"gstin"}))[0] is None, "what tells two apart for certain still does"
    assert _with(0.9, decides=True, learned={"own:for": -9.0})[0] is None, "and people have the last word"


# --------------------------------------------------------------------------- in a workspace
def test_an_owner_chooses_a_function_and_the_open_questions_follow(w):  # noqa: F811
    tasks = _open(w)
    _save(w, PLACE, KNOWN)
    told = w.get(w.at)
    assert told["judge"] is None and [f["name"] for f in told["functions"]] == ["same_place"]
    w.call("PUT", w.at, {"judge": {"function": "same_place", "how": "adds"}})
    done = _look(w)
    left = _open(w)
    assert done["judge"] == {"function": "same_place", "how": "adds"} and done["looked"]["closed"] > 0
    assert set(left) == {i for i, t in tasks.items() if _same_place(t)}
    assert all(r[-1] == "same_place speaks for it" for r in _reasons(w).values())
    # The function changes: the pairs are judged again by themselves.
    _save(w, PLACE.replace("return -40", "return 0"), KNOWN, 1)
    assert w.get(w.at)["looking"]
    _look(w)
    assert set(_open(w)) == set(tasks)
    w.call("PUT", w.at, {})
    _look(w)
    assert not any("same_place" in r for rs in _reasons(w).values() for r in rs)


def test_new_files_are_judged_as_well_and_a_rename_is_followed(w):  # noqa: F811
    _save(w, CHANCE, [{"given": ["1 MG Road", "1 MG Rd"], "gives": 0.97}])
    w.call("PUT", w.at, {"judge": {"function": "same_place", "how": "decides"}})
    _look(w)
    before = set(_open(w))
    assert all(r[-1] == "same_place says 97%" for r in _reasons(w).values())
    w.call("POST", f"ontology/types/{w.outlet}/rename-property", {"property": "address", "to": "street"})
    w.dg.upload(w.ws, [("outlets_2.csv", b"outlet_id,label,phone,address\n901,Zenith Plywood,9123456780,5 Station Road\n902,Zenith Plywood,9123456780,88 Market Yard\n"
                                         b"903,Apex Glass,9123456781,6 Station Road\n904,Apex Glass,9000000000,6 Station Rd\n")])
    new = [t["title"] for i, t in _open(w).items() if i not in before]
    assert len(new) == 1 and "Apex Glass" in new[0]
    # The input is still called address_1, and an owner can go on changing the rest.
    assert [f["name"] for f in w.get(w.at)["functions"]] == ["same_place"]
    w.call("PUT", w.at, {"judge": {"function": "same_place", "how": "adds"}})
    assert w.get(w.at)["judge"] == {"function": "same_place", "how": "adds"}


def test_what_is_refused(w):  # noqa: F811
    def said(code, given, gives):
        name = _save(w, code, [{"given": given, "gives": gives}])["name"]
        return w.call("PUT", w.at, {"judge": {"function": name}}, 422)["detail"]
    assert "There is no function nobody" in w.call("PUT", w.at, {"judge": {"function": "nobody"}}, 422)["detail"]
    assert "has to give a number" in said("def a1(phone_1: text, phone_2: text) -> text:\n    return phone_1\n", ["1", "2"], "1")
    assert "with _1 or _2 at its end" in said("def a2(phone_1: text, other: text) -> number:\n    return 1\n", ["1", "2"], 1)
    assert "with _1 or _2 at its end" in said("def a3(salary_1: text, salary_2: text) -> number:\n    return 1\n", ["1", "2"], 1)
    assert "is a number, and address is a text" in said("def a4(address_1: number, address_2: number) -> number:\n    return 1\n", [1, 2], 1)
    assert "of each of the two records" in said("def a5(phone_1: text) -> number:\n    return 1\n", ["1"], 1)
    assert "uses today()" in said("def a6(phone_1: text, phone_2: text) -> number:\n    return 0 * today().day\n", ["1", "2"], 0)
    assert w.get(w.at)["functions"] == []


def test_a_phone_that_is_kept_as_a_number_is_read_as_a_text(w):  # noqa: F811
    _save(w, "def ends(phone_1: text, phone_2: text) -> number:\n    return -40 if phone_1.endswith(\"0\") else 0\n", [{"given": ["10", "1"], "gives": -40}])
    w.call("PUT", w.at, {"judge": {"function": "ends"}})
    _look(w)
    assert _open(w) and len(_open(w)) == 14, "the phones of two of the sixteen pairs end with 0"


def test_a_function_that_judges_stays_and_keeps_its_inputs(w):  # noqa: F811
    _save(w, PLACE, KNOWN)
    w.call("PUT", w.at, {"judge": {"function": "same_place"}})
    who = w.get("functions")["items"][0]["used_by"]
    assert len(who) == 1 and who[0].endswith("(finding duplicates)")
    assert "uses same_place" in w.call("DELETE", "functions/same_place?version=1", None, 409)["detail"]

    def change(code, given=("1 MG Road", "1 MG Rd"), gives=1):
        return w.call("PUT", "functions", {"code": code, "examples": [{"given": [*given], "gives": gives}], "replaces": 1}, 409)["detail"]
    assert "address_1 would be gone" in change(PLACE.replace("address_1", "phone_1"))
    assert "cannot use today()" in change(PLACE.replace("return 1", "return 1 + 0 * today().day"))


def test_one_that_never_ends_stops_the_look_and_not_the_file(w, monkeypatch):  # noqa: F811
    before = set(_open(w))
    _save(w, PLACE, KNOWN)
    monkeypatch.setattr(small_python, "STEPS_TOGETHER", 10)
    monkeypatch.setattr(matching, "STEPS_FOR", 0)
    w.call("PUT", w.at, {"judge": {"function": "same_place"}})
    told = _look(w)
    assert "take too long" in told["looked"]["problem"] and set(_open(w)) == before
    w.dg.upload(w.ws, [("outlets_2.csv", b"outlet_id,label,phone,address\n903,Apex Glass,9123456781,6 Station Road\n904,Apex Glass,9123456781,6 Station Road\n")])
    assert set(_open(w)) == before
    monkeypatch.undo()
    w.call("PUT", w.at, {"judge": {"function": "same_place"}})
    assert "problem" not in _look(w)["looked"] and any("Apex Glass" in t["title"] for t in _open(w).values())


def test_what_it_said_is_hidden_with_what_it_read(w):  # noqa: F811
    _save(w, PLACE, KNOWN)
    w.call("PUT", w.at, {"judge": {"function": "same_place"}})
    _look(w)
    ed = w.member("ed@example.org", "editor")
    shown = _open(w)
    assert shown.keys() <= {t["id"] for t in w.get("reviews", ed)["items"]}
    w.call("PUT", f"ontology/types/{w.outlet}/visibility", {"property": "address", "visible_to": "owner"})
    # That a pair is here and how certain it is comes from the address, so without it the whole pair goes.
    assert not shown.keys() & {t["id"] for t in w.get("reviews", ed)["items"]}
    w.call("POST", f"reviews/{next(iter(shown))}/resolve", {"decision": "reject"}, 403, ed)
    assert shown.keys() == _open(w).keys()


def test_one_that_said_nothing_is_kept_from_the_same_people(w):  # noqa: F811
    _save(w, "def no_idea(address_1: text, address_2: text) -> number:\n    return None\n", [{"given": ["a", "b"], "gives": None}])
    w.call("PUT", w.at, {"judge": {"function": "no_idea"}})
    _look(w)
    ed = w.member("ed@example.org", "editor")
    assert _open(w) and all(t["payload"]["judged"]["reason"] == "" for t in _open(w).values())
    w.call("PUT", f"ontology/types/{w.outlet}/visibility", {"property": "address", "visible_to": "owner"})
    assert not _open(w).keys() & {t["id"] for t in w.get("reviews", ed)["items"]}


def test_where_a_page_ends_tells_nothing_about_a_hidden_pair(w, monkeypatch):  # noqa: F811
    from dragdata.datagram import api
    from dragdata.datagram import db as T

    from .test_actions import _mcp
    monkeypatch.setattr(api, "SHOWN_AT_ONCE", 1)
    ids = [o["id"] for o in w.get("objects?size=50")["items"] if o["type_id"] == w.outlet][:2]

    def put(title, score, **more):
        with w.dg.rt.engine.begin() as conn:
            conn.execute(T.review_tasks.insert().values(id=T.new_id("rv"), workspace_id=w.ws, kind="duplicate", status="open", title=title, fingerprint=title,
                                                        created_at=T.now(), payload={"object_ids": ids, "score": score, "reasons": [], **more}))
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.review_tasks.delete().where(T.review_tasks.c.workspace_id == w.ws))
    ed = w.member("ed@example.org", "editor")
    w.call("PUT", f"ontology/types/{w.outlet}/visibility", {"property": "address", "visible_to": "owner"})
    put("open one", 0.7)
    put("open two", 0.5, judged={"reason": "", "by": ["phone"]})

    def pages(kind):
        return [([t["title"] for t in p["items"]], p["more"]) for p in (w.get(f"reviews?skip={n}{kind}", ed) for n in range(4))]
    before = [pages(kind) for kind in ("", "&kind=duplicate")]
    assert before[1] == [(["open one"], True), (["open two"], False), ([], False), ([], False)]
    for title, score in (("above", 0.9), ("between", 0.6), ("below", 0.1)):
        put(title, score, judged={"reason": "x", "by": ["address", "phone"]})
    assert [pages(kind) for kind in ("", "&kind=duplicate")] == before
    assert [t["title"] for t in w.get("reviews?kind=duplicate&skip=0")["items"]] == ["above"]
    assert {t["title"] for t in _mcp(w)("datagram_reviews")[0]["items"]} == {"open one", "open two"}


def test_one_that_decides_is_asked_also_where_little_speaks_for_the_pair():
    assert _with(0.9, decides=True, sure=0.8)[0].judged == "mine says 90%"


def test_an_owner_who_may_not_see_what_it_reads_cannot_swap_it(w):  # noqa: F811
    _save(w, PLACE, KNOWN)
    w.call("PUT", w.at, {"judge": {"function": "same_place"}})
    _look(w)
    other = w.member("second@example.org", "owner")
    me = next(m["id"] for m in w.get("members")["items"] if m["role"] == "owner" and m["email"] != "second@example.org")
    w.call("PUT", "labels", {"id": None, "name": "Places", "properties": [{"object_type_id": w.outlet, "property": "address"}], "people": [me], "keepers": [me]})
    told = w.get(w.at, other)
    assert told["judge"] is None and told["judge_kept"] and told["functions"] == []
    # How many pairs it suggests changes with the address of one record, so these counts would tell what is in it.
    assert w.get(w.at)["looked"].keys() == {"at", "compared", "suggested", "added", "closed"} and told["looked"].keys() == {"at", "compared"}
    w.call("PUT", w.at, {"ask": "sure"}, 200, other)
    assert w.get(w.at)["judge"]["function"] == "same_place", "it stays when they change something else"
    _save(w, PLACE.replace("address", "phone").replace("same_place", "by_phone"), KNOWN)
    assert "may not see" in w.call("PUT", w.at, {"judge": {"function": "by_phone"}}, 403, other)["detail"]


def test_why_it_stopped_is_told_only_to_who_may_see_what_it_reads(w, monkeypatch):  # noqa: F811
    _save(w, PLACE, KNOWN)
    monkeypatch.setattr(small_python, "STEPS_TOGETHER", 10)
    monkeypatch.setattr(matching, "STEPS_FOR", 0)
    w.call("PUT", w.at, {"judge": {"function": "same_place"}})
    _look(w)
    other = w.member("second@example.org", "owner")
    me = next(m["id"] for m in w.get("members")["items"] if m["role"] == "owner" and m["email"] != "second@example.org")
    w.call("PUT", "labels", {"id": None, "name": "Places", "properties": [{"object_type_id": w.outlet, "property": "address"}], "people": [me], "keepers": [me]})
    assert "take too long" in w.get(w.at)["looked"]["problem"]
    assert w.get(w.at, other)["looked"]["problem"] == matching.KEPT_REASON

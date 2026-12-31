"""Many likely duplicates merged at once, and all of it taken back."""
from __future__ import annotations

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T
from dragdata.datagram import matching, merging
from dragdata.datagram.api import SHOWN_AT_ONCE

from .test_actions import Client

NAMES = "Kohinoor Plastics,Meenakshi Motors,Saraswati Pharma,Venkateshwara Logistics,Chamundi Agencies,Rajdhani Paper".split(",")
ROWS = "outlet_id,label,phone,city\n" + "".join(
    f"{k}{n},{name},98765{n:05d},{'Pune' if k == 'A' or n else 'Kochi'}\n" for n, name in enumerate(NAMES) for k in "AB")


@pytest.fixture()
def w(dg):
    s = Client(dg)
    dg.upload(s.ws, [("outlets.csv", ROWS.encode())])
    s.outlet = next(t["id"] for t in s.get("ontology")["object_types"] if t["name"].lower().startswith("outlet"))
    s.at = f"ontology/types/{s.outlet}/duplicates"
    return s


def _open(w):
    return [t for t in w.get("reviews?kind=duplicate")["items"] if t["objects"][0]["type"].lower().startswith("outlet")]


def _work(w):
    for _ in range(50):
        if not merging.merge_some(w.dg.rt.engine):
            return w.get(w.at)["runs"][0]
    raise AssertionError("it never ends")


def _records(w):
    """What the workspace says now, without when it was said."""
    o, lk = T.objects.c, T.links.c
    with w.dg.rt.engine.connect() as conn:
        return ([tuple(map(str, r)) for r in conn.execute(sa.select(o.id, o.title, o.status, o.merged_into, o.properties, o.conflicts, o.source_count).order_by(o.id))],
                [tuple(r) for r in conn.execute(sa.select(lk.id, lk.source_id, lk.target_id, lk.status).order_by(lk.id))],
                sorted(tuple(r) for r in conn.execute(sa.select(T.review_tasks.c.fingerprint, T.review_tasks.c.status))))


def _pair(w, a, b, score=0.999, status="open", **payload):
    """A question about two of the records, by their keys."""
    o = T.objects.c
    with w.dg.rt.engine.begin() as conn:
        ids = sorted(conn.execute(sa.select(o.id).where(o.object_type_id == w.outlet, o.key_value == k.lower())).scalar_one() for k in (a, b))
        conn.execute(T.review_tasks.delete().where(T.review_tasks.c.fingerprint == f"duplicate:{ids[0]}:{ids[1]}"))
        conn.execute(T.review_tasks.insert().values(
            id=T.new_id("rv"), workspace_id=w.ws, kind="duplicate", status=status, title=f"{a} / {b}", fingerprint=f"duplicate:{ids[0]}:{ids[1]}", created_at=T.now(),
            payload={"object_ids": ids, "score": score, "signs": ["name:same"], "reasons": ["Same name"], **payload}))
    return ids


@pytest.fixture()
def bare(w):
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.review_tasks.delete())
    return w


def _left(w):
    with w.dg.rt.engine.connect() as conn:
        o = T.objects.c
        return sorted(conn.execute(sa.select(o.key_value).where(o.object_type_id == w.outlet, o.status == "active")).scalars())


def test_all_that_are_certain_are_merged_and_taken_back(w, monkeypatch):
    monkeypatch.setattr(merging, "AT_ONCE", 2)
    before = _records(w)
    seen = w.get(f"{w.at}?at_least=0.9")
    assert seen["open"] == len(NAMES) and seen["would"] == len(NAMES) - 1 == len(seen["some"]), "one of them is in another city"
    assert w.get(f"{w.at}?at_least=0.9&alike=false")["would"] == len(NAMES)
    run = w.call("POST", w.at, {"at_least": 0.9})
    assert run["found"] == len(NAMES) - 1
    w.call("POST", w.at, {"at_least": 0.9}, 409)
    done = _work(w)
    assert (done["status"], done["merged"], done["left"], len(_left(w))) == ("merged", 5, 0, 7)
    assert len(_open(w)) == 1
    w.call("POST", w.at, {"at_least": 0.9}, 409)
    w.call("POST", f"{w.at}/{run['id']}/undo")
    back = _work(w)
    assert (back["status"], back["undone"], back["stuck"]) == ("undone", 5, 0) and _records(w) == before
    w.call("POST", f"{w.at}/{run['id']}/undo", None, 409)


def test_a_chain_is_not_merged_into_one(bare):
    w = bare
    _pair(w, "A1", "A2"), _pair(w, "A2", "A3")
    w.call("POST", w.at, {})
    done = _work(w)
    assert (done["merged"], done["left"], len(_left(w))) == (1, 1, 11), "nobody said that the first and the last are alike"
    [task] = _open(w)
    assert len(task["objects"]) == 2 and {o["id"] for o in task["objects"]} == set(task["payload"]["object_ids"])
    w.call("POST", f"reviews/{task['id']}/resolve", {"decision": "approve", "survivor_id": task["payload"]["object_ids"][1]})
    assert len(_left(w)) == 10, "a person may say so, and sees the records as they are now"


def test_three_that_are_all_alike_become_one_and_three_again(bare):
    w = bare
    _pair(w, "A1", "A2"), _pair(w, "A2", "A3"), _pair(w, "A1", "A3")
    before = _records(w)
    run = w.call("POST", w.at, {})
    done = _work(w)
    assert (done["merged"], done["left"], len(_left(w)), _open(w)) == (3, 0, 10, [])
    w.call("POST", f"{w.at}/{run['id']}/undo")
    _work(w)
    assert _records(w) == before


def test_what_a_person_kept_apart_stays_apart(bare):
    w = bare
    _pair(w, "A1", "A2"), _pair(w, "A1", "A3"), _pair(w, "A2", "A3", status="rejected")
    w.call("POST", w.at, {})
    assert (_work(w)["merged"], len(_left(w))) == (1, 11)


def test_the_one_that_stays_keeps_its_values_without_a_question(bare):
    w = bare
    _pair(w, "A0", "B0")
    run = w.call("POST", w.at, {})
    _work(w)
    with w.dg.rt.engine.connect() as conn:
        o = T.objects.c
        merged = conn.execute(sa.select(o.merged_into, o.properties).where(o.status == "merged")).one()
        stays = conn.execute(sa.select(o.properties, o.conflicts).where(o.id == merged.merged_into)).one()
    assert stays.conflicts == [] and stays.properties["city"] != merged.properties["city"] and w.get("reviews")["items"] == []
    w.call("POST", f"{w.at}/{run['id']}/undo")
    _work(w)
    assert len(_left(w)) == 12


def test_it_teaches_nothing_and_says_what_people_thought(w):
    first, second = _open(w)[:2]
    for t, say in ((first, "approve"), (second, "reject")):
        w.call("POST", f"reviews/{t['id']}/resolve", {"decision": say})
    w.call("POST", w.at, {"at_least": 0.9, "alike": False})
    _work(w)
    assert w.get(f"{w.at}?at_least=0.9&alike=false")["people"] == {"same": 1, "different": 1}
    assert {k: w.get(w.at.replace("duplicates", "matching"))["lesson"][k] for k in ("same", "different")} == {"same": 1, "different": 1}


def test_one_that_keeps_failing_stops_and_can_be_taken_back(w, monkeypatch):
    monkeypatch.setattr(merging, "AT_ONCE", 2)
    before = _records(w)
    run = w.call("POST", w.at, {"at_least": 0.9})
    assert merging.merge_some(w.dg.rt.engine)
    with monkeypatch.context() as m:
        m.setattr(merging, "recompute_objects", lambda *a: 1 / 0)
        for _ in range(merging.TRIES):
            assert w.get(w.at)["runs"][0]["status"] == "merging" and merging.merge_some(w.dg.rt.engine) is None
    stopped = w.get(w.at)["runs"][0]
    assert (stopped["status"], stopped["merged"]) == ("stopped", 2) and merging.merge_some(w.dg.rt.engine) is None
    w.call("POST", f"{w.at}/{run['id']}/undo")
    assert _work(w)["undone"] == 2 and _records(w) == before


def test_only_an_owner_and_only_such_certainty(w):
    ed = w.member("ed@example.org", "editor")
    w.call("POST", w.at, {}, 403, ed)
    w.call("POST", w.at, {"at_least": 0.5}, 422)
    w.call("POST", w.at.replace(w.outlet, "nothing"), {}, 404)
    w.call("POST", f"{w.at}/nothing/undo", None, 409)


def test_an_owner_whom_a_label_keeps_out_merges_nothing(w):
    second = w.member("second@example.org", "owner")
    me = next(m["id"] for m in w.get("members")["items"] if m["role"] == "owner" and m["email"] != "second@example.org")
    w.call("PUT", "labels", {"id": None, "name": "Phones", "properties": [{"object_type_id": w.outlet, "property": "phone"}], "people": [me], "keepers": [me]})
    assert w.get(w.at)["open"]
    for verb, at in (("GET", w.at), ("POST", w.at), ("POST", f"{w.at}/x/undo")):
        w.call(verb, at, {} if at == w.at and verb == "POST" else None, 403, second)


def test_the_queue_has_pages_and_a_long_one_hides_nothing_else(bare):
    w = bare
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.review_tasks.insert(), [{"id": T.new_id("rv"), "workspace_id": w.ws, "kind": k, "status": "open", "title": str(n), "fingerprint": f"{k}{n}", "created_at": T.now(),
                                                "payload": {"object_ids": ["x", "y"], "score": n / 1000} if k == "duplicate" else {}} for k, many in (("scanned", 1), ("duplicate", SHOWN_AT_ONCE + 5)) for n in range(many)])
    page = w.get("reviews")
    assert page["items"][0]["kind"] == "scanned" and page["more"] and page["counts"] == {"scanned": 1, "duplicate": SHOWN_AT_ONCE + 5}
    first, then = w.get("reviews?kind=duplicate"), w.get(f"reviews?kind=duplicate&skip={SHOWN_AT_ONCE}")
    assert first["items"][0]["title"] == str(SHOWN_AT_ONCE + 4) and first["more"] and [t["title"] for t in then["items"]] == list("43210") and not then["more"]


def test_a_look_afterwards_is_due(w):
    w.call("POST", w.at, {"at_least": 0.9})
    _work(w)
    assert matching.look_one(w.dg.rt.engine) == w.outlet

"""A newer version of a file replaces the old one: its rows, its links and its values, and nothing else."""
from __future__ import annotations

from datetime import timedelta

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T

from .conftest import H

V1 = b"invoice_id,customer_id,amount,status\nI1,C1,10,open\nI2,C1,20,open\nI3,C2,30,open\n"
V2 = b"invoice_id,customer_id,amount,status\nI1,C2,10,paid\nI3,C2,30,open\n"


@pytest.fixture
def g(dg):
    return Graph(dg)


class Graph:
    def __init__(self, dg):
        self.dg, self.ws = dg, dg.workspace()

    def up(self, *bodies, name="invoices.csv"):
        return [self.dg.upload(self.ws, [(name, b)])[0] for b in bodies]

    def call(self, method, path, body=None):
        r = self.dg.client.request(method, f"/api/dg/workspaces/{self.ws}/{path}", json=body, headers=H)
        assert r.status_code == 200, r.text
        return r.json()

    def keys(self, **q):
        return {n["key"] for n in self.call("GET", "graph" + "".join(f"?{k}={v}" for k, v in q.items()))["nodes"]}

    def links(self, path="graph"):
        d = self.call("GET", path)
        key = {n["id"]: n["key"] for n in d["nodes"]}
        return {(key[e["source"]], key[e["target"]]) for e in d["edges"]}

    def id(self, key):
        with self.dg.rt.engine.connect() as conn:
            return conn.execute(sa.select(T.objects.c.id).where(T.objects.c.key_value == key)).scalar_one()


def test_rows_and_links_follow_the_newest_version(g):
    g.up(V1)
    assert g.links() == {("i1", "c1"), ("i2", "c1"), ("i3", "c2")}
    g.up(V2)
    assert g.keys() == {"i1", "i3", "c2"}  # i2 is gone, and nothing mentions c1
    assert g.links() == {("i1", "c2"), ("i3", "c2")}
    old = g.call("GET", f"objects/{g.id('i2')}")
    assert old["object"]["status"] == "retired" and old["versions"][0]["changed"]["amount"] == {"from": 20, "to": None}


def test_going_back_to_an_earlier_version_is_a_change(g):
    first, _, back = g.up(V1, V2, V1)
    assert first["status"] == back["status"] == "CREATED"
    assert g.links() == {("i1", "c1"), ("i2", "c1"), ("i3", "c2")}
    assert g.up(V1)[0]["status"] == "DUPLICATE"


def test_as_of_still_shows_what_was_there(g):
    g.up(V1)
    with g.dg.rt.engine.connect() as conn:
        then = max(T.aware(t) for t in conn.execute(sa.select(T.objects.c.updated_at)).scalars()) + timedelta(milliseconds=1)
    g.up(V2)
    path = "graph?as_of=" + then.isoformat().replace("+", "%2B")
    assert g.links(path) == {("i1", "c1"), ("i2", "c1"), ("i3", "c2")}


def test_what_another_source_or_a_person_says_stays(g):
    g.up(V1)
    g.up(b"invoice_id,customer_id,note\nI2,C1,call back\n", name="notes.csv")
    g.call("POST", f"objects/{g.id('i1')}/properties", {"property": "status", "value": "disputed", "note": "phone call"})
    g.up(b"invoice_id,customer_id,amount,status\nI3,C2,30,open\n")
    assert g.keys() == {"i1", "i2", "i3", "c1", "c2"}
    assert g.links() == {("i2", "c1"), ("i3", "c2")}
    assert g.call("GET", f"objects/{g.id('i2')}")["object"]["properties"] == {"invoiceId": "I2", "note": "call back"}


def test_a_document_mention_returns_with_its_object(g):
    v1, v2 = V1.replace(b"I2", b"INV-2024"), V2
    g.up(b"Please check invoice INV-2024 before Friday.", name="mail.txt")
    g.up(v1, v2)
    assert ("mail.txt", "inv-2024") not in g.links()
    near = g.call("GET", f"graph/neighbors/{g.id('mail.txt')}")
    assert "inv-2024" not in {n["key"] for n in near["nodes"]}
    g.up(v1)
    assert ("mail.txt", "inv-2024") in g.links()


def test_reading_a_file_again_or_deleting_it(g):
    f = g.up(V1)[0]["file_id"]
    before = g.links()
    g.call("POST", f"files/{f}/reprocess")
    g.dg.drain()
    assert g.links() == before
    g.call("DELETE", f"files/{f}")
    assert g.keys() == set() and g.links() == set()


def test_a_file_can_be_replaced_after_a_merge_moved_its_links(g):
    g.up(V1)
    g.up(b"customer_id,name\nC1,Asha Traders\nC2,Asha Trader\n", name="customers.csv")
    g.call("POST", f"objects/{g.id('c2')}/merge", {"other_id": g.id("c1")})
    assert g.links() == {("i1", "c2"), ("i2", "c2"), ("i3", "c2")}
    g.up(V1.replace(b"20,open", b"20,paid"))  # still says C1, which is now C2
    assert g.links() == {("i1", "c2"), ("i2", "c2"), ("i3", "c2")}
    with g.dg.rt.engine.connect() as conn:
        assert set(conn.execute(sa.select(T.jobs.c.state)).scalars()) == {"COMPLETED"}

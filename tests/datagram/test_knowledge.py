"""Both clocks at once: what the files and edits of one day said about another."""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T
from dragdata.datagram.mcp_server import DataGramMCP

from .conftest import H
from .test_valid_time import CUSTOMERS, LIMITS, World

STAMPS = [(T.assertions, "created_at"), (T.files, "created_at"), (T.knowledge_gaps, "since"), (T.knowledge_gaps, "until"),
          (T.merges, "created_at"), (T.merges, "undone_at")]


class Two(World):
    def wait(self, days=10):
        """Let days pass, by moving everything stored so far that much earlier."""
        with self.dg.rt.engine.begin() as conn:
            for table, name in STAMPS:
                key, stamp = table.c.id, table.c[name]
                for r in conn.execute(sa.select(key, stamp).where(stamp.is_not(None))).all():
                    conn.execute(table.update().where(key == r[0]).values({name: T.aware(r[1]) - timedelta(days=days)}))

    def held(self, key, on, ago, prop="creditLimit", **kw):
        d = self.get(f"objects/{self.id(key)}/timeline", on=on, known=str(date.today() - timedelta(days=ago)), **kw)["on"]
        return (d["values"].get(prop) or {}).get("value"), d["incomplete"]

    def post(self, path, body, status=200):
        r = self.dg.client.post(f"/api/dg/workspaces/{self.ws}/{path}", json=body, headers=H)
        assert r.status_code == status, r.text
        return r.json()

    def edit(self, key, value, prop="creditLimit"):
        return self.post(f"objects/{self.id(key)}/properties", {"property": prop, "value": value})


@pytest.fixture
def w(dg, monkeypatch):
    x = Two(dg, monkeypatch)
    x.day(datetime.now(UTC).date().isoformat())
    x.load("customers.csv", CUSTOMERS)
    x.load()
    return x


def test_a_corrected_file_does_not_change_what_was_known_before(w):
    w.wait()
    w.load(text=LIMITS.replace("C1,1000", "C1,1200"))
    w.wait()
    assert w.on("C1", "2025-03-01")[0] == 1200
    assert w.held("C1", "2025-03-01", 0) == w.held("C1", "2025-03-01", 5) == (1200, False)
    assert w.held("C1", "2025-03-01", 15) == (1000, False)
    assert w.held("C1", "2025-08-01", 15) == (2000, False)  # the other clock still turns
    assert w.held("C1", "2025-03-01", 25) == (None, False)  # nothing was loaded yet
    d = w.get(f"objects/{w.id('C1')}/timeline", on="2025-03-01", known=str(date.today() - timedelta(days=15)))["on"]
    assert d["values"]["creditLimit"]["dated"] and d["links"] == [] and d["links_included"] is False
    assert w.get(f"objects/{w.id('C1')}/timeline", on="2025-03-01", known=str(date.today()))["on"]["links_included"]


def test_an_edit_and_its_undo_are_both_remembered(w):
    w.wait()
    w.edit("C1", "Mumbai", "city")
    w.wait()
    assert [w.held("C1", "2025-03-01", ago, "city")[0] for ago in (0, 5, 15)] == ["Mumbai", "Mumbai", "Pune"]
    w.edit("C1", "Nashik", "city")
    w.wait()
    assert [w.held("C1", "2025-03-01", ago, "city")[0] for ago in (5, 15, 25)] == ["Nashik", "Mumbai", "Pune"]


def test_undoing_an_edit_does_not_bring_back_a_file_that_was_replaced(w):
    from dragdata.datagram import actions as AX
    with w.dg.rt.engine.begin() as conn:
        effect = AX.set_property(conn, w.ws, w.id("C1"), "city", "Mumbai", "a@example.com")
    w.wait()
    w.load("customers.csv", CUSTOMERS.replace(b"Pune", b"Nagpur"))
    with w.dg.rt.engine.begin() as conn:
        AX.undo_effects(conn, w.ws, [effect], "a@example.com")
    o = w.get(f"objects/{w.id('C1')}")["object"]
    assert o["properties"]["city"] == "Nagpur" and not o["conflicts"]
    assert w.held("C1", "2025-03-01", 5, "city")[0] == "Mumbai"


def test_a_value_is_known_again_after_an_undo(w):
    from dragdata.datagram import actions as AX
    w.wait()
    with w.dg.rt.engine.begin() as conn:
        effect = AX.set_property(conn, w.ws, w.id("C1"), "city", "Mumbai", "a@example.com")
    w.wait()
    with w.dg.rt.engine.begin() as conn:
        AX.undo_effects(conn, w.ws, [effect], "a@example.com")
    w.wait()
    assert [w.held("C1", "2025-03-01", ago, "city") for ago in (0, 5, 15, 25)] == [
        ("Pune", False), ("Pune", False), ("Mumbai", False), ("Pune", False)]


def test_merged_objects_were_apart_before_the_merge(w):
    w.wait()
    a, b = w.id("C1"), w.id("C2")
    m = w.post(f"objects/{a}/merge", {"other_id": b})["merge_id"]
    w.wait()
    names = lambda ago: w.held("C1", "2025-03-01", ago, "name")[0]  # noqa: E731
    assert names(15) == "Asha Traders" and names(5) == "Bose Metals"  # the later row wins, as it does today
    w.post(f"merges/{m}/undo", {})
    w.wait()
    assert [names(ago) for ago in (5, 15, 25)] == ["Asha Traders", "Bose Metals", "Asha Traders"]


def test_what_cannot_be_placed_in_time_is_said(w):
    w.edit("C1", "Mumbai", "city")
    with w.dg.rt.engine.begin() as conn:  # as if the edit was made before DataGram kept these moments
        conn.execute(T.knowledge_gaps.delete())
    w.wait()
    assert w.held("C1", "2025-03-01", 5, "city") == ("Mumbai", True) and w.held("C2", "2025-03-01", 5)[1] is False
    fid = next(f["id"] for f in w.get("files")["items"] if f["filename"] == "customers.csv")
    w.post(f"files/{fid}/reprocess", {})
    w.dg.drain()
    assert w.held("C2", "2025-03-01", 5, "city") == (None, True)  # its values were stored anew


def test_a_deleted_file_leaves_nothing_behind(w):
    w.load(text=LIMITS.replace("C1,1000", "C1,1200"))
    for f in w.get("files")["items"]:
        assert w.dg.client.delete(f"/api/dg/workspaces/{w.ws}/files/{f['id']}", headers=H).status_code in (200, 404, 409)
    assert w.dg.count(T.value_periods) == w.dg.count(T.assertions) == w.dg.count(T.knowledge_gaps) == 0


def test_a_hidden_property_stays_hidden_in_the_past(w):
    w.wait()
    viewer = w.dg.new_user("v@example.com")
    w.post("members", {"email": "v@example.com", "role": "viewer"})
    tid = w.get(f"objects/{w.id('C1')}")["type"]["id"]
    w.dg.client.put(f"/api/dg/workspaces/{w.ws}/ontology/types/{tid}/visibility",
                    json={"property": "creditLimit", "visible_to": "editor"}, headers=H)
    assert w.held("C1", "2025-03-01", 5, client=viewer) == (None, False) and w.held("C1", "2025-03-01", 5)[0] == 1000


def test_agents_and_wrong_questions(w):
    w.wait()
    w.load(text=LIMITS.replace("C1,1000", "C1,1200"))
    server, before = DataGramMCP(w.dg.rt.engine, w.ws, w.dg.settings), str(date.today() - timedelta(days=5))

    def call(**args):
        return server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                              "params": {"name": "datagram_get_object", "arguments": {"object_id": w.id("C1"), **args}}})["result"]
    assert call(on="2025-03-01", known=before)["structuredContent"]["on"]["values"]["creditLimit"]["value"] == 1000
    assert call(known=before)["isError"] and call(on="2025-03-01", known="2025-02-31")["isError"]
    w.get(f"objects/{w.id('C1')}/timeline", known=before, status=422)

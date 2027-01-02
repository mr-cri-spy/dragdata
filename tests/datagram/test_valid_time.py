"""Valid time: files that date their rows, and what was true on a day."""
from __future__ import annotations

import sqlalchemy as sa
import pytest

from dragdata.datagram import db as T
from dragdata.datagram import valid_time as V
from dragdata.datagram.mcp_server import DataGramMCP

from .conftest import H, says

CUSTOMERS = b"customer_id,name,city\nC1,Asha Traders,Pune\nC2,Bose Metals,Goa\n"
LIMITS = """customer_id,credit_limit,manager_id,effective_from,effective_to
C1,1000,M1,2025-01-01,2025-06-30
C1,2000,M2,2025-07-01,
C1,9000,M3,2027-07-01,
C2,500,M1,2025-01-01,2025-12-31
"""


class World:
    def __init__(self, dg, monkeypatch):
        self.dg, self.ws, self.patch = dg, dg.workspace(), monkeypatch
        self.day("2026-12-22")

    def day(self, d):
        self.patch.setattr(V, "today", lambda: d)

    def load(self, name="credit_limits.csv", text=LIMITS):
        self.dg.upload(self.ws, [(name, text if isinstance(text, bytes) else text.encode())])

    def get(self, path, client=None, status=200, **params):
        r = (client or self.dg.client).get(f"/api/dg/workspaces/{self.ws}/{path}", params=params)
        assert r.status_code == status, r.text
        return r.json()

    def id(self, key):
        return next(o["id"] for o in self.get("objects", size=200)["items"] if o["key"].upper() == key)

    def now(self, key):
        d = self.get(f"objects/{self.id(key)}")
        return d["object"]["properties"].get("creditLimit"), sorted(x["other"]["title"] for x in d["links"])

    def on(self, key, day, **kw):
        d = self.get(f"objects/{self.id(key)}/timeline", on=day, **kw)["on"]
        return (d["values"].get("creditLimit") or {}).get("value"), sorted(x["title"] for x in d["links"])

    def ask(self, q):
        return self.dg.client.post(f"/api/dg/workspaces/{self.ws}/ask", json={"question": q}, headers=H).json()["answer"]


@pytest.fixture
def w(dg, monkeypatch):
    x = World(dg, monkeypatch)
    x.load("customers.csv", CUSTOMERS)
    return x


def test_the_rows_of_a_history_file_belong_to_one_object(w):
    w.load()
    assert w.now("C1") == (2000, ["M2"])
    assert {o["type"] for o in w.get("objects")["items"]} == {"Customer", "Manager"}
    assert w.get("reviews")["items"] == []  # an older value is history, not a disagreement
    assert not any(q["code"] == "DUPLICATE_KEYS" for d in w.get("datasets")["items"]
                   for q in w.get(f"datasets/{d['id']}")["dataset"]["quality"])
    did = next(d["id"] for d in w.get("datasets")["items"] if d["name"] == "credit_limits")
    assert {m["source_column"]: m["kind"] for m in w.get(f"datasets/{did}")["mappings"]}["effective_from"] == "period"


def test_what_was_true_on_a_day(w):
    w.load()
    assert [w.on("C1", d) for d in ("2024-12-31", "2025-01-01", "2025-06-30", "2025-07-01", "2027-07-01")] == [
        (None, []), (1000, ["M1"]), (1000, ["M1"]), (2000, ["M2"]), (9000, ["M3"])]
    d = w.get(f"objects/{w.id('C1')}/timeline", on="2025-03-01")
    assert [(p["from"], p["state"]) for p in d["periods"]] == [("2027-07-01", "future"), ("2025-07-01", "true"), ("2025-01-01", "past")]
    assert d["on"]["values"]["creditLimit"]["dated"] and not d["on"]["values"]["city"]["dated"]
    w.get(f"objects/{w.id('C1')}/timeline", on="soon", status=422)


def test_an_ended_period_leaves_no_value_but_the_object_keeps_its_name(w):
    w.load()
    assert w.now("C2") == (None, [])
    w.load("shops.csv", "shop_id,name,valid_from,valid_to\nS1,Old Name,2020-01-01,2021-12-31\nS1,Last Name,2022-01-01,2023-12-31\n")
    shop = w.get(f"objects/{w.id('S1')}")["object"]
    assert shop["title"] == "Last Name" and shop["status"] == "active"


def test_a_date_passing_changes_the_graph(w):
    w.load()
    assert w.now("C1") == (2000, ["M2"]) and V.turn_the_page(w.dg.rt.engine) is None
    w.day("2027-07-01")
    assert V.turn_the_page(w.dg.rt.engine) == w.ws and V.turn_the_page(w.dg.rt.engine) is None
    assert w.now("C1") == (9000, ["M3"])
    assert w.get(f"objects/{w.id('C1')}")["versions"][0]["reason"] == "dated rows on 2027-07-01"
    assert V.next_change("2025-01-01", "9999-12-31", "2026-01-01") is None


def test_a_newer_version_of_the_history_replaces_it(w):
    w.load()
    w.load(text=LIMITS.replace("C1,2000,M2,2025-07-01,\n", "").replace("2025-06-30", ""))
    assert w.now("C1") == (1000, ["M1"]) and w.on("C1", "2025-08-01") == (1000, ["M1"])
    assert len(w.get(f"objects/{w.id('C1')}/timeline")["periods"]) == 2


def test_two_files_that_disagree_about_today_still_conflict(w):
    w.load()
    w.load("branch.csv", "customer_id,credit_limit,valid_from\nC1,1500,2024-01-01\nC1,2500,2025-08-01\n")
    conflict, = w.get(f"objects/{w.id('C1')}")["object"]["conflicts"]
    assert [v["value"] for v in conflict["values"]] == [2000, 2500]


def test_ordinary_tables_with_dates_are_not_history(w):
    w.load("contracts.csv", "contract_id,party,valid_from,valid_to\nK1,Asha,2020-01-01,2021-01-01\nK2,Bose,2020-01-01,2021-01-01\n")
    k = w.get(f"objects/{w.id('K1')}")["object"]["properties"]
    assert k["party"] == "Asha" and k["validTo"] == "2021-01-01" and w.dg.count(T.value_periods) == 0
    w.load("orders.csv", "order_id,customer_id,effective_date\nO1,C1,2025-01-01\nO2,C1,2025-02-01\n")
    assert w.get(f"objects/{w.id('O1')}")["object"]["type"] == "Order" and w.dg.count(T.value_periods) == 0


def test_a_link_another_file_supports_does_not_end(w):
    w.load()
    w.load("staff.csv", "customer_id,name,city,manager_id\nC1,Asha Traders,Pune,M1\nC2,Bose Metals,Goa,M9\n")
    assert w.now("C1")[1] == ["M1", "M2"]
    links = w.get(f"objects/{w.id('C1')}/timeline", on="2025-08-01")["on"]["links"]
    assert {x["title"]: x["dated"] for x in links} == {"M1": False, "M2": True}


def test_merge_and_undo_keep_the_periods(w):
    w.load()
    a, b = w.id("C1"), w.id("C2")
    r = w.dg.client.post(f"/api/dg/workspaces/{w.ws}/objects/{a}/merge", json={"other_id": b}, headers=H)
    assert r.status_code == 200, r.text
    assert w.now("C1")[1] == ["M2"]
    w.day("2027-07-01")
    V.turn_the_page(w.dg.rt.engine)
    assert w.now("C1")[1] == ["M3"]
    w.dg.client.post(f"/api/dg/workspaces/{w.ws}/merges/{r.json()['merge_id']}/undo", headers=H)
    assert w.on("C2", "2025-05-05") == (500, ["M1"]) and w.now("C2") == (None, []) and w.now("C1") == (9000, ["M3"])


def test_the_graph_on_a_day(w):
    w.load()

    def links(**kw):
        g = w.get("graph", **kw)
        name = {n["id"]: n["title"] for n in g["nodes"]}
        return {(name[e["source"]], name[e["target"]]) for e in g["edges"]}
    assert links() == {("Asha Traders", "M2")}
    assert links(true_on="2025-02-02") == {("Asha Traders", "M1"), ("Bose Metals", "M1")}
    w.get("graph", true_on="2025-02-02", as_of="2025-02-02T00:00:00Z", status=422)


def test_asking_about_a_day(w):
    w.load()
    assert w.ask("what was the credit limit of Asha Traders on 1 March 2025?") == "On 2025-03-01, Asha Traders: credit limit 1000."
    assert w.ask("Asha Traders on 2025-08-01") == "On 2025-08-01, Asha Traders: credit limit 2000, Manager M2."
    assert "Manager M1" in w.ask("manager of Asha Traders as of March 1, 2025")
    assert w.ask("Asha Traders on 2020-01-01").startswith("Nothing in the files says")
    assert "(from a source that gives no dates)" in w.ask("city of Asha Traders on 2025-03-01")


def test_an_agent_can_ask_about_a_day(w):
    w.load()
    server = DataGramMCP(w.dg.rt.engine, w.ws, w.dg.settings)

    def call(**args):
        return server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                              "params": {"name": "datagram_get_object", "arguments": {"object_id": w.id("C1"), **args}}})["result"]
    d = call(on="2025-03-01")["structuredContent"]
    assert d["on"]["values"]["creditLimit"]["value"] == 1000 and d["object"]["properties"]["creditLimit"] == 2000
    assert "on" not in call()["structuredContent"] and call(on="2025-02-31")["isError"] and call(on="May")["isError"]


def test_a_hidden_property_stays_hidden_on_every_day(w):
    w.load()
    viewer = w.dg.new_user("v@example.com")
    w.dg.client.post(f"/api/dg/workspaces/{w.ws}/members", json={"email": "v@example.com", "role": "viewer"}, headers=H)
    tid = w.get(f"objects/{w.id('C1')}")["type"]["id"]
    w.dg.client.put(f"/api/dg/workspaces/{w.ws}/ontology/types/{tid}/visibility",
                    json={"property": "creditLimit", "visible_to": "editor"}, headers=H)
    d = w.get(f"objects/{w.id('C1')}/timeline", client=viewer, on="2025-03-01")
    assert not says("1000", d) and "creditLimit" not in str(d) and d["on"]["links"]


def test_deleting_the_file_removes_its_periods(w):
    w.load()
    fid = next(f["id"] for f in w.get("files")["items"] if f["filename"] == "credit_limits.csv")
    assert w.dg.client.delete(f"/api/dg/workspaces/{w.ws}/files/{fid}", headers=H).status_code == 200
    assert w.dg.count(T.value_periods) == 0 and w.now("C1") == (None, [])
    with w.dg.rt.engine.connect() as c:
        assert not c.execute(sa.select(T.links.c.id).where(T.links.c.status == "ended")).first()

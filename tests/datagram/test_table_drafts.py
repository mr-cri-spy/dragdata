"""Combined tables in a draft: made and compared without loading a row, and then all at once."""
from __future__ import annotations

from dragdata.datagram import sources as S

from .conftest import H
from .test_combine import BY_REGION, INV, WITH_CUSTOMER, Work, w  # noqa: F401

BIG = {"op": "keep", "formula": "amount > 100"}
TOTAL = {"op": "group", "by": [], "totals": [{"column": "all", "how": "sum", "of": "total"}]}
FEE = 'def fee(amount: number) -> number:\n    """What we take."""\n    return amount * %s\n'


class Draft:
    def __init__(self, w: Work, client=None):  # noqa: F811
        self.w, self.client = w, client or w.dg.client
        self.id = w.call("POST", "drafts", {"name": "Better tables"}, client=self.client)["id"]

    def call(self, method, path, body=None, expect=200, client=None):
        r = (client or self.client).request(method, f"/api/dg/workspaces/{self.w.ws}/{path}", json=body, headers={**H, "X-DataGram-Draft": self.id})
        assert r.status_code == expect, r.text
        return r.json()

    def make(self, name, *steps, table=INV, expect=200):
        return self.call("POST", "combined", {"name": name, "config": {"table": table, "steps": list(steps)}}, expect)

    def change(self, sid, *steps, table=INV, expect=200, **kw):
        return self.call("PUT", f"combined/{sid}", {"config": {"table": table, "steps": list(steps)}, **kw}, expect)

    def show(self, client=None):
        return self.w.call("GET", f"drafts/{self.id}", client=client or self.client)

    def effect(self, client=None):
        return self.w.call("GET", f"reviews/{self.id}/effect", client=client or self.client)

    def finish(self):
        return self.w.call("POST", f"drafts/{self.id}/finish", {"seen": [c["id"] for c in self.show()["changes"]]}, client=self.client)


def _due(w):  # noqa: F811
    """What waits for another table is not left for later, as it is for a real worker."""
    from datetime import timedelta
    S_SOON, S.SOON = S.SOON, timedelta(0)
    try:
        for _ in range(8):
            S.pull_one(w.dg.rt.engine, w.dg.rt.store, w.dg.settings)
            w.dg.drain()
    finally:
        S.SOON = S_SOON


def _rows(w, name):  # noqa: F811
    return sorted(tuple(r["data"].values()) for r in w.table(name)[1])


def test_a_change_is_compared_before_a_row_is_loaded(w):  # noqa: F811
    sid = w.make(WITH_CUSTOMER, BY_REGION)
    was = _rows(w, "Sales by region")
    d = Draft(w)
    assert [(m["name"], m["drafted"]) for m in d.call("GET", "combined")["made"]] == [("Sales by region", None)]
    d.change(sid, BIG, WITH_CUSTOMER, BY_REGION)
    (step,) = d.show()["changes"]
    assert step["title"] == "Change combined table Sales by region" and step["rows"] == [["Step 1", "", "Keep rows where amount > 100"]]
    assert [m["drafted"] for m in d.call("GET", "combined")["made"]] == ["saved"]
    (t,) = d.effect()["tables"]
    assert (t["name"], t["before"], t["after"], t["come"], t["go"], t["new"]) == ("Sales by region", 3, 2, 0, 1, False)
    assert t["gone"] == [["", "40", "1"]] and t["columns_gone"] == t["columns_added"] == []
    assert w.run() == 0 and _rows(w, "Sales by region") == was
    assert len(w.call("GET", "sources")["items"][0]["config"]["steps"]) == 2, "live it is as before"
    assert d.finish() == {"applied": True}
    _due(w)
    assert len(_rows(w, "Sales by region")) == 2


def test_a_chain_of_new_tables_is_prepared_together_and_made_in_its_order(w):  # noqa: F811
    d = Draft(w)
    first = d.make("By region", WITH_CUSTOMER, BY_REGION)
    assert first["drafted"] and first["id"].startswith("src_")
    offered = next(t for t in d.call("GET", "combined")["tables"] if t["file"] == "By region.csv")
    assert (offered["rows"], [c["name"] for c in offered["columns"]]) == (3, ["region", "total", "invoices"])
    seen = d.call("POST", "combined/preview", {"table": {"file": "By region.csv"}, "steps": [TOTAL]})
    assert seen["rows"] == [["1590.5"]]
    d.make("Everything", TOTAL, table={"file": "By region.csv"})
    d.change(first["id"], BIG, WITH_CUSTOMER, BY_REGION)
    found = {t["name"]: t for t in d.effect()["tables"]}
    assert found["By region"]["new"] and found["Everything"]["rows"] == [["1550.5"]], "it follows the later change"
    assert "need its own result" in d.change(first["id"], {"op": "tidy"}, table={"file": "Everything.csv"}, expect=422)["detail"]
    assert w.call("GET", "sources")["items"] == []
    d.finish()
    with w.dg.rt.engine.begin() as conn:  # the second one comes first
        conn.execute(S.T.data_sources.update().where(S.T.data_sources.c.name == "Everything").values(next_run_at=S.T.now() - S.LEASE))
    _due(w)
    assert [str(v) for r in _rows(w, "Everything") for v in r] == ["1550.5"]
    made = {s["name"]: s["runs"] for s in w.call("GET", "sources")["items"]}
    assert all(r["status"] in ("loaded", "unchanged") for runs in made.values() for r in runs), "none failed because the other was not there yet"


def test_a_changed_function_shows_what_it_does_to_rows(w):  # noqa: F811
    w.call("PUT", "functions", {"code": FEE % "2", "examples": [{"given": [0], "gives": 0}]})
    w.make({"op": "calculate", "column": "fee", "formula": "fee(amount)"}, name="Fees")
    w.make({"op": "keep", "formula": "fee > 500"}, name="Large fees", table={"file": "Fees.csv"})
    d = Draft(w)
    d.call("PUT", "functions", {"code": FEE % "3", "examples": [{"given": [0], "gives": 0}], "replaces": 1})
    assert {m["name"]: m["drafted"] for m in d.call("GET", "combined")["made"]} == {"Fees": "follows", "Large fees": "follows"}
    found = {t["name"]: t for t in d.effect()["tables"]}
    assert (found["Fees"]["come"], found["Fees"]["go"], found["Fees"]["after"]) == (4, 4, 4)
    assert (found["Large fees"]["before"], found["Large fees"]["after"]) == (3, 3)
    assert found["Large fees"]["gone_columns"] == found["Large fees"]["columns"]


def test_what_can_no_longer_be_made_says_so(w):  # noqa: F811
    first = w.make(WITH_CUSTOMER, BY_REGION)
    w.make(TOTAL, name="Everything", table={"file": "Sales by region.csv"})
    d = Draft(w)
    d.change(first, WITH_CUSTOMER, {"op": "group", "by": ["region"], "totals": [{"column": "invoices", "how": "count"}]})
    found = {t["name"]: t for t in d.effect()["tables"]}
    assert found["Sales by region"]["columns_gone"] == ["total"] and "total" in found["Everything"]["problem"]
    assert "no column" in d.change(first, {"op": "drop", "columns": ["nothing"]}, expect=422)["detail"].lower() or len(d.show()["changes"]) == 1


def test_somebody_changes_the_table_meanwhile(w):  # noqa: F811
    sid = w.make(WITH_CUSTOMER, BY_REGION)
    d = Draft(w)
    d.change(sid, BIG, WITH_CUSTOMER, BY_REGION)
    w.call("PUT", f"combined/{sid}", {"config": {"table": INV, "steps": [WITH_CUSTOMER]}})
    assert "changed since" in d.show()["problem"]
    assert "changed since" in d.effect()["problem"]
    w.call("DELETE", f"sources/{sid}")
    assert "not there any more" in d.show()["problem"]


def test_only_owners_make_tables_and_others_learn_only_that_there_is_one(w):  # noqa: F811
    ed = w.dg.new_user("ed@example.test")
    w.call("POST", "members", {"email": "ed@example.test", "role": "editor"})
    d = Draft(w)
    w.call("POST", f"drafts/{d.id}/share", {"shared": True})
    d.make("Secret plan", WITH_CUSTOMER, BY_REGION)
    d.call("GET", "combined", expect=403, client=ed)
    d.call("POST", "combined", {"name": "x", "config": {"table": INV, "steps": [BIG]}}, 403, ed)
    assert [c["title"] for c in d.show(ed)["changes"]] == ["A change to a combined table"]
    found = d.effect(ed)
    assert found["tables"] == [] and "Secret" not in str(found)


def test_a_name_that_is_taken_is_refused_in_the_draft(w):  # noqa: F811
    w.make(WITH_CUSTOMER, BY_REGION)
    d = Draft(w)
    assert "already" in d.make("sales by region", BIG, expect=422)["detail"]
    assert "already a file" in d.make("receipts", BIG, expect=422)["detail"]
    assert d.show()["changes"] == []


def test_every_step_is_said_in_words():
    from dragdata.datagram.table_drafts import TableBody, words
    steps = [WITH_CUSTOMER | {"keep": "matched", "how": "by", "on": [{"left": "a", "right": "b", "nearly": True}]}, {"op": "append", "table": INV}, BY_REGION,
             {"op": "tidy"}, {"op": "replace", "column": "region", "changes": {"N": "North"}}, {"op": "fill", "column": "region", "value": "-"},
             {"op": "rename", "column": "region", "to": "area"}, {"op": "drop", "columns": ["area"]}, {"op": "unique", "columns": ["total"]},
             {"op": "calculate", "column": "x", "formula": "total * 2"}, {"op": "code", "code": "def f(a: rows) -> rows:\n    return a", "tables": []}]
    title, rows = words("", TableBody(name="T", config={"kind": "tables", "table": INV, "steps": steps}), None)
    assert title == "Add combined table T" and len(rows) == len(steps) + 2 and rows[0] == ["First", "", "Start with invoices.csv"]
    assert "a is nearly b" in rows[1][2] and rows[7][2] == "Rename region to area" and rows[-1] == ["Made again", "", "When a table changes"]

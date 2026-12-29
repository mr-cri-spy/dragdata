"""Members who see only some objects: every way of reading data is tried, as for hidden properties."""
from __future__ import annotations

import pytest

from dragdata.datagram.row_limits import OPEN
from dragdata.datagram.visibility import CLEARED

from .conftest import H
from .test_visibility import Seeded

SECRETS = ("Bharat", "bharat", "C3", "5550177777", "5550155555", "O2")


class Limited(Seeded):
    """Sees the customers in Pune, and every order."""

    def __init__(self, dg, role="viewer"):
        super().__init__(dg, "viewer")
        types = {t["name"]: t["id"] for t in self.get("ontology")["object_types"]}
        self.order = types["Order"]
        self.pune = {"object_type_id": self.type_id, "property": "city", "values": ["Pune"]}
        self.member_client = self.member("sales@example.com", role)
        self.uid = next(m["id"] for m in self.get("members")["items"] if m["email"] == "sales@example.com")

    def see(self, sees, status=200, client=None, uid=None, measures=()):
        return self.call("PUT", f"members/{uid or self.uid}/limit", {"sees": sees, "measures": list(measures)}, status, client)

    def titles(self, path="objects?size=200"):
        return {o["title"] for o in self.get(path, self.member_client)["items"]}


@pytest.fixture
def s(dg):
    return Limited(dg)


@pytest.mark.parametrize("role", ["viewer", "editor"])
def test_no_route_shows_an_object_that_is_not_theirs(dg, role):
    s = Limited(dg, role)
    assert s.see([s.pune])["objects"] == 2
    seen = s.everything(s.member_client)
    assert [u for u, (_, text) in seen.items() if any(x in text for x in SECRETS)] == []
    assert any(any(x in text for x in SECRETS) for _, text in s.everything(s.c).values())
    answered = {u.split(s.ws, 1)[1].split("/")[1].split("?")[0] if "/" in u.split(s.ws, 1)[1] else "" for u, (code, _) in seen.items() if code == 200}
    assert answered == {"", "objects", "measures", "labels", "graph", "dashboards", "work"} and s.get("labels/mine", s.member_client)["items"] == [] and s.get("measures", s.member_client)["items"] == []
    assert s.titles() == {"Asha Traders", "Asha Trader"}


def test_only_the_open_routes_answer(s):
    s.see([s.pune])
    paths = {(m.upper(), p) for p, ms in s.dg.app.openapi()["paths"].items() for m in ms}
    assert OPEN <= paths and OPEN <= CLEARED
    for method, path in sorted(paths):
        if "{ws}" not in path or (method, path) in OPEN:
            continue
        url = path.replace("{ws}", s.ws)
        r = s.member_client.request(method, url.replace("{", "").replace("}", ""), json={}, headers=H)
        assert r.status_code == 403 and "part of this workspace" in r.text, (method, path, r.status_code)


def test_a_limited_member_says_why_too(s):
    s.see([s.pune])
    lid = s.call("PUT", "labels", {"id": None, "name": "Where", "kinds": [], "properties": [{"object_type_id": s.type_id, "property": "city"}],
                                   "people": [s.uid], "reason_hours": 1})["id"]
    hidden = lambda: s.get(f"objects/{s.ids['C1']}", s.member_client)["object"]["hidden_properties"]  # noqa: E731
    assert "city" in hidden()
    s.call("POST", f"labels/{lid}/open", {"reason": "Planning a visit"}, client=s.member_client)
    assert "city" not in hidden()
    s.call("POST", f"labels/{lid}/close", client=s.member_client)
    assert "city" in hidden()


def test_an_object_that_is_not_theirs_does_not_exist(s):
    s.see([s.pune])
    for tail in ("", "/timeline", "/timeline?on=2026-01-01"):
        r = s.member_client.get(f"/api/dg/workspaces/{s.ws}/objects/{s.ids['C3']}{tail}")
        assert r.status_code == 404
        assert s.member_client.get(f"/api/dg/workspaces/{s.ws}/objects/{s.ids['C1']}{tail}").status_code == 200
    assert s.get("objects?q=bharat", s.member_client)["total"] == 0


def test_links_lead_only_to_their_objects(s):
    s.see([{"object_type_id": s.order, "property": None, "values": []}])
    orders = s.get("objects?size=50", s.member_client)["items"]
    assert {o["key"].upper() for o in orders} == {"O1", "O2"}
    for o in orders:
        assert s.get(f"objects/{o['id']}")["links"]  # the owner sees the customer
        assert s.get(f"objects/{o['id']}", s.member_client)["links"] == []
        assert s.get(f"objects/{o['id']}/timeline?on=2030-01-01", s.member_client)["on"]["links"] == []
    s.see([{"object_type_id": s.order, "property": None, "values": []}, s.pune])
    links = {o["key"].upper(): [x["other"]["title"] for x in s.get(f"objects/{o['id']}", s.member_client)["links"]] for o in orders}
    assert links == {"O1": ["Asha Traders"], "O2": []}


def test_an_object_moves_in_and_out_with_its_value(s):
    s.see([s.pune])
    s.call("POST", f"objects/{s.ids['C3']}/properties", {"property": "city", "value": "Pune"})
    assert "Bharat Foods" in s.titles()
    s.call("POST", f"objects/{s.ids['C3']}/properties", {"property": "city", "value": "Delhi"})
    assert "Bharat Foods" not in s.titles()


def test_an_undone_merge_does_not_name_the_other_object(s):
    s.see([s.pune])
    c1 = s.ids["C1"]
    s.dg.upload(s.ws, [("nicknames.csv", b"customer_id,nickname\nC3,Bharat ji\n")])
    merge = s.call("POST", f"objects/{c1}/merge", {"other_id": s.ids["C3"]})
    mid = merge.get("merge_id") or next(m["id"] for m in s.get("merges")["items"])
    s.call("POST", f"merges/{mid}/undo")
    assert "Bharat" in s.c.get(f"/api/dg/workspaces/{s.ws}/objects/{c1}").text  # an owner still finds it in the versions
    url = f"/api/dg/workspaces/{s.ws}/objects/{c1}"
    assert "Bharat" not in s.member_client.get(url).text
    assert "Bharat" not in s.member_client.get(url + "/timeline?on=2030-01-01").text
    assert s.member_client.get(url + "/timeline?on=2030-01-01&known=2030-01-01").status_code == 403


def test_a_new_type_and_an_empty_list_show_nothing(s):
    s.see([])
    assert s.titles() == set()
    s.see([s.pune])
    s.dg.upload(s.ws, [("suppliers.csv", b"supplier_id,name\nS1,Zen Mills\nS2,Omega\n")])
    assert s.titles() == {"Asha Traders", "Asha Trader"}


def test_the_limit_outlives_role_changes_and_renames(s):
    s.see([s.pune])
    s.call("POST", "members", {"email": "sales@example.com", "role": "editor"})
    assert s.titles() == {"Asha Traders", "Asha Trader"}
    s.call("POST", f"ontology/types/{s.type_id}/rename-property", {"property": "city", "to": "town"})
    assert s.titles() == {"Asha Traders", "Asha Trader"}
    s.call("DELETE", f"members/{s.uid}")
    s.call("POST", "members", {"email": "sales@example.com", "role": "viewer"})
    assert s.titles() == {"Asha Traders", "Asha Trader"}
    s.see(None)
    assert "Bharat Foods" in s.titles()


def test_numbers_can_be_chosen_too(s):
    found = {i["value"]: i["count"] for i in s.get(f"ontology/types/{s.type_id}/values?property=creditLimit")["items"]}
    low = next(v for v in found if v.startswith("100"))
    s.see([{"object_type_id": s.type_id, "property": "creditLimit", "values": [low]}])
    assert s.titles() == {"Bharat Foods"}


def test_only_an_owner_sets_it_and_never_on_an_owner(s):
    ed = s.member("ed@example.com", "editor")
    s.see([s.pune], 403, ed)
    assert ed.get(f"/api/dg/workspaces/{s.ws}/ontology/types/{s.type_id}/values?property=city").status_code == 403
    assert all(m["sees"] is None for m in s.get("members", ed)["items"])
    owner = next(m["id"] for m in s.get("members")["items"] if m["role"] == "owner")
    s.see([s.pune], 422, uid=owner)
    s.see([s.pune], 404, uid="usr_nobody")
    for wrong in ({"object_type_id": "nope"}, {"values": []}, {"property": "nope"}, {"property": None}):
        s.see([{**s.pune, **wrong}], 422)
    s.see([s.pune, s.pune], 422)
    assert s.see([s.pune])["ok"]
    assert next(m for m in s.get("members")["items"] if m["id"] == s.uid)["sees"] == [s.pune]
    used = [u for u in s.get(f"ontology/types/{s.type_id}/usage")["used_by"] if u["kind"] == "member"]
    assert used[0]["title"] == "sales@example.com" and used[0]["reads"][0]["property"] == "city"
    assert not any(u["kind"] == "member" for u in s.get(f"ontology/types/{s.type_id}/usage", ed)["used_by"])


def test_the_lists_outside_the_workspace_say_little(s):
    s.see([s.pune])
    w = next(w for w in s.member_client.get("/api/dg/workspaces").json()["items"] if w["id"] == s.ws)
    assert w["limited"] is True and w["objects"] is None and w["files"] is None
    full = s.c.get(f"/api/dg/assistant/status?workspace_id={s.ws}").json()["tips"]
    none = s.member_client.get("/api/dg/assistant/status").json()["tips"]
    assert s.member_client.get(f"/api/dg/assistant/status?workspace_id={s.ws}").json()["tips"] == none != full


def test_a_hidden_property_stays_hidden(s):
    s.see([s.pune])
    s.limit("phone", "editor")
    d = s.get(f"objects/{s.ids['C1']}", s.member_client)
    assert "phone" not in d["object"]["properties"] and d["object"]["hidden_properties"] == ["phone"]


# ---------------------------------------------------------------- explore and the graph
def _explore(s, *steps, status=200, client=None, headers=H, **body):
    r = (client or s.member_client).post(f"/api/dg/workspaces/{s.ws}/explore", json={"steps": [{"conditions": [], **x} for x in steps], **body}, headers=headers)
    assert r.status_code == status, r.text
    return r.json()


def _link(s, other):
    return next(x["id"] for x in s.get("ontology")["link_types"] if {x["source_type_id"], x["target_type_id"]} == {s.type_id, other})


def test_they_explore_only_their_objects(s):
    orders = {"object_type_id": s.order, "property": None, "values": []}
    s.see([s.pune, orders])
    for prop in ("phone", "creditLimit"):
        s.limit(prop, "viewer")
    here = {"object_type_id": s.type_id}
    d = _explore(s, here)
    assert d["total"] == 2 and {o["title"] for o in d["objects"]} == {"Asha Traders", "Asha Trader"} and not any(x in str(d) for x in SECRETS)
    assert _explore(s, here, charts=["city"])["charts"][0]["bars"] == [{"label": "Pune", "count": 2, "only": [{"op": "eq", "value": "Pune"}]}]
    assert {x["type"]: x["count"] for x in d["links"]} == {"Order": 1}
    assert _explore(s, {**here, "conditions": [{"property": "city", "op": "eq", "value": "Delhi"}]})["total"] == 0
    link = _link(s, s.order)
    assert _explore(s, {"object_type_id": s.order})["links"][0]["count"] == 1  # of two customers, the one they see
    assert _explore(s, {"object_type_id": s.order}, client=s.c)["links"][0]["count"] == 2
    there = _explore(s, {"object_type_id": s.order}, {**here, "link": link})
    assert [o["title"] for o in there["objects"]] == ["Asha Traders"] and [x["total"] for x in there["steps"]] == [2, 1]
    both = _explore(s, here, against=[{**here, "conditions": []}], keep="either")
    assert both["total"] == 2 and both["against"]["total"] == 2


def test_exploring_tells_nothing_of_the_others(s):
    s.see([s.pune])
    link, here = _link(s, s.order), {"object_type_id": s.type_id}
    assert _explore(s, here)["links"] == []  # not even that there are orders
    assert _explore(s, {"object_type_id": s.order}, status=404) == _explore(s, {"object_type_id": "ot_none"}, status=404)
    _explore(s, here, {"object_type_id": s.order, "link": link}, status=404)
    _explore(s, here, against=[{"object_type_id": s.order}, {**here, "link": link}], status=404)
    assert "counts links" in _explore(s, {**here, "conditions": [{"link_type_id": link, "op": "gt", "value": 0}]}, status=403)["detail"]
    s.call("PUT", f"ontology/types/{s.type_id}/formulas", {"name": "ordered", "formula": "count(Order)"})
    s.call("PUT", f"ontology/types/{s.type_id}/formulas", {"name": "shout", "formula": "upper(city)"})
    assert {"ordered", "shout"} <= {p["name"] for p in _explore(s, here, client=s.c)["properties"]}
    seen = {p["name"] for p in _explore(s, here)["properties"]}
    assert "shout" in seen and "ordered" not in seen
    d = _explore(s, here, columns=["ordered", "shout"], charts=["ordered"], sort="ordered")
    assert d["columns"] == ["shout"] and d["columns_left_out"] == 1 and d["charts"] == []
    _explore(s, {**here, "conditions": [{"property": "ordered", "op": "gt", "value": 0}]}, status=422)
    assert s.member_client.post(f"/api/dg/workspaces/{s.ws}/explore/export.csv", json={"steps": [here]}, headers=H).status_code == 403


def test_the_graph_holds_only_their_objects(s):
    s.see([s.pune, {"object_type_id": s.order, "property": None, "values": []}])
    g = s.get("graph", s.member_client)
    assert {n["title"] for n in g["nodes"] if n["type_id"] == s.type_id} == {"Asha Traders", "Asha Trader"} and g["total_objects"] == 4
    assert len(g["edges"]) == 1 and {t["id"] for t in g["types"]} == {s.type_id, s.order}
    assert s.get("graph")["total_objects"] > 4
    o2 = next(n["id"] for n in g["nodes"] if (n["key"] or "").upper() == "O2")
    near = lambda oid, c: {n["title"] for n in s.get(f"graph/neighbors/{oid}?depth=3", c)["nodes"]}  # noqa: E731
    assert "Bharat Foods" in near(o2, s.c) and len(near(o2, s.member_client)) == 1
    base = f"/api/dg/workspaces/{s.ws}/graph"
    assert s.member_client.get(f"{base}/neighbors/{s.ids['C3']}").status_code == 404
    for past in ("as_of=2030-01-01T00:00:00Z", "true_on=2030-01-01"):
        assert s.member_client.get(f"{base}?{past}").status_code == 403
    s.see([s.pune])
    g = s.get("graph", s.member_client)
    assert g["edges"] == [] and [t["id"] for t in g["types"]] == [s.type_id]
    s.see([])
    assert s.get("graph", s.member_client)["nodes"] == [] and _explore(s, {"object_type_id": s.type_id}, status=404)


def test_a_link_with_details_is_followed_only_through_their_records(s):
    s.dg.upload(s.ws, [("depots.csv", b"depot_id,name\nD1,North depot\nD2,South depot\n"),
                       ("supplies.csv", b"supply_id,depot_id,customer_id,lane\nS1,D1,C1,red\nS2,D2,C1,blue\n")])
    types = {t["name"]: t["id"] for t in s.get("ontology")["object_types"]}
    links = {x["target_type_id"]: x["id"] for x in s.get("ontology")["link_types"] if x["source_type_id"] == types["Supply"]}
    s.call("PUT", "ontology/detailed-links", {"name": "supplied by", "through": types["Supply"],
                                              "from_link": links[s.type_id], "to_link": links[types["Depot"]]})
    every = {"property": None, "values": []}
    depots, red = {"object_type_id": types["Depot"], **every}, {"object_type_id": types["Supply"], "property": "lane", "values": ["red"]}
    full = next(x for x in _explore(s, {"object_type_id": s.type_id}, client=s.c)["links"] if x.get("through"))
    assert full["count"] == 2
    step = {"object_type_id": types["Depot"], "link": full["link"]}
    s.see([s.pune, depots, red])
    mine = next(x for x in _explore(s, {"object_type_id": s.type_id})["links"] if x.get("through"))
    assert mine["count"] == 1
    assert [o["title"] for o in _explore(s, {"object_type_id": s.type_id}, step)["objects"]] == ["North depot"]
    s.see([s.pune, depots])
    assert not any(x.get("through") for x in _explore(s, {"object_type_id": s.type_id})["links"])
    _explore(s, {"object_type_id": s.type_id}, step, status=404)


# ---------------------------------------------------------------- metrics
def _measure(s, name, **body):
    s.call("PUT", "measures", {"kind": "metric", "name": name, "title": name.replace("_", " ").capitalize(),
                               "object_type_id": s.type_id, **body})


def test_a_number_covers_only_their_objects(s):
    _measure(s, "customers")
    _measure(s, "by_city", group_by="city")
    _measure(s, "limits", aggregate="sum", property="creditLimit")
    _measure(s, "limit_each", aggregate="sum", property="creditLimit", over="customers")
    _measure(s, "bharat", conditions=[{"property": "name", "op": "eq", "value": "Bharat Foods"}])
    _measure(s, "orders", object_type_id=s.order)
    s.call("PUT", "measures", {"kind": "rule", "name": "big", "title": "Big limits", "object_type_id": s.type_id,
                               "conditions": [{"property": "creditLimit", "op": "gt", "value": 5}]})
    s.call("PUT", f"ontology/types/{s.type_id}/format", {"property": "creditLimit", "style": "currency", "currency": "INR"})
    s.see([s.pune], measures=["customers", "by_city", "limits", "limit_each", "big", "orders"])
    raw = s.member_client.get(f"/api/dg/workspaces/{s.ws}/measures")
    assert not any(x in raw.text for x in SECRETS) and "Delhi" not in raw.text
    got = {m["name"]: m for m in raw.json()["items"]}
    assert {n for n, m in got.items() if m.get("format")} == {"limits"}
    mine = sum(s.props(k)["creditLimit"] for k in ("C1", "C2"))
    assert set(got) == {"customers", "by_city", "limits", "limit_each", "big", "orders"}
    assert got["customers"]["result"]["value"] == 2 and got["orders"]["result"]["value"] == 0
    assert got["by_city"]["result"]["groups"] == [{"group": "Pune", "value": 2, "objects": 2}]
    assert got["limits"]["result"]["value"] == mine and got["limit_each"]["result"]["value"] == mine / 2
    assert {o["title"] for o in got["big"]["result"]["objects"]} == {"Asha Traders", "Asha Trader"}
    assert "conditions" not in got["big"]
    assert next(m for m in s.get("measures")["items"] if m["name"] == "customers")["result"]["value"] == 3  # the owner's


def test_a_metric_that_counts_links_is_not_given(s):
    link = next(x["id"] for x in s.get("ontology")["link_types"] if s.type_id in (x["source_type_id"], x["target_type_id"]))
    _measure(s, "ordered")
    s.see([s.pune], measures=["ordered"])
    _measure(s, "ordered", conditions=[{"link_type_id": link, "op": "is_set"}])
    m = s.get("measures", s.member_client)["items"][0]
    assert m["result"] is None and "cannot be worked out" in m["problem"]
    _measure(s, "share", over="ordered")
    for name in ("ordered", "share", "nope"):
        s.see([s.pune], 422, measures=[name])


def test_a_metric_on_a_hidden_property_says_nothing(s):
    s.see([s.pune], measures=["top_limit"])
    assert s.get("measures", s.member_client)["items"][0]["result"]["value"]
    s.limit("creditLimit", "editor")
    m = s.get("measures", s.member_client)["items"][0]
    assert m["result"] is None and "creditLimit" not in m["problem"]


def test_given_metrics_go_with_the_metric_and_the_limit(s):
    _measure(s, "customers")
    s.see([s.pune], measures=["customers", "top_limit"])
    assert next(m for m in s.get("members")["items"] if m["id"] == s.uid)["measures"] == ["customers", "top_limit"]
    s.call("DELETE", "measures/customers")
    assert [m["name"] for m in s.get("measures", s.member_client)["items"]] == ["top_limit"]
    s.see(None)
    s.see([s.pune])
    assert s.get("measures", s.member_client)["items"] == []


def test_a_warning_names_no_hidden_currency_and_no_other_metric(s):
    s.dg.upload(s.ws, [("bills.csv", b"bill_id,amount,fee,currency\nB1,10,1,INR\nB2,20,2,USD\n")])
    bill = next(t["id"] for t in s.get("ontology")["object_types"] if t["name"] == "Bill")
    _measure(s, "secret_fees", object_type_id=bill, aggregate="sum", property="fee")
    _measure(s, "billed", object_type_id=bill, aggregate="sum", property="amount")
    _measure(s, "counted", object_type_id=bill)
    for name, uses in (("per_fee", {"over": "secret_fees"}), ("plus_fee", {"plus": ["secret_fees"]})):
        _measure(s, name, object_type_id=bill, **uses)
    s.see([{"object_type_id": bill, "property": None, "values": []}], measures=["billed", "per_fee", "plus_fee"])

    def warnings(client):
        return {m["name"]: m["result"]["warning"] for m in s.get("measures", client)["items"] if m["result"]}
    mixed = "This mixes amounts in INR, USD. Group by currency, or filter to one"
    assert warnings(s.member_client) == {"billed": mixed, "per_fee": mixed, "plus_fee": mixed}
    assert warnings(s.c)["per_fee"] == "Secret fees: " + mixed
    viewer = s.member("viewer2@example.com", "viewer")
    s.call("PUT", f"ontology/types/{bill}/visibility", {"property": "currency", "visible_to": "owner"})
    raw = "".join(c.get(f"/api/dg/workspaces/{s.ws}/{p}").text for c in (s.member_client, viewer) for p in ("measures", "measures/suggestions", "measures/billed/history"))
    assert "INR" not in raw and "USD" not in raw
    assert warnings(s.member_client)["billed"] == "This mixes amounts in more than one currency" == warnings(viewer)["billed"]
    assert warnings(s.c)["billed"] == mixed


def test_the_owner_is_told_which_metrics_count_links(s):
    link = next(x["id"] for x in s.get("ontology")["link_types"] if s.type_id in (x["source_type_id"], x["target_type_id"]))
    _measure(s, "ordered", conditions=[{"link_type_id": link, "op": "is_set"}])
    _measure(s, "share", over="ordered")
    assert {m["name"]: m["counts_links"] for m in s.get("measures")["items"]} == {"ordered": True, "share": True, "top_limit": False}


# ---------------------------------------------------------------- groups
def _group(s, status=200, **body):
    return s.call("PUT", "groups", {"name": "Pune sales", "sees": [s.pune], "members": [s.uid], **body}, status)


def _mine(s, uid=None):
    return next(m for m in s.get("members")["items"] if m["id"] == (uid or s.uid))


def test_a_group_limits_everyone_in_it(s):
    other = s.member("two@example.com", "editor")
    uid = next(m["id"] for m in s.get("members")["items"] if m["email"] == "two@example.com")
    gid = _group(s, members=[s.uid, uid], measures=["top_limit"])["id"]
    for c in (s.member_client, other):
        assert {o["title"] for o in s.get("objects?size=200", c)["items"]} == {"Asha Traders", "Asha Trader"}
        assert [m["name"] for m in s.get("measures", c)["items"]] == ["top_limit"]
    assert _mine(s)["group"] == {"id": gid, "name": "Pune sales"}
    _group(s, id=gid, sees=[{**s.pune, "values": ["Delhi"]}], members=[s.uid, uid])  # one change reaches both
    assert s.titles() == {o["title"] for o in s.get("objects?size=200", other)["items"]} == {"Bharat Foods"}
    assert s.get("measures", other)["items"] == []
    assert len(s.get("groups")["items"]) == 1


def test_nobody_sees_more_because_a_group_went_away(s):
    gid = _group(s)["id"]
    before = s.titles()
    _group(s, id=gid, members=[], sees=[])  # taken out, so the change does not reach them
    assert s.titles() == before and _mine(s)["group"] is None and _mine(s)["sees"] == [s.pune]
    _group(s, id=gid)
    s.call("DELETE", f"groups/{gid}")
    assert s.titles() == before and s.get("groups")["items"] == []
    s.call("DELETE", f"groups/{gid}", status=404)


def test_a_new_member_starts_in_the_group(s):
    gid = _group(s, members=[], measures=["top_limit"])["id"]
    s.call("POST", "members", {"email": "sales@example.com", "role": "editor", "group_id": gid})
    assert s.titles() == {"Asha Traders", "Asha Trader"} and _mine(s)["measures"] == ["top_limit"]
    s.call("POST", "members", {"email": "sales@example.com", "role": "owner", "group_id": gid}, 422)
    s.call("POST", "members", {"email": "sales@example.com", "role": "viewer", "group_id": "nope"}, 404)
    assert _mine(s)["role"] == "editor"  # a refused change leaves nothing behind
    s.call("DELETE", "measures/top_limit")
    s.call("POST", "members", {"email": "sales@example.com", "role": "viewer", "group_id": gid})
    assert _mine(s)["measures"] == [] and s.get("groups")["items"][0]["measures"] == []


def test_someone_is_in_one_group_at_most(s):
    a = _group(s)["id"]
    b = _group(s, name="Delhi sales", sees=[{**s.pune, "values": ["Delhi"]}])["id"]
    assert {g["id"]: g["members"] for g in s.get("groups")["items"]} == {a: [], b: [s.uid]}
    assert s.titles() == {"Bharat Foods"}
    s.see(None)  # a limit of their own, or none, takes them out
    assert _mine(s)["group"] is None and s.get("groups")["items"][0]["members"] == []


def test_a_renamed_property_is_renamed_in_the_group(s):
    gid = _group(s)["id"]
    s.call("POST", f"ontology/types/{s.type_id}/rename-property", {"property": "city", "to": "town"})
    assert s.get("groups")["items"][0]["sees"][0]["property"] == "town" == _mine(s)["sees"][0]["property"]
    _group(s, id=gid, sees=s.get("groups")["items"][0]["sees"])
    assert s.titles() == {"Asha Traders", "Asha Trader"}


def test_wrong_groups_are_refused(s):
    owner = next(m["id"] for m in s.get("members")["items"] if m["role"] == "owner")
    _group(s, 422, members=[owner])
    _group(s, 404, members=["nobody"])
    _group(s, 404, id="nope")
    _group(s, 422, name="  ")
    _group(s, 422, measures=["nope"])
    _group(s, 422, sees=[{**s.pune, "property": "nope"}])
    assert s.get("groups")["items"] == [] and _mine(s)["sees"] is None
    _group(s)
    _group(s, 422, name="pune SALES")
    for m, p in (("GET", "groups"), ("PUT", "groups")):
        s.call(m, p, {"name": "x", "sees": []} if m == "PUT" else None, 403, s.member_client)


def test_a_new_member_does_not_get_a_group_metric_that_came_to_count_links(s):
    _measure(s, "ordered")
    gid = _group(s, members=[], measures=["ordered"])["id"]
    link = next(x["id"] for x in s.get("ontology")["link_types"] if s.type_id in (x["source_type_id"], x["target_type_id"]))
    _measure(s, "ordered", conditions=[{"link_type_id": link, "op": "is_set"}])
    s.call("POST", "members", {"email": "sales@example.com", "role": "viewer", "group_id": gid})
    assert s.get("measures", s.member_client)["items"][0]["result"] is None

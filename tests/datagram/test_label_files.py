"""Labels on whole files: the table, the text, the download, and every property that a version of the file filled."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T
from dragdata.datagram import notices as N
from dragdata.datagram.mcp_server import DataGramMCP
from dragdata.datagram.samples import minimal_pdf

from .conftest import H
from .test_visibility import Seeded

PAY = b"""employee_id,employee_name,city,grade_points,notes
E1,Asha Rao,Pune,7290215,zebrafish one
E2,Ravi Shah,Goa,7290377,zebrafish two
E3,Meera Nair,Pune,7290455,zebrafish three
"""
OTHER = b"employee_id,employee_name,desk\nE1,Asha Rao,D-14\n"
LETTER = minimal_pdf(["Notice for customer C1 Asha Traders", "The zebrafish clause applies to them"])
SECRETS = ("7290215", "7290377", "zebrafish")


@pytest.fixture
def s(dg):
    s = Seeded(dg, "viewer")
    s.viewer = s.member("viewer@example.com", "viewer")
    s.person = lambda email: next(m["id"] for m in s.get("members")["items"] if m["email"] == email)
    s.me = next(m["id"] for m in s.get("members")["items"] if m["email"] != "viewer@example.com")

    def label(files=("pay.csv", "letter.pdf"), people=(), lid=None, name="Board only", status=200, client=None, **more):
        return s.call("PUT", "labels", {"id": lid, "name": name, "files": files and list(files), "people": list(people), **more}, status, client)
    s.label = label
    s.load = lambda *files: dg.upload(s.ws, list(files))
    s.fid = lambda name: next(f["id"] for f in s.get("files")["items"] if f["filename"] == name)
    s.named = lambda title, client=None: s.get(f"objects/{next(o['id'] for o in s.get('objects?size=200')['items'] if o['title'] == title)}", client)
    return s


def _tells(s, client):
    seen = s.everything(client)
    seen["word"] = (200, client.get(f"/api/dg/workspaces/{s.ws}/search?q=zebrafish").text.replace('"query":"zebrafish"', "").replace('"terms":["zebrafish"]', ""))
    return sorted(u.split(f"{s.ws}/")[-1] for u, (_, text) in seen.items() if any(x in text for x in SECRETS))


def test_no_route_tells_what_is_in_a_closed_file(s):
    s.load(("pay.csv", PAY), ("letter.pdf", LETTER))
    before = _tells(s, s.viewer)
    assert "word" in before and any(u.startswith("objects/") for u in before) and any(u.startswith("datasets/") for u in before)
    lid = s.label()["id"]
    assert _tells(s, s.viewer) == [] and _tells(s, s.c) == before  # the owner still sees it
    s.call("GET", f"files/{s.fid('pay.csv')}/download", status=403, client=s.viewer)
    assert "covers this file" in s.call("GET", f"files/{s.fid('letter.pdf')}/download", status=403, client=s.viewer)["detail"]
    s.call("GET", f"files/{s.fid('orders.csv')}/download", client=s.viewer)  # other files stay open
    s.label(lid=lid, people=[s.person("viewer@example.com")])
    assert _tells(s, s.viewer) == before
    s.call("DELETE", f"labels/{lid}")


def test_the_file_can_come_after_the_label(s):
    lid = s.label(("PAY.csv",))["id"]
    s.load(("pay.csv", PAY))
    assert s.named("Asha Rao", s.viewer)["object"]["hidden_properties"] == ["city", "gradePoints", "notes"]
    assert _tells(s, s.viewer) == []
    s.load(("pay.csv", PAY.replace(b"notes", b"remarks")))  # the next version
    assert s.named("Asha Rao", s.viewer)["object"]["hidden_properties"] == ["city", "gradePoints", "notes", "remarks"]
    item = s.get("labels")["items"][0]
    assert item["files"] == ["PAY.csv"] and {c["property"] for c in item["covers"]} >= {"city", "gradePoints", "remarks"}
    assert not any(c["chosen"] for c in item["covers"]) and {c["property"] for c in item["not_covered"]} == {"employeeId", "employeeName"}
    s.label((), lid=lid, kinds=["pay"])
    assert s.named("Asha Rao", s.viewer)["object"]["hidden_properties"] == [] and _tells(s, s.viewer)


def test_what_another_file_says_of_the_same_records_stays_open(s):
    s.load(("pay.csv", PAY), ("desks.csv", OTHER))
    s.label(("pay.csv",))
    seen = s.named("Asha Rao", s.viewer)["object"]
    assert seen["properties"]["desk"] == "D-14" and "gradePoints" not in seen["properties"]


def test_a_file_that_is_deleted_or_read_differently_stays_covered(s):
    s.load(("pay.csv", PAY), ("desks.csv", OTHER.replace(b"desk", b"notes")))
    s.label(("pay.csv",))
    mapping = next(m for m in s.get("ontology")["mappings"] if m["source_column"] == "notes" and m["dataset"].startswith("pay"))
    r = s.c.patch(f"/api/dg/workspaces/{s.ws}/ontology/mappings/{mapping['id']}", json={"property_name": "remark"}, headers=H)
    assert r.status_code == 200, r.text
    assert {"notes", "remark"} <= set(s.named("Asha Rao", s.viewer)["object"]["hidden_properties"])
    assert _tells(s, s.viewer) == []
    s.call("DELETE", f"files/{s.fid('pay.csv')}")
    assert "gradePoints" in s.named("Asha Rao", s.viewer)["object"]["hidden_properties"]
    assert _tells(s, s.viewer) == []


def test_agents_and_a_kept_out_owner_get_nothing_of_it(s):
    s.load(("pay.csv", PAY), ("letter.pdf", LETTER))
    other = s.member("other@example.com", "owner")
    lid = s.label(keepers=[s.me], people=[s.me])["id"]
    assert _tells(s, other) == [] and _tells(s, s.c)
    s.call("GET", f"files/{s.fid('pay.csv')}/download", status=403, client=other)
    s.label((), lid=lid, status=403, client=other)
    agent = DataGramMCP(s.dg.rt.engine, s.ws, s.dg.settings, actor="agent-7")
    oid = s.named("Asha Rao")["object"]["id"]
    for name, args in (("datagram_get_object", {"object_id": oid}), ("datagram_get_object", {"object_id": s.ids["C1"]}),
                       ("datagram_lineage", {"object_id": oid})):
        out = str(agent.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}))
        assert "Asha" in out and not any(x in out for x in SECRETS), name


def test_cashflow_closes_when_a_file_feeds_it(s):
    s.call("POST", "cashflow/demo/load")
    s.call("GET", "cashflow/exceptions", client=s.viewer)
    source = _sources(s)[0]
    s.label((source,))
    s.call("GET", "cashflow/exceptions", status=403, client=s.viewer)


def _sources(s):
    with s.dg.rt.engine.connect() as conn:
        return list(conn.execute(sa.select(T.cashflow_records.c.source_file).distinct()).scalars())


def test_files_stay_when_a_request_does_not_name_them(s):
    lid = s.label()["id"]
    s.label(None, lid=lid)
    assert s.get("labels")["items"][0]["files"] == ["letter.pdf", "pay.csv"]
    s.label([""], lid=lid, status=422)
    s.label([], lid=lid)
    assert s.get("labels")["items"][0]["files"] == []


def test_what_a_column_filled_before_the_file_got_its_label_is_covered_too(s):
    s.load(("pay.csv", PAY), ("desks.csv", OTHER.replace(b"desk", b"notes")))
    mapping = next(m for m in s.get("ontology")["mappings"] if m["source_column"] == "notes" and m["dataset"].startswith("pay"))
    s.call("PATCH", f"ontology/mappings/{mapping['id']}", {"property_name": "remark"})
    s.label(("pay.csv",))
    assert {"notes", "remark"} <= set(s.named("Asha Rao", s.viewer)["object"]["hidden_properties"])
    assert _tells(s, s.viewer) == []
    s.call("POST", f"files/{s.fid('pay.csv')}/reprocess")
    s.dg.drain()
    assert {"notes", "remark"} <= set(s.named("Asha Rao", s.viewer)["object"]["hidden_properties"])


@pytest.mark.parametrize("name", ["pay.csv", "p" * 230 + ".csv"])
def test_a_note_about_a_closed_file_does_not_say_what_the_checks_found(s, name):
    s.load((name, PAY))
    s.call("POST", "members", {"email": "viewer@example.com", "role": "editor"})
    with s.dg.rt.engine.begin() as conn:
        N.file_checked(conn, s.ws, SimpleNamespace(filename=name, uploaded_by=s.person("viewer@example.com")), "7290215 is not a grade", True)

    def notes(client):
        return [n["text"] for n in s.get("notices", client)["items"] if n["title"].endswith("was held")]
    assert notes(s.viewer) == ["7290215 is not a grade."]
    s.label((name,), people=[s.me])
    assert notes(s.viewer) == [""] and notes(s.c) == ["7290215 is not a grade."]

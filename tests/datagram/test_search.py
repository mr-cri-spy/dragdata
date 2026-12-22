"""Search: every word in any order, best match first, values only, and nothing out of date or hidden."""
from __future__ import annotations

import pytest

from dragdata.datagram.search import snippet, terms

from .conftest import H

CUSTOMERS = """customer_id,name,city,note
C1,Asha Traders,Pune,pays on time
C2,Asha Traders Export House,Goa,second branch
C3,Mehta and Sons,Pune,buys from Asha
C4,Ravi Kirana Traders,Agra,100% advance
C5,École Verte,Paris,city school
C6,आशा भंडार,दिल्ली,नया ग्राहक
C7,Bharat_Steel,Delhi,1000 kg a week
"""


@pytest.fixture
def s(dg):
    ws = dg.workspace()
    dg.upload(ws, [("customers.csv", CUSTOMERS.encode())])

    def get(path, client=None, **params):
        r = (client or dg.client).get(f"/api/dg/workspaces/{ws}/{path}", params=params)
        assert r.status_code == 200, r.text
        return r.json()
    get.dg, get.ws = dg, ws
    return get


def titles(s, q, **kw):
    found = [o["title"] for o in s("search", q=q, **kw)["objects"]]
    assert found == [o["title"] for o in s("objects", q=q, **kw)["items"]]  # both ways of searching agree
    return found


def test_terms():
    assert terms('  Asha, "Export  House" asha 50% ') == ["asha", "export house", "50%"]
    assert terms("...") == ["..."] and terms("  ") == []
    assert snippet("one two three", ["three", "one"], 2) == "one t"


def test_words_match_in_any_order_and_across_values(s):
    assert titles(s, "traders asha") == ["Asha Traders", "Asha Traders Export House"]
    assert titles(s, "pune asha") == ["Asha Traders", "Mehta and Sons"]
    assert titles(s, '"traders asha"') == [] and titles(s, "asha zebra") == []
    assert s("search", q="house goa")["records"][0]["row_number"] == s("search", q="C2")["records"][0]["row_number"]


def test_the_best_match_comes_first(s):
    assert titles(s, "asha") == ["Asha Traders", "Asha Traders Export House", "Mehta and Sons"]
    assert titles(s, "traders")[0] != "Mehta and Sons" and titles(s, "c3") == ["Mehta and Sons"]
    page = [s("objects", q="asha", size=1, page=n)["items"][0]["title"] for n in (1, 2, 3)]
    assert page == titles(s, "asha") and s("objects", q="asha", size=1)["total"] == 3


def test_percent_and_underscore_mean_themselves(s):
    assert titles(s, "100%") == ["Ravi Kirana Traders"] and titles(s, "b_arat") == []
    assert titles(s, "bharat_steel") == ["Bharat_Steel"] and titles(s, "\\") == [] and titles(s, "'") == []


def test_other_alphabets_are_found(s):
    assert titles(s, "दिल्ली") == ["आशा भंडार"] and titles(s, "ग्राहक आशा") == ["आशा भंडार"]
    assert titles(s, "école") == titles(s, "ÉCOLE") == ["École Verte"]


def test_property_names_are_not_values(s):
    assert titles(s, "city") == ["École Verte"] and titles(s, "note") == []
    assert [r["data"]["customer_id"] for r in s("search", q="city")["records"]] == ["C5"]
    did = s("datasets")["items"][0]["id"]
    assert s(f"datasets/{did}/rows", q="city")["total"] == 1
    assert s(f"datasets/{did}/rows", q="pune asha")["total"] == 2


def test_replaced_files_are_not_searched(s):
    s.dg.upload(s.ws, [("notes.txt", b"The warehouse in Nashik opens in May.")])
    assert len(s("search", q="nashik warehouse")["documents"]) == 1
    s.dg.upload(s.ws, [("customers.csv", CUSTOMERS.replace("Goa", "Kochi").encode()),
                       ("notes.txt", b"The warehouse in Surat opens in May.")])
    old, new = s("search", q="goa"), s("search", q="kochi")
    assert old["records"] == old["objects"] == [] and len(new["records"]) == len(new["objects"]) == 1
    assert s("search", q="nashik")["documents"] == [] and len(s("search", q="surat")["documents"]) == 1


def test_a_spelling_mistake_gets_a_suggestion(s):
    d = s("search", q="Ashe Tradres")
    assert d["objects"] == [] and d["did_you_mean"] == "asha traders"
    assert s("search", q="qqqqqqq")["did_you_mean"] is None and s("search", q="asha")["did_you_mean"] is None


def test_a_hidden_value_is_not_found_even_beside_a_visible_one(s):
    viewer = s.dg.new_user("v@example.com")
    s.dg.client.post(f"/api/dg/workspaces/{s.ws}/members", json={"email": "v@example.com", "role": "viewer"}, headers=H)
    tid = s("objects", q="c1")["items"][0]["type_id"]
    r = s.dg.client.put(f"/api/dg/workspaces/{s.ws}/ontology/types/{tid}/visibility",
                        json={"property": "city", "visible_to": "editor"}, headers=H)
    assert r.status_code == 200, r.text
    assert len(titles(s, "pune asha")) == 2 and titles(s, "pune asha", client=viewer) == []
    assert s("search", q="pune", client=viewer)["records"] == [] and len(titles(s, "asha", client=viewer)) == 3


def test_ask_picks_the_best_match(s):
    r = s.dg.client.post(f"/api/dg/workspaces/{s.ws}/ask", json={"question": "tell me about traders asha"}, headers=H)
    assert r.json()["answer"].startswith("Asha Traders (")

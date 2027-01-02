"""A question that needs a link which is not there says which one. All names and numbers are made up."""
from __future__ import annotations

import pytest

from .test_asked_numbers import H, Asker, table

CUSTOMERS = [("Asha Stores", "Pune"), ("Balaji Traders", "Surat"), ("Chetan Electricals", "Pune")]
SALES = [("2026-10-05", "Asha Stores", "S/1", 1180), ("2026-10-20", "Balaji Traders", "S/2", 3540), ("2026-11-02", "Chetan Electricals", "S/3", 590)]


@pytest.fixture
def apart(dg):
    ws = dg.workspace()
    dg.upload(ws, [table("Customers.csv", "Customer,City", CUSTOMERS), table("Sales Register.csv", "Date,Particulars,Vch No.,Gross Total", SALES)])
    return Asker(dg, ws)


@pytest.mark.parametrize("question, word", [("total sales by city", "city"), ("total sales by customer city", "city"), ("total sales in Pune", "city")])
def test_it_names_the_link_that_is_missing_and_works_once_it_is_made(apart, question, word):
    got = apart.ask(question)
    assert "worked_out" not in got and got["answer"].startswith(f"I cannot work this out yet: only customer records have “{word}”"), got["answer"]
    assert "3 of 3 values of “particulars”" in got["answer"]
    url = f"/api/dg/workspaces/{apart.ws}/ontology/links"
    s = next(s for s in apart.c.get(url + "/suggestions").json()["items"] if s["target"] == "Customer" and s["source"] == "Sale")
    r = apart.c.put(url, json={"name": s["name"], "source_type_id": s["source_type_id"], "target_type_id": s["target_type_id"], "property": s["property"]}, headers=H)
    assert r.status_code == 200, r.text
    got = apart.ask(question)["worked_out"]
    if "Pune" in question:
        assert got["value"] == 1770
    else:
        assert sorted((g["group"], g["value"]) for g in got["groups"]) == [("Pune", 1770), ("Surat", 3540)]


def test_a_word_that_nobody_has_is_still_not_understood(apart):
    for question in ("total sales by colour", "total sales in Jupiter"):
        assert apart.ask(question)["answer"].startswith("I did not work this out")


def test_values_that_are_not_there_say_nothing(dg):
    ws = dg.workspace()
    dg.upload(ws, [table("Customers.csv", "Customer,City", [("Om Mills", "Pune"), ("Sai Paper", "Surat")]), table("Sales Register.csv", "Date,Particulars,Vch No.,Gross Total", SALES)])
    assert Asker(dg, ws).ask("total sales by city")["answer"].startswith("I did not work this out")


def test_not_told_to_somebody_from_whom_something_is_hidden(apart):
    types = {t["name"]: t for t in apart.c.get(f"/api/dg/workspaces/{apart.ws}/ontology").json()["object_types"]}
    r = apart.c.put(f"/api/dg/workspaces/{apart.ws}/ontology/types/{types['Customer']['id']}/visibility", json={"property": "city", "visible_to": "owner"}, headers=H)
    assert r.status_code == 200, r.text
    viewer = apart.dg.new_user("viewer@example.com")
    apart.c.post(f"/api/dg/workspaces/{apart.ws}/members", json={"email": "viewer@example.com", "role": "viewer"}, headers=H)
    answer = apart.ask("total sales by city", viewer)["answer"]
    assert "customer" not in answer and "value" not in answer.split("because")[0], answer

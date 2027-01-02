"""Mobile numbers, bank accounts and PIN codes are codes made of digits, not numbers to add up."""
from __future__ import annotations

import io

import openpyxl
import pytest

from dragdata.datagram.profiling import is_code, normalize_value, profile_column

MOBILES = [9876500000 + i for i in range(6)]


class Empty:
    def __init__(self, dg):
        self.dg, self.c, self.ws = dg, dg.client, dg.workspace()

    def load(self, files):
        self.dg.upload(self.ws, files)

    def get(self, path):
        r = self.c.get(f"/api/dg/workspaces/{self.ws}/{path}")
        assert r.status_code == 200, r.text
        return r.json()


@pytest.fixture
def w(dg):
    return Empty(dg)


def csv(name, *lines):
    return [(name, ("\n".join(lines) + "\n").encode())]


def types(w):
    return {t["name"]: t for t in w.get("ontology")["object_types"]}


def records(w, name):
    return w.get(f"objects?type_id={types(w)[name]['id']}&limit=200")["items"]


def kinds(w, name):
    return {p["name"]: p["type"] for p in types(w)[name]["properties"]}


@pytest.mark.parametrize("column, values", [
    ("Mobile No", MOBILES), ("Phone", ["02226543210"[1:]] * 2), ("WhatsApp", [919876543210]), ("PIN Code", [411001, 560001]),
    ("Zip", ["94105"]), ("Postal code", [1010, 1020]), ("Bank Account No", [50100123456789]), ("Aadhaar", [234567890123]),
    ("Mobile", [9876543210.0, None, "9876543211"]), ("Mobile", MOBILES + ["12345"])])
def test_digits_under_such_a_name_are_a_code(column, values):
    assert is_code(column, values)
    p = profile_column(column, values)
    assert p["type"] == "text" and "mean" not in p and all(s.isdigit() for s in p["samples"])


@pytest.mark.parametrize("column, values", [
    ("Mobile", [125000, 98000]),  # the sales of mobiles
    ("Mobile", [12500000.5, 98000000]), ("Mobile", ["1,25,00,000"]), ("Mobile", [-987654321]),
    ("Mobile Sales", [125000000]), ("Phones sold", [12345678]), ("Bank account balance", [1234567890]), ("UPI amount", [123456789]),
    ("Pin", [1, 2, 3]), ("Posts", [12345]), ("Amount", [9876543210]), ("Invoice No", [12345678])])
def test_numbers_stay_numbers(column, values):
    assert not is_code(column, values)
    assert profile_column(column, values)["type"] in ("integer", "decimal")


def test_a_spreadsheet_holds_a_mobile_number_as_a_number():
    assert normalize_value(9876543210.0, "text", mark="code") == normalize_value(9876543210, "text", mark="code") == "9876543210"
    assert normalize_value(None, "text", mark="code") is None


def book(*rows):
    b = openpyxl.Workbook()
    for r in rows:
        b.active.append(r)
    b.active.title = "Customers"
    out = io.BytesIO()
    b.save(out)
    return out.getvalue()


def test_a_customer_keeps_the_mobile_number_as_it_is_written(w):
    w.load([("Customers.xlsx", book(["Customer ID", "Name", "Mobile No", "PIN Code", "Credit limit"],
                                    *[[f"C{i}", f"Shop {i}", m, 411001 + i, 1000 * i] for i, m in enumerate(MOBILES, 1)]))])
    found = kinds(w, "Customer")
    assert found["mobileNo"] == found["pinCode"] == "text" and found["creditLimit"] == "integer"
    one = next(r for r in records(w, "Customer") if r["properties"]["name"] == "Shop 1")
    assert one["properties"]["mobileNo"] == "9876500000" and one["properties"]["pinCode"] == "411002"


def test_a_type_that_held_them_as_numbers_goes_on(w, monkeypatch):
    """A workspace from before has the property as a number, and the next file does not mix the two."""
    from dragdata.datagram import profiling
    with monkeypatch.context() as before:
        before.setattr(profiling, "is_code", lambda *a: False)
        w.load(csv("customers.csv", "customer_id,name,mobile", "C1,Shop 1,9876500001", "C2,Shop 2,9876500002"))
    assert kinds(w, "Customer")["mobile"] == "integer"
    w.load(csv("customers_new.csv", "customer_id,name,mobile", "C2,Shop 2,9876500002", "C3,Shop 3,9876500003"))
    assert kinds(w, "Customer")["mobile"] == "integer"
    assert {r["properties"]["mobile"] for r in records(w, "Customer")} == {9876500001, 9876500002, 9876500003}


def test_a_party_is_linked_by_its_mobile_number_in_either_form(w):
    w.load([("Customers.xlsx", book(["Customer ID", "Name", "Mobile"], *[[f"C{i}", f"Shop {i}", m] for i, m in enumerate(MOBILES, 1)]))])
    w.load(csv("calls.csv", "call_id,mobile,minutes", *[f"K{i},{m},{i}" for i, m in enumerate(MOBILES, 1)]))
    found = w.get("ontology/links/suggestions")
    assert "mobile" in str(found)

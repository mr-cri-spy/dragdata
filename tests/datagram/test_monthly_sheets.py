"""Sheets that are for one month, such as salaries: the next month adds to them and does not replace them. All names are made up."""
from __future__ import annotations

import pytest

from dragdata.datagram.extract.tabular import extract_csv

from .test_actions import Client
from .test_office_exports import sheet

HEAD = "Sr,Emp Code,Employee Name,Designation,Basic,Net Pay"


def salaries(title, more=0):
    return f"Orbit Plastics,,,,,\n{title},,,,,\n{HEAD}\n1,E001,Ravi Kale,Operator,{15000 + more},{19000 + more}\n2,E002,Sana Shaikh,Accountant,24000,31000\n".encode()


@pytest.fixture
def w(dg):
    return Client(dg)


def ask(w, question):
    return w.call("POST", "ask", {"question": question})["answer"]


def kinds(w):
    return {t["name"]: t for t in w.get("ontology")["object_types"]}


@pytest.mark.parametrize("title, month", [
    ("Salary Sheet for the month of October 2026", "2026-10-01"), ("Month: Oct-26", "2026-10-01"), ("Attendance for Sept 2026", "2026-09-01"),
    ("For the month of May'26", "2026-05-01"), ("Ageing as on 31-Oct-2026", None), ("Sales from 1-Oct-26 to 31-Dec-26 for Pune", None),
    ("Published October 2026", None), ("Plan for 2026", None)])
def test_the_month_above_a_list(title, month):
    t = extract_csv(f"Orbit,,\n{title},,\nCode,Who,Pay\nE1,Ravi,5\nE2,Sana,6\n".encode(), "x.csv", 100).tables[0]
    assert [r.get("Month") for r in t.rows] == [month] * 2 and ("Month" in t.columns) == bool(month)
    assert [n for n in t.notes if "month that is written above" in n] == (["Each row has the month that is written above the list, " + f"{month[5:7]}/2026"] if month else [])


def test_rows_with_a_date_of_their_own_need_no_month():
    title = [["Register for the month of October 2026"]]
    assert "Month" not in sheet(*title, ["Date", "Bill", "Amount"], ["1/10/2026", "B1", 5], ["2/10/2026", "B2", 6]).columns
    assert sheet(*title, ["Emp", "Date of joining", "Pay"], ["E1", "1/6/2021", 5], ["E2", "2/6/2021", 6]).columns[0] == "Month"


@pytest.mark.parametrize("together", [True, False])
def test_the_next_month_adds_to_the_first(w, together):
    files = [("Salary Oct.csv", salaries("Salary Sheet for the month of October 2026")), ("Salary Nov.csv", salaries("Salary Sheet for the month of November 2026", 500))]
    for some in [files] if together else [[f] for f in files]:
        w.dg.upload(w.ws, some)
    t = kinds(w)
    assert t["Salary"]["key_property"] is None and {"month", "netPay"} <= {p["name"] for p in t["Salary"]["properties"]}
    assert ask(w, "total net pay").startswith("100,500, from 4 salary record(s)")
    assert "2026-10: 50,000; 2026-11: 50,500" in ask(w, "total net pay by month")
    assert ask(w, "total net pay in October 2026").startswith("50,000")
    assert "Sana Shaikh: 62,000; Ravi Kale: 38,500" in ask(w, "total net pay by employee")
    assert not [r for r in w.get("reviews")["items"] if r["kind"] == "conflict"]


def test_a_month_column_of_its_own_does_the_same(w):
    for m in ("2026-10", "2026-11"):
        w.dg.upload(w.ws, [(f"Salary {m}.csv", f"Month,Emp Code,Net Pay\n{m}-01,E1,100\n{m}-01,E2,200\n".encode())])
    assert ask(w, "total net pay").startswith("600, from 4 salary record(s)")


def test_a_list_of_the_employees_themselves_keeps_its_key(w):
    w.dg.upload(w.ws, [("Employees.csv", b"Employees for the month of October 2026,,\nEmployee Id,Name,Age\nE1,Ravi Kale,30\nE2,Sana Shaikh,40\n")])
    assert kinds(w)["Employee"]["key_property"] == "employeeId"


def test_only_what_is_said_of_a_record_without_its_own_file_is_known(w):
    """The sheet names the employee, so a total by name works. Their city is not known, and that is not the same as empty."""
    w.dg.upload(w.ws, [("Salary Oct.csv", salaries("Salary Sheet for the month of October 2026"))])
    w.dg.upload(w.ws, [("Employees.csv", b"Emp Code,Employee Name,City\nE009,Tom Dias,Goa\n")])
    assert "Ravi Kale: 19,000" in ask(w, "total net pay by employee")
    assert "without one" in ask(w, "total net pay by employee city")


@pytest.mark.parametrize("first", [True, False])
def test_the_name_of_an_employee_is_one_property_in_both_files(w, first):
    files = [("Employees.csv", b"Emp Code,Employee Name,City\nE001,Ravi Kale,Goa\nE002,Sana Shaikh,Pune\n"),
             ("Salary Oct.csv", salaries("Salary Sheet for the month of October 2026"))]
    for f in files if first else files[::-1]:
        w.dg.upload(w.ws, [f])
    assert len({p["name"] for p in kinds(w)["Employee"]["properties"]} & {"name", "employeeName"}) == 1
    assert "Goa: 19,000" in ask(w, "total net pay by employee city")
    assert "Ravi Kale: 19,000" in ask(w, "total net pay by employee")


OCT = "Salary Sheet for the month of October 2026"


def twice(w):
    return [q["message"] for d in w.get("datasets")["items"] for q in w.get(f"datasets/{d['id']}")["dataset"]["quality"] if q["code"] == "SAME_MONTH_TWICE"]


def test_a_corrected_sheet_under_another_name_is_told(w):
    w.dg.upload(w.ws, [("Salary Oct.csv", salaries(OCT))])
    w.dg.upload(w.ws, [("Salary Oct final.csv", salaries(OCT, 500))])
    assert ask(w, "total net pay").startswith("69,500") and len(twice(w)) == 1 and "has 1 of these row(s) for the same month" in twice(w)[0]
    w.call("DELETE", f"files/{next(f['id'] for f in w.get('files')['items'] if f['filename'] == 'Salary Oct.csv')}")
    assert ask(w, "total net pay").startswith("50,500") and not twice(w)


@pytest.mark.parametrize("second", [salaries("Salary Sheet for the month of November 2026", 500), salaries(OCT),
                                    salaries(OCT, 500).replace(b"E00", b"P00").replace(b"Ravi Kale", b"Tom Dias").replace(b"Sana Shaikh", b"Uma Rao")])
def test_another_month_the_same_sheet_and_another_branch_are_no_correction(w, second):
    w.dg.upload(w.ws, [("Salary Oct.csv", salaries(OCT))])
    w.dg.upload(w.ws, [("Salary.csv", second + b"\n")])
    assert not twice(w)


def test_a_new_version_under_the_same_name_is_no_second_sheet(w):
    for more in (0, 500):
        w.dg.upload(w.ws, [("Salary Oct.csv", salaries(OCT, more))])
    assert ask(w, "total net pay").startswith("50,500") and not twice(w)


def test_a_corrected_sheet_with_a_column_for_each_month(w):
    for name, may in (("Sales.csv", 5), ("Sales corrected.csv", 6)):
        w.dg.upload(w.ws, [(name, f"Customer,Apr-26,May-26,Jun-26\nAsha,1,2,3\nBala,4,{may},6\n".encode())])
    assert len(twice(w)) == 1 and "has 1 of these" in twice(w)[0]


@pytest.mark.parametrize("serial", ["", "Sr No,"])
def test_people_known_only_by_a_number_are_told_too(w, serial):
    for name, rows in (("Pay.csv", [("7,", 101, 500), ("8,", 102, 600)]), ("Pay final.csv", [("1,", 101, 550), ("2,", 102, 600)])):
        said = "".join(f"2026-10-01,{n if serial else ''}{code},{pay}\n" for n, code, pay in rows)
        w.dg.upload(w.ws, [(name, f"Month,{serial}Emp Code,Net Pay\n{said}".encode())])
    assert len(twice(w)) == 1 and "has 1 of these" in twice(w)[0]


@pytest.mark.parametrize("head, first, second, told", [
    ("Month,Year", "10,2026", "11,2026", 0), ("Month,Year", "10,2026", "10,2027", 0), ("Month,Year", "10,2026", "10,2026", 1),
    ("Month,Financial Year", "10,2026", "10,2027", 0)])
def test_a_month_and_a_year_as_numbers_are_kept_apart(w, head, first, second, told):
    for name, when, pay in (("Pay.csv", first, 500), ("Pay final.csv", second, 550)):
        w.dg.upload(w.ws, [(name, f"{head},Employee,City,Net Pay\n{when},Ravi Kale,Goa,{pay}\n{when},Sana Shaikh,Pune,600\n".encode())])
    assert len(twice(w)) == told


def test_a_replaced_correction_keeps_no_warning(w):
    w.dg.upload(w.ws, [("Salary Oct.csv", salaries(OCT))])
    w.dg.upload(w.ws, [("Salary Oct final.csv", salaries(OCT, 500))])
    assert len(twice(w)) == 1
    w.dg.upload(w.ws, [("Salary Oct final.csv", salaries(OCT) + b"\n")])
    assert ask(w, "total net pay").startswith("50,000") and not twice(w)

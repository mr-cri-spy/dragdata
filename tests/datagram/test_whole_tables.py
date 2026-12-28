"""A step in code over whole tables: what it can say, where its rows come from, and what it may not do."""
from __future__ import annotations

from pathlib import Path

import pytest

from dragdata.datagram import combine as X
from dragdata.datagram import small_python as SP

from .test_combine import CUS, REC, WITH_CUSTOMER, Work, hide, viewer

SETTLE = '''def settle(invoices: rows, receipts: rows) -> rows:
    """Pays each invoice from its receipts."""
    of = {}
    for r in receipts:
        if of.get(r.invoice) is None:
            of[r.invoice] = []
        of[r.invoice].append(r)
    out = []
    for i in invoices:
        mine = of.get(i.invoice_id, [])
        paid = sum([r.paid for r in mine])
        out.append(new_row(i, mine, {"Paid in full": paid >= i.amount}, invoice_id=i.invoice_id, open=i.amount - paid))
    return out
'''


def code(text, *tables):
    return {"op": "code", "code": text, "tables": list(tables)}


@pytest.fixture
def w(dg):
    dg.rt.worker.stop()
    return Work(dg)


def test_it_reads_whole_tables_and_each_row_leads_to_its_source_rows(w):
    seen = w.look(code(SETTLE, REC))
    assert [c["name"] for c in seen["columns"]] == ["Paid in full", "invoice_id", "open"]
    assert [c["kind"] for c in seen["columns"]] == ["yes or no", "text", "number"]
    assert seen["rows"] == [["yes", "I1", "0"], ["no", "I2", "250.5"], ["yes", "I3", "0"], ["no", "I4", "40"]]
    assert seen["steps"][0]["made"] == 4 and seen["steps"][0]["unused"] == 0
    sid = w.make(code(SETTLE, REC), name="Settled")
    assert w.last(sid)["status"] == "loaded"
    _, rows = w.table("Settled")
    first = next(r for r in rows if r["data"]["invoice_id"] == "I1")
    found = w.call("GET", f"records/{first['id']}/origins")
    assert sorted((i["file"], i["row_number"]) for i in found["items"]) == [("invoices.csv", 1), ("receipts.csv", 1), ("receipts.csv", 2)]


def test_it_goes_on_with_the_rows_of_the_step_before_and_hands_on_its_own(w):
    text = '''def share(sales: rows) -> rows:
    total = sum([s.amount for s in sales])
    return [copy_row(s, share=round(s.amount / total, 3)) for s in sales if s.region]
'''
    seen = w.look(WITH_CUSTOMER, code(text), {"op": "keep", "formula": "share > 0.2"})
    assert [c["name"] for c in seen["columns"]] == ["invoice_id", "customer_id", "amount", "due", "region", "share"]
    assert [(r[0], r[-1]) for r in seen["rows"]] == [("I1", "0.629")]
    assert seen["steps"][1]["unused"] == 1


def test_a_copied_column_can_get_a_new_value(w):
    seen = w.look(code('''def halve(i: rows) -> rows:
    out = []
    for x in i:
        if x.amount > 260:
            out.append(copy_row(x, amount=x.amount / 2))
        else:
            out.append(copy_row(x))
    return out
'''), {"op": "calculate", "column": "more", "formula": "amount + 1"})
    assert [(float(r[2]), float(r[-1])) for r in seen["rows"]] == [(500, 501), (250.5, 251.5), (150, 151), (40, 41)]


def test_what_it_only_passes_on_is_no_second_source(w):
    w.make(code("""def pay(invoices: rows, receipts: rows) -> rows:
    return [new_row(i, r, invoice_id=i.invoice_id, amount=i.amount, due=i.due.month, received=r.paid) for i, r in zip(invoices[:3], receipts)]
""", REC), name="Invoice view")
    i1 = next(o for o in w.objects("Invoice") if o["key"] == "i1")
    chains = w.call("GET", f"objects/{i1['id']}/lineage")["chains"]
    found = {(c["property"], c["file"]["filename"]) for c in chains}
    assert ("amount", "invoices.csv") in found and ("amount", "Invoice view.csv") not in found and ("received", "Invoice view.csv") in found
    assert ("due", "Invoice view.csv") in found  # it is no longer the same value


@pytest.mark.parametrize("text, why", [
    ("def f(a: rows) -> rows:\n    return [new_row(x, y=x.nothing) for x in a]", "Line 2: No table has a column 'nothing'"),
    ("def f(a: rows) -> rows:\n    return [new_row(x, {'': 1}) for x in a]", "'' cannot be the name of a column"),
    ("def f(a: rows, b: rows) -> rows:\n    return []", "f takes 2 tables, and the step has 1"),
    ("def f(a: number) -> number:\n    return a", "A step works on whole tables"),
    ("def f(a: rows, n: number) -> rows:\n    return []", "takes rows and gives rows"),
    ("def f(a: rows) -> rows:\n    return a", "made with new_row(...) or copy_row(...)"),
    ("def f(a: rows) -> rows:\n    return 5", "It gave a number"),
    ("def f(a: rows) -> rows:\n    return [new_row(y=1)]", "Name the rows it is made from first"),
    ("def f(a: rows) -> rows:\n    return [new_row([], y=1)]", "It says no row that this one is made from"),
    ("def f(a: rows) -> rows:\n    return [new_row(x) for x in a]", "The row has no columns"),
    ("def f(a: rows) -> rows:\n    n = 'amount'\n    return [new_row(x, y=x[n]) for x in a]", "Line 3: Write the name of the column itself"),
    ("def f(a: rows) -> rows:\n    n = 'amount'\n    return [new_row(x, {n: 1}) for x in a]", "Write the names of the columns themselves"),
    ("def f(a: rows) -> rows:\n    return [new_row(x, y=today()) for x in a]", "would make old rows out of date"),
    ("def f(a: rows) -> rows:\n    return [new_row(x, y=x) for x in a]", "y gets a row"),
    ("def f(a: rows) -> rows:\n    a[0].amount = 5\n    return []", "A row stays as it is"),
    ("def f(a: rows) -> rows:\n    a[0]['amount'] = 5\n    return []", "A row stays as it is"),
    ("def f(a: rows) -> rows:\n    return [new_row(new_row(x, y=1), y=1) for x in a]", "not from one that was just made"),
    ("def f(a: rows) -> rows:\n    return [new_row(x, y=1, Y=2) for x in a]", "same name"),
    ("def f(a: rows) -> rows:\n    return [new_row(x, y=x.amount if x.amount > 260 else 'low') for x in a]", "y holds a number in one row and a text in another"),
    ("def f(a: rows) -> rows:\n    t = {}\n    return [new_row(x, y=t[x.customer_id]) for x in a]", "Line 3: There is no such value in it"),
    ("def f(a: rows) -> rows:\n    while True:\n        pass\n    return a", "takes more than 10,000,000 steps"),
    ("def f(a: rows) -> rows:\n    return a[0].gone", "No table has a column 'gone'"),
])
def test_what_it_refuses(w, text, why):
    detail = w.look(code(text), expect=422)["detail"]
    assert detail.startswith("Step 1: ") and why in detail, detail


def test_long_texts_and_lists_are_paid_for(w):
    for line in ("x = x + x if len(x) < 2000 else x[1:]\n        kept.append(x + 'a')", "x = list_ + list_\n        kept.append(x)"):
        text = f"def f(a: rows) -> rows:\n    x = 'ab'\n    list_ = range(60000)\n    kept = []\n    for i in range(150000):\n        {line}\n    return []"
        assert "takes more than" in w.look(code(text), expect=422)["detail"]


def test_a_copy_is_of_the_first_table(w):
    assert "copies a row of a, the first table" in w.look(code("def f(a: rows, b: rows) -> rows:\n    return [copy_row(x) for x in b]", REC), expect=422)["detail"]


def test_it_calls_the_functions_of_the_workspace_and_follows_them(w):
    fn = lambda rate: {"code": f"def fee(n: number) -> number:\n    return n * {rate}", "examples": [{"given": [0], "gives": 0}]}  # noqa: E731
    w.call("PUT", "functions", {**fn(2), "replaces": 0})
    step = code("def f(a: rows) -> rows:\n    return [new_row(x, invoice=x.invoice_id, fee=fee(x.amount)) for x in a]")
    w.make(step, name="Fees", every="change")
    assert "2000" in {str(r["data"]["fee"]) for r in w.table("Fees")[1]}
    assert w.call("GET", "functions")["items"][0]["used_by"] == ["Fees (steps)"]
    w.call("DELETE", "functions/fee?version=1", expect=409)
    w.call("PUT", "functions", {**fn(3), "replaces": 1})
    assert w.run() == 1
    assert "3000" in {str(r["data"]["fee"]) for r in w.table("Fees")[1]}
    dated = {"code": "def fee(n: number) -> number:\n    return n + today().day", "examples": [{"given": [0], "gives": 1, "today": "2026-01-01"}], "replaces": 2}
    assert "cannot use today()" in w.call("PUT", "functions", dated, expect=409)["detail"]


def test_it_is_no_function_of_the_workspace(w):
    text = "def f(a: rows) -> rows:\n    return [copy_row(x) for x in a]"
    assert "step of a combined table" in w.call("PUT", "functions", {"code": text, "examples": [], "replaces": 0}, expect=422)["detail"]


def test_it_is_made_again_when_its_other_table_changes(w):
    sid = w.make(code(SETTLE, REC), name="Settled", every="change")
    w.dg.upload(w.ws, [("receipts.csv", b"receipt_id,invoice,paid\nR1,I1,600\nR2,I1,400\nR3,I3,300\nR4,I4,40\n")])
    assert w.run() == 1 and w.last(sid)["status"] == "loaded"
    assert next(r for r in w.table("Settled")[1] if r["data"]["invoice_id"] == "I4")["data"]["Paid in full"] == "yes"
    loop = {"table": {"file": "Settled.csv"}, "steps": [code("def f(a: rows, b: rows) -> rows:\n    return []", {"file": "Other.csv"})]}
    assert "need its own result" in w.call("POST", "combined", {"name": "Other", "config": loop}, expect=422)["detail"]


def test_what_it_reads_that_is_hidden_covers_all_it_makes(w):
    hide(w, "Receipt", "paid")
    assert w.look(code(SETTLE, REC))["hidden"] == ["Paid in full", "invoice_id", "open"]
    # A column that the code does not name cannot be in what it makes.
    assert w.look(code("def f(a: rows, b: rows) -> rows:\n    return [new_row(x, invoice=x.invoice) for x in b]", REC))["hidden"] == []
    hide(w, "Invoice", "due")
    assert w.look(code("def f(a: rows) -> rows:\n    return [copy_row(x, n=1) for x in a]"))["hidden"] == ["due"]


def test_a_column_that_only_some_rows_change_stays_covered(w):
    hide(w, "Invoice", "amount")
    some = code("""def f(a: rows) -> rows:
    return [copy_row(a[0], amount=0)] + [copy_row(x) for x in a[1:]]
""")
    on = code("def g(a: rows) -> rows:\n    return [new_row(x, id=x.invoice_id, carried=x.amount) for x in a]")
    assert w.look(some)["hidden"] == ["amount"] and "carried" in w.look(some, on)["hidden"]
    every = code("def f(a: rows) -> rows:\n    return [copy_row(x, amount=0) for x in a]")
    assert w.look(every)["hidden"] == [], "nothing of it is left"


@pytest.mark.parametrize("made", ["copy_row(a[0], a[1], amount=a[1].amount)", "new_row(a[1], invoice_id='I1', amount=a[1].amount)",
                                  "new_row(a[1], invoice_id='I1', amount=a[1].amount, before=a[1].invoice_id)",
                                  "new_row(a[0], a[1], invoice_id=a[0].invoice_id, amount=a[1].amount)"])
def test_a_value_of_another_record_is_a_new_one(w, made):
    w.make(code(f"def move(a: rows) -> rows:\n    return [{made}]"), name="Invoice moves")
    i1 = next(o for o in w.objects("Invoice") if o["key"] == "i1")
    found = {(c["property"], c["file"]["filename"]) for c in w.call("GET", f"objects/{i1['id']}/lineage")["chains"]}
    assert ("amount", "Invoice moves.csv") in found


def test_the_row_limit_holds(w):
    assert "more than" in w.look(code("def f(a: rows) -> rows:\n    out = []\n    for n in range(50001):\n        out.append(new_row(a[0], n=n))\n    return out"), expect=422)["detail"]


def test_a_blank_key_and_a_number_stay_what_they_are(w):
    seen = w.look(code("def f(a: rows) -> rows:\n    return [new_row(x, a=key(x.customer_id), b=key(x.amount), c=key(None) is None) for x in a[1:2]]"))
    assert seen["rows"] == [["c1", "250.5", "yes"]]


def test_names_as_code_writes_them():
    kinds = {c: X.C.Kind() for c in ("Invoice number", "a-b", "A b", "year")}
    t = X._Table("t", list(kinds), kinds)
    row = SP.Row(t, {"Invoice number": "I1", "a-b": "1", "A b": "2", "year": "2026"})
    assert t.read(row, "invoice_number") == t.read(row, "Invoice number") == "I1" and t.read(row, "A b") == "2"
    with pytest.raises(SP.CodeError):  # two columns could be meant
        t.read(row, "a_b")


def test_only_an_owner_runs_it(w):
    w.call("POST", "combined/preview", {"table": CUS, "steps": [code("def f(a: rows) -> rows:\n    return []")]}, 403, viewer(w))


def test_the_example_in_the_guide_works(w):
    guide = (Path(__file__).parents[2] / "docs" / "DATAGRAM_COMBINED_TABLES.md").read_text()
    text = guide.split("```python\n")[1].split("```")[0]
    w.dg.upload(w.ws, [("payments.csv", b"payment_id,customer_id,amount\nP1,C1,700\nP2,C1,400\nP3,C2,10\n")])
    seen = w.look(code(text, {"file": "payments.csv"}))
    assert [(r[0], r[-2], r[-1]) for r in seen["rows"]] == [("I1", "1000", "0"), ("I2", "100", "150.5"), ("I3", "10", "290"), ("I4", "0", "40")]

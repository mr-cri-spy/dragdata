"""A long list that a program reads page by page, as it was when the first page was asked for."""
from __future__ import annotations

from datetime import timedelta

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T
from dragdata.datagram import fixed_lists as FL

from . import test_library as lib_tests
from .test_agent_access import _token
from .test_combine import hide
from .test_library import _api, _compiles, _file, _invoices, _python, _set
from .test_library_java import _compile, _run

w, address = lib_tests.w, lib_tests.address
LARGEST = {"sort": "amount", "descending": True}


def _kept(w) -> tuple[int, int]:
    with w.dg.rt.engine.connect() as conn:
        return tuple(conn.execute(sa.select(sa.func.count()).select_from(t)).scalar() for t in (T.fixed_lists, T.fixed_pages))


def _page(w, token, after=None, status=200, size=1, **more):
    return _api(w, token, "objects", _invoices(w, fixed=True, size=size, **{**LARGEST, **more}, **({"after": after} if after else {})), status).json()


def _amounts(got):
    return [str(o["values"]["amount"]) for o in got["objects"]]


def test_the_pages_are_as_the_list_was_at_first(w):
    token = _token(w)["token"]
    first = _page(w, token)
    assert _amounts(first) == ["400"] and first["as_of"]
    _set(w, "I1", amount="999")  # it would now come first, and so never be seen
    _set(w, "I3", state="gone")
    got, after = [], first["next"]
    while after:
        page = _page(w, token, after, size=3)  # the size is what it was at first
        got.append((*_amounts(page), page["objects"][0]["values"]["state"], page["as_of"] == first["as_of"]))
        after = page["next"]
    assert got == [("300", "open", True), ("200", "open", True), ("100", "open", True)]
    assert _amounts(_page(w, token)) == ["999"] and _kept(w) == (2, 6)
    assert _page(w, token, size=100)["next"] is None and _kept(w) == (2, 6)  # one page is not kept
    assert _page(w, token, ids=[])["objects"] == []
    unsorted = _api(w, token, "objects", _invoices(w, fixed=True, size=2)).json()
    assert [o["id"] for o in unsorted["objects"]] == sorted(w.ids[k] for k in ("I1", "I2", "I3", "I4"))[:2]


def test_only_who_asked_goes_on_and_with_the_same_question(w):
    token, other = _token(w)["token"], _token(w, name="another")["token"]
    after = _page(w, token)["next"]
    _page(w, other, after, 410)
    _page(w, token, after, 422, descending=False)
    _page(w, token, after, 422, columns=["amount"])
    for odd in ("fx_none.1", after.split(".")[0], after.split(".")[0] + ".99", after.split(".")[0] + ".-1", "1"):
        _page(w, token, odd, 410)
    _page(w, token, after)


def test_what_was_closed_meanwhile_is_not_handed_out(w):
    token = _token(w)["token"]
    after = _page(w, token)["next"]
    hide(w, "Invoice", "state")
    assert "changed since the first page" in _page(w, token, after, 409)["detail"]
    assert "state" not in _page(w, token)["objects"][0]["values"]


def test_a_list_is_gone_after_some_minutes(w, monkeypatch):
    token = _token(w)["token"]
    after = _page(w, token)["next"]
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.fixed_lists.update().values(created_at=T.now() - timedelta(minutes=FL.MINUTES)))
    assert "Start again" in _page(w, token, after, 410)["detail"] and _kept(w) == (1, 3)
    FL.clear_away(w.dg.rt.engine)
    assert _kept(w) == (0, 0)
    monkeypatch.setattr(FL, "LISTS", 2)
    first, second, third = (_page(w, token)["next"] for _ in range(3))
    assert _kept(w) == (2, 6)
    _page(w, token, first, 410)
    assert _amounts(_page(w, token, second)) == _amounts(_page(w, token, third)) == ["300"]


def test_a_list_that_is_too_long_says_so(w, monkeypatch):
    monkeypatch.setattr(FL, "MOST", 3)
    token = _token(w)["token"]
    assert "more than 3 records" in _page(w, token, status=422)["detail"] and _kept(w) == (0, 0)
    assert _page(w, token, ids=[w.ids["I1"], w.ids["I2"]])["next"]


def test_the_python_library_reads_a_fixed_list(w, tmp_path, address, monkeypatch):
    lib, dg = _python(w, tmp_path, address)
    p = lib.Invoice.props
    largest = dg.objects(lib.Invoice).order_by(p.amount, descending=True).fixed()
    found, after = largest.page(1)
    _set(w, "I1", amount="999")
    while after:
        more, after = largest.page(1, after)
        found += more
    assert [int(i.amount) for i in found] == [400, 300, 200, 100] and [int(i.amount) for i in largest] == [999, 400, 300, 200]
    kept = _kept(w)
    assert largest.take(2)[0].amount == 999 and largest.first().amount == 999 and _kept(w) == kept  # nothing is kept for a few


def test_the_other_libraries_read_a_fixed_list(w, tmp_path, address):
    (tmp_path / "datagram_client.ts").write_text(_file(w, "typescript"))
    (tmp_path / "app.ts").write_text("""import { DataGram, Invoice } from "./datagram_client.ts";
export async function all(dg: DataGram): Promise<number> {
  let n = 0;
  for await (const i of dg.objects(Invoice).orderBy(Invoice.props.amount, true).fixed()) n += Number(i.amount);
  return n + (await dg.objects(Invoice).fixed().take(2000)).length;
}
""")
    _compiles(tmp_path)
    assert _compile(tmp_path, _file(w, "java"), App="""import datagram.DataGramClient.*;

public class App {
  public static void main(String[] args) {
    DataGram dg = new DataGram();
    Records<Invoice> largest = dg.objects(Invoice.kind).orderByDescending(Invoice.props.amount).fixed();
    StringBuilder out = new StringBuilder();
    for (String after = null; ; ) {
      Page<Invoice> page = largest.page(1, after);
      out.append(page.records().get(0).amount()).append(' ');
      if ((after = page.next()) == null) break;
    }
    System.out.println("out = " + out + largest.take(2).size() + " " + largest.take(2000).size());
  }
}
""") == ""
    assert _run(tmp_path, DATAGRAM_TOKEN=_token(w)["token"], DATAGRAM_URL=address) == {"out": "400 300 200 100 2 4"}
    assert _kept(w) == (1, 3)


@pytest.mark.parametrize("among", [False, True])
def test_a_fixed_list_after_a_step_and_of_a_joined_set(w, among):
    token = _token(w)["token"]
    invoice = w.types["Invoice"]["id"]
    link = next(x["id"] for t in _api(w, token, "ontology").json()["types"] if t["name"] == "Customer" for x in t["links"] if x["type_id"] == invoice)
    q = {"steps": [{"object_type_id": w.type_id}, {"object_type_id": invoice, "link": link}], "fixed": True, "size": 1}
    if among:
        q["among"] = {"op": "union", "sets": [{"steps": [{"object_type_id": w.type_id}]}] * 2}
    got, after = [], None
    while True:
        page = _api(w, token, "objects", {**q, **({"after": after} if after else {})}).json()
        got += [o["id"] for o in page["objects"]]
        if (after := page["next"]) is None:
            break
    assert got == sorted(got) and len(got) == 4

"""The library in Java, compiled as strictly as the compiler can and used by a program over a real port."""
from __future__ import annotations

import http.server
import json
import os
import re
import shutil
import subprocess
import threading

import pytest

from dragdata.datagram import library

from . import test_attached as attached_to
from . import test_library as lib_tests
from .test_agent_access import _token
from .test_asking import LATE
from .test_by_function import OWES, _code
from .test_library import NASTY, _file, _set

w, address, address_of = lib_tests.w, lib_tests.address, lib_tests.address.__wrapped__
ENV = {"PATH": os.environ["PATH"], "LC_ALL": "C.UTF-8", **({"JAVA_HOME": os.environ["JAVA_HOME"]} if "JAVA_HOME" in os.environ else {})}


def _compile(folder, text, **programs):
    """What the compiler says about the library and the programs that use it, with every warning turned on."""
    if not shutil.which("javac"):
        assert not os.environ.get("DATAGRAM_TEST_JAVA"), "The Java compiler is missing"
        pytest.skip("The Java compiler is not here")
    assert text.isascii()
    files = {"DataGramClient": text, **programs}
    for name, body in files.items():
        (folder / f"{name}.java").write_text(body, encoding="utf-8")
    r = subprocess.run(["javac", "--release", "17", "-Xlint:all", "-Werror", "-Xmaxerrs", "1000", "-d", "out", *(f"{n}.java" for n in files)],
                       cwd=folder, capture_output=True, text=True, timeout=300, env=ENV)
    return "" if r.returncode == 0 else r.stdout + r.stderr


def _run(folder, name="App", **env):
    r = subprocess.run(["java", "-cp", "out", name], cwd=folder, capture_output=True, text=True, timeout=120, env={**ENV, **env})
    assert r.returncode == 0, r.stderr
    return dict(line.split(" = ", 1) for line in r.stdout.splitlines())


HEAD = '''import datagram.DataGramClient.*;
import java.math.BigDecimal;
import java.time.*;
import java.util.*;
import static datagram.DataGramClient.Invoice.props;

public class App {
  static void say(String name, Object value) { System.out.println(name + " = " + value); }
'''
APP = HEAD + '''
  public static void main(String[] args) throws Exception {
    DataGram dg = new DataGram();
    Records<Invoice> all = dg.objects(Invoice.kind);
    Records<Invoice> open = all.where(props.state.eq("open"));
    List<String> seen = new ArrayList<>();
    for (Invoice i : open.where(props.amount.gt(100)).orderByDescending(props.amount)) {
      Long amount = i.amount();
      LocalDate due = i.due();
      seen.add(amount + " " + due);
    }
    say("seen", seen);
    say("open", open.count() + " " + open.sum(props.amount) + " " + all.avg(props.amount) + " " + all.percentile(props.amount, 50) + " " + all.max(props.amount));
    say("dates", all.min(props.due) + " " + all.different(props.state) + " " + all.where(props.due.lt(new Days(0))).count() + " " + all.where(props.due.lt(LocalDate.of(2026, 4, 1))).count());
    say("empty", all.where(props.due.isEmpty()).count() + " " + all.where(props.state.oneOf(List.of("held", "lost"))).count() + " " + all.where(props.state.eq("lost")).sum(props.amount));
    say("exact", all.where(props.amount.eq(new BigDecimal("100.00")), props.amount.lt(100.5), props.amount.gte(1e2)).count());
    say("none", all.get("none").isPresent() + " " + all.get("I3").get().due());
    Invoice few = all.select(props.state).first().get();
    say("few", few.state() != null);
    try { few.amount(); } catch (NoSuchElementException e) { say("not asked", e.getMessage()); }
    Records<Invoice> large = all.where(props.amount.gte(200));
    say("joined", open.intersect(large).count() + " " + open.subtract(large).count() + " " + open.union(large).union(large).union(open).count() + " " + open.union(large).where(props.state.eq("held")).count());
    Customer c1 = dg.objects(Customer.kind).get("C1").orElseThrow();
    say("same", dg.objects(Customer.kind).withId(c1.objectId()).get().equals(c1) + " " + c1);
    Link<Invoice> theirs = LINK;
    say("linked", c1.linked(theirs).count() + " " + c1.linked(theirs).withId(c1.objectId()).isPresent() + " " + dg.objects(Customer.kind).where(theirs.count().gte(2)).count());
    say("back", all.where(props.state.eq("held")).to(BACK).to(theirs).sum(props.amount));
    List<String> groups = new ArrayList<>();
    for (Group<BigDecimal> g : all.split(props.state).groupsSum(props.amount)) groups.add(g.name() + " " + g.value() + " " + g.records());
    say("groups", groups);
    say("months", all.split(props.due, Every.MONTH).groupsCount().groups().size() + " " + all.splitBands(props.amount, List.of(0, new BigDecimal("250"))).groupsCount().groups().size());
    try { all.split(props.state).count(); } catch (DataGramException e) { say("split", e.getMessage()); }
    say("owes", dg.functions.owes(c1));
    List<Long> late = dg.functions.late(c1, LocalDate.of(2026, 6, 1)).stream().map(Invoice::amount).toList();
    say("late", late);
    Metric m = dg.metrics.invoiced();
    say("metric", m.value() + " " + m.records() + " " + m.groups().groups().size());
    var ask = dg.actions.raiseLimit(c1).limit(new BigDecimal("9000.50")).reason("growth").key("limit-2026-12");
    say("check", ask.check("Pays on time for a year").status());
    Run run = ask.ask("Pays on time for a year");
    say("run", run.status() + " " + dg.run(run.id()).status() + " " + ask.ask("Pays on time for a year").equals(run));
    try { dg.actions.raiseLimit(c1).limit(20000).reason("growth").ask("Pays on time for a year"); }
    catch (DataGramException e) { say("refused", e.status() + " " + e.getMessage()); }
    say("changed", dg.changed());
    int n = 0;
    for (Change<Invoice> c : all.select(props.state).watch()) {
      say("change " + n, c.records().size() + " " + c.added().size() + " " + c.changed().size() + " " + c.gone().size());
      if (n++ == 1) break;
      java.net.URI.create(System.getenv("NUDGE")).toURL().openStream().close();
    }
    var none = dg.objects(Customer.kind, List.of());
    int lists = 0;
    for (News n1 : dg.watch(all, none)) {
      n1.about(all).ifPresent(c -> say("news of all", c.added().size()));
      n1.about(none).ifPresent(c -> say("news of none", c.added().size()));
      if (++lists == 2) break;
    }
    var first = new java.util.concurrent.CountDownLatch(1);
    Thread waits = new Thread(() -> {
      int times = 0;
      for (Change<Invoice> c : all.watch(Duration.ofSeconds(60))) { times += c.records().size(); first.countDown(); }
      say("interrupted", times);
    });
    waits.start();
    say("first news", first.await(60, java.util.concurrent.TimeUnit.SECONDS));
    waits.interrupt();
    waits.join(5000);
    DataGram wrong = new DataGram("dgat_wrong", System.getenv("DATAGRAM_URL"));
    try { for (Change<Invoice> c : wrong.objects(Invoice.kind).watch(Duration.ofSeconds(2))) say("news", c); }
    catch (DataGramException e) { say("ended", e.status()); }
  }
}
'''


@pytest.fixture
def java(w):
    _code(w, OWES)
    _code(w, LATE)
    w.call("PUT", "action-types", w.definition(checks=w.definition()["checks"][1:]))
    w.call("PUT", "measures", {"kind": "metric", "name": "invoiced", "title": "Invoiced", "object_type_id": w.types["Invoice"]["id"],
                               "aggregate": "sum", "property": "amount", "group_by": "state"})
    return _file(w, "java")


def test_java_reads_and_asks_the_same(w, java, tmp_path, address):
    @w.dg.app.get("/nudge")
    def nudge():
        _set(w, "I1", state="held")
    w.dg.app.router.routes.insert(0, w.dg.app.router.routes.pop())  # before the pages of the app
    found = dict(re.findall(r"public final Link<(Invoice|Customer)> (\w+) = ", java))
    app = APP.replace("LINK", f"Customer.links.{found['Invoice']}").replace("BACK", f"Invoice.links.{found['Customer']}")
    assert _compile(tmp_path, java, App=app) == ""
    out = _run(tmp_path, DATAGRAM_TOKEN=_token(w, "read", "propose")["token"], DATAGRAM_URL=address, NUDGE=f"{address}/nudge")
    assert out == {
        "seen": "[300 null, 200 2026-03-01]", "open": "3 600 250 250 400", "dates": "2026-01-01 2 3 2", "empty": "1 1 null", "exact": "1", "none": "false null",
        "few": "true", "not asked": "amount was not among the properties that were asked for", "same": out["same"],
        "linked": "3 false 1", "back": "400", "joined": "2 1 4 1", "groups": "[open 600 3, held 400 1]", "months": out["months"], "split": "These are split into groups. Use the methods that start with groups",
        "owes": "600", "late": "[200, 100]", "metric": "1000 4 2", "check": "possible", "run": "waiting waiting true", "refused": out["refused"], "changed": "false",
        "change 0": "4 4 0 0", "change 1": "4 0 1 0", "news of all": "4", "news of none": "0", "first news": "true", "interrupted": "4", "ended": "401"}
    assert out["same"].startswith("true Customer ") and out["refused"].startswith("409 ") and "10,000" in out["refused"] and int(out["months"].split()[1]) >= 2


def test_java_refuses_what_does_not_fit(java, tmp_path):
    wrong = ['props.due.lt("yesterday")', 'props.amount.eq("100")', "dg.actions.raiseLimit(i)", "dg.functions.owes(i)", "all.sum(props.state)", "all.union(dg.objects(Customer.kind))", 'all.withId("o").get().nothing()']
    right = ["props.due.lt(new Days(-30))", "props.amount.eq(100)", "dg.actions.raiseLimit(c).limit(5)", "dg.functions.owes(c)", "all.sum(props.amount)", "all.union(all)", 'all.withId("o").get().state()']

    def app(lines):
        return HEAD + "  static void all(DataGram dg, Records<Invoice> all, Invoice i, Customer c) {\n" + "".join(f'    say("x", {x});\n' for x in lines) + "  }\n}\n"
    assert _compile(tmp_path, java, App=app(right)) == ""
    said = _compile(tmp_path, java, App=app(wrong))
    lines = {int(n) for n in re.findall(r"^App\.java:(\d+): error:", said, re.M)}
    first = app(wrong).split("\n").index(f'    say("x", {wrong[0]});') + 1
    assert lines == set(range(first, first + len(wrong))) and "DataGramClient.java:" not in said, said


def test_no_name_or_description_becomes_java(tmp_path):
    odd = {"description": "\\u002a/ class Bad {} /* {@code x} <b>", "key": None, "properties": [], "links": []}
    more = [{"id": f"ot_{n}", "name": name, **odd} for n, name in enumerate(
        ("LIST", "list", "Props", "Invoice", "INVOICE", "Thread", "Raise limit", "x" * 500, "\u0917" * 200, "a\u00b7b", "\U0001e900\U0001e901", "Class", "\\u0041", "Kind", "\u5ba2\u6237"), 20)]
    asks = [{"name": name, "title": "\\u002a/", "description": "\\", "applies_to": [], "needs_object": True, "one_of": [], "parameters": [
        {"name": p, "type": kind, "choices": ["*/", "\\u000a"], "several": many, "object_type_id": None, "description": "\\u000a x", "needed": False}
        for p, kind, many in (("ask", "text", False), ("wait", "choice", False), ("give$", "object", True), ("to string", "number", True))]} for name in ("raise limit", "raiseLimit", "get class", "")]
    functions = [{"name": n, "description": "\\u002a/", "gives": gives, "inputs": [{"name": "client", "kind": "text", "blank": blank}, {"name": "this", "kind": "list of date", "blank": False}]}
                 for n, gives, blank in (("wait", "yes or no", True), ("to_string", "list of number", False), ("one", "List record", True))]
    functions.append({"name": "lookup", "description": "", "gives": "\u5ba2\u6237 record", "inputs": [{"name": "\u5ba2\u6237", "kind": "text", "blank": False}]})  # a letter that is neither small nor large
    what = {**NASTY, "types": [*NASTY["types"], *more], "actions": [*NASTY["actions"], *asks], "functions": [*NASTY["functions"], *functions]}
    text = library.write("java", what, 'https://x.example/"\\u0022')
    assert _compile(tmp_path, text) == ""
    classes = [p.name for p in (tmp_path / "out" / "datagram").iterdir()]
    assert len({c.casefold() for c in classes}) == len(classes) and max(len(c.encode()) for c in classes) < 200  # each is a file
    assert not any("Bad" in c for c in classes)
    assert "Closed" not in text and " gone(" not in text  # it gives records of a type that is closed


VALUES = r'''import datagram.DataGramClient.*;
import java.math.*;
import java.util.*;

public class App {
  static void say(String name, Object value) { System.out.println(name + " = " + value); }
  static void fails(String name, Runnable r) { try { r.run(); say(name, "nothing"); } catch (DataGramException e) { say(name, e.status() + " " + e.getMessage()); } }
  public static void main(String[] args) {
    DataGram dg = new DataGram("dgat_example", null);
    for (int i = 0; i < 2; i++) {
      ClassImportOs r = dg.objects(ClassImportOs.kind).first().get();
      say("row" + i, r.class_() + " " + r.class__2() + " " + r.objectUnreadable() + " " + r.date() + " " + r.n2nd() + " " + r.n2nd().local().getHour() + " " + r.creditLimit() + " " + r.property());
      say("ids" + i, r.objectId().equals("o\\\"\u2028") && r.tags().equals(List.of("a", "\ud83d\udcb0")) && r.linked(ClassImportOs.links.import_).first().get().equals(r));
      say("more" + i, r.lines() + " " + r.where() + " " + r.list().name() + " " + r.list().fileId().isPresent());
      fails("file" + i, () -> r.list().read());
    }
    List<Number> odd = List.of(1, 2L, 1.5, 1e20, new BigDecimal("1E+3"), new BigInteger("7"));
    fails("moved", () -> dg.actions.moved().v(odd).ask("why"));
    fails("odd", () -> dg.actions.odd().ask("why"));
    fails("html", () -> dg.actions.html().ask("why"));
    fails("nan", () -> dg.actions.odd().v(List.of(Double.NaN)).ask("why"));
    say("none", dg.functions.delete(List.of(1)).isEmpty());
    for (String url : List.of("http://datagram.example", "ftp://localhost", "https://", "not an address", "http://localhost@datagram.example"))
      fails("address " + url, () -> new DataGram("dgat_example", url));
    fails("token", () -> new DataGram(" ", null));
  }
}
'''


def test_java_reads_every_kind_of_value(tmp_path):
    """Against answers that no workspace of the other tests gives."""
    row = {"id": 'o\\"\u2028', "type_id": "ot_1", "title": "T", "unreadable": {"Class": "to follow"}, "values": {p["name"]: None for p in NASTY["types"][0]["properties"]} | {
        "class": 9007199254740993, "date": "2026-01-02", "2nd": "2026-01-02T03:04:05+05:30", "creditLimit": "0.10", "tags": ["a", "\U0001f4b0"], "lines": [{"a": "x", "b": "2.5"}],
        "property": True, "where": {"lat": 1.5}, "list": "only a name.pdf"}}
    seen = []

    class Answers(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append((self.path, self.headers["authorization"], json.loads(self.rfile.read(int(self.headers["content-length"])))))
            path = self.path.rsplit("/", 1)[1]
            body = {"moved": "", "odd": json.dumps({"detail": [{"loc": ["body", "steps", 0], "msg": "is wrong"}]}), "html": "<html>", "delete": '{"records": []}'}.get(
                path, json.dumps({"objects": [row], "next": None}, ensure_ascii=len(seen) > 1))
            self.send_response({"moved": 302, "odd": 422, "html": 502}.get(path, 200))
            self.send_header("location", "/elsewhere")
            self.send_header("content-length", str(len(body.encode())))
            self.end_headers()
            self.wfile.write(body.encode())

        def do_GET(self):
            seen.append((self.path, self.headers["authorization"], {}))
            self.send_error(404)

        def log_message(self, *a):
            pass
    asks = [{"name": n, "title": n, "description": "", "applies_to": [], "needs_object": False, "one_of": [], "parameters": [
        {"name": "v", "type": "number", "choices": [], "several": True, "object_type_id": None, "description": "", "needed": True}]} for n in ("moved", "odd", "html")]
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Answers)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        text = library.write("java", {**NASTY, "actions": asks}, f"http://127.0.0.1:{server.server_port}/")
        assert _compile(tmp_path, text, App=VALUES) == ""
        out = _run(tmp_path)
    finally:
        server.shutdown()
        server.server_close()
    for i in "01":
        assert out[f"row{i}"] == "9007199254740993 null {Class=to follow} 2026-01-02 2026-01-02T03:04:05+05:30 3 0.10 true" and out[f"ids{i}"] == "true"
        assert out[f"more{i}"] == "[{a=x, b=2.5}] {lat=1.5} only a name.pdf false" and "only a name" in out[f"file{i}"]
    assert (out["moved"], out["odd"], out["html"]) == ("302 DataGram answered 302", "422 steps.0: is wrong", "502 DataGram answered 502")
    assert "NaN is not a number" in out["nan"] and out["none"] == "true" and "DATAGRAM_TOKEN" in out["token"]
    assert sum("https://, so that" in v for k, v in out.items() if k.startswith("address ")) == 5
    assert not any(path == "/elsewhere" for path, *_ in seen) and {token for _, token, _ in seen} == {"Bearer dgat_example"}
    assert next(b for p, _, b in seen if p.endswith("moved"))["parameters"] == {"v": [1, 2, 1.5, 100000000000000000000, "1000", "7"]}
    assert next(b for p, _, b in seen if p.endswith("objects") and len(b["steps"]) == 2)["ids"] == [row["id"]]


def test_java_opens_an_attached_file(dg_with, tmp_path):
    w = attached_to.w.__wrapped__(dg_with())
    serve = address_of(w)
    at = next(serve)
    try:
        file = w.attach()
        assert _compile(tmp_path, _file(w, "java"), App='''import datagram.DataGramClient.*;

public class App {
  public static void main(String[] args) {
    Deal deal = new DataGram().objects(Deal.kind).get("D1").get();
    System.out.println("file = " + deal.contract().fileId().get() + " " + deal.contract().read().length);
  }
}
''') == ""
        assert _run(tmp_path, DATAGRAM_TOKEN=_token(w)["token"], DATAGRAM_URL=at) == {"file": f"{file['id']} {len(attached_to.PDF)}"}
    finally:
        next(serve, None)

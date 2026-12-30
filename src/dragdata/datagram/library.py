"""Libraries for developers: one file in Python, TypeScript or Java with a class for each type of a workspace, made from
``programs.describe``. For a web page where people sign in (``own_pages.py``) the TypeScript one also holds the sign-in.

The file is a fixed part, ``client_base.py``, ``.ts`` (and ``client_page.ts``) or ``.java``, and after it what this module writes. Names and
descriptions come from uploaded files and from people, so they are never written as code: a name is made of letters,
digits and underscores, and everything else is a quoted text or a comment on one line without signs that nobody can see.
"""
from __future__ import annotations

import ast
import builtins
import json
import keyword
import re
import unicodedata
from collections.abc import Iterable
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from . import areas, attached, lists, places

Language = Literal["python", "typescript", "java"]
Style = Literal["snake", "camel", "pascal"]
Form = Literal["ts", "js", "d.ts"]
FILES: dict[str, str] = {"python": "datagram_client.py", "typescript": "datagram_client.ts", "java": "DataGramClient.java"}
BASE = {"python": "client_base.py", "typescript": "client_base.ts", "java": "client_base.java"}
LOOSE = {places.KIND, areas.KIND, attached.KIND}  # given as DataGram keeps them
FILE = "AttachedFile"
RECORD = " record"
_KIND = {"number": "decimal", "yes or no": "boolean"}  # as a function says it
_PYTHON = {"integer": "int", "decimal": "_Decimal", "number": "_Decimal", "currency": "_Decimal", "date": "_date", "datetime": "_datetime", "boolean": "bool"}
_TYPESCRIPT = {"integer": "number", "boolean": "boolean"}
# What a property gives, and what a condition on it is compared with.
_JAVA = {"integer": ("Long", "Number"), **dict.fromkeys(("decimal", "number", "currency"), ("BigDecimal", "Number")), "date": ("LocalDate", "LocalDate"),
         "datetime": ("Moment", "Moment"), "boolean": ("Boolean", "Boolean")}
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_JS_WORDS = set(
    "break case catch class const continue debugger default delete do else enum export extends false finally for function if import in instanceof new null return "
    "super switch this throw true try typeof var void while with yield let static implements interface package private protected public await async of any unknown "
    "never string number boolean bigint symbol object undefined arguments eval constructor prototype".split())
_JS_THERE = set(  # what the fixed part uses from outside itself
    "Object Array Promise Symbol Error Map Set String Number Boolean URL Response JSON Math Date Function RegExp AbortSignal AbortController WeakMap AsyncIterable AsyncIterator "
    "Pick Exclude Partial Record Omit ReturnType Actions Functions Metrics DataGram "
    "URLSearchParams TextEncoder Uint8Array RequestInit Blob SignIn".split())
_JAVA_WORDS = set(
    "abstract assert boolean break byte case catch char class const continue default do double else enum extends final finally float for goto if implements import "
    "instanceof int interface long native new package private protected public return short static strictfp super switch synchronized this throw throws transient try "
    "void volatile while true false null var yield record sealed permits".split())
_JAVA_THERE = set(  # what the written part uses, and what each class of Java has
    "String Object Number Boolean Long Collection Override Record Actions Functions Metrics DataGram DataGramClient Props Links".split())
_JAVA_OBJECT = set("clone equals finalize getClass hashCode notify notifyAll toString wait".split())
ON_SERVER = (''' *     const dg = new DataGram({ token: process.env.DATAGRAM_TOKEN! });
 *
 * Use it on a server. Whoever has the token can read the workspace, so it must never reach a browser, and DataGram refuses
 * requests from other web pages.
''')
ON_PAGE = (''' *     const signIn = new SignIn();
 *     const dg = new DataGram(signIn);
 *     const person = await signIn.ready();        // when the page opens
 *     button.onclick = () => signIn.start();      // if person is null
 *
 * It is for the web page that an owner registered in DataGram, and it holds nothing secret: each person signs in with their
 * own account, and reads and does here what they may in DataGram, as far as the page was given it.
''')


# --------------------------------------------------------------------------- names
def _words(name: str) -> list[str]:
    kept = "".join(c if ("a" + c).isidentifier() and c != "_" else " " for c in unicodedata.normalize("NFKC", name))
    return _CAMEL.sub(" ", kept).split()


_GIVEN: ContextVar[dict[tuple[str, str], str] | None] = ContextVar("given", default=None)


def names_of(language: Language, what: dict) -> dict[tuple[str, str], str]:
    """The name that the library gives to each thing, by its place and what it is."""
    given: dict[tuple[str, str], str] = {}
    was = _GIVEN.set(given)
    try:
        write(language, what, "")
    finally:
        _GIVEN.reset(was)
    return given


class Names:
    """Names that are free in one place of the file. The same names in the same order give the same result."""

    def __init__(self, of: str, kept: Iterable[str], one_case: bool = False):
        self.of = of  # the place
        self.fold = str.casefold if one_case else str  # a class of Java is a file, and many disks do not tell a from A
        self.kept, self.given = frozenset(map(self.fold, kept)), set[str]()

    def new(self, name: str, style: Style, about: str | None = None) -> str:
        """``about`` tells what has this name, where ``name`` does not."""
        first = _styled(_words(name), style)
        while self.fold(first) in self.kept:  # it means something else there
            first += "_"
        out = next(c for c in (first, *(f"{first}_{n}" for n in range(2, 10_000))) if self.fold(c) not in self.given and self.fold(c) not in self.kept)
        self.given.add(self.fold(out))
        if (given := _GIVEN.get()) is not None:
            given[self.of, name if about is None else about] = out
        return out


def _styled(words: list[str], style: Style) -> str:
    if not words:
        words = ["unnamed"]
    if style == "snake":
        out = "_".join(words).lower()
    else:
        out = "".join(w[:1].upper() + w[1:] for w in words)
        if style == "camel":
            out = words[0].lower() + out[len(words[0]):]
    return unicodedata.normalize("NFKC", out if out.isidentifier() else f"n{out}" if style != "pascal" else f"N{out}")


def _line(*said: str) -> str:
    """A description as one line, without what could end a comment or hide something in it."""
    words = " ".join(" ".join("".join(c if c.isprintable() else " " for c in s).split()) for s in said if s)
    return words.replace("*/", "* /")[:600]


def _q(v: str) -> str:
    """A text in TypeScript, with every sign outside ASCII written out."""
    return json.dumps(v)


def _p(v: str) -> str:
    """The same in Python, which does not read two halves of a sign, such as an emoji, as one."""
    return '"' + "".join(json.dumps(c)[1:-1] if ord(c) < 0x10000 else f"\\U{ord(c):08x}" for c in v) + '"'


# --------------------------------------------------------------------------- what the file is made of
def write(language: Language, what: dict, url: str, page: dict | None = None) -> str:
    """``page`` is the registered web page that it is for, which is always TypeScript."""
    base = _fixed(BASE[language])
    if language == "java":
        return _ascii(base + "\n" + "\n".join(_java(base, what, url)) + "\n")
    if page is not None:
        if ON_SERVER not in base:
            raise RuntimeError("client_base.ts no longer says where it is used")  # it would be wrong for a page
        base = base.replace(ON_SERVER, ON_PAGE).replace("import { DataGram }", "import { DataGram, SignIn }") + _fixed("client_page.ts")
    said = _python(base, what, url) if language == "python" else _typescript(base, what, url, page)
    return base + "\n\n" + "\n".join(said) + "\n"


def _fixed(name: str) -> str:
    return Path(__file__).with_name(name).read_text(encoding="utf-8")


def _python_type(kind: str) -> str:
    if one := lists.element(kind):
        return "list[dict[str, _Any]]" if lists.fields(kind) else f"list[{_python_type(one)}]"
    return "_Any" if kind in LOOSE else _PYTHON.get(kind, "str")


def _typescript_type(kind: str) -> str:
    if one := lists.element(kind):
        return "{ readonly [field: string]: unknown }[]" if lists.fields(kind) else f"{_typescript_type(one)}[]"
    return "unknown" if kind in LOOSE else _TYPESCRIPT.get(kind, "string")


def _file_type(kind: str, language: Language) -> str | None:
    """A file is given as something that can be read. In a condition it is still the text that the property holds."""
    many = {attached.KIND: False, attached.MANY: True}.get(kind)
    return None if many is None else FILE if not many else f"list[{FILE}]" if language == "python" else f"{FILE}[]"


def _record_kind(kind: str, by_name: dict[str, str]) -> str | None:
    """The class of the records that a function takes or gives, or None if it is about values."""
    one = lists.element(kind) or kind
    return by_name.get(one.removesuffix(RECORD).casefold()) if one.endswith(RECORD) else None


def _usable(what: dict, by_name: dict[str, str]) -> list[dict]:
    """The functions whose records are all of a type that is in the library."""
    return [f for f in what["functions"] if all(
        not (lists.element(k) or k).endswith(RECORD) or _record_kind(k, by_name) for k in (f["gives"], *(i["kind"] for i in f["inputs"])))]


def _kinds(what: dict) -> list[dict]:
    """The types, and after them the interfaces as types without a key or links. In this order an interface never takes the name of a type."""
    names = {t["id"]: t["name"] for t in what["types"]}
    return [*what["types"], *({**i, "key": None, "links": [], "description": f"An interface over {', '.join(names[t] for t in i['types'])}. {i['description']}"}
                              for i in what.get("interfaces", []))]


def _takes(what: dict, named: dict[str, str]) -> dict[str, list[str]]:
    """The classes that an input of an action takes. One of an interface takes the records of its types as well, as the workspace does."""
    return {t["id"]: [named[t["id"]]] for t in what["types"]} | {i["id"]: [named[x] for x in (i["id"], *i["types"])] for i in what.get("interfaces", [])}


def usable(what: dict) -> list[dict]:
    return _usable(what, {t["name"].casefold(): t["name"] for t in what["types"]})


def _python(base: str, what: dict, url: str) -> list[str]:
    tree = ast.parse(base)
    there = {n.name for n in tree.body if isinstance(n, (ast.ClassDef, ast.FunctionDef))} | {
        a.asname or a.name.split(".")[0] for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names} | {
        t.id for n in tree.body if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)}
    words = {*keyword.kwlist, *keyword.softkwlist}
    classes = Names("types", {*words, *there, *dir(builtins), "DataGram", "Actions", "Functions", "Metrics"})
    named = {t["id"]: classes.new(t["name"], "pascal", t["id"]) for t in _kinds(what)}
    by_name = {t["name"].casefold(): named[t["id"]] for t in what["types"]}
    # A name inside a class hides the same one outside it from what follows, so what is used there has one that nothing else gets.
    inside = {*words, *named.values(), "property", "str", "int", "float", "bool", "list", "dict", "self"}
    out = ["# --------------------------------------------------------------------------- this workspace",
           "_Any = Any", "_Decimal = Decimal", "_date = date", "_datetime = datetime", ""]
    for t in _kinds(what):
        cls, names = named[t["id"]], Names(f"properties of {t['id']}", {*inside, "props", "links", "linked", "object_id", "object_title", "object_unreadable"})
        props = [(names.new(p["name"], "snake"), p) for p in t["properties"]]
        ends = _links(t, named, Names(f"links of {t['id']}", inside), "snake")
        out += ["", f"class _{cls}Props:", *([f"    {n} = Prop[{_python_type(p['type'])}]({_p(p['name'])}, {_p(p['type'])})" for n, p in props] or ["    pass"]), "",
                "", f"class _{cls}Links:", *([f"    {n}: Link[{named[x['type_id']]}] = Link({_p(x['id'])}, {_p(x['type_id'])}{', True' if x['back'] else ''})" for n, x in ends] or ["    pass"]), "",
                "", f"class {cls}(Record):", f"    {_p(_line(t['name'] + '.', t['description']))}", f"    _type_id = {_p(t['id'])}", f"    _key = {_p(t['key']) if t['key'] else None}",
                "    _kinds = {" + ", ".join(f"{_p(p['name'])}: {_p(p['type'])}" for _, p in props) + "}", f"    props = _{cls}Props", f"    links = _{cls}Links"]
        for n, p in props:
            gives = _file_type(p["type"], "python") or _python_type(p["type"])
            out += ["", "    @property", f"    def {n}(self) -> {gives} | None:", *([f"        {_p(d)}"] if (d := _line(p["description"])) else []),
                    f"        out: {gives} | None = self._read({_p(p['name'])})", "        return out"]
        out.append("")
    groups = []
    for title, items, about in (("Actions", what["actions"], "What can be asked for. A person approves it before anything changes."),
                                ("Functions", _usable(what, by_name), "The functions in code of this workspace."), ("Metrics", what["metrics"], "The saved metrics, with their value now.")):
        names = Names(title, inside)
        groups += ["", f"class {title}:", f"    {_p(about)}", "", "    def __init__(self, client: Client):", "        self._client = client"]
        for x in items:
            made = {"Actions": _python_action, "Functions": _python_function, "Metrics": _python_metric}[title]
            others = _takes(what, named) if title == "Actions" else by_name
            groups += ["", *made(names.new(x["name"], "snake"), x, named, others)]
        groups.append("")
    return [*out, *groups, "", "class DataGram(Client):", f"    {_p('The connection to this workspace.')}",
            "    _types = {" + ", ".join(f"{_p(i)}: {c}" for i, c in named.items()) + "}", f"    _version = {_p(what['version'])}", f"    _url = {_p(url)}", "",
            "    def __init__(self, token: str | None = None, url: str | None = None, timeout: float = 60):", "        super().__init__(token, url, timeout)",
            "        self.actions, self.functions, self.metrics = Actions(self), Functions(self), Metrics(self)"]


def _links(t: dict, named: dict[str, str], names: Names, style: Style) -> list[tuple[str, dict]]:
    """Each link by its name. Where one name leads to two types, the type is part of both, so that a new link never takes over
    the name of another one."""
    def of(x: dict) -> str:
        return _styled(_words(x["name"]), style)
    all_ = [of(x) for x in t["links"]]
    return [(names.new(f"{x['name']} {named[x['type_id']]}{' back' if x['back'] else ''}" if all_.count(of(x)) > 1 else x["name"], style, f"{x['id']} {x['type_id']} {x['back']}"), x) for x in t["links"]]


def _python_action(name: str, a: dict, named: dict[str, str], takes: dict[str, list[str]]) -> list[str]:
    names = Names(f"inputs of the action {a['name']}", {*keyword.kwlist, *named.values(), "self", "record", "why", "key", "check_only", "str", "int", "float", "bool", "list"})
    given = [(names.new(p["name"], "snake"), p) for p in a["parameters"]]
    one = [(names.new("type of record", "snake", "_type"), a["one_of"])] if a["one_of"] else []

    def kind(p: dict) -> str:
        k = {"number": "_Decimal | int | float", "boolean": "bool", "date": "_date", "file": "NewFile"}.get(p["type"], "str")
        if p["type"] == "choice":
            k = f"Literal[{', '.join(_p(c) for c in p['choices'])}]"
        elif p["type"] == "object":
            k = " | ".join(takes.get(p["object_type_id"] or "", ["Record"]))
        return f"Sequence[{k}]" if p["several"] else k
    needed, rest = ([x for x in given if x[1]["needed"] == want] for want in (True, False))
    on = " | ".join(named[i] for i in a["applies_to"]) or "Record"
    signs = [*([f"record: {on}"] if a["needs_object"] else []), "*", *(f"{n}: Literal[{', '.join(map(_p, c))}]" for n, c in one), *(f"{n}: {kind(p)}" for n, p in needed),
             "why: str", *(f"{n}: {kind(p)} | None = None" for n, p in rest), "key: str | None = None", "check_only: bool = False"]
    values = ", ".join([*(f'"_type": {n}' for n, _ in one), *(f"{_p(p['name'])}: {n}" for n, p in given)])
    return [f"    def {name}(self, {', '.join(signs)}) -> Run:", f"        {_p(_line(a['title'] + '.', a['description'], *(n + ': ' + p['description'] + '.' for n, p in given)))}",
            f"        return self._client._act({_p(a['name'])}, {'record' if a['needs_object'] else 'None'}, {{{values}}}, why, key, check_only)"]


def _python_function(name: str, f: dict, named: dict[str, str], by_name: dict[str, str]) -> list[str]:
    names = Names(f"inputs of the function {f['name']}", {*keyword.kwlist, *named.values(), "self", "str", "int", "float", "bool", "list"})
    given = sorted(((names.new(i["name"], "snake"), i) for i in f["inputs"]), key=lambda x: x[1]["blank"])

    def kind(k: str) -> str:
        made = _record_kind(k, by_name) or {"number": "_Decimal | int | float", "yes or no": "bool", "date": "_date"}.get(lists.element(k) or k, "str")
        return f"Sequence[{made}]" if lists.element(k) else made
    cls, many = _record_kind(f["gives"], by_name), lists.element(f["gives"])
    gives = _said_kind(f["gives"])
    back = (f"list[{cls}]" if many else f"{cls} | None") if cls else f"{_python_type(gives)} | None"
    values = ", ".join(f"{_p(i['name'])}: {n}" for n, i in given)
    call = f"self._client._ask({_p(f['name'])}, {{{values}}}, {_p(gives)}{', ' + cls if cls else ''})"
    signs = [f"{n}: {kind(i['kind'])}{' | None = None' if i['blank'] else ''}" for n, i in given]
    return [f"    def {name}(self{', *, ' + ', '.join(signs) if signs else ''}) -> {back}:", *([f"        {_p(d)}"] if (d := _line(f["description"])) else []),
            f"        out: {back if many or not cls else f'list[{cls}]'} = {call}", "        return out" if many or not cls else "        return out[0] if out else None"]


def _said_kind(kind: str) -> str:
    one = lists.element(kind)
    return lists.of(_KIND.get(one, one)) if one else _KIND.get(kind, kind)


def _python_metric(name: str, m: dict, named: dict[str, str], by_name: dict[str, str]) -> list[str]:
    return [f"    def {name}(self) -> Metric:", f"        {_p(_line(m['title'] + '.', m['description']))}", f"        return self._client._metric({_p(m['name'])})"]


# --------------------------------------------------------------------------- TypeScript
@dataclass(frozen=True)
class _Method:
    """A method in the three ways that it is written: in TypeScript, and for a package as JavaScript and what a compiler reads
    beside it. ``args`` are (name, type, value if it is left out)."""
    doc: str
    name: str
    args: list[tuple[str, str, str | None]]
    gives: str
    body: str
    typed: str | None = None  # the body where TypeScript has to be told a type
    waits: bool = False

    def write(self, form: Form) -> list[str]:
        about = [f"  /** {self.doc} */"] if self.doc and form != "js" else []
        if form == "d.ts":
            return [*about, f"  {self.name}({', '.join(n + ('?: ' if d else ': ') + t for n, t, d in self.args)}): Promise<{self.gives}>;"]
        ends = {n: f" = {d}" if d else "" for n, _, d in self.args}
        start = f"  {'async ' if self.waits else ''}{self.name}"
        if form == "js":
            return [f"{start}({', '.join(n + ends[n] for n, _, _ in self.args)}) {{ {self.body} }}"]
        return [*about, f"{start}({', '.join(f'{n}: {t}{ends[n]}' for n, t, _ in self.args)}): Promise<{self.gives}> {{ {self.typed or self.body} }}"]


def _typescript(base: str, what: dict, url: str, page: dict | None = None, form: Form = "ts") -> list[str]:
    there = set(re.findall(r"^(?:export )?(?:abstract )?(?:class|interface|type|const|function) (\w+)", base, re.M))
    classes = Names("types", {*_JS_WORDS, *_JS_THERE, *there})
    named = {t["id"]: classes.new(t["name"], "pascal", t["id"]) for t in _kinds(what)}
    by_name = {t["name"].casefold(): named[t["id"]] for t in what["types"]}
    out = ["// --------------------------------------------------------------------------- this workspace"]
    for t in _kinds(what):
        cls, names = named[t["id"]], Names(f"properties of {t['id']}", {"constructor", "prototype", "toString", "valueOf", "hasOwnProperty"})
        props = [(names.new(p["name"], "camel"), p) for p in t["properties"]]
        ends = _links(t, named, Names(f"links of {t['id']}", {"constructor", "prototype", "toString", "valueOf", "hasOwnProperty"}), "camel")
        if form != "js":
            out += ["", f"/** {_line(t['name'] + '.', t['description'])} */", f"export interface {cls} extends Row {{", f"  readonly $type: {_q(t['name'])};"]
            for n, p in props:
                out += [*([f"  /** {d} */"] if (d := _line(p["description"])) else []), f"  readonly {n}: {_file_type(p['type'], 'typescript') or _typescript_type(p['type'])} | null;"]
            out.append("}")
        if form == "d.ts":  # what a compiler finds out from the lines below
            out += [f"export declare const {cls}: {{", "  typeId: string; typeName: string; key: string | null;", "  props: {",
                    *(f"    {n}: Prop<{_typescript_type(p['type'])}>;" for n, p in props), "  };", "  links: {",
                    *(f"    {n}: Link<{named[x['type_id']]}>;" for n, x in ends), "  };", f"}} & {{ readonly _row?: {cls} }};"]
            continue

        def of(kind: str) -> str:
            return "" if form == "js" else f"<{kind}>"
        out += [f"export const {cls} = define{of(cls)}()({{", f"  typeId: {_q(t['id'])}, typeName: {_q(t['name'])}, key: {_q(t['key']) if t['key'] else 'null'},", "  props: {",
                *(f"    {n}: new Prop{of(_typescript_type(p['type']))}({_q(p['name'])}, {_q(p['type'])})," for n, p in props), "  },", "  links: {",
                *(f"    {n}: new Link{of(named[x['type_id']])}({_q(x['id'])}, {_q(x['type_id'])}{', true' if x['back'] else ''})," for n, x in ends), "  },", "});"]
    for title, items, about in (("Actions", what["actions"], "What can be asked for. A person approves it before anything changes." if page is None else
                                 "What the person can do. It is done with their role, at once or after an approval, as in DataGram."),
                                ("Functions", _usable(what, by_name), "The functions in code of this workspace."), ("Metrics", what["metrics"], "The saved metrics, with their value now.")):
        names = Names(title, {*_JS_WORDS, "client"})
        out += ["", f"/** {about} */", *{
            "ts": [f"export class {title} {{", "  private readonly client: Client;", "  constructor(client: Client) { this.client = client; }"],
            "js": [f"export class {title} {{", "  constructor(client) { this.client = client; }"],
            "d.ts": [f"export declare class {title} {{", "  private readonly client;", "  constructor(client: Client);"]}[form]]
        for x in items:
            made = {"Actions": _typescript_action, "Functions": _typescript_function, "Metrics": _typescript_metric}[title]
            others = _takes(what, named) if title == "Actions" else by_name
            out += ["", *made(names.new(x["name"], "camel"), x, named, others).write(form)]
        out.append("}")
    ends_with = f"{_q(url)}, {_q(what['version'])}, [{', '.join(named.values())}]);"
    parts = ("actions", "functions", "metrics")
    fields = [f"  readonly {p}: {p.capitalize()};" for p in parts]
    fills = [f"    this.{p} = new {p.capitalize()}(this);" for p in parts]
    about = "/** The connection to this workspace. */"
    options = "options: { token: string; url?: string; timeout?: number }"
    if form == "d.ts":
        return [*out, "", about, "export declare class DataGram extends Client {", *fields, f"  constructor({options});", "}"]
    if form == "js":
        return [*out, "", about, "export class DataGram extends Client {", "  constructor(options) {", f"    super(options, {ends_with}", *fills, "  }", "}"]
    if page is None:
        opens = [f"  constructor({options}) {{", f"    super(options, {ends_with}"]
    else:
        out += ["", f"/** The sign-in of the page {_line(page['name'])}. */", "export class SignIn extends PageSignIn {",
                f"  constructor() {{ super({_q(url)}, {_q(page['id'])}, [{', '.join(map(_q, page['returns']))}]); }}", "}"]
        opens = ["  constructor(signIn: SignIn, options: { timeout?: number } = {}) {", f"    super({{ ...options, token: signIn.token }}, {ends_with}"]
    return [*out, "", about, "export class DataGram extends Client {", *fields, *opens, *fills, "  }", "}"]


def _typescript_action(name: str, a: dict, named: dict[str, str], takes: dict[str, list[str]]) -> _Method:
    def kind(p: dict) -> str:
        k = {"number": "string | number", "boolean": "boolean", "file": "NewFile"}.get(p["type"], "string")
        if p["type"] == "choice":
            k = " | ".join(map(_q, p["choices"]))
        elif p["type"] == "object":
            k = " | ".join(map(_ref, takes.get(p["object_type_id"] or "", ["Row"])))
        return f"({k})[]" if p["several"] else k
    given = a["parameters"]
    fields = [*([f"_type: {' | '.join(map(_q, a['one_of']))}"] if a["one_of"] else []),
              *(f"{_q(p['name'])}{'' if p['needed'] else '?'}: {kind(p)}{'' if p['needed'] else ' | null'}" for p in given)]
    on = " | ".join(_ref(named[i]) for i in a["applies_to"]) or "Row"
    return _Method(_line(a["title"] + ".", a["description"], *(p["name"] + ": " + p["description"] + "." for p in given)), name,
                   [*([("record", on, None)] if a["needs_object"] else []), ("given", f"{{ {'; '.join(fields)} }}" if fields else "{}", None), ("ask", "Ask", None)],
                   "Run", f"return this.client.act({_q(a['name'])}, {'record' if a['needs_object'] else 'null'}, given, ask);")


def _ref(cls: str) -> str:
    """Which record is meant is enough for an input, also for one that was read with some of its properties."""
    return cls if cls == "Row" else f"Ref<{cls}>"


def _typescript_function(name: str, f: dict, named: dict[str, str], by_name: dict[str, str]) -> _Method:
    def kind(k: str) -> str:
        cls = _record_kind(k, by_name)
        made = _ref(cls) if cls else {"number": "string | number", "yes or no": "boolean"}.get(lists.element(k) or k, "string")
        return f"({made})[]" if lists.element(k) else made
    cls, many, gives = _record_kind(f["gives"], by_name), lists.element(f["gives"]), _said_kind(f["gives"])
    fields = "; ".join(f"{_q(i['name'])}{'?' if i['blank'] else ''}: {kind(i['kind'])}{' | null' if i['blank'] else ''}" for i in f["inputs"])
    args: list[tuple[str, str, str | None]] = [("given", f"{{ {fields} }}", "{}" if all(i["blank"] for i in f["inputs"]) else None)] if f["inputs"] else []
    ask, back = f"{_q(f['name'])}, {'given' if f['inputs'] else '{}'}", (f"{cls}[]" if many else f"{cls} | null") if cls else f"{_typescript_type(gives)} | null"
    if cls:
        body = f"return this.client.askRecords({ask}, {cls});" if many else f"return (await this.client.askRecords({ask}, {cls}))[0] ?? null;"
        return _Method(_line(f["description"]), name, args, back, body, waits=True)
    body = f"return answered(await this.client.ask({ask}), {_q(gives)})"
    return _Method(_line(f["description"]), name, args, back, f"{body};", f"{body} as {back};", waits=True)


def _typescript_metric(name: str, m: dict, named: dict[str, str], by_name: dict[str, str]) -> _Method:
    return _Method(_line(m["title"] + ".", m["description"]), name, [], "Metric", f"return this.client.metric({_q(m['name'])});")


def for_npm(what: dict, url: str) -> dict[str, str]:
    """The TypeScript library as JavaScript, which Node runs from a package, and the types beside it."""
    source = _fixed(BASE["typescript"])  # the names come from it, so that they are the same in every form
    forms: tuple[Form, ...] = ("js", "d.ts")
    return {f"index.{form}": _fixed(f"client_base.{form}") + "\n" + "\n".join(_typescript(source, what, url, form=form)) + "\n" for form in forms}


# --------------------------------------------------------------------------- Java
def _ascii(text: str) -> str:
    """Every sign outside ASCII written out, so that the file means the same whatever encoding a compiler expects."""
    return "".join(c if ord(c) < 0x7f else json.dumps(c)[1:-1] for c in text)


def _java_words(name: str) -> str:
    """Python knows signs that Java 17 does not yet, or that it does not take in a name. All letters of an older list are in both."""
    return "".join(c if unicodedata.ucd_3_2_0.category(c) in {"Lu", "Ll", "Lt", "Lm", "Lo", "Nd", "Nl", "Mn", "Mc"} else " " for c in unicodedata.normalize("NFKC", name))


def _java_class(names: Names, name: str, about: str) -> str:
    short = _java_words(name)
    while len(short.encode()) > 120:  # a class is a file, and its name can have 255 bytes
        short = short[:-1]
    return names.new(short, "pascal", about)


def _doc(*said: str) -> str:
    """The same for Java, which reads a backslash and a u as a sign also inside a comment, and tags as HTML."""
    words = _line(*(s.replace("\\", "/") for s in said))
    return words.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("@", "&#64;")


def _java_type(kind: str) -> str:
    if one := lists.element(kind):
        return "List<Map<String, Object>>" if lists.fields(kind) else f"List<{_java_type(one)}>"
    return "Object" if kind in LOOSE else _JAVA.get(kind, ("String", ""))[0]


def _java_prop(p: dict) -> str:
    """A condition on a list is about one of its values, or about any field of one of its groups."""
    kind, one = p["type"], lists.element(p["type"]) or p["type"]
    asked = "Object" if lists.fields(kind) else _JAVA.get(one, ("", _java_type(one)))[1]
    return f"Prop<{_java_type(kind)}, {asked}>"


def _java(base: str, what: dict, url: str) -> list[str]:
    code = re.sub(r"/\*.*?\*/|//[^\n]*", " ", base, flags=re.S)
    classes = Names("types", {*_JAVA_WORDS, *_JAVA_THERE, *re.findall(r"\b[A-Z]\w*", code)}, one_case=True)
    named = {t["id"]: _java_class(classes, t["name"], t["id"]) for t in _kinds(what)}
    by_name = {t["name"].casefold(): named[t["id"]] for t in what["types"]}
    out = ["  // ------------------------------------------------------------ this workspace"]
    for t in _kinds(what):
        cls = named[t["id"]]
        # A getter and the field of the property have one name, so what is kept for either is kept for both.
        names = Names(f"properties of {t['id']}", {*_JAVA_WORDS, *_JAVA_OBJECT, "objectId", "objectTitle", "objectUnreadable", "linked"})
        props = [(names.new(_java_words(p["name"]), "camel", p["name"]), p) for p in t["properties"]]
        ends = _links({**t, "links": [{**x, "name": _java_words(x["name"])} for x in t["links"]]}, named, Names(f"links of {t['id']}", _JAVA_WORDS), "camel")
        kinds = ", ".join(f"{_q(p['name'])}, {_q(p['type'])}" for _, p in props)
        out += ["", f"  /** {_doc(t['name'] + '.', t['description'])} */", f"  public static final class {cls} extends Row {{",
                f"    public static final Kind<{cls}> kind = new Kind<>({_q(t['id'])}, {_q(t['name'])}, {_q(t['key']) if t['key'] else 'null'}, new String[] {{{kinds}}}, {cls}::new);",
                "    public static final Props props = new Props();", "    public static final Links links = new Links();",
                f"    private {cls}(Client client, Map<String, Object> said) {{ super(client, kind, said); }}"]
        for n, p in props:
            gives = {attached.KIND: FILE, attached.MANY: f"List<{FILE}>"}.get(p["type"]) or _java_type(p["type"])
            out += [*([f"    /** {d} */"] if (d := _doc(p["description"])) else []), f"    public {gives} {n}() {{ return read$({_q(p['name'])}); }}"]
        out += ["", "    public static final class Props {", "      private Props() {}",
                *(f"      public final {_java_prop(p)} {n} = new Prop<>({_q(p['name'])}, {_q(p['type'])});" for n, p in props), "    }",
                "    public static final class Links {", "      private Links() {}",
                *(f"      public final Link<{named[x['type_id']]}> {n} = new Link<>({_q(x['id'])}, {_q(x['type_id'])}, {'true' if x['back'] else 'false'});" for n, x in ends), "    }", "  }"]
    for title, items, about in (("Actions", what["actions"], "What can be asked for. A person approves it before anything changes."),
                                ("Functions", _usable(what, by_name), "The functions in code of this workspace."), ("Metrics", what["metrics"], "The saved metrics, with their value now.")):
        names = Names(title, {*_JAVA_WORDS, *_JAVA_OBJECT, "client"})
        out += ["", f"  /** {about} */", f"  public static final class {title} {{", "    private final Client client;", f"    private {title}(Client client) {{ this.client = client; }}"]
        for x in items:
            name = names.new(_java_words(x["name"]), "camel", x["name"])
            if title == "Actions":
                out += ["", *_java_action(name, _java_class(classes, x["name"], f"action {x['name']}"), x, named, _takes(what, named))]
            elif title == "Functions":
                out += ["", *_java_function(name, x, named, by_name)]
            else:
                out += ["", f"    /** {_doc(x['title'] + '.', x['description'])} */", f"    public Metric {name}() {{ return client.metric({_q(x['name'])}); }}"]
        out.append("  }")
    kinds = ", ".join(f"{c}.kind" for c in named.values())
    return [*out, "", "  /** The connection to this workspace. */", "  public static final class DataGram extends Client {",
            "    public final Actions actions = new Actions(this);", "    public final Functions functions = new Functions(this);", "    public final Metrics metrics = new Metrics(this);",
            "    /** With the token in DATAGRAM_TOKEN. */", "    public DataGram() { this(null, null); }",
            "    public DataGram(String token, String url) { this(token, url, Duration.ofSeconds(60)); }",
            "    /** The timeout is for each answer. */", "    public DataGram(String token, String url, Duration timeout) {",
            f"      super(token, url, timeout, {_q(url)}, {_q(what['version'])}, List.<Kind<?>>of({kinds}));", "    }", "  }", "}"]


def _java_action(name: str, cls: str, a: dict, named: dict[str, str], takes: dict[str, list[str]]) -> list[str]:
    """One method for each type that it can be done to, and a class that takes what it is asked with by name."""
    names = Names(f"inputs of the action {a['name']}", {*_JAVA_WORDS, *_JAVA_OBJECT, "ask", "check", "key"})
    out = [f"    /** {_doc(a['title'] + '.', a['description'])} */", f"    public static final class {cls} extends Asking<{cls}> {{",
           f"      private {cls}(Client client, Row record) {{ super(client, {_q(a['name'])}, record); }}"]
    if a["one_of"]:
        out += [f"      /** Needed. One of: {_doc(', '.join(a['one_of']))} */", f"      public {cls} {names.new('type of record', 'camel', '_type')}(String value) {{ return give$(\"_type\", value); }}"]
    for p in a["parameters"]:
        one = takes.get(p["object_type_id"] or "", [])  # Java has no "one of these classes" for an input
        kind = (one[0] if len(one) == 1 else "Row") if p["type"] == "object" else {"number": "Number", "boolean": "Boolean", "date": "LocalDate", "file": "NewFile"}.get(p["type"], "String")
        one_of = f"One of: {', '.join(p['choices'])}" if p["type"] == "choice" else ""
        if d := _doc("Needed." if p["needed"] else "", p["description"] and p["description"] + ".", one_of):
            out.append(f"      /** {d} */")
        out.append(f"      public {cls} {names.new(_java_words(p['name']), 'camel', p['name'])}({f'Collection<? extends {kind}>' if p['several'] else kind} value) {{ return give$({_q(p['name'])}, value); }}")
    out.append("    }")
    for on in ([named[i] for i in a["applies_to"]] or ["Row"]) if a["needs_object"] else [None]:
        out += [f"    /** {_doc(a['title'] + '.', a['description'])} */",
                f"    public {cls} {name}({f'{on} record' if on else ''}) {{ return new {cls}(client, {'record' if on else 'null'}); }}"]
    return out


def _java_function(name: str, f: dict, named: dict[str, str], by_name: dict[str, str]) -> list[str]:
    names = Names(f"inputs of the function {f['name']}", {*_JAVA_WORDS, *named.values(), "client"})
    given = sorted(((names.new(_java_words(i["name"]), "camel", i["name"]), i) for i in f["inputs"]), key=lambda x: x[1]["blank"])

    def kind(k: str) -> str:
        made = _record_kind(k, by_name) or {"number": "Number", "yes or no": "Boolean", "date": "LocalDate"}.get(lists.element(k) or k, "String")
        return f"Collection<? extends {made}>" if lists.element(k) else made
    cls, many, gives = _record_kind(f["gives"], by_name), lists.element(f["gives"]), _said_kind(f["gives"])
    back = (f"List<{cls}>" if many else f"Optional<{cls}>") if cls else _java_type(gives)
    values = "".join(f", {_q(i['name'])}, {n}" for n, i in given)
    call = f"client.rows({_q(f['name'])}, {cls}.kind{values}){'' if many else '.stream().findFirst()'}" if cls else f"client.value({_q(f['name'])}, {_q(gives)}{values})"
    about = [f"    /** {d} */"] if (d := _doc(f["description"])) else []
    needed = [(n, i) for n, i in given if not i["blank"]]

    def signs(some: list[tuple[str, dict]]) -> str:
        return ", ".join(f"{kind(i['kind'])} {n}" for n, i in some)
    out = [*about, f"    public {back} {name}({signs(given)}) {{ return {call}; }}"]
    if len(needed) < len(given):  # the others can be left out
        out += [*about, f"    public {back} {name}({signs(needed)}) {{ return {name}({', '.join('null' if i['blank'] else n for n, i in given)}); }}"]
    return out

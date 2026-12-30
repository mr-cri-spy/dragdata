"""Numbered versions of the library for developers, which pip and npm install straight from DataGram.

A file that somebody downloads again when the types change is hard to use in a team: nobody knows which one a program was built
with. A package has versions that never change, so a program names the one it needs, and gets the same one on every computer.

* **An owner makes each version**, of the whole workspace or of chosen parts of it. The number is worked out from what is different:
  a program could stop working (2.0.0), there is something new (1.1.0), or neither (1.0.1). Nothing different, no version.
* **It is installed with a token of the workspace**, the same that the program reads with. The addresses are those that the tools
  expect: the simple index of Python packages, and the registry of npm. A Java project is a file for Maven.
* **A version names types and properties, and names can be secret too.** So a token gets one only while it could read everything that
  is named in it. After a property was hidden, versions with its name are refused until a new one is made.
* **A version can be withdrawn.** Its files are deleted, and its number is never used again.
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import html
import io
import json
import re
import tarfile
import unicodedata
import zipfile
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from typing import Annotated, Any

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import Field
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError

from . import db as T
from . import library
from . import programs as P
from .actions import ActionError, _Strict
from .agent_access import Chosen
from .auth import require_csrf, require_role, user_from_request
from .pipeline import jsonable
from .row_limits import Rows
from .runtime import Runtime
from .visibility import EVERYTHING

MAX_PACKAGES, MAX_VERSIONS = 20, 50  # versions of one package that have files
SCOPE = "@datagram"
PARTS = (("types", "id"), ("interfaces", "id"), ("actions", "name"), ("functions", "name"), ("metrics", "name"))
NO_STORE = {"cache-control": "private, no-store", "x-content-type-options": "nosniff"}
_THEN = (1980, 1, 1, 0, 0, 0)  # the same files give the same package
Name = Annotated[str, Field(min_length=2, max_length=50, pattern=r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$")]


class NewPackage(_Strict):
    name: Name
    only: Chosen | None = None  # None: the whole workspace, as a program may see it


class NewVersion(_Strict):
    number: str = Field(max_length=30)  # what the owner was shown, so that nobody makes another one than they looked at
    source: str = Field(min_length=1, max_length=64)  # the same for what is in it, where two changes would have one number
    note: str = Field(default="", max_length=300)


# --------------------------------------------------------------------------- what is different
def _moved(old: dict, new: dict) -> bool:
    """Whether something is written differently in one of the languages: ``a_b`` is then another property than it was."""
    for language in library.BASE:
        was, now = library.names_of(language, old), library.names_of(language, new)
        if any(was[k] != now[k] for k in was.keys() & now.keys()):
            return True
    return False


def _by(items: Iterable[dict], *keys: str) -> dict[Any, dict]:
    return {tuple(x[k] for k in keys) if len(keys) > 1 else x[keys[0]]: x for x in items}


def changes(old: dict, new: dict) -> list[dict]:
    """What is different for whoever uses the library, and whether a program that uses it could stop working."""
    out: list[dict] = []

    def say(text: str, breaks: bool = False) -> None:
        out.append({"text": text, "breaks": breaks})

    def pairs(was: dict[Any, dict], now: dict[Any, dict], called: Callable[[dict], str]) -> Iterator[tuple[dict, dict]]:
        for k in was.keys() - now.keys():
            say(f"{called(was[k])} is gone", True)
        for k in now.keys() - was.keys():
            say(f"{called(now[k])} is new")
        yield from ((was[k], now[k]) for k in was.keys() & now.keys())

    for a, b in pairs(_by(old.get("interfaces", []), "id"), _by(new.get("interfaces", []), "id"), lambda t: f"Interface {t['name']}"):
        if a["name"] != b["name"]:
            say(f"Interface {a['name']} is now called {b['name']}", True)
        if set(a["types"]) != set(b["types"]):
            say(f"Interface {b['name']} covers {'other' if set(a['types']) - set(b['types']) else 'more'} types", bool(set(a["types"]) - set(b["types"])))
        for p, q in pairs(_by(a["properties"], "name"), _by(b["properties"], "name"), lambda p, t=b: f"Property {p['name']} of {t['name']}"):  # type: ignore[misc]
            if p["type"] != q["type"]:
                say(f"Property {p['name']} of {b['name']} was {p['type']} and is now {q['type']}", True)
        for _ in pairs(_by(a.get("links", []), "id", "type_id"), _by(b.get("links", []), "id", "type_id"), lambda x, t=b: f"Link {x['name']} of {t['name']}"):  # type: ignore[misc]
            pass
    for a, b in pairs(_by(old["types"], "id"), _by(new["types"], "id"), lambda t: f"Type {t['name']}"):
        if a["name"] != b["name"]:
            say(f"Type {a['name']} is now called {b['name']}", True)
        if a["key"] != b["key"]:
            say(f"The key of {b['name']} is now {b['key'] or 'not there'}", True)
        for p, q in pairs(_by(a["properties"], "name"), _by(b["properties"], "name"), lambda p, t=b: f"Property {p['name']} of {t['name']}"):  # type: ignore[misc]
            if p["type"] != q["type"]:
                say(f"Property {p['name']} of {b['name']} was {p['type']} and is now {q['type']}", True)
        for x, y in pairs(_by(a["links"], "id", "type_id", "back"), _by(b["links"], "id", "type_id", "back"), lambda x, t=b: f"Link {x['name']} of {t['name']}"):  # type: ignore[misc]
            if x["name"] != y["name"]:
                say(f"Link {x['name']} of {b['name']} is now called {y['name']}", True)
    for a, b in pairs(_by(old["actions"], "name"), _by(new["actions"], "name"), lambda a: f"Action {a['name']}"):
        called = f"action {a['name']}"
        if a["needs_object"] != b["needs_object"] or set(a["applies_to"]) - set(b["applies_to"]) or set(a["one_of"]) - set(b["one_of"]) or bool(a["one_of"]) != bool(b["one_of"]):
            say(f"The {called} is about other types", True)
        elif set(a["applies_to"]) != set(b["applies_to"]) or set(a["one_of"]) != set(b["one_of"]):
            say(f"The {called} is about more types")
        was, now = _by(a["parameters"], "name"), _by(b["parameters"], "name")
        for k in was.keys() - now.keys():
            say(f"Input {k} of the {called} is gone", True)
        for k in now.keys() - was.keys():
            say(f"Input {k} of the {called} is new" + (" and needed" if now[k]["needed"] else ""), now[k]["needed"])
        for k in was.keys() & now.keys():
            p, q = was[k], now[k]
            if any(p[x] != q[x] for x in ("type", "several", "object_type_id")) or q["needed"] and not p["needed"] or set(p["choices"] or ()) - set(q["choices"] or ()):
                say(f"Input {k} of the {called} takes something else", True)
            elif p["needed"] != q["needed"] or set(p["choices"] or ()) != set(q["choices"] or ()):
                say(f"Input {k} of the {called} takes more")
    for a, b in pairs(_by(library.usable(old), "name"), _by(library.usable(new), "name"), lambda f: f"Function {f['name']}"):
        if a["gives"] != b["gives"]:
            say(f"The function {a['name']} gave {a['gives']} and now gives {b['gives']}", True)
        if [(i["name"], i["kind"], i["blank"]) for i in a["inputs"]] != [(i["name"], i["kind"], i["blank"]) for i in b["inputs"]]:
            say(f"The function {a['name']} has other inputs", True)
    for _ in pairs(_by(old["metrics"], "name"), _by(new["metrics"], "name"), lambda m: f"Metric {m['name']}"):
        pass
    if not any(c["breaks"] for c in out) and _moved(old, new):
        say("Something new has nearly the same name as something else, which is now written differently", True)
    return sorted(out, key=lambda c: (not c["breaks"], c["text"]))


def _made_from(what: dict, url: str) -> str:
    """Changes with anything that is in the files, also when DataGram itself writes them differently."""
    return hashlib.sha256("\0".join([*(library.write(x, what, url) for x in library.BASE), *library.for_npm(what, url).values()]).encode()).hexdigest()


def _following(number: str, different: list[dict]) -> str:
    major, minor, patch = map(int, number.split("."))
    if any(c["breaks"] for c in different):
        return f"{major + 1}.0.0"
    return f"{major}.{minor + 1}.0" if different else f"{major}.{minor}.{patch + 1}"


# --------------------------------------------------------------------------- the files
def python_name(name: str) -> str:
    return f"datagram-{name}"


def _module(name: str) -> str:
    return python_name(name).replace("-", "_")


def _file_names(name: str, number: str) -> dict[str, str]:
    return {"python": f"{_module(name)}-{number}-py3-none-any.whl", "typescript": f"{name}-{number}.tgz", "java": f"datagram-{name}-{number}.zip"}


def _zip(files: dict[str, str]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for path, text in files.items():
            about = zipfile.ZipInfo(path, _THEN)
            about.compress_type, about.external_attr = zipfile.ZIP_DEFLATED, 0o644 << 16
            z.writestr(about, text.encode())
    return out.getvalue()


def _wheel(name: str, number: str, what: dict, url: str) -> bytes:
    module, info = _module(name), f"{_module(name)}-{number}.dist-info"
    files = {
        f"{module}/__init__.py": library.write("python", what, url).replace("from datagram_client import", f"from {module} import", 1),
        f"{module}/py.typed": "",
        f"{info}/METADATA": f"Metadata-Version: 2.1\nName: {python_name(name)}\nVersion: {number}\nSummary: A library for one DataGram workspace\nRequires-Python: >=3.10\n",
        f"{info}/WHEEL": "Wheel-Version: 1.0\nGenerator: datagram\nRoot-Is-Purelib: true\nTag: py3-none-any\n"}

    def digest(text: str) -> str:
        return base64.urlsafe_b64encode(hashlib.sha256(text.encode()).digest()).rstrip(b"=").decode()
    record = "".join(f"{path},sha256={digest(text)},{len(text.encode())}\n" for path, text in files.items())
    return _zip({**files, f"{info}/RECORD": f"{record}{info}/RECORD,,\n"})


def _about_npm(name: str, number: str) -> dict:
    return {"name": f"{SCOPE}/{name}", "version": number, "description": "A library for one DataGram workspace", "type": "module", "private": False,
            "exports": {".": {"types": "./index.d.ts", "default": "./index.js"}}, "types": "./index.d.ts", "engines": {"node": ">=18"}}


def _npm(name: str, number: str, what: dict, url: str) -> bytes:
    files = {"package.json": json.dumps(_about_npm(name, number), indent=2) + "\n", **library.for_npm(what, url)}
    files["index.d.ts"] = files["index.d.ts"].replace('"./datagram_client"', f'"{SCOPE}/{name}"', 1)
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as tar:
        for path, text in files.items():
            about = tarfile.TarInfo(f"package/{path}")
            about.size, about.mode = len(text.encode()), 0o644
            tar.addfile(about, io.BytesIO(text.encode()))
    return gzip.compress(out.getvalue(), mtime=0)


def _maven(name: str, number: str, what: dict, url: str) -> bytes:
    pom = f"""<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <groupId>datagram</groupId>
  <artifactId>{name}</artifactId>
  <version>{number}</version>
  <properties>
    <maven.compiler.release>17</maven.compiler.release>
    <project.build.sourceEncoding>UTF-8</project.build.sourceEncoding>
  </properties>
  <build><plugins><plugin>
    <groupId>org.apache.maven.plugins</groupId>
    <artifactId>maven-compiler-plugin</artifactId>
    <version>3.10.1</version>
  </plugin></plugins></build>
</project>
"""
    return _zip({f"datagram-{name}-{number}/pom.xml": pom, f"datagram-{name}-{number}/src/main/java/datagram/{library.FILES['java']}": library.write("java", what, url)})


def files_of(name: str, number: str, what: dict, url: str) -> dict[str, bytes]:
    return {"python": _wheel(name, number, what, url), "typescript": _npm(name, number, what, url), "java": _maven(name, number, what, url)}


# --------------------------------------------------------------------------- who may have which
class Open:
    """Which versions a token may have: those that name nothing which it could not read now."""

    def __init__(self, conn: Connection, ws: str, only: Chosen | None):
        self.only, self.now, self.there = only, P.describe(conn, ws, only), P.describe(conn, ws, view=EVERYTHING)

    def has(self, what: dict) -> bool:
        for part, key in PARTS:
            named = {x[key] for x in what.get(part, [])}
            now, there = ({x[key] for x in of[part]} for of in (self.now, self.there))
            if named & there - now or self.only is not None and part != "interfaces" and named - set(getattr(self.only, part)):
                return False
        now, there, named = ({(t["id"], p["name"]) for t in (*of["types"], *of.get("interfaces", [])) for p in t["properties"]} for of in (self.now, self.there, what))
        return not named & there - now


# --------------------------------------------------------------------------- kept
def _order(number: str) -> tuple[int, ...]:
    return tuple(map(int, number.split(".")))


def _versions(conn: Connection, package_id: str, *more: sa.ColumnElement[Any]) -> list[dict]:
    """The newest first, without the files."""
    v, u = T.library_versions.c, T.users.c
    found = conn.execute(sa.select(v.id, v.number, v.what, v.changes, v.note, v.source, v.made_at, v.withdrawn_at, u.name.label("made_by"), *more)
                         .select_from(T.library_versions.outerjoin(T.users, u.id == v.made_by)).where(v.package_id == package_id)).mappings()
    return sorted(map(dict, found), key=lambda x: _order(x["number"]), reverse=True)


def _package(conn: Connection, ws: str, *which: sa.ColumnElement[bool]) -> dict:
    p = T.library_packages
    found = conn.execute(sa.select(p).where(p.c.workspace_id == ws, *which)).mappings().first()
    if found is None:
        raise ActionError("There is no such package", 404)
    return dict(found)


def _reach(package: dict) -> Chosen | None:
    return None if package["chosen"] is None else Chosen.model_validate(package["chosen"])


def _next(conn: Connection, ws: str, package: dict, versions: list[dict], url: str) -> tuple[dict, dict | None]:
    """What a version would hold now, and what it would be called, or None if it would be the same as the last one."""
    what = P.describe(conn, ws, _reach(package))
    source = _made_from(what, url)
    if not versions:
        return what, {"number": "1.0.0", "changes": [], "source": source}
    last = versions[0]
    if last["source"] == source and last["withdrawn_at"] is None:
        return what, None
    different = changes(last["what"], what)
    return what, {"number": _following(last["number"], different), "changes": different, "source": source}


def _suggested(name: str) -> str:
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    out = "-".join(re.findall(r"[a-z0-9]+", plain))[:40].strip("-")
    return out if re.match(r"[a-z].", out) else "workspace"


# --------------------------------------------------------------------------- the routes
def add_routes(router: APIRouter, rt: Runtime, installer: Callable[..., dict]) -> None:
    """``installer`` is who asks with a token, which pip sends as a password."""
    url = rt.settings.public_url or ""

    @contextmanager
    def owner(ws: str, request: Request) -> Iterator[tuple[Connection, dict]]:
        require_csrf(request)
        user = user_from_request(rt.engine, request)
        try:
            with rt.engine.begin() as conn:
                require_role(conn, ws, user, "owner")
                if Rows.load(conn, ws, None, "viewer").limited:
                    raise ActionError(P.CLOSED, 409)
                yield conn, user
        except ActionError as exc:
            raise HTTPException(exc.status, str(exc)) from exc

    def audit(conn: Connection, ws: str, user: str | None, action: str, target: str, **detail: Any) -> None:
        conn.execute(T.audit_events.insert().values(workspace_id=ws, actor_id=user, action=action, target=target, detail=detail, created_at=T.now()))

    def make(conn: Connection, ws: str, user: dict, package: dict, body: NewVersion | None = None) -> dict:
        """``body`` is None for the first version, which comes with the package and has nothing before it to look at."""
        T.hold(conn, T.library_packages, T.library_packages.c.id == package["id"])
        versions = _versions(conn, package["id"])
        if sum(v["withdrawn_at"] is None for v in versions) >= MAX_VERSIONS:
            raise ActionError(f"A package has at most {MAX_VERSIONS} versions. Withdraw one that no program uses any more", 409)
        what, new = _next(conn, ws, package, versions, url)
        if new is None:
            raise ActionError(f"Nothing is different since {versions[0]['number']}", 409)
        if body and new["number"] != body.number:
            raise ActionError(f"Something changed since you looked. The next version is now {new['number']}", 409)
        if body and body.source != new["source"]:
            raise ActionError("Something else changed since you looked. See what is different now", 409)
        conn.execute(T.library_versions.insert().values(
            id=T.new_id("lbv"), package_id=package["id"], **new, note=" ".join(body.note.split()) if body else "", what=jsonable(what),
            made_by=user["id"], made_at=T.now(), **files_of(package["name"], new["number"], what, url)))
        audit(conn, ws, user["id"], "library.version_made", package["id"], package=package["name"], number=new["number"])
        return new

    @router.get("/workspaces/{ws}/packages")
    def packages(ws: str, request: Request) -> dict:
        with owner(ws, request) as (conn, _):
            p, out = T.library_packages, []
            for x in conn.execute(sa.select(p).where(p.c.workspace_id == ws).order_by(p.c.name)).mappings().all():
                versions = _versions(conn, x["id"])
                out.append({"id": x["id"], "name": x["name"], "only": x["chosen"], "python": python_name(x["name"]), "npm": f"{SCOPE}/{x['name']}",
                            "module": _module(x["name"]), "next": _next(conn, ws, dict(x), versions, url)[1],
                            "versions": [{k: v[k] for k in ("number", "changes", "note", "made_by", "made_at", "withdrawn_at")} for v in versions]})
            name = conn.execute(sa.select(T.workspaces.c.name).where(T.workspaces.c.id == ws)).scalar()
        return jsonable({"items": out, "suggested": _suggested(name or "")})

    @router.post("/workspaces/{ws}/packages")
    def new_package(ws: str, body: NewPackage, request: Request) -> dict:
        p = T.library_packages
        with owner(ws, request) as (conn, user):
            if body.only is not None:
                P.check_chosen(conn, ws, body.only, propose=True)
            T.hold(conn, T.workspaces, T.workspaces.c.id == ws)
            if conn.execute(sa.select(sa.func.count()).select_from(p).where(p.c.workspace_id == ws)).scalar_one() >= MAX_PACKAGES:
                raise ActionError(f"A workspace has at most {MAX_PACKAGES} packages", 409)
            package = {"id": T.new_id("lbp"), "workspace_id": ws, "name": body.name, "chosen": body.only and body.only.model_dump(), "created_at": T.now()}
            try:
                with conn.begin_nested():
                    conn.execute(p.insert().values(**package))
            except IntegrityError as exc:
                raise ActionError(f"There is already a package called {body.name}", 409) from exc
            return {"id": package["id"], **make(conn, ws, user, package)}

    @router.post("/workspaces/{ws}/packages/{package}/versions")
    def new_version(ws: str, package: str, body: NewVersion, request: Request) -> dict:
        with owner(ws, request) as (conn, user):
            return make(conn, ws, user, _package(conn, ws, T.library_packages.c.id == package), body)

    @router.delete("/workspaces/{ws}/packages/{package}/versions/{number}")
    def withdraw(ws: str, package: str, number: str, request: Request) -> dict:
        v = T.library_versions
        with owner(ws, request) as (conn, user):
            found = _package(conn, ws, T.library_packages.c.id == package)
            done = conn.execute(v.update().where(v.c.package_id == package, v.c.number == number, v.c.withdrawn_at.is_(None)).values(
                withdrawn_at=T.now(), python=None, typescript=None, java=None)).rowcount
            if not done:
                raise ActionError("There is no such version", 404)
            audit(conn, ws, user["id"], "library.version_withdrawn", package, package=found["name"], number=number)
        return {"ok": True}

    def handed(body: bytes, file: str) -> Response:
        return Response(body, media_type="application/octet-stream", headers={**NO_STORE, "content-disposition": f'attachment; filename="{file}"'})

    @router.get("/workspaces/{ws}/packages/{package}/versions/{number}/{language}")
    def for_an_owner(ws: str, package: str, number: str, language: library.Language, request: Request) -> Response:
        v = T.library_versions.c
        with owner(ws, request) as (conn, _):
            found = _package(conn, ws, T.library_packages.c.id == package)
            body = conn.execute(sa.select(v[language]).where(v.package_id == package, v.number == number)).scalar()
            if body is None:
                raise ActionError("There is no such version", 404)
        return handed(body, _file_names(found["name"], number)[language])

    # ----------------------------------------------------------------------- as pip and npm ask
    @contextmanager
    def program(g: dict) -> Iterator[Connection]:
        if "user" in g:
            raise HTTPException(403, "A library is installed with the token of a program")
        try:
            with rt.engine.begin() as conn:
                yield conn
        except ActionError as exc:
            raise HTTPException(exc.status, str(exc)) from exc

    def theirs(conn: Connection, g: dict, name: str, *files: sa.ColumnElement[Any]) -> list[dict]:
        """The versions that this token may have, and an answer that says why if there are none."""
        found = _package(conn, g["workspace_id"], T.library_packages.c.name == name)
        there = [v for v in _versions(conn, found["id"], *files) if v["withdrawn_at"] is None]
        may = Open(conn, g["workspace_id"], g["only"])
        out = [v for v in there if may.has(v["what"])]
        if there and not out:
            raise ActionError("Every version names something that this token does not open. An owner can make a new version, or a package for the token", 403)
        return out

    def one(g: dict, name: str, language: library.Language, file: str) -> Response:
        with program(g) as conn:
            v = next((v for v in theirs(conn, g, name, T.library_versions.c[language]) if _file_names(name, v["number"])[language] == file), None)
            if v is None:
                raise ActionError("There is no such file", 404)
            audit(conn, g["workspace_id"], None, "library.installed", name, number=v["number"], language=language, through=g["name"])
        return handed(v[language], file)

    @router.get("/v1/packages/python/simple/{name}/")
    def python_index(name: str, g: dict = Depends(installer)) -> Response:
        plain = re.sub(r"[-_.]+", "-", name).lower().removeprefix("datagram-")
        with program(g) as conn:
            links = []
            for v in theirs(conn, g, plain, T.library_versions.c.python):
                file = _file_names(plain, v["number"])["python"]
                links.append(f'<a href="../../files/{plain}/{file}#sha256={hashlib.sha256(v["python"]).hexdigest()}" data-requires-python="&gt;=3.10">{html.escape(file)}</a><br>')
        return HTMLResponse(f'<!DOCTYPE html><html><head><meta name="pypi:repository-version" content="1.0"></head><body>{"".join(links)}</body></html>', headers=NO_STORE)

    @router.get("/v1/packages/python/files/{name}/{file}")
    def python_file(name: str, file: str, g: dict = Depends(installer)) -> Response:
        return one(g, name, "python", file)

    @router.get("/v1/packages/npm/@datagram/{name}")  # npm writes the slash as %2f, which arrives here as a slash
    def npm_index(name: str, request: Request, g: dict = Depends(installer)) -> Response:
        base = (url or str(request.base_url)).rstrip("/")
        with program(g) as conn:
            found = theirs(conn, g, name, T.library_versions.c.typescript)
            if not found:
                raise ActionError("Every version was withdrawn", 404)
            versions = {v["number"]: {**_about_npm(name, v["number"]), "dist": {
                "tarball": f"{base}/api/dg/v1/packages/npm/{SCOPE}/{name}/-/{_file_names(name, v['number'])['typescript']}",
                "shasum": hashlib.sha1(v["typescript"], usedforsecurity=False).hexdigest(),
                "integrity": "sha512-" + base64.b64encode(hashlib.sha512(v["typescript"]).digest()).decode()}} for v in found}
            times = {v["number"]: v["made_at"].isoformat() for v in found}
        return JSONResponse({"name": f"{SCOPE}/{name}", "dist-tags": {"latest": found[0]["number"]}, "versions": versions, "time": times}, headers=NO_STORE)

    @router.get("/v1/packages/npm/@datagram/{name}/-/{file}")
    def npm_file(name: str, file: str, g: dict = Depends(installer)) -> Response:
        return one(g, name, "typescript", file)

    @router.get("/v1/packages/java/{name}/{file}")
    def java_file(name: str, file: str, g: dict = Depends(installer)) -> Response:
        return one(g, name, "java", file)

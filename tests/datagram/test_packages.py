"""Numbered versions of the library, installed with the tools that developers use."""
from __future__ import annotations

import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import zipfile

import sqlalchemy as sa
import pytest
from fastapi.testclient import TestClient

from dragdata.datagram import db as T
from dragdata.datagram import library, packages

from . import test_by_function as base
from .conftest import H
from .test_agent_access import _token
from .test_by_function import OWES, _code
from .test_library import NASTY, ROOT, TSC, _compiles, _needs, address  # noqa: F401

w = base.w


def _packages(w):
    return w.call("GET", "packages")["items"]


def _new(w, name="acme", **more):
    return w.call("POST", "packages", {"name": name, **more})


def _next(w, note="", status=200):
    p = _packages(w)[0]
    return w.call("POST", f"packages/{p['id']}/versions", {"number": p["next"]["number"], "source": p["next"]["source"], "note": note}, status)


def _ask(w, token, path, status=200, basic=False):
    how = {"auth": ("__token__", token)} if basic else {"headers": {"authorization": f"Bearer {token}"} if token else {}}
    r = TestClient(w.dg.app).get(f"/api/dg/v1/packages/{path}", **how)
    assert r.status_code == status, r.text
    return r


def _only(w, *types, **more):
    return {"types": [w.types[t]["id"] for t in types], "actions": [], "functions": [], "metrics": [], **more}


def _run(*command, cwd, **env):
    r = subprocess.run(command, cwd=cwd, capture_output=True, text=True, timeout=300, env={**os.environ, **env})
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout


# --------------------------------------------------------------------------- the tools
def test_pip_installs_a_version_that_can_be_used(w, tmp_path, address):  # noqa: F811
    _needs(importlib.util.find_spec("pip") is not None, "pip")
    assert _new(w)["number"] == "1.0.0"
    token = _token(w)["token"]
    index = address.replace("http://", f"http://__token__:{token}@") + "/api/dg/v1/packages/python/simple/"
    _run(sys.executable, "-m", "pip", "install", "--isolated", "--no-input", "--disable-pip-version-check", "--no-cache-dir", "--index-url", index, "--target", str(tmp_path / "libs"),
         "datagram-acme==1.0.0", cwd=tmp_path)
    assert (tmp_path / "libs" / "datagram_acme" / "py.typed").exists()
    (tmp_path / "app.py").write_text("import importlib.metadata as m\nfrom datagram_acme import DataGram, Invoice\ndg = DataGram(url=__import__('os').environ['ADDRESS'])\n"
                                     "print(m.version('datagram-acme'), dg.objects(Invoice).count())\n")
    out = _run(sys.executable, "app.py", cwd=tmp_path, PYTHONPATH=str(tmp_path / "libs"), DATAGRAM_TOKEN=token, ADDRESS=address)
    assert out.split() == ["1.0.0", "4"]
    with w.dg.rt.engine.connect() as conn:
        a = T.audit_events.c
        said = conn.execute(sa.select(a.detail).where(a.workspace_id == w.ws, a.action == "library.installed")).scalars().all()
    assert [(d["number"], d["language"]) for d in said] == [("1.0.0", "python")]


def test_npm_installs_a_version_that_node_and_the_compiler_can_use(w, tmp_path, address):  # noqa: F811
    _needs(shutil.which("npm") is not None, "npm")
    _code(w, OWES)
    _new(w)
    token = _token(w)["token"]
    (tmp_path / ".npmrc").write_text(f"@datagram:registry={address}/api/dg/v1/packages/npm/\n//{address.removeprefix('http://')}/api/dg/v1/packages/npm/:_authToken={token}\n")
    (tmp_path / "package.json").write_text('{"type": "module", "private": true}')
    _run("npm", "install", "--no-audit", "--no-fund", "--cache", str(tmp_path / "cache"), "@datagram/acme@^1.0.0", cwd=tmp_path)
    app = ('import { Customer, DataGram, Invoice } from "@datagram/acme";\nconst dg = new DataGram({ token: process.env.TOKEN!, url: process.env.ADDRESS! });\n'
           'const c = await dg.objects(Customer).get("C1");\nconst owes: string | null = await dg.functions.owes({ customer: c! });\n'
           'const first: number | null = (await dg.objects(Invoice).get("I1"))!.amount;\nconsole.log(await dg.objects(Invoice).count(), owes, first);\n')
    (tmp_path / "app.ts").write_text(app)
    (tmp_path / "app.js").write_text(app.replace("!", "").replace(": string | null", "").replace(": number | null", ""))
    assert _run("node", "app.js", cwd=tmp_path, TOKEN=token, ADDRESS=address).split() == ["4", "600", "100"]
    _compiles(tmp_path)


def test_the_javascript_is_made_from_the_typescript():
    _needs(TSC.exists(), "the TypeScript compiler")
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import build_client_js
    finally:
        sys.path.pop(0)
    for name, text in build_client_js.compiled().items():
        assert (build_client_js.HERE / name).read_text(encoding="utf-8") == text, "run python scripts/build_client_js.py"


def test_no_name_becomes_code_in_a_package(tmp_path):
    files = packages.files_of("odd", "1.0.0", NASTY, "https://x.example/")
    assert files == packages.files_of("odd", "1.0.0", NASTY, "https://x.example/")
    for name, text in library.for_npm(NASTY, "https://x.example/").items():
        assert all(c.isprintable() or c == "\n" for c in text)
        (tmp_path / name).write_text(text)
    if node := shutil.which("node"):
        (tmp_path / "index.js").rename(tmp_path / "index.mjs")
        subprocess.run([node, "--check", str(tmp_path / "index.mjs")], check=True, timeout=60)
    _compiles(tmp_path)
    java = zipfile.ZipFile(io.BytesIO(files["java"]))
    assert java.namelist() == ["datagram-odd-1.0.0/pom.xml", "datagram-odd-1.0.0/src/main/java/datagram/DataGramClient.java"]


# --------------------------------------------------------------------------- numbers
def test_the_number_says_what_is_different(w):
    _new(w)
    assert _packages(w)[0]["next"] is None
    p = _packages(w)[0]["id"]
    assert "Nothing is different since 1.0.0" in str(w.call("POST", f"packages/{p}/versions", {"number": "1.0.1", "source": "x"}, 409))
    _code(w, OWES)
    new = _packages(w)[0]["next"]
    assert (new["number"], new["changes"]) == ("1.1.0", [{"text": "Function owes is new", "breaks": False}])
    w.call("PUT", f"ontology/types/{w.types['Invoice']['id']}/properties", {"name": "remark", "type": "text"})  # which has the same number
    stale = w.call("POST", f"packages/{p}/versions", {"number": "1.1.0", "source": new["source"]}, 409)
    assert "Something else changed" in str(stale) and len(_packages(w)[0]["next"]["changes"]) == 2
    assert "now 1.1.0" in str(w.call("POST", f"packages/{p}/versions", {"number": "2.0.0", "source": new["source"]}, 409))
    for nothing in ({}, {"source": ""}):  # which would make a version of what nobody looked at
        w.call("POST", f"packages/{p}/versions", {"number": "1.1.0", **nothing}, 422)
    _next(w, "With  what a customer owes")
    invoice = w.types["Invoice"]["id"]
    w.call("POST", f"ontology/types/{invoice}/rename-property", {"property": "state", "to": "status"})
    new = _packages(w)[0]["next"]
    assert new["number"] == "2.0.0" and {"text": "Property state of Invoice is gone", "breaks": True} in new["changes"]
    _next(w)
    assert [(v["number"], v["note"]) for v in _packages(w)[0]["versions"]] == [("2.0.0", ""), ("1.1.0", "With what a customer owes"), ("1.0.0", "")]


def test_what_could_stop_a_program():
    def of(**more):
        return {"types": [{"id": "t", "name": "Invoice", "description": "", "key": "no", "links": [],
                           "properties": [{"name": "no", "type": "text", "description": ""}, *more.get("props", [])]}],
                "actions": more.get("actions", []), "functions": more.get("functions", []), "metrics": [], "version": "x"}

    def said(a, b):
        return [(c["text"], c["breaks"]) for c in packages.changes(a, b)]

    def prop(name, kind="text"):
        return {"name": name, "type": kind, "description": ""}
    assert said(of(), of()) == []
    assert said(of(), of(props=[prop("amount")])) == [("Property amount of Invoice is new", False)]
    assert said(of(props=[prop("amount")]), of(props=[prop("amount", "decimal")])) == [("Property amount of Invoice was text and is now decimal", True)]
    # "a b" comes first now, so it takes the name that "a-b" had
    moved = ("Something new has nearly the same name as something else, which is now written differently", True)
    assert said(of(props=[prop("a-b")]), of(props=[prop("a b"), prop("a-b")])) == [moved, ("Property a b of Invoice is new", False)]
    assert said(of(props=[prop("a-b")]), of(props=[prop("a-b"), prop("a b")])) == [("Property a b of Invoice is new", False)]
    ask = {"name": "raise", "title": "Raise", "description": "", "applies_to": ["t"], "needs_object": True, "one_of": [],
           "parameters": [{"name": "limit", "type": "number", "choices": None, "several": False, "object_type_id": None, "description": "", "needed": False}]}
    needed = {**ask, "parameters": [{**ask["parameters"][0], "needed": True}]}
    assert said(of(actions=[ask]), of(actions=[needed])) == [("Input limit of the action raise takes something else", True)]
    assert said(of(actions=[needed]), of(actions=[ask])) == [("Input limit of the action raise takes more", False)]
    first = {**ask, "parameters": [{**ask["parameters"][0], "name": "LIMIT"}, *ask["parameters"]]}
    assert said(of(actions=[ask]), of(actions=[first]))[0] == moved and said(of(actions=[ask]), of(actions=[{**ask, "name": "RAISE"}, ask]))[0] == moved
    assert said(of(actions=[{**ask, "parameters": []}]), of(actions=[ask])) == [("Input limit of the action raise is new", False)]
    f = {"name": "f", "description": "", "gives": "number", "inputs": [{"name": "a", "kind": "text", "blank": False}]}
    assert said(of(functions=[f]), of(functions=[{**f, "gives": "text"}]))[0] == ("The function f gave number and now gives text", True)


def test_a_property_that_comes_back_takes_no_name_unnoticed(w):
    invoice = w.types["Invoice"]["id"]
    for name in ("aB", "a_b"):
        w.call("PUT", f"ontology/types/{invoice}/properties", {"name": name, "type": "text"})
    w.call("PUT", f"ontology/types/{invoice}/visibility", {"property": "aB", "visible_to": "editor"})
    _new(w)
    w.call("PUT", f"ontology/types/{invoice}/visibility", {"property": "aB", "visible_to": "viewer"})
    assert _packages(w)[0]["next"]["number"] == "2.0.0"


@pytest.mark.parametrize("language", ["python", "typescript", "java"])
def test_every_name_has_its_own_place(language):
    """Two things under one key would hide that one of them is written differently."""
    seen, real = [], library.Names.new

    def new(self, name, style, about=None):
        out = real(self, name, style, about)
        seen.append(((self.of, name if about is None else about), out))
        return out
    with pytest.MonkeyPatch.context() as m:
        m.setattr(library.Names, "new", new)
        assert library.names_of(language, NASTY) == dict(seen)
    assert len(seen) == len(dict(seen)) > 20


# --------------------------------------------------------------------------- who gets what
def test_a_token_gets_only_versions_that_name_nothing_closed_to_it(w):
    _new(w)
    _new(w, "invoices", only=_only(w, "Invoice"))
    whole = _token(w)["token"]
    few = w.call("POST", "agent-tokens", {"name": "few", "scopes": ["read"], "expires_in_days": 5, "only": _only(w, "Invoice")})["token"]
    _ask(w, whole, "npm/@datagram/acme")
    _ask(w, whole, "npm/@datagram/invoices")
    _ask(w, few, "npm/@datagram/invoices")
    assert "does not open" in _ask(w, few, "npm/@datagram/acme", 403).json()["detail"]
    _ask(w, few, "python/simple/datagram-acme/", 403, basic=True)
    _ask(w, few, "npm/@datagram/acme/-/acme-1.0.0.tgz", 403)
    w.call("PUT", f"ontology/types/{w.types['Invoice']['id']}/visibility", {"property": "amount", "visible_to": "editor"})
    for path in ("npm/@datagram/acme", "npm/@datagram/invoices/-/invoices-1.0.0.tgz", "python/files/acme/datagram_acme-1.0.0-py3-none-any.whl", "java/acme/datagram-acme-1.0.0.zip"):
        _ask(w, whole, path, 403)  # the name is closed to programs now
    p = next(p for p in _packages(w) if p["name"] == "acme")
    assert p["next"]["number"] == "2.0.0"
    _next(w)
    assert list(_ask(w, whole, "npm/@datagram/acme").json()["versions"]) == ["2.0.0"]
    listed = _ask(w, whole, "python/simple/datagram-acme/", basic=True).text
    assert "2.0.0" in listed and "1.0.0-py3" not in listed


def test_a_strange_token_or_another_workspace_gets_nothing(w):
    _new(w)
    _ask(w, None, "npm/@datagram/acme", 401)
    _ask(w, "dgat_wrong", "python/simple/datagram-acme/", 401, basic=True)
    r = TestClient(w.dg.app).get("/api/dg/v1/packages/npm/@datagram/acme", headers={"authorization": "Basic nonsense!"})
    assert r.status_code == 401
    # a password opens nothing but the packages
    assert TestClient(w.dg.app).get("/api/dg/v1/ontology", auth=("x", _token(w)["token"])).status_code == 401
    other = w.dg.workspace("Other")
    made = w.c.post(f"/api/dg/workspaces/{other}/agent-tokens", json={"name": "o", "scopes": ["read"], "expires_in_days": 5}, headers=H).json()
    _ask(w, made["token"], "npm/@datagram/acme", 404)


def test_only_an_owner_makes_and_withdraws_a_version(w):
    _new(w)
    p = _packages(w)[0]["id"]
    for role in ("viewer", "editor"):
        other = w.member(f"{role}@example.com", role)
        assert other.get(f"/api/dg/workspaces/{w.ws}/packages").status_code == 403
        assert other.get(f"/api/dg/workspaces/{w.ws}/packages/{p}/versions/1.0.0/java").status_code == 403
        w.call("DELETE", f"packages/{p}/versions/1.0.0", status=403, client=other)
    assert w.c.get(f"/api/dg/workspaces/{w.ws}/packages/{p}/versions/1.0.0/java").status_code == 200
    w.call("DELETE", f"packages/{p}/versions/1.0.0")
    token = _token(w)["token"]
    _ask(w, token, "npm/@datagram/acme", 404)
    _ask(w, token, "npm/@datagram/acme/-/acme-1.0.0.tgz", 404)
    assert "<a" not in _ask(w, token, "python/simple/datagram-acme/", basic=True).text
    assert w.c.get(f"/api/dg/workspaces/{w.ws}/packages/{p}/versions/1.0.0/java").status_code == 404
    w.call("DELETE", f"packages/{p}/versions/1.0.0", status=404)
    assert _packages(w)[0]["next"]["number"] == "1.0.1"  # the number is not used again
    _next(w)
    assert list(json.loads(_ask(w, token, "npm/@datagram/acme").text)["versions"]) == ["1.0.1"]


def test_a_package_has_a_name_of_its_own(w):
    assert w.call("GET", "packages")["suggested"]
    _new(w)
    w.call("POST", "packages", {"name": "acme"}, 409)
    for bad in ("Acme", "a", "../x", "a--b", "1a", "a_b"):
        w.call("POST", "packages", {"name": bad}, 422)
    w.call("POST", "packages", {"name": "none", "only": _only(w, "Invoice", metrics=["nothing"])}, 422)
    assert [p["name"] for p in _packages(w)] == ["acme"]
    assert packages._suggested("Asha & Söhne") == "asha-sohne" and packages._suggested("आशा") == "workspace"

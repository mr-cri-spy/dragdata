"""Hand your own Python functions to DataGram, with any library you like.

Copy this one file next to your code. It needs Python 3.10 or newer and nothing else:

    import os
    from datagram_functions import Functions

    app = Functions(key=os.environ["DATAGRAM_KEY"])

    @app.function
    def credit_risk(amount: float, days_late: int) -> float:
        \"""How likely it is that this is never paid, from 0 to 1.\"""
        return float(model.predict_proba([[amount, days_late]])[0][1])

    if __name__ == "__main__":
        app.run(port=8000)   # to try it on your own computer

``app`` is a WSGI application, so any host for Python web programs runs it, such as ``gunicorn yourfile:app``. It has to be
reached over HTTPS. Then open Integrations in DataGram, choose "Functions on your server", and give its address and the key.

* An input is an ``int``, ``float``, ``Decimal``, ``str``, ``date`` or ``bool``, and is never blank.
* The answer is one of these, or a list of them. Write ``float | None`` where there may be none.
* The same question can come more than once, so a function should work something out, and not order or book anything.
* Whoever has the key can call every function here. Make a long one, for example with ``python -c "import secrets; print(secrets.token_urlsafe(32))"``.
"""
from __future__ import annotations

import hmac
import inspect
import json
import logging
import math
import re
import types
import typing
from collections.abc import Callable, Iterable
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

log = logging.getLogger("datagram_functions")
_KINDS: dict[Any, str] = {bool: "yesno", int: "number", float: "number", Decimal: "number", str: "text", date: "date"}
_NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")
_MOST_INPUTS, _MOST_BYTES = 10, 512 * 1024


class _Refused(Exception):
    def __init__(self, status: str, why: str):
        super().__init__(why)
        self.status = status


class Functions:
    """The functions that DataGram may call, and the web application that answers it."""

    def __init__(self, key: str):
        if not re.fullmatch(r"[!-~]{16,}", key or ""):
            raise ValueError("The key needs at least 16 letters, digits or signs, without spaces")
        self._key = key.encode()
        self._functions: dict[str, tuple[Callable[..., Any], dict[str, Any], Any, bool, bool, str]] = {}

    def function(self, f: Callable[..., Any]) -> Callable[..., Any]:
        """Offer ``f`` to DataGram. Used as ``@app.function``. The function itself stays as it is."""
        name, hints = f.__name__, typing.get_type_hints(f)
        inputs = inspect.signature(f).parameters
        if not _NAME.fullmatch(name):
            raise TypeError(f"{name}: a name has up to 40 small letters, digits and _, and begins with a letter")
        if name in self._functions:
            raise TypeError(f"There are two functions called {name}")
        if not 1 <= len(inputs) <= _MOST_INPUTS:
            raise TypeError(f"{name} needs 1 to {_MOST_INPUTS} inputs")
        for p in inputs.values():
            if p.kind is not p.POSITIONAL_OR_KEYWORD or p.default is not p.empty:
                raise TypeError(f"{name}: {p.name} has to be a plain input, without a star or a value to start with")
            if not _NAME.fullmatch(p.name):
                raise TypeError(f"{name}: the input {p.name} needs a name of small letters, digits and _")
            if hints.get(p.name) not in _KINDS:
                raise TypeError(f"{name}: say what {p.name} is: int, float, Decimal, str, date or bool")
        one, blank = _without_none(hints.get("return"))
        if many := typing.get_origin(one) is list and not blank:
            one, blank = _without_none(typing.get_args(one)[0])
        if one not in _KINDS:
            raise TypeError(f"{name}: say what it gives: int, float, Decimal, str, date, bool, or a list of one of them such as list[float]")
        self._functions[name] = f, {n: hints[n] for n in inputs}, one, many, blank, " ".join((inspect.getdoc(f) or "").split())[:200]
        return f

    # ----------------------------------------------------------------------- what DataGram asks
    def __call__(self, environ: dict[str, Any], start_response: Callable[..., Any]) -> Iterable[bytes]:
        try:
            status, body = "200 OK", self._answer(environ)
        except _Refused as exc:
            status, body = exc.status, json.dumps({"error": str(exc)})
        out = body.encode()
        head = [("Content-Type", "application/json"), ("Content-Length", str(len(out))), ("Cache-Control", "no-store")]
        start_response(status, head)
        return [out]

    def _answer(self, environ: dict[str, Any]) -> str:
        question = self._question(environ)  # first, as a connection that closes with something unread is reset and the reason may not arrive
        said = environ.get("HTTP_AUTHORIZATION", "").encode("latin-1", "replace")
        if not hmac.compare_digest(said, b"Bearer " + self._key):
            raise _Refused("401 Unauthorized", "The key is wrong")
        name, method = environ.get("PATH_INFO", "").strip("/"), environ.get("REQUEST_METHOD")
        if method not in ("GET", "POST") or (method == "POST") != bool(name):
            raise _Refused("405 Method Not Allowed", "Use GET for the list and POST to call a function")
        if not name:
            return json.dumps({"datagram_functions": 1, "functions": [self._described(n) for n in self._functions]})
        if name not in self._functions:  # not 404: DataGram takes that for "nothing is known about this"
            raise _Refused("410 Gone", f"There is no function {name}")
        f, inputs, one, many, blank, _ = self._functions[name]
        given = self._given(question, inputs)
        try:
            out = f(**given)
            return json.dumps({"gives": None}) if out is None and blank and not many else f'{{"gives": {_written(out, one, many, blank)}}}'
        except Exception as exc:  # whatever went wrong is for the log of this server, as it can hold values
            log.exception("%s failed", name)
            raise _Refused("500 Internal Server Error", f"{name} failed. The log of its server says why") from exc

    def _described(self, name: str) -> dict[str, Any]:
        _, inputs, one, many, blank, about = self._functions[name]
        gives = _KINDS[one] + (" | None" if blank else "")
        return {"name": name, "about": about, "inputs": [{"name": n, "kind": _KINDS[t]} for n, t in inputs.items()], "gives": f"list[{gives}]" if many else gives}

    @staticmethod
    def _question(environ: dict[str, Any]) -> bytes | None:
        """What was sent, or None if it is too long."""
        try:
            size = int(environ.get("CONTENT_LENGTH") or 0)
        except ValueError:
            size = -1
        return environ["wsgi.input"].read(size) if 0 < size <= _MOST_BYTES else None if size else b""

    @staticmethod
    def _given(question: bytes | None, inputs: dict[str, Any]) -> dict[str, Any]:
        if question is None:
            raise _Refused("413 Content Too Large", "The question is too long")
        try:
            doc = json.loads(question, parse_float=Decimal)
        except (ValueError, RecursionError, InvalidOperation) as exc:
            raise _Refused("400 Bad Request", "The question has to be JSON") from exc
        if not isinstance(doc, dict) or doc.keys() != inputs.keys():
            raise _Refused("400 Bad Request", f"It takes {', '.join(inputs)}")
        try:
            return {n: _read(doc[n], t) for n, t in inputs.items()}
        except (ValueError, TypeError, OverflowError, InvalidOperation) as exc:
            raise _Refused("400 Bad Request", "A value is of the wrong kind") from exc

    def run(self, port: int = 8000, host: str = "127.0.0.1") -> None:
        """Answer on this computer, to try it. Behind HTTPS on a real server use one made for that, such as gunicorn."""
        from socketserver import ThreadingMixIn
        from wsgiref.simple_server import WSGIServer, make_server

        class Server(ThreadingMixIn, WSGIServer):
            daemon_threads = True
        with make_server(host, port, self, server_class=Server) as server:
            print(f"{len(self._functions)} functions on http://{host}:{server.server_port}/")
            server.serve_forever()


def _without_none(t: Any) -> tuple[Any, bool]:
    if typing.get_origin(t) in (typing.Union, types.UnionType):
        left = [x for x in typing.get_args(t) if x is not type(None)]
        if len(left) == 1 and len(typing.get_args(t)) == 2:
            return left[0], True
    return t, False


def _read(v: Any, t: Any) -> Any:
    """A value of the question as the function wants it."""
    if t in (int, float, Decimal):
        if isinstance(v, bool) or not isinstance(v, int | Decimal):
            raise TypeError
        if isinstance(v, Decimal) and not -400 < v.adjusted() < 300:  # which would take very long to write out as a whole number
            raise ValueError
        if t is int and v != int(v):
            raise ValueError
        return t(v)
    if not isinstance(v, bool if t is bool else str):
        raise TypeError
    return date.fromisoformat(v) if t is date else v


def _written(v: Any, t: Any, many: bool, blank: bool) -> str:
    """What a function gave, as JSON. It has to be what the function says that it gives."""
    if many:
        if hasattr(v, "tolist"):  # an array of numpy or a column of pandas
            v = v.tolist()
        if not isinstance(v, list | tuple):
            raise TypeError("it did not give a list")
        return "[" + ", ".join(_written(x, t, False, blank) for x in v) + "]"
    if v is None and blank:
        return "null"
    if not isinstance(v, (*_KINDS, datetime)) and hasattr(v, "item"):  # a single value of numpy
        v = v.item()
    kind = _KINDS[t]
    if kind == "number" and isinstance(v, int | float | Decimal) and not isinstance(v, bool):
        if not math.isfinite(v):
            raise ValueError("it gave a number that is none, such as nan. Give None instead, and say so with | None")
        return f"{v:f}" if isinstance(v, Decimal) else repr(int(v)) if isinstance(v, int) else repr(float(v))
    if kind == "date" and isinstance(v, date):
        return json.dumps((v.date() if isinstance(v, datetime) else v).isoformat())
    if (kind == "text" and isinstance(v, str)) or (kind == "yesno" and isinstance(v, bool)):
        return json.dumps(v)
    raise TypeError(f"it gave a {type(v).__name__}, and it is said to give a {t.__name__}")

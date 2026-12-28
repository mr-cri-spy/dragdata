"""The free TDS check: a page that reads the files on the person's own computer.

The page gets Python (Pyodide) and the rules below as a zip file, and works offline from then on. No route here takes a file,
and the browser is told not to let the page send anything (``PAGE_CSP``).
"""
from __future__ import annotations

import functools
import hashlib
import importlib.metadata
import io
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
# What tds_check.py needs of this package. Nothing else may be imported by it: see test_tds_check.py.
MODULES = ("../__init__", "__init__", "areas", "cashflow", "cashflow_bank", "content", "profiling", "extract/__init__", "extract/tabular",
           "lists", "places", "tds", "tds_check", "tds_files", "tds_paper", "tds_shape")
PACKAGES = ("openpyxl", "et_xmlfile")  # to read and write Excel. Both are only Python (MIT)

_COMMON = ("default-src 'none'", "base-uri 'none'", "form-action 'none'", "frame-ancestors 'none'", "object-src 'none'")
PAGE_CSP = "; ".join([*_COMMON, "script-src 'self'", "style-src 'self' 'unsafe-inline'", "img-src 'self' data:", "font-src 'self' data:",
                      "connect-src 'none'", "worker-src 'self'"])
# The worker loads Python once. It has a policy of its own, since only it may run WebAssembly.
WORKER_CSP = "; ".join([*_COMMON, "script-src 'self' 'wasm-unsafe-eval'", "connect-src 'self'"])
PAGE = "tds-check.html"
WORKER = "tds-check-worker"


@functools.lru_cache(maxsize=1)
def rules() -> tuple[bytes, str]:
    """The zip file with the rules, and a tag that changes when they do."""
    found: dict[str, bytes] = {}
    for name in MODULES:
        path = (HERE / f"{name}.py").resolve()
        found[path.relative_to(HERE.parent.parent).as_posix()] = path.read_bytes()
    for package in PACKAGES:
        for f in importlib.metadata.files(package) or ():
            inside = f.as_posix()
            if inside.endswith(".py") or "licen" in inside.lower():
                found[inside] = Path(str(f.locate())).read_bytes()
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as box:
        for name, data in sorted(found.items()):
            box.writestr(zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0)), data, zipfile.ZIP_DEFLATED)
    return out.getvalue(), f'"{hashlib.sha256(out.getvalue()).hexdigest()[:32]}"'

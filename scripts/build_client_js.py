"""Write ``client_base.js`` and ``client_base.d.ts`` from ``client_base.ts``, for the package that npm installs.

Node does not run TypeScript from ``node_modules``, and the server that makes the package has no compiler. So the fixed part of
the library is compiled here, and a test says when that was forgotten. Needs ``npm ci`` in ``frontend``.

    python scripts/build_client_js.py
"""
from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / "src" / "dragdata" / "datagram"
TSC = ROOT / "frontend" / "node_modules" / "typescript" / "bin" / "tsc"  # run by node, because Windows cannot start it by itself


def compiled() -> dict[str, str]:
    """The two files as the compiler gives them now."""
    with tempfile.TemporaryDirectory() as to:
        common = ["node", str(TSC), str(HERE / "client_base.ts"), "--target", "es2022", "--module", "es2022", "--moduleResolution", "bundler", "--strict",
                  "--lib", "es2022,dom,dom.iterable", "--outDir", to]
        subprocess.run([*common, "--removeComments"], check=True)
        subprocess.run([*common, "--declaration", "--emitDeclarationOnly"], check=True)
        return {f"client_base{end}": (Path(to) / f"client_base{end}").read_text(encoding="utf-8") for end in (".js", ".d.ts")}


if __name__ == "__main__":
    for name, text in compiled().items():
        (HERE / name).write_text(text, encoding="utf-8")

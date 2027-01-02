"""Make the folder dist/DataGram with the program in it, for the kind of computer that this runs on.

    pip install . pyinstaller && python scripts/build_desktop.py

The web app has to be built first (npm run build in frontend/), and the package installed with it."""
import os
from pathlib import Path

import PyInstaller.__main__

ROOT = Path(__file__).resolve().parents[1]
if not (ROOT / "src/dragdata/static/app/index.html").exists():
    raise SystemExit("Build the web app first: npm run build in frontend/")
PyInstaller.__main__.run([
    str(ROOT / "scripts/desktop_entry.py"), "--name", "DataGram", "--console", "--noconfirm", "--clean",
    "--paths", str(ROOT / "src"), "--collect-data", "dragdata", "--collect-submodules", "dragdata", "--collect-submodules", "uvicorn",
    "--copy-metadata", "paramiko",  # it asks for its own version
    # Some modules read a file of the program: the free check, and the one for a company's own server.
    "--add-data", f"{ROOT / 'src/dragdata/datagram/*.py'}{os.pathsep}dragdata/datagram",
    "--python-option", "X utf8", "--distpath", str(ROOT / "dist"), "--workpath", str(ROOT / "build/desktop"), "--specpath", str(ROOT / "build")])

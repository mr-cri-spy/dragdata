"""Use the finished program as a person would: start it, sign in, load a file, back up, and take the backup over on an empty computer.

    python scripts/desktop_check.py dist/DataGram/DataGram.exe
"""
from __future__ import annotations

import hashlib
import http.cookiejar
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

CSV = "invoice,customer,amount\nINV-1,Asha Traders,1200\nINV-2,Bäcker & Söhne,800\n".encode()
EMAIL = "owner@example.com"


class Copy:
    """One computer's DataGram."""

    def __init__(self, command: list[str], home: Path):
        self.command, self.env = command, {**os.environ, "DATAGRAM_HOME": str(home), "BROWSER": "true", "PYTHONUNBUFFERED": "1"}
        self.web = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def say(self, *args: str, good: bool = True) -> str:
        r = subprocess.run([*self.command, *args], env=self.env, capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL, timeout=120)
        assert (r.returncode == 0) == good, r.stdout + r.stderr
        return r.stdout + r.stderr

    def start(self, first: bool) -> str:
        self.p = subprocess.Popen(self.command, env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8")
        if first:
            self.p.stdin.write(f"{EMAIL}\n")
            self.p.stdin.flush()
        said = ""
        while "Your data is in" not in said:
            line = self.p.stdout.readline()
            assert line, f"It stopped: {said}"
            said += line
        self.base = re.search(r"http://localhost:\d+", said).group()
        for _ in range(120):
            try:
                assert json.load(self.web.open(f"{self.base}/health", timeout=5))["mode"] == "datagram"
                return said
            except OSError:
                time.sleep(0.5)
        raise AssertionError("It did not answer")

    def stop(self) -> None:
        self.p.kill()  # what closing the window does
        self.p.wait(30)

    def ask(self, method: str, path: str, body: dict | None = None):
        r = urllib.request.Request(f"{self.base}/api/dg/{path}", method=method, data=None if body is None else json.dumps(body).encode(),
                                   headers={"content-type": "application/json", "x-datagram-client": "web"})
        return json.load(self.web.open(r, timeout=30))

    def files(self, ws: str) -> list[dict]:
        found = self.ask("GET", f"workspaces/{ws}/files")
        return found.get("items", found) if isinstance(found, dict) else found

    def until_loaded(self, ws: str, file: str) -> None:
        runs: list[dict] = []
        for _ in range(60):
            runs = self.ask("GET", f"workspaces/{ws}/sources")["items"][0]["runs"]
            if any(r["status"] == "loaded" and file in r["message"] for r in runs):
                return
            time.sleep(1)
        raise AssertionError(f"{file} was not loaded: {runs}")


def main(command: list[str]) -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        one, two, kept = Copy(command, Path(tmp) / "one"), Copy(command, Path(tmp) / "two"), Path(tmp) / "kept"
        try:
            word = re.search(r"^    (\S+)$", one.start(first=True), re.M).group(1)
            one.ask("POST", "auth/login", {"email": EMAIL, "password": word})
            assert "<div id=" in one.web.open(f"{one.base}/app/").read().decode()
            ws = one.ask("POST", "workspaces", {"name": "Kept"})["id"]
            batch = one.ask("POST", f"workspaces/{ws}/batches", {})["id"]
            item = one.ask("POST", f"workspaces/{ws}/uploads", {"batch_id": batch, "files": [
                {"filename": "Invoices.csv", "size": len(CSV), "sha256": hashlib.sha256(CSV).hexdigest()}]})["items"][0]
            one.web.open(urllib.request.Request(one.base + item["upload"]["url"], data=CSV, method="PUT"), timeout=30).read()
            one.ask("POST", f"workspaces/{ws}/files/{item['file_id']}/finalize", {})
            for _ in range(60):
                if (now := one.files(ws)[0]["status"]) == "COMPLETED":
                    break
                time.sleep(1)
            assert now == "COMPLETED", now
            leave = Path(tmp) / "one" / "DataGram files"
            (leave / "Orders-1.csv").write_bytes(CSV.replace(b"INV", b"ORD"))
            assert one.ask("POST", f"workspaces/{ws}/sources/look", {"config": {"kind": "folder"}})["names"] == ["Orders-1.csv"]
            try:  # the library for SFTP is in the program, if it comes as far as the address
                one.ask("POST", f"workspaces/{ws}/sources/look", {"config": {"kind": "sftp", "host": "localhost", "user": "a", "path": "a.csv"}})
                raise AssertionError("an address of this computer was asked")
            except urllib.error.HTTPError as exc:
                assert "public internet" in exc.read().decode()
            one.ask("POST", f"workspaces/{ws}/sources", {"name": "Orders", "config": {"kind": "folder", "path": "orders-*.csv"}, "every": "arrival"})
            one.until_loaded(ws, "Orders-1.csv")
            (leave / "Orders-2.csv").write_bytes(CSV.replace(b"INV", b"ORD") + b"ORD-3,Asha Traders,50\n")
            one.until_loaded(ws, "Orders-2.csv")  # nobody asked for it
            assert "already open" in one.say()
            one.say("backup", str(kept))  # while it is open
            one.stop()

            saved = next(kept.glob("*.zip"))
            two.start(first=True)
            assert "Close its window first" in two.say("restore", str(saved), good=False)
            two.stop()
            two.say("restore", str(saved))
            two.start(first=False)
            two.ask("POST", "auth/login", {"email": EMAIL, "password": word})
            at = two.ask("GET", f"workspaces/{ws}/files/{item['file_id']}/download")["url"]
            assert two.web.open(two.base + at).read() == CSV
        finally:
            for c in (one, two):
                if hasattr(c, "p"):
                    c.stop()
    print("DataGram as a program: started, loaded a file, took two from a folder, backed up and restored")


if __name__ == "__main__":
    main(sys.argv[1:])

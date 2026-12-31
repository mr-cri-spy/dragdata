"""Fixtures for DataGram tests: an isolated app per test with its own database and storage.

Set DATAGRAM_TEST_DATABASE_URL (e.g. postgresql://dg:dg@localhost/datagram_test) to run the
same tests against PostgreSQL; the default is a temporary SQLite file.
"""
from __future__ import annotations

import hashlib
import os
import re
import tempfile
from dataclasses import replace
from pathlib import Path

import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dragdata.datagram import db as T
from dragdata.datagram.config import load_settings
from dragdata.datagram.mount import install_datagram
from dragdata.datagram.samples import generate

H = {"x-datagram-client": "web"}
PASSWORD = "example-test-password"
TERMINAL = {"COMPLETED", "FAILED", "CANCELLED", "NEEDS_REVIEW", "PARTIALLY_COMPLETED"}


def make_settings(tmp_path: Path, **overrides):
    url = os.environ.get("DATAGRAM_TEST_DATABASE_URL") or f"sqlite:///{tmp_path / 'dg.db'}"
    base = replace(load_settings(), enabled=True, database_url=url, storage_backend="local",
                   local_storage_dir=tmp_path / "objects", session_secret="test-secret", cookie_secure=False,
                   bootstrap_email="admin@example.com", bootstrap_password=PASSWORD, bootstrap_name="Admin",
                   worker_enabled=True, allow_signup=False, ai_provider="", ai_api_key="")
    return replace(base, **overrides)


class DG:
    def __init__(self, tmp_path: Path, **overrides):
        self.tmp_path = tmp_path
        self.settings = make_settings(tmp_path, **overrides)
        if self.settings.database_url.startswith("postgres"):
            eng = T.make_engine(self.settings.database_url)
            T.metadata.drop_all(eng)
            eng.dispose()
        self.app = FastAPI()
        self.rt = install_datagram(self.app, self.settings, start_worker=True)
        self.client = TestClient(self.app)

    def restart(self) -> "DG":
        """A fresh process over the same database and storage (simulated redeploy)."""
        other = DG.__new__(DG)
        other.tmp_path, other.settings = self.tmp_path, self.settings
        other.app = FastAPI()
        other.rt = install_datagram(other.app, self.settings, start_worker=True)
        other.client = TestClient(other.app)
        return other

    def login(self, email="admin@example.com", password=PASSWORD, client=None):
        c = client or self.client
        r = c.post("/api/dg/auth/login", json={"email": email, "password": password}, headers=H)
        assert r.status_code == 200, r.text
        return c

    def new_user(self, email: str) -> TestClient:
        r = self.client.post("/api/dg/admin/users", json={"email": email, "password": PASSWORD, "name": email},
                             headers=H)
        assert r.status_code == 200, r.text
        c = TestClient(self.app)
        return self.login(email, client=c)

    def workspace(self, name="Demo", client=None) -> str:
        c = client or self.client
        return c.post("/api/dg/workspaces", json={"name": name}, headers=H).json()["id"]

    def upload(self, ws: str, files: list[tuple[str, bytes]], client=None, drain=True) -> list[dict]:
        c = client or self.client
        batch = c.post(f"/api/dg/workspaces/{ws}/batches", json={}, headers=H).json()["id"]
        meta = [{"filename": n, "size": len(b), "sha256": hashlib.sha256(b).hexdigest()} for n, b in files]
        r = c.post(f"/api/dg/workspaces/{ws}/uploads", json={"batch_id": batch, "files": meta}, headers=H)
        assert r.status_code == 200, r.text
        items = r.json()["items"]
        for item, (_, data) in zip(items, files):
            if item["status"] != "CREATED":
                continue
            put = c.put(item["upload"]["url"], content=data)
            assert put.status_code == 200, put.text
            fin = c.post(f"/api/dg/workspaces/{ws}/files/{item['file_id']}/finalize", headers=H)
            assert fin.status_code == 200, fin.text
        if drain:
            self.drain()
        return items

    def drain(self, limit: int = 100) -> None:
        for _ in range(limit):
            if self.rt.worker.run_one() is None:
                return

    def examples(self, folder: str) -> list[tuple[str, bytes]]:
        return [(p.name, p.read_bytes()) for p in sorted((_examples() / folder).iterdir())]

    def count(self, table, **where) -> int:
        with self.rt.engine.connect() as conn:
            q = sa.select(sa.func.count()).select_from(table)
            for k, v in where.items():
                q = q.where(table.c[k] == v)
            return conn.execute(q).scalar()


_EXAMPLE_DIR: list[Path] = []


def _examples() -> Path:
    if not _EXAMPLE_DIR:
        _EXAMPLE_DIR.append(generate(Path(tempfile.mkdtemp(prefix="dg-examples-"))))
    return _EXAMPLE_DIR[0]


@pytest.fixture
def dg(tmp_path):
    d = DG(tmp_path)
    d.login()
    yield d
    d.rt.engine.dispose()


@pytest.fixture
def dg_with(tmp_path):
    """A DataGram instance with settings overrides, e.g. dg_with(metrics_token=...)."""
    made = []

    def make(**overrides):
        d = DG(tmp_path, **overrides)
        d.login()
        made.append(d)
        return d
    yield make
    for d in made:
        d.rt.engine.dispose()


def says(number: str, found: object) -> bool:
    """Whether a number stands there by itself. The same digits in an id or in the fraction of a second say nothing."""
    return re.search(rf"(?<![\w.]){number}(?!\w)", str(found)) is not None

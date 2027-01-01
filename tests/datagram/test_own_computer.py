"""DataGram on a company's own computer: compose.datagram.yml and its commands. CI starts the containers as well."""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest
import sqlalchemy as sa
import yaml
from fastapi.testclient import TestClient

from dragdata.datagram import db as T
from dragdata.datagram import own_computer

COMPOSE = yaml.safe_load((Path(__file__).parents[2] / "compose.datagram.yml").read_text(encoding="utf-8"))


def test_the_keys_are_made_once_and_only_their_owner_reads_them(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DATAGRAM_KEYS_DIR", str(tmp_path))
    (tmp_path / "app.json.new").write_text("half a k")  # the computer was switched off while it was written
    assert own_computer.main(["keys"]) == 0
    first = {p.name: p.read_text() for p in tmp_path.iterdir()}
    assert set(first) == {"database_password", "app.json"}
    assert os.name == "nt" or all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in tmp_path.iterdir())
    keys = json.loads(first["app.json"])
    assert len({*keys.values(), first["database_password"]}) == 3 and all(len(k) >= 40 for k in keys.values())
    own_computer.main(["keys"])
    assert {p.name: p.read_text() for p in tmp_path.iterdir()} == first
    out = capsys.readouterr()
    assert out.out + out.err == ""


def test_settings_can_be_changed_but_not_the_keys_that_a_backup_holds(tmp_path, monkeypatch):
    for name in own_computer.ROOM:
        monkeypatch.delenv(name, raising=False)
    own_computer.make_keys(tmp_path)
    found = own_computer.environment(tmp_path)
    assert found["DATABASE_URL"] == f"postgresql://datagram:{(tmp_path / 'database_password').read_text()}@db:5432/datagram"
    assert found["DATAGRAM_MAX_ROWS_PER_FILE"] == "100000"
    monkeypatch.setenv("DATAGRAM_SECRETS_KEY", "one of their own")
    monkeypatch.setenv("DATAGRAM_MAX_ROWS_PER_FILE", "50000")
    again = own_computer.environment(tmp_path)
    assert again["DATAGRAM_SECRETS_KEY"] == found["DATAGRAM_SECRETS_KEY"] and "DATAGRAM_MAX_ROWS_PER_FILE" not in again
    # Compose puts its own values before those of datagram.env, so none of these may be there.
    assert not {*own_computer.ROOM, *again} & set(COMPOSE["services"]["app"]["environment"])


def test_the_first_administrator_and_a_forgotten_password(dg):
    word, new = own_computer.new_password(dg.rt.engine, " Owner@Example.com ")
    assert new
    owner = dg.login("owner@example.com", word, client=TestClient(dg.app))
    assert owner.get("/api/dg/auth/me").json()["user"]["is_admin"]
    again, new = own_computer.new_password(dg.rt.engine, "owner@example.com")
    assert not new and again != word
    assert owner.get("/api/dg/auth/me").status_code == 401  # every sign-in with the old one ended
    dg.login("owner@example.com", again, client=TestClient(dg.app))
    with dg.rt.engine.connect() as conn:
        told = [dict(r._mapping) for r in conn.execute(sa.select(T.audit_events).where(T.audit_events.c.action == "auth.password_set_on_computer"))]
    assert [t["detail"] for t in told] == [{"new_account": True}, {"new_account": False}] and word not in str(told)


def test_a_new_password_makes_nobody_an_administrator(dg):
    dg.new_user("kim@example.com")
    word, new = own_computer.new_password(dg.rt.engine, "kim@example.com")
    assert not new
    assert not dg.login("kim@example.com", word, client=TestClient(dg.app)).get("/api/dg/auth/me").json()["user"]["is_admin"]


@pytest.mark.parametrize("email", ["", "kim", "@example.com", "kim@", "kim lee@example.com", "a@b@c"])
def test_something_that_is_no_address_makes_no_account(dg, email):
    with pytest.raises(ValueError, match="email address"):
        own_computer.new_password(dg.rt.engine, email)


def test_an_account_that_is_switched_off_stays_off(dg):
    dg.new_user("kim@example.com")
    with dg.rt.engine.begin() as conn:
        conn.execute(T.users.update().where(T.users.c.email == "kim@example.com").values(is_active=False))
    with pytest.raises(ValueError, match="switched off"):
        own_computer.new_password(dg.rt.engine, "kim@example.com")


def test_only_this_computer_can_open_it():
    services = COMPOSE["services"]
    assert [p for s in services.values() for p in s.get("ports", [])] == ["127.0.0.1:${DATAGRAM_PORT:-8765}:8000"]
    assert COMPOSE["networks"]["inside"] == {"internal": True}
    assert all(services[s]["networks"] == ["inside"] for s in ("db", "backup", "restore"))


def test_no_key_is_written_in_the_file():
    for name, service in COMPOSE["services"].items():
        for key in service.get("environment", {}):
            assert key == "POSTGRES_PASSWORD_FILE" or not any(w in key for w in ("PASSWORD", "SECRET", "TOKEN", "DATABASE_URL")), (name, key)


def test_the_commands_are_explained_when_one_is_wrong(capsys):
    assert own_computer.main(["pasword"]) == 2
    assert "password EMAIL" in capsys.readouterr().err

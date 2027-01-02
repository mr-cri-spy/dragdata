"""DataGram as one program. CI also builds it for Windows and uses it there (scripts/desktop_check.py)."""
from __future__ import annotations

import json
import os
import socket
import sqlite3
import zipfile

import pytest

from dragdata.datagram import on_desktop as D
from dragdata.datagram.own_computer import new_password
from dragdata.datagram.storage import for_windows


@pytest.fixture
def at(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("DATAGRAM_HOME", str(home))
    for name in list(os.environ):  # so that what ``prepare`` sets is taken away after the test
        if name.startswith(("DATAGRAM_", "DRAGDATA_RATE")) and name not in ("DATAGRAM_HOME", "DATAGRAM_TEST_DATABASE_URL"):
            monkeypatch.delenv(name)
    monkeypatch.setattr(os, "environ", os.environ.copy())
    os.environ.pop("DATABASE_URL", None)
    return home


def filled(at, email="owner@example.com"):
    with D.alone(at):
        D.prepare(at)
    engine = D._engine(at)
    word, _ = new_password(engine, email)
    engine.dispose()
    (at / D.FILES / "ws").mkdir(parents=True)
    (at / D.FILES / "ws" / "a.csv").write_text(email)
    return word


def people(at):
    conn = sqlite3.connect(at / D.DATABASE)
    try:
        return [e for e, in conn.execute("SELECT email FROM users")]
    finally:
        conn.close()


def test_it_keeps_everything_in_one_folder_and_the_keys_stay(at):
    from dragdata.datagram.config import load_settings
    filled(at)
    s = load_settings()
    assert s.enabled and not s.cookie_secure and s.local_storage_dir == at / "files" and s.database_url.endswith("/home/datagram.db")
    assert s.tally  # it may be on the same computer
    assert s.folder == str(at / "DataGram files")
    assert s.secrets_key and s.session_secret == json.loads((at / "app.json").read_text())["DATAGRAM_SESSION_SECRET"]
    assert not (at / "database_password").exists()
    before = (at / "app.json").read_text()
    D.prepare(at)
    assert (at / "app.json").read_text() == before


def test_the_folder_for_files_is_chosen_at_the_computer(at, tmp_path, capsys):
    (tmp_path / "exports").mkdir()
    for own in (D.FILES, "before-1", D.FILES_FROM):
        (at / own / "ws").mkdir(parents=True)
    assert D.main(["folder", str(tmp_path / "exports")]) == 0 and D.files_from(at) == (tmp_path / "exports").resolve()
    D.prepare(at)
    assert os.environ["DATAGRAM_FOLDER"] == str((tmp_path / "exports").resolve())
    for wrong, said in ((tmp_path, "its own data"), (at, "its own data"), (at / D.FILES, "its own data"),
                        (at / D.FILES / "ws", "its own data"), (at / "before-1", "its own data"), (tmp_path / "none", "no folder"), (at / "app.json", "is a file")):
        assert D.main(["folder", str(wrong)]) == 1 and said in capsys.readouterr().err
    assert D.files_from(at) == (tmp_path / "exports").resolve()
    assert D.main(["folder", str(at / D.FILES_FROM)]) == 0 and D.files_from(at) == (at / D.FILES_FROM).resolve()


def test_a_backup_goes_back_with_its_keys_and_what_was_there_is_kept(at, tmp_path, capsys):
    filled(at, "first@example.com")
    keys = (at / "app.json").read_text()
    assert D.main(["backup", str(tmp_path / "kept")]) == 0
    saved, = (tmp_path / "kept").iterdir()
    engine = D._engine(at)
    new_password(engine, "second@example.com")
    engine.dispose()
    (at / "app.json").write_text(keys.replace("DATAGRAM_SECRETS_KEY", "DATAGRAM_SECRETS_KEY_"))
    assert D.main(["restore", str(saved)]) == 0
    assert people(at) == ["first@example.com"] and (at / "app.json").read_text() == keys
    assert (at / "files/ws/a.csv").read_text() == "first@example.com"
    aside, = at.glob("before-*")
    assert people(aside) == ["first@example.com", "second@example.com"]
    assert "not encrypted" in capsys.readouterr().out


def test_a_file_that_goes_or_comes_during_a_backup_is_in_it(at, tmp_path, monkeypatch):
    filled(at)
    real = sqlite3.connect

    def meanwhile(*args, **kw):
        (at / "files/ws/a.csv").unlink(missing_ok=True)
        (at / "files/ws/b.csv").write_text("new")
        return real(*args, **kw)
    monkeypatch.setattr(D.sqlite3, "connect", meanwhile)
    with zipfile.ZipFile(D.backup(at, tmp_path)) as z:
        assert sorted(z.namelist()) == ["app.json", "datagram.db", "files/ws/a.csv", "files/ws/b.csv"]


@pytest.mark.parametrize("wrong", ["text", "other zip", "cut"])
def test_what_is_no_whole_backup_changes_nothing(at, tmp_path, capsys, wrong):
    filled(at)
    file = D.backup(at, tmp_path)
    if wrong == "text":
        file.write_text("hello")
    elif wrong == "cut":
        file.write_bytes(file.read_bytes()[:-400])
    else:
        with zipfile.ZipFile(file, "w") as z:
            z.writestr("holiday.txt", "sun")
    assert D.main(["restore", str(file)]) == 1
    assert "nothing was changed" in capsys.readouterr().err
    assert people(at) == ["owner@example.com"] and not list(at.glob("before-*"))


def test_only_one_has_the_folder_open(at, tmp_path, capsys):
    filled(at)
    file = D.backup(at, tmp_path)
    with D.alone(at) as first, D.alone(at) as second:
        assert first and not second
        assert D.main(["restore", str(file)]) == 1
    assert D.RUNNING in capsys.readouterr().err
    with D.alone(at) as again:
        assert again


def test_another_program_on_the_usual_address():
    with socket.socket() as taken:
        try:
            taken.bind(("127.0.0.1", D.PORT))
        except OSError:
            pass  # something else has it already, which is the same
        taken.listen()
        with D._listen() as s:
            host, port = s.getsockname()
    assert host == "127.0.0.1" and D.PORT < port < D.PORT + 20


def test_a_backup_of_nothing_and_a_wrong_word_say_so(at, capsys):
    assert D.main(["backup"]) == 1 and "nothing to back up" in capsys.readouterr().err
    assert D.main(["bakcup"]) == 2 and "DataGram backup" in capsys.readouterr().err


@pytest.mark.parametrize("name", ["Orders: 2026.csv", "a?.csv", "NUL", "con.csv", "ends.", "x" * 200 + ".csv", "..", ""])
def test_a_name_that_windows_does_not_take(name):
    safe = for_windows(f"ws/ws_1/files/f_1/{name}").split("/")
    assert safe[:4] == ["ws", "ws_1", "files", "f_1"] and len(safe) == 5
    assert safe[4].endswith(".file") and len(safe[4]) == 45


def test_usual_names_stay_as_they_are():
    for key in ("ws/ws_1/files/f_1/Invoices 2026-12 (final).csv", "ws/ws_1/files/f_1/बिल.xlsx", "ws/ws_1/files/f_1/console.csv"):
        assert for_windows(key) == key

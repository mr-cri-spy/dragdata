"""DataGram on a company's own computer, as ``compose.datagram.yml`` starts it. See docs/DATAGRAM_OWN_COMPUTER.md.

Nobody has to think of a password for the database or a key for the files: ``keys`` makes them once, in a place that only these
containers read. They are never printed, and never in an environment that ``docker inspect`` shows.

    python -m dragdata.datagram.own_computer keys             makes what is missing, and changes nothing that is there
    python -m dragdata.datagram.own_computer start            runs DataGram with them
    python -m dragdata.datagram.own_computer password EMAIL   an administrator, or a new password for somebody who forgot it
"""
from __future__ import annotations

import json
import os
import secrets
import sys
from pathlib import Path

import sqlalchemy as sa

from . import db as T
from . import own_pages
from .auth import hash_password

DATABASE, APP = "database_password", "app.json"  # apart: a backup holds the second, and the database it goes back to has its own

# For one company and not for the many strangers of a public address. What somebody sets by hand counts more.
ROOM = {"DATAGRAM_WORKSPACE_QUOTA_BYTES": str(5 * 1024 ** 3), "DATAGRAM_MAX_ROWS_PER_FILE": "100000",
        "DRAGDATA_RATE_LIMIT_PER_MINUTE": "600", "DRAGDATA_RATE_LIMIT_BURST": "120"}


def _keys() -> Path:
    return Path(os.environ.get("DATAGRAM_KEYS_DIR", "/keys"))


def make_keys(at: Path, wanted: tuple[str, ...] = (DATABASE, APP)) -> None:
    app = {"DATAGRAM_SESSION_SECRET": secrets.token_urlsafe(48), "DATAGRAM_SECRETS_KEY": secrets.token_urlsafe(48)}
    for name, text in ((DATABASE, secrets.token_urlsafe(32)), (APP, json.dumps(app))):
        if name not in wanted or (at / name).exists():
            continue
        new = at / f"{name}.new"  # a computer that is switched off now leaves no half a key
        with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            if os.name != "nt":  # there the folder of the user is closed to others
                os.fchmod(f.fileno(), 0o600)
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        new.rename(at / name)


def environment(at: Path) -> dict[str, str]:
    """What DataGram reads at its start. The keys and the database are always these, because a backup holds these."""
    return {**{k: v for k, v in ROOM.items() if not os.environ.get(k)}, **json.loads((at / APP).read_text()), "DATABASE_URL": f"postgresql://datagram:{(at / DATABASE).read_text().strip()}@db:5432/datagram"}


def new_password(engine: sa.Engine, email: str) -> tuple[str, bool]:
    """Returns the password, and whether the account is new. Every sign-in with the old one ends."""
    email, u = email.strip().lower(), T.users.c
    if email.count("@") != 1 or not all(email.split("@")) or any(c.isspace() for c in email):
        raise ValueError("Give the email address that the person signs in with")
    word = secrets.token_urlsafe(12)
    with engine.begin() as conn:
        who = conn.execute(sa.select(u.id, u.is_active).where(u.email == email).with_for_update()).first()
        if who is not None and not who.is_active:
            raise ValueError("That account is switched off. An administrator can switch it on again")
        if who is None:
            uid = T.new_id("usr")
            conn.execute(T.users.insert().values(id=uid, email=email, name="Administrator", password_hash=hash_password(word),
                                                 is_admin=True, is_active=True, created_at=T.now()))
        else:
            uid, s = who.id, T.sessions.c
            conn.execute(T.users.update().where(u.id == uid).values(password_hash=hash_password(word)))
            conn.execute(T.sessions.update().where(s.user_id == uid, s.revoked_at.is_(None)).values(revoked_at=T.now()))
            own_pages.end_all(conn, uid)
        conn.execute(T.audit_events.insert().values(workspace_id=None, actor_id=uid, created_at=T.now(), action="auth.password_set_on_computer",
                                                    target=uid, detail={"new_account": who is None}))
    return word, who is None


def main(args: list[str]) -> int:
    at = _keys()
    if args == ["keys"]:
        make_keys(at)
        return 0
    if args == ["start"]:
        os.environ.update(environment(at))
        os.execvp("uvicorn", ["uvicorn", "dragdata.api:app", "--host", "0.0.0.0", "--port", "8000"])
    if len(args) == 2 and args[0] == "password":
        os.environ.update(environment(at))
        from .config import load_settings
        try:
            word, new = new_password(T.make_engine(load_settings().database_url), args[1])
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 1
        print(f"{'An administrator was made' if new else 'The password was changed'}. Sign in with {args[1].strip().lower()} and\n\n    {word}\n\n"
              "It is not shown again. Choose one of your own in the app.")
        return 0
    print((__doc__ or "").split("\n\n")[-1], file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

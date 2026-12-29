"""Signing in with a company account (OpenID Connect), and what the groups of the company directory give.

An administrator of the server connects one directory, such as Microsoft Entra ID, Okta, Keycloak or Google. The owner of
a workspace then writes rules: people in this directory group are viewers here, see what this group of limited
members sees, and hold these labels. The rules are applied each time someone signs in and each time they change.

- The first rule that fits decides the role and the limit. Labels add up over every rule that fits.
- Someone whom no rule fits any more loses the workspace. People an owner added by hand are left alone.
- A rule takes back only the labels a rule gave. One that an owner gave by hand stays.
- Without a connected directory the rules give nobody anything, but deleting one still takes away what it gave.
- A rule never makes an owner, so nobody can give away a workspace from outside.

An account is known by the directory's own id for it (``sub``), never by its email, because an email can change hands.
The ID token comes straight from the token endpoint over TLS, which OpenID Connect Core 3.1.3.7 accepts in place of
checking its signature.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import db as T
from . import groups as GP
from . import labels, own_pages
from .config import Settings

ACC, RULE, IN = T.directory_accounts.c, T.directory_rules.c, T.directory_members.c
FLOW_COOKIE = "dg_directory"
FLOW_SECONDS = 600
GOOGLE = "https://accounts.google.com"
MAX_GROUPS = 2000


class DirectoryError(Exception):
    """``code`` is one of the reasons the sign-in page can explain."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.code = code


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def fetch(url: str, form: dict[str, str] | None = None, headers: dict[str, str] | None = None) -> dict:
    """JSON from the directory. A redirect is refused, since a secret may be on its way."""
    data = urllib.parse.urlencode(form).encode() if form is not None else None
    req = urllib.request.Request(url, data=data, headers={"Accept": "application/json", **(headers or {})})
    with urllib.request.build_opener(_NoRedirect).open(req, timeout=10) as r:  # noqa: S310  the address is set by the administrator
        out = json.loads(r.read(2_000_000))
    if not isinstance(out, dict):
        raise ValueError("Not a JSON object")
    return out


# ---------------------------------------------------------------------- signing in
_found: dict[str, tuple[float, dict]] = {}


def _endpoints(issuer: str) -> dict:
    """The directory's own description of itself, kept for an hour."""
    at, known = _found.get(issuer, (0.0, {}))
    if known and time.monotonic() - at < 3600:
        return known
    about = fetch(issuer + "/.well-known/openid-configuration")
    if str(about.get("issuer", "")).rstrip("/") != issuer:
        raise ValueError("The directory names another issuer than the one that was set")
    secure = issuer.startswith("https://")
    for k in ("authorization_endpoint", "token_endpoint", *(("userinfo_endpoint",) if about.get("userinfo_endpoint") else ())):
        if not isinstance(about.get(k), str) or (secure and not about[k].startswith("https://")):
            raise ValueError(f"The directory's {k} is not a secure address")
    _found[issuer] = (time.monotonic(), about)
    return about


def _seal(settings: Settings, data: dict) -> str:
    body = base64.urlsafe_b64encode(json.dumps(data).encode()).decode()
    return body + "." + hmac.new(settings.session_secret.encode(), b"directory:" + body.encode(), hashlib.sha256).hexdigest()


def _unseal(settings: Settings, sealed: str) -> dict:
    body, _, mark = sealed.partition(".")
    good = hmac.new(settings.session_secret.encode(), b"directory:" + body.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(mark.encode(), good.encode()):
        raise DirectoryError("expired")
    data = json.loads(base64.urlsafe_b64decode(body))
    if data["until"] < time.time():
        raise DirectoryError("expired")
    return data


def own_page(path: str) -> str:
    """A page of DataGram to return to. Anything else becomes the start page."""
    return path if re.fullmatch(r"/app(/[A-Za-z0-9_\-/]*)?(\?[^\\\s#]*)?", path) and "//" not in path.split("?")[0] else "/app/"


def redirect_uri(settings: Settings) -> str:
    return settings.public_url + "/api/dg/auth/directory/callback"


def start(settings: Settings, back_to: str) -> tuple[str, str]:
    """The directory's sign-in page, and the cookie that ties its answer to this browser."""
    state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    try:
        page = _endpoints(settings.oidc_issuer)["authorization_endpoint"]
    except (OSError, ValueError) as exc:
        raise DirectoryError("unreachable", str(exc)) from exc
    asked = {"response_type": "code", "client_id": settings.oidc_client_id, "redirect_uri": redirect_uri(settings),
             "scope": settings.oidc_scopes, "state": state, "nonce": nonce, "code_challenge": challenge, "code_challenge_method": "S256"}
    if settings.oidc_issuer == GOOGLE and len(settings.oidc_domains) == 1:
        asked["hd"] = settings.oidc_domains[0]
    return page + ("&" if "?" in page else "?") + urllib.parse.urlencode(asked), _seal(settings, {
        "state": state, "nonce": nonce, "verifier": verifier, "until": time.time() + FLOW_SECONDS, "to": own_page(back_to)})


def _claims(token: str) -> dict:
    part = token.split(".")[1]
    out = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    if not isinstance(out, dict):
        raise ValueError("The ID token holds no claims")
    return out


def finish(settings: Settings, cookie: str, state: str, code: str) -> tuple[dict, str]:
    """Who signed in: ``subject``, ``email``, ``trusted``, ``name`` and ``groups``. And the page to return to."""
    flow = _unseal(settings, cookie)
    if not hmac.compare_digest(flow["state"].encode(), state.encode()):
        raise DirectoryError("expired")
    form = {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri(settings), "code_verifier": flow["verifier"]}
    headers = {}
    try:
        about = _endpoints(settings.oidc_issuer)
        if "client_secret_basic" in about.get("token_endpoint_auth_methods_supported", ["client_secret_basic"]):
            pair = ":".join(urllib.parse.quote(x, safe="") for x in (settings.oidc_client_id, settings.oidc_client_secret))
            headers["Authorization"] = "Basic " + base64.b64encode(pair.encode()).decode()
        else:
            form |= {"client_id": settings.oidc_client_id, "client_secret": settings.oidc_client_secret}
        answer = fetch(about["token_endpoint"], form, headers)
        who = _claims(answer["id_token"])
        aud = who.get("aud")
        if str(who.get("iss", "")).rstrip("/") != settings.oidc_issuer or settings.oidc_client_id not in ([aud] if isinstance(aud, str) else aud or []):
            raise ValueError("The ID token is for another application")
        if isinstance(aud, list) and len(aud) > 1 and who.get("azp") != settings.oidc_client_id:
            raise ValueError("The ID token is for another application")
        if who.get("nonce") != flow["nonce"] or float(who.get("exp", 0)) < time.time() - 60 or not who.get("sub"):
            raise ValueError("The ID token is old or not for this sign-in")
        claim = settings.oidc_groups_claim
        if claim in (who.get("_claim_names") or {}) or who.get("hasgroups"):
            raise DirectoryError("too_many_groups")  # Entra leaves them out, and none would look like having left them all
        if about.get("userinfo_endpoint") and answer.get("access_token") and (claim not in who or not who.get("email")):
            more = fetch(about["userinfo_endpoint"], headers={"Authorization": f"Bearer {answer['access_token']}"})
            if more.get("sub") == who["sub"]:
                who = {**more, **who}
    except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
        raise DirectoryError("failed", f"{type(exc).__name__}: {exc}") from exc
    email = str(who.get("email") or who.get("preferred_username") or who.get("upn") or "").strip().lower()
    domain = email.rpartition("@")[2]
    if "@" not in email or domain not in settings.oidc_domains or who.get("email_verified") in (False, "false"):
        raise DirectoryError("domain")
    # A private Google account can carry a company address. Only an account of the company itself has "hd".
    if settings.oidc_issuer == GOOGLE and str(who.get("hd", "")).lower() not in settings.oidc_domains:
        raise DirectoryError("domain")
    found = who.get(claim)
    listed = [found] if isinstance(found, str) else found if isinstance(found, list) else []
    return {"subject": str(who["sub"]), "email": email, "name": str(who.get("name") or email.split("@")[0])[:200],
            "trusted": settings.oidc_trust_email or (bool(who.get("email")) and who.get("email_verified") in (True, "true")),
            # A longer name fits no rule. Cut short, it could become the name of another group.
            "groups": sorted(g for g in {str(g).strip() for g in listed} if 0 < len(g) <= 200)[:MAX_GROUPS]}, flow["to"]


def _one_at_a_time(conn: Connection) -> None:
    """A first sign-in and a change of the rules do not see each other's unfinished work, so one waits for the other."""
    if conn.dialect.name == "postgresql":
        conn.execute(sa.text("SELECT pg_advisory_xact_lock(7265199)"))


def account(conn: Connection, settings: Settings, who: dict, changed: Callable[[str, str, dict], None]) -> dict:
    """The user behind a company account, made on their first visit if a rule gives them a workspace."""
    _one_at_a_time(conn)
    issuer, u = settings.oidc_issuer, T.users.c
    known = conn.execute(sa.select(ACC.user_id).where(ACC.issuer == issuer, ACC.subject == who["subject"])).scalar()
    if known is None:
        same = conn.execute(sa.select(u.id).where(u.email == who["email"])).scalar()
        if same is not None:
            taken = conn.execute(sa.select(ACC.id).where(ACC.issuer == issuer, ACC.user_id == same)).first()
            if taken or not who["trusted"]:
                raise DirectoryError("account_exists")
            known = same
        else:
            wanted = {g.casefold() for g in who["groups"]}
            if not any(g.casefold() in wanted for g in conn.execute(sa.select(RULE.directory_group).distinct()).scalars()):
                raise DirectoryError("no_access")
            known = T.new_id("usr")
            conn.execute(T.users.insert().values(id=known, email=who["email"], name=who["name"], password_hash="", is_admin=False,
                                                 is_active=True, created_at=T.now()))  # no password fits an empty hash
        conn.execute(T.directory_accounts.insert().values(id=T.new_id("da"), issuer=issuer, subject=who["subject"], user_id=known,
                                                          groups=who["groups"], created_at=T.now(), last_at=T.now()))
    else:
        conn.execute(T.directory_accounts.update().where(ACC.issuer == issuer, ACC.subject == who["subject"])
                     .values(groups=who["groups"], last_at=T.now()))
    user = conn.execute(sa.select(T.users).where(u.id == known)).mappings().one()
    if not user["is_active"]:
        raise DirectoryError("disabled")
    for ws in conn.execute(sa.select(RULE.workspace_id).union(sa.select(IN.workspace_id).where(IN.user_id == known))).scalars().all():
        apply(conn, ws, known, who["groups"], changed)
    return dict(user)


# ---------------------------------------------------------------------- the rules of a workspace
def rules(conn: Connection, ws: str) -> list[dict]:
    have = set(conn.execute(sa.select(T.labels.c.id).where(T.labels.c.workspace_id == ws)).scalars())
    return [{"directory_group": r.directory_group, "note": r.note, "role": r.role, "group_id": r.group_id,
             "labels": [x for x in r.labels if x in have]}
            for r in conn.execute(sa.select(T.directory_rules).where(RULE.workspace_id == ws).order_by(RULE.position))]


def save_rules(conn: Connection, issuer: str, ws: str, wanted: list[dict], changed: Callable[[str, str, dict], None],
               by: str = "") -> None:
    """``issuer`` is the directory connected now, or empty. What another one said about someone lets them have nothing new.
    A rule may keep giving or stop giving a label that others than ``by`` look after, but not start to."""
    _one_at_a_time(conn)
    g, lb = T.member_groups.c, T.labels.c
    # Held until the rules are there, so that nobody starts to look after one of them between the question and the answer.
    conn.execute(sa.select(lb.id).where(lb.workspace_id == ws, lb.id.in_({x for r in wanted for x in r["labels"]})).order_by(lb.id).with_for_update()).all()
    not_mine = labels.of_others(conn, ws, by) if by else set()
    groups = set(conn.execute(sa.select(g.id).where(g.workspace_id == ws)).scalars())
    known = set(conn.execute(sa.select(lb.id).where(lb.workspace_id == ws)).scalars())
    names = [r["directory_group"].casefold() for r in wanted]
    if "" in names:
        raise ValueError("Give the directory group of each rule")
    if len(set(names)) < len(names):
        raise ValueError("Each directory group can have one rule")
    for r in wanted:
        if r["group_id"] and r["group_id"] not in groups:
            raise ValueError("That group does not exist")
        if set(r["labels"]) - known:
            raise ValueError("That label does not exist")
    gave = {(r["directory_group"].casefold(), x) for r in rules(conn, ws) for x in r["labels"]}
    if any(x in not_mine and (r["directory_group"].casefold(), x) not in gave for r in wanted for x in r["labels"]):
        raise ValueError("Only the people who look after a label can let a rule give it")
    conn.execute(T.directory_rules.delete().where(RULE.workspace_id == ws))
    if wanted:
        conn.execute(T.directory_rules.insert(), [{"id": T.new_id("dr"), "workspace_id": ws, "position": i, "created_at": T.now(), **r}
                                                  for i, r in enumerate(wanted)])
    people: dict[str, tuple[bool, list[str]]] = {}
    for a in conn.execute(sa.select(ACC.user_id, ACC.groups, ACC.issuer).order_by(ACC.last_at)):
        current = bool(issuer) and a.issuer == issuer
        if current or not people.get(a.user_id, (False,))[0]:
            people[a.user_id] = (current, a.groups)
    for uid, (current, listed) in people.items():
        apply(conn, ws, uid, listed, changed, may_give=current)


def apply(conn: Connection, ws: str, user_id: str, listed: list[str], changed: Callable[[str, str, dict], None],
          may_give: bool = True) -> None:
    """Give one person what the rules of a workspace say, and take away what they no longer say."""
    m, who, ruled = T.memberships.c, T.label_people.c, T.directory_labels.c
    mine = sa.and_(m.workspace_id == ws, m.user_id == user_id)
    role = conn.execute(sa.select(m.role).where(mine)).scalar()
    ours = conn.execute(sa.select(IN.user_id).where(IN.workspace_id == ws, IN.user_id == user_id)).scalar() is not None
    if role is not None and not ours:
        return  # an owner added them
    if not ours and not may_give:
        return
    has = {g.casefold() for g in listed}
    fits = [r for r in rules(conn, ws) if r["directory_group"].casefold() in has]
    if not fits:
        if ours:
            conn.execute(T.memberships.delete().where(mine))
            conn.execute(T.directory_members.delete().where(IN.workspace_id == ws, IN.user_id == user_id))
            labels.leave(conn, ws, user_id)
            own_pages.leave(conn, ws, user_id)
            if role is not None:
                changed(ws, "workspace.member_removed", {"user": user_id, "by": "company directory"})
        return
    first = fits[0]
    if role != first["role"] and (may_give or role == "editor"):
        conn.execute(T.memberships.delete().where(mine))
        conn.execute(T.memberships.insert().values(workspace_id=ws, user_id=user_id, role=first["role"], created_at=T.now()))
        changed(ws, "workspace.member_set", {"user": user_id, "role": first["role"], "by": "company directory"})
    if not ours:
        conn.execute(T.directory_members.insert().values(workspace_id=ws, user_id=user_id))
    if first["group_id"] and may_give:  # without one, a limit they have stays: nobody sees more because a group went away
        GP.join(conn, ws, first["group_id"], user_id)
    give = {x for r in fits for x in r["labels"]}
    given = set(conn.execute(sa.select(ruled.label_id).where(ruled.user_id == user_id, ruled.label_id.in_(
        sa.select(T.labels.c.id).where(T.labels.c.workspace_id == ws)))).scalars())
    held = set(conn.execute(sa.select(who.label_id).where(who.user_id == user_id)).scalars())
    take, new = given - give, give - held if may_give else set()
    if take:
        conn.execute(T.label_people.delete().where(who.user_id == user_id, who.label_id.in_(take)))
        conn.execute(T.directory_labels.delete().where(ruled.user_id == user_id, ruled.label_id.in_(take)))
    if new:
        rows = [{"label_id": x, "user_id": user_id} for x in sorted(new)]
        conn.execute(T.label_people.insert(), rows)
        conn.execute(T.directory_labels.insert(), rows)
    if take or new:
        changed(ws, "workspace.labels_given", {"user": user_id, "labels": sorted(give), "changed": sorted(take | new), "by": "company directory",
                                               "keepers": {x: labels.keepers_of(conn, ws, x) for x in sorted(give | take)}})


def members(conn: Connection, ws: str) -> set[str]:
    """The people who are here because of a rule."""
    return set(conn.execute(sa.select(IN.user_id).where(IN.workspace_id == ws)).scalars())


def by_hand(conn: Connection, ws: str, user_id: str) -> None:
    """An owner decided about this person, so the rules leave them alone from now on."""
    conn.execute(T.directory_members.delete().where(IN.workspace_id == ws, IN.user_id == user_id))
    conn.execute(T.directory_labels.delete().where(T.directory_labels.c.user_id == user_id, T.directory_labels.c.label_id.in_(
        sa.select(T.labels.c.id).where(T.labels.c.workspace_id == ws))))


def used_by(conn: Connection, ws: str, group_id: str) -> str | None:
    """The directory group whose rule puts people in this group."""
    return conn.execute(sa.select(RULE.directory_group).where(RULE.workspace_id == ws, RULE.group_id == group_id)).scalar()

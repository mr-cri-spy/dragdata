"""Write-back: tell outside systems about changes a person ran or approved.

* **Outbox.** A delivery row is written in the same transaction as the change, so an event is
  never lost and never sent for a change that rolled back. The worker sends it and retries.
* **Signed.** Requests follow the open Standard Webhooks scheme: ``webhook-id``,
  ``webhook-timestamp`` and ``webhook-signature`` (HMAC-SHA256). The id stays the same across
  retries, so a receiver can ignore repeats.
* **Outbound only to public HTTPS.** The host is resolved once, every address must be public, and
  the connection goes to that address. Redirects are not followed. A workspace owner can therefore
  not use DataGram to reach its private network.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import ipaddress
import json
import logging
import secrets
import socket
import ssl
import time
import urllib.parse
from collections.abc import Callable
from datetime import timedelta

import sqlalchemy as sa
from cryptography.fernet import InvalidToken
from sqlalchemy.engine import Connection, Engine

from . import db as T
from .config import Settings
from .pipeline import jsonable
from .visibility import View

log = logging.getLogger("datagram.webhooks")
EVENTS = ("action.applied", "action.undone", "cashflow.follow_up")
RETRY_AFTER = [timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=30), timedelta(hours=2), timedelta(hours=12)]
LEASE = timedelta(minutes=2)
TIMEOUT_SECONDS = 10
MAX_PER_WORKSPACE = 10
_TRANSLATED = [ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("2002::/16"), ipaddress.ip_network("2001::/32")]


class WebhookError(ValueError):
    pass


# --------------------------------------------------------------------------- address safety
def _public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%")[0])
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        elif any(ip in net for net in _TRANSLATED):  # these embed an IPv4 address that could be private
            return False
    return ip.is_global and not ip.is_multicast


def check_url(url: str) -> urllib.parse.SplitResult:
    """Validate the shape of a webhook address. Its host is resolved and checked again at every send."""
    try:
        u = urllib.parse.urlsplit(url)
        port = u.port
    except ValueError as exc:
        raise WebhookError("This is not a valid address") from exc
    if u.scheme != "https" or not u.hostname:
        raise WebhookError("The address must start with https://")
    if port not in (None, 443):
        raise WebhookError("Only the standard HTTPS port is allowed")
    if u.username or u.password:
        raise WebhookError("Do not put a user name or password in the address")
    if not url.isascii() or any(c <= " " for c in url):
        raise WebhookError("The address contains characters that are not allowed")
    return u


def resolve(host: str) -> str:
    """One public address for ``host``. Refuses if any of its addresses is not public."""
    try:
        found = {str(info[4][0]) for info in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
    except (OSError, UnicodeError) as exc:
        raise WebhookError("The host name could not be found") from exc
    if not found or not all(_public(a) for a in found):
        raise WebhookError("The host is not on the public internet")
    return sorted(found, key=lambda a: ":" in a)[0]  # prefer IPv4


class _PinnedConnection(http.client.HTTPSConnection):
    """Connects to an address that was already checked, while verifying the certificate for the host name."""

    def __init__(self, host: str, address: str):
        self._ctx = ssl.create_default_context()
        super().__init__(host, 443, timeout=TIMEOUT_SECONDS, context=self._ctx)
        self._address = address
        self.until: float | None = None  # by ``time.monotonic()``, when making the connection has to be done

    def connect(self) -> None:
        left = TIMEOUT_SECONDS if self.until is None else max(0.01, min(TIMEOUT_SECONDS, self.until - time.monotonic()))
        raw = socket.create_connection((self._address, 443), left)
        try:
            # Known before the two agree on a key, so that whoever has no more time can close it meanwhile.
            self.sock = self._ctx.wrap_socket(raw, server_hostname=self.host, do_handshake_on_connect=False)
        except BaseException:
            raw.close()
            raise
        try:
            self.sock.do_handshake()
        except BaseException:
            self.close()
            raise
        self.sock.settimeout(TIMEOUT_SECONDS)


def send(url: str, body: bytes, headers: dict[str, str]) -> int:
    u = check_url(url)
    host = u.hostname or ""
    conn = _PinnedConnection(host, resolve(host))
    try:
        conn.request("POST", urllib.parse.urlunsplit(("", "", u.path or "/", u.query, "")), body, headers)
        return conn.getresponse().status  # the body is not read, stored or shown
    finally:
        conn.close()


# --------------------------------------------------------------------------- signing
def new_secret() -> str:
    return "whsec_" + base64.b64encode(secrets.token_bytes(32)).decode()


def sign(secret: str, message_id: str, timestamp: int, body: bytes) -> str:
    key = base64.b64decode(secret.removeprefix("whsec_"))
    mac = hmac.new(key, f"{message_id}.{timestamp}.".encode() + body, hashlib.sha256).digest()
    return "v1," + base64.b64encode(mac).decode()


# --------------------------------------------------------------------------- outbox
def create(conn: Connection, settings: Settings, ws: str, name: str, url: str, events: list[str], user: dict) -> dict:
    from .assistant import _fernet
    check_url(url)
    count = conn.execute(sa.select(sa.func.count()).select_from(T.webhooks).where(T.webhooks.c.workspace_id == ws)).scalar()
    if (count or 0) >= MAX_PER_WORKSPACE:
        raise WebhookError(f"A workspace can have at most {MAX_PER_WORKSPACE} webhooks")
    secret, wid = new_secret(), T.new_id("wh")
    conn.execute(T.webhooks.insert().values(
        id=wid, workspace_id=ws, name=name, url=url, events=sorted(set(events)), active=True,
        ciphertext=_fernet(settings).encrypt(secret.encode()).decode(), created_by=user["id"], created_at=T.now()))
    return {"id": wid, "secret": secret}


def queue(conn: Connection, ws: str, webhook_id: str, event: str, data: dict) -> str:
    mid = T.new_id("msg")
    now = T.now()
    conn.execute(T.webhook_deliveries.insert().values(
        id=mid, workspace_id=ws, webhook_id=webhook_id, event=event, status="pending", attempts=0,
        payload=jsonable({"type": event, "timestamp": now, "data": data}), next_attempt_at=now, created_at=now))
    return mid


def queue_test(conn: Connection, ws: str, webhook_id: str) -> str:
    return queue(conn, ws, webhook_id, "test", {"message": "Test from DataGram"})


def run_changed(conn: Connection, ws: str, run_id: str, event: str) -> None:
    """Queue ``event`` for every webhook that wants it. Call inside the transaction that made the change."""
    hooks = [h for h in conn.execute(sa.select(T.webhooks.c.id, T.webhooks.c.events).where(
        T.webhooks.c.workspace_id == ws, T.webhooks.c.active.is_(True))) if event in h.events]
    if not hooks:
        return
    run = conn.execute(sa.select(T.action_runs).where(T.action_runs.c.id == run_id)).mappings().one()
    obj = conn.execute(sa.select(T.objects.c.key_value, T.objects.c.title, T.objects.c.object_type_id,
                                 T.object_types.c.name).join(
        T.object_types, T.object_types.c.id == T.objects.c.object_type_id).where(
        T.objects.c.id == run["object_id"])).first()
    view = View.load(conn, ws)  # another system sees what a viewer sees
    if run["action_name"] in view.actions:
        return
    if view.closed:  # and hears nothing of a change that touches a record which a label closes with its name
        touched = {str(e[k]) for e in run["effects"] for k in ("object_id", "source_id", "target_id", "survivor", "merged") if e.get(k)}
        if conn.execute(sa.select(T.objects.c.id).where(T.objects.c.id.in_({*touched, run["object_id"]}),
                                                        T.objects.c.object_type_id.in_(view.closed)).limit(1)).first():
            return
    public = {"set_property": ("op", "property", "previous", "value"), "add_link": ("op", "link_id", "source_id", "target_id", "name"),
              "merge_objects": ("op", "survivor", "merged"), "remove_link": ("op", "link_id", "source_id", "target_id", "name"),
              "delete_object": ("op",)}
    ids = {e["object_id"] for e in run["effects"] if e.get("object_type_id")}
    linked = {o.id: {"id": o.id, "type": o.name, "key": o.key_value, "title": o.title} for o in conn.execute(sa.select(
        T.objects.c.id, T.objects.c.key_value, T.objects.c.title, T.object_types.c.name).join(
        T.object_types, T.object_types.c.id == T.objects.c.object_type_id).where(T.objects.c.id.in_(ids)))} if ids else {}

    def shown(e: dict) -> dict:
        type_id = e.get("object_type_id") or (obj.object_type_id if obj else None)
        if e["op"] == "create_object":
            return {"op": e["op"], "link_id": e["link_id"], "object": linked.get(e["object_id"]), "values": [
                {"property": v["property"], "hidden": True} if view.hides(type_id, v["property"]) else v for v in e["values"]]}
        hidden = e["op"] == "set_property" and view.hides(type_id, e["property"])
        what = {"op": e["op"], "property": e["property"], "hidden": True} if hidden else {k: e.get(k) for k in public[e["op"]]}
        return {**what, "object": linked.get(e["object_id"])} if e.get("object_type_id") else what
    data = {"workspace_id": ws, "run_id": run_id, "action": run["action_name"], "requested_via": run["via"],
            "object": {"id": run["object_id"], "type": obj.name if obj else None, "key": obj.key_value if obj else None,
                       "title": obj.title if obj else None},
            "changes": [shown(e) for e in run["effects"]]}
    for h in hooks:
        queue(conn, ws, h.id, event, data)


WITHHELD = "Not sent, because a security label now covers a record or an action that it is about"


def _as_allowed(conn: Connection, ws: str, payload: dict) -> dict | None:
    """What was queued, as another system may read it now: a label can have been put on it while it waited, or between two tries."""
    view, data = View.load(conn, ws), payload.get("data") or {}
    if data.get("action") in view.actions:
        return None
    if not view or "changes" not in data:
        return payload
    own = (data.get("object") or {}).get("id")
    ids = {str(i) for c in data["changes"] for i in (*(c.get(k) for k in ("source_id", "target_id", "survivor", "merged")), (c.get("object") or {}).get("id")) if i}
    types = {i: t for i, t in conn.execute(sa.select(T.objects.c.id, T.objects.c.object_type_id).where(
        T.objects.c.workspace_id == ws, T.objects.c.id.in_({*ids, *([own] if own else [])})))}
    if view.closed and ((ids | ({own} if own else set())) - types.keys() or view.closed & set(types.values())):
        return None

    def now(c: dict) -> dict:
        tid = types.get((c.get("object") or {}).get("id") or own or "")
        if "values" in c:
            return {**c, "values": [{"property": v["property"], "hidden": True} if view.hides(tid, v["property"]) else v for v in c["values"]]}
        if c.get("property") and view.hides(tid, c["property"]):
            return {k: c[k] for k in ("op", "property", "object") if k in c} | {"hidden": True}
        return c
    return {**payload, "data": {**data, "changes": [now(c) for c in data["changes"]]}}


def deliver_one(engine: Engine, settings: Settings, sender: Callable[[str, bytes, dict[str, str]], int] | None = None) -> str | None:
    """Send the next due delivery. Returns its id, or None when nothing is due."""
    from .assistant import _fernet
    d, h = T.webhook_deliveries, T.webhooks
    now = T.now()
    with engine.begin() as conn:
        row = conn.execute(sa.select(d, h.c.url, h.c.ciphertext).join(h, h.c.id == d.c.webhook_id).where(
            d.c.status == "pending", d.c.next_attempt_at <= now, h.c.active.is_(True))
            .order_by(d.c.next_attempt_at).limit(1)).mappings().first()
        # Claim it by moving the next attempt forward: if this process dies, another one retries later.
        if row is None or not conn.execute(d.update().where(
                d.c.id == row["id"], d.c.status == "pending", d.c.attempts == row["attempts"]).values(
                attempts=row["attempts"] + 1, next_attempt_at=now + LEASE)).rowcount:
            return None
        payload = _as_allowed(conn, row["workspace_id"], row["payload"])
        if payload is None:
            conn.execute(d.update().where(d.c.id == row["id"]).values(status="failed", last_status=None, last_error=WITHHELD))
            return row["id"]
    status, error = None, ""
    try:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
        stamp = int(now.timestamp())
        secret = _fernet(settings).decrypt(row["ciphertext"].encode()).decode()
        status = (sender or send)(row["url"], body, {
            "content-type": "application/json", "user-agent": "DataGram-Webhooks/1", "webhook-id": row["id"],
            "webhook-timestamp": str(stamp), "webhook-signature": sign(secret, row["id"], stamp, body)})
        if not 200 <= status < 300:
            error = f"The receiver answered {status}" + (" (redirects are not followed)" if 300 <= status < 400 else "")
    except WebhookError as exc:
        error = str(exc)
    except InvalidToken:
        error = "The signing secret can no longer be read. Delete this webhook and add it again"
    except (OSError, http.client.HTTPException) as exc:  # includes TLS errors and timeouts
        error = f"Could not connect ({type(exc).__name__})"
    attempt = row["attempts"] + 1
    values: dict = {"last_status": status, "last_error": error}
    if not error:
        values |= {"status": "delivered", "delivered_at": T.now()}
    elif attempt > len(RETRY_AFTER):
        values |= {"status": "failed"}
    else:
        values |= {"next_attempt_at": T.now() + RETRY_AFTER[attempt - 1]}
    with engine.begin() as conn:
        conn.execute(d.update().where(d.c.id == row["id"], d.c.attempts == attempt).values(**values))
    if error:
        log.warning("webhook delivery %s attempt %s: %s", row["id"], attempt, error)
    return row["id"]

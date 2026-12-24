"""Pip, DataGram's in-app companion.

Two modes:

* **Guide** (always available, no network): scripted, state-aware suggestions built from the
  workspace's own counts, e.g. "3 files failed, open the Files page".
* **Claude** (opt-in): the same guide context plus the conversation is sent to Claude through the
  official Anthropic SDK. The key comes from the server environment (``ANTHROPIC_API_KEY``) or
  from a key a workspace owner saved for their workspace, which is stored encrypted and never
  returned to the browser.

Privacy rule: by default Claude sees only product guidance and the user's own message. Workspace
*shape* (type names, property names, counts, open reviews) is added only when the user ticks
"share workspace summary" for that message. Row values and document text are never sent.
"""
from __future__ import annotations

import base64
import hashlib
import logging
import threading
import time
from collections import defaultdict, deque

import sqlalchemy as sa
from cryptography.fernet import Fernet, InvalidToken

from . import db as T
from .config import Settings

log = logging.getLogger(__name__)

SECRET_NAME = "anthropic_api_key"
MAX_TURNS = 12
MAX_MESSAGE_CHARS = 2000

PRODUCT_BRIEF = """You are Pip, the small, warm and quick-witted bird who lives in DataGram's corner.
DataGram turns a pile of business files (CSV, Excel, JSON, JSONL, PDF, Word, text, Markdown,
Parquet) into one connected knowledge graph. Upload several files at once and each one moves
through: stored, extracting, profiling, schema discovery, mapping, entity resolution, graph
update, validation. DataGram finds entity types (Customer, Order...) and their keys, links
records across files through shared identifiers, merges the same entity seen in different files,
flags near-duplicates and conflicting values for human review (never auto-merging fuzzy
matches), keeps lineage from every property back to the file, sheet, row or page it came from,
and lets people search, explore neighbours and paths, ask questions, and export.

Pages: Overview, Dashboards, Uploads (live per-file status), Datasets (rows, schema), Data quality,
CashFlow Intelligence, Ontology (discovered types, links and the reason for each mapping, editable),
Explore (charts that filter objects), SQL (read-only queries over the objects, a button on Explore), Graph (neighbours, shortest path, time slider), Metrics and rules,
Search and ask, Review queue (duplicates, conflicts, changes that wait), Lineage (where data comes from),
Integrations, Jobs and activity, Administration.

How to talk: like a friendly colleague sitting next to the user. Short paragraphs, plain words,
at most about 120 words unless asked for more. Suggest one concrete next step in the app.
Help the user think about their data: what entities they might have, which identifiers connect
files, what a conflict means. Never invent numbers about their workspace: use only the summary
you are given, and say so when you do not have it. Do not claim DataGram can do things it cannot
(no OCR for scanned PDFs yet, no automatic fuzzy merges)."""


class AssistantError(Exception):
    pass


# ----------------------------------------------------------------------------- key storage
def _fernet(settings: Settings) -> Fernet:
    material = settings.secrets_key or settings.session_secret
    digest = hashlib.sha256(b"datagram-workspace-secrets\0" + material.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def save_key(conn, settings: Settings, ws: str, user_id: str, api_key: str) -> dict:
    token = _fernet(settings).encrypt(api_key.encode()).decode()
    hint = api_key[-4:] if len(api_key) >= 12 else ""
    conn.execute(T.workspace_secrets.delete().where(T.workspace_secrets.c.workspace_id == ws,
                                                    T.workspace_secrets.c.name == SECRET_NAME))
    conn.execute(T.workspace_secrets.insert().values(workspace_id=ws, name=SECRET_NAME, ciphertext=token,
                                                     hint=hint, set_by=user_id, set_at=T.now()))
    return key_status(conn, settings, ws)


def delete_key(conn, ws: str) -> None:
    conn.execute(T.workspace_secrets.delete().where(T.workspace_secrets.c.workspace_id == ws,
                                                    T.workspace_secrets.c.name == SECRET_NAME))


def _load_key(conn, settings: Settings, ws: str | None) -> tuple[str, str]:
    """Return (key, source). Workspace key wins over the server key."""
    if ws:
        row = conn.execute(sa.select(T.workspace_secrets.c.ciphertext).where(
            T.workspace_secrets.c.workspace_id == ws, T.workspace_secrets.c.name == SECRET_NAME)).first()
        if row is not None:
            try:
                return _fernet(settings).decrypt(row.ciphertext.encode()).decode(), "workspace"
            except InvalidToken:
                log.warning("workspace %s has an assistant key that no longer decrypts", ws)
    if settings.anthropic_api_key:
        return settings.anthropic_api_key, "server"
    return "", "none"


def key_status(conn, settings: Settings, ws: str | None) -> dict:
    row = None
    if ws:
        row = conn.execute(sa.select(T.workspace_secrets.c.hint, T.workspace_secrets.c.set_at,
                                     T.workspace_secrets.c.ciphertext).where(
            T.workspace_secrets.c.workspace_id == ws, T.workspace_secrets.c.name == SECRET_NAME)).first()
    readable = False
    if row is not None:
        try:
            _fernet(settings).decrypt(row.ciphertext.encode())
            readable = True
        except InvalidToken:
            readable = False
    source = "workspace" if readable else ("server" if settings.anthropic_api_key else "none")
    return {"mode": "claude" if source != "none" else "guide", "source": source,
            "model": settings.assistant_model if source != "none" else None,
            "workspace_key": {"set": row is not None, "readable": readable,
                              "ends_with": row.hint if row is not None and row.hint else None,
                              "set_at": row.set_at.isoformat() if row is not None and row.set_at else None},
            "server_key": bool(settings.anthropic_api_key)}


# ----------------------------------------------------------------------------- guide mode
def workspace_summary(conn, ws: str) -> dict:
    def count(table, *where):
        return conn.execute(sa.select(sa.func.count()).select_from(table).where(
            table.c.workspace_id == ws, *where)).scalar() or 0
    types = conn.execute(sa.select(T.object_types.c.id, T.object_types.c.name, T.object_types.c.properties)
                         .where(T.object_types.c.workspace_id == ws)).all()
    per_type = dict(conn.execute(sa.select(T.objects.c.object_type_id, sa.func.count()).where(
        T.objects.c.workspace_id == ws, T.objects.c.status == "active").group_by(T.objects.c.object_type_id)).all())
    links = dict(conn.execute(sa.select(T.link_types.c.name, sa.func.count(T.links.c.id)).select_from(
        T.link_types.outerjoin(T.links, sa.and_(T.links.c.link_type_id == T.link_types.c.id,
                                                T.links.c.status == "active")))
        .where(T.link_types.c.workspace_id == ws).group_by(T.link_types.c.name)).all())
    return {
        "files": count(T.files, T.files.c.deleted_at.is_(None)),
        "failed_files": count(T.files, T.files.c.deleted_at.is_(None), T.files.c.status == "FAILED"),
        "files_needing_review": count(T.files, T.files.c.deleted_at.is_(None),
                                      T.files.c.status.in_(["NEEDS_REVIEW", "PARTIALLY_COMPLETED"])),
        "processing": count(T.jobs, T.jobs.c.state.notin_(["COMPLETED", "FAILED", "CANCELLED", "NEEDS_REVIEW",
                                                          "PARTIALLY_COMPLETED"])),
        "datasets": count(T.datasets),
        "object_types": [{"name": t.name, "objects": per_type.get(t.id, 0),
                          "properties": sorted((t.properties or {}).keys())[:12] if isinstance(t.properties, dict)
                          else [p.get("name") for p in (t.properties or [])][:12]} for t in types],
        "link_types": [{"name": k, "links": v} for k, v in links.items()],
        "open_reviews": count(T.review_tasks, T.review_tasks.c.status == "open"),
        "open_duplicate_reviews": count(T.review_tasks, T.review_tasks.c.status == "open",
                                        T.review_tasks.c.kind == "duplicate"),
        "open_conflict_reviews": count(T.review_tasks, T.review_tasks.c.status == "open",
                                       T.review_tasks.c.kind == "conflict"),
    }


def guide_tips(summary: dict | None, page: str = "") -> list[dict]:
    """Deterministic next steps; each tip has a message and an optional in-app destination."""
    if summary is None:
        return [{"text": "Hi, I'm Pip. Pick or create a workspace and I'll walk you through turning files into a graph.",
                 "action": None}]
    tips: list[dict] = []
    if summary["files"] == 0:
        tips.append({"text": "This workspace is empty. Drop a few related files on Uploads together, for example a "
                             "customer list, an order export and a contract PDF. I'll connect them through shared IDs.",
                     "action": {"label": "Upload files", "to": "uploads"}})
        tips.append({"text": "No files handy? Download a synthetic sample pack from Uploads and use that.",
                     "action": {"label": "Get sample files", "to": "uploads"}})
        return tips
    if summary["processing"]:
        tips.append({"text": f"{summary['processing']} file(s) are still being processed. Watch each step live on Uploads.",
                     "action": {"label": "Open Uploads", "to": "uploads"}})
    if summary["failed_files"]:
        tips.append({"text": f"{summary['failed_files']} file(s) failed. Each one shows the stage and the reason; "
                             "most can be fixed and retried.", "action": {"label": "See failures", "to": "uploads"}})
    if summary["files_needing_review"]:
        tips.append({"text": f"{summary['files_needing_review']} file(s) need a look, for example a scanned PDF "
                             "without a text layer or a few malformed lines.", "action": {"label": "Open Uploads", "to": "uploads"}})
    if summary["open_duplicate_reviews"]:
        tips.append({"text": f"I found {summary['open_duplicate_reviews']} possible duplicate(s). I never merge "
                             "these on my own: approve or reject them, and every merge can be undone.",
                     "action": {"label": "Review matches", "to": "reviews"}})
    if summary["open_conflict_reviews"]:
        tips.append({"text": f"{summary['open_conflict_reviews']} value conflict(s): two files disagree. Pick the "
                             "value you trust; the other stays as history.", "action": {"label": "Resolve conflicts", "to": "reviews"}})
    types = sorted(summary["object_types"], key=lambda t: -t["objects"])
    if types:
        names = ", ".join(f"{t['objects']} {t['name']}" for t in types[:4])
        tips.append({"text": f"So far the graph holds {names}. Open the graph and click any node to see its "
                             "neighbours and where every value came from.", "action": {"label": "Explore graph", "to": "graph"}})
        tips.append({"text": f"Try asking: \"how many {types[0]['name']}\" or \"show path between\" two IDs.",
                     "action": {"label": "Ask a question", "to": "search"}})
    if page == "ontology":
        tips.insert(0, {"text": "Each mapping here says why it was chosen. Rename a type or move a column if I guessed wrong; "
                                "it applies to the evidence already loaded.", "action": None})
    return tips[:5]


# ----------------------------------------------------------------------------- Claude mode
class Throttle:
    """Per-user sliding window so one person cannot run up the key owner's bill."""

    def __init__(self, limit: int = 20, window: float = 600.0):
        self.limit, self.window = limit, window
        self.hits: dict[str, deque] = defaultdict(deque)
        self.lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self.lock:
            q = self.hits[key]
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) >= self.limit:
                return False
            q.append(now)
            return True


def _api_message(exc) -> str:
    """The API's own error text (never includes the key), trimmed for display."""
    body = getattr(exc, "body", None)
    err = body.get("error") if isinstance(body, dict) else None
    msg = err.get("message") if isinstance(err, dict) else None
    return str(msg or getattr(exc, "message", "") or "unknown error")[:200]


def _client(api_key: str):
    import anthropic
    return anthropic.Anthropic(api_key=api_key, timeout=45.0, max_retries=1)


def chat(conn, settings: Settings, ws: str | None, messages: list[dict], page: str,
         share_summary: bool) -> dict:
    """Answer the latest user message. Falls back to guide mode when no key is configured."""
    summary = workspace_summary(conn, ws) if ws else None
    tips = guide_tips(summary, page)
    api_key, source = _load_key(conn, settings, ws)
    if not api_key:
        return {"mode": "guide", "reply": tips[0]["text"] if tips else "", "tips": tips, "shared": []}

    turns = [{"role": m["role"], "content": str(m["content"])[:MAX_MESSAGE_CHARS]}
             for m in messages[-MAX_TURNS:] if m.get("role") in ("user", "assistant") and m.get("content")]
    while turns and turns[0]["role"] != "user":
        turns.pop(0)
    if not turns or turns[-1]["role"] != "user":
        raise AssistantError("The last message must be from the user")
    context = [f"The user is on the {page or 'unknown'} page."]
    shared = ["page"]
    if share_summary and summary is not None:
        import json
        context.append("Workspace summary the user chose to share (counts and names only, no row values):\n"
                       + json.dumps(summary, default=str))
        shared.append("workspace_summary")
    else:
        context.append("The user did not share workspace details for this message; do not guess them.")
    import anthropic
    request = dict(
        model=settings.assistant_model,
        max_tokens=2000,
        system=[{"type": "text", "text": PRODUCT_BRIEF, "cache_control": {"type": "ephemeral"}},
                {"type": "text", "text": "\n\n".join(context)}],
        output_config={"effort": "low"},
        messages=turns,
    )
    client = _client(api_key)
    try:
        try:
            resp = client.beta.messages.create(**request, betas=["server-side-fallback-2026-07-01"],
                                               fallbacks="default")
        except anthropic.BadRequestError as exc:
            # Some accounts cannot use the fallback beta; the plain request is still valid.
            log.warning("assistant: Claude rejected the fallback request (%s); retrying without it",
                        _api_message(exc))
            resp = client.messages.create(**request)
    except anthropic.AuthenticationError as exc:
        raise AssistantError("The Anthropic key was rejected. A workspace owner can replace it in Settings.") from exc
    except anthropic.RateLimitError as exc:
        raise AssistantError("Claude is rate limited right now; try again in a minute.") from exc
    except anthropic.APIStatusError as exc:
        reason = _api_message(exc)
        log.warning("assistant: Claude returned %s: %s", exc.status_code, reason)
        # Keep Pip useful: answer in guide mode and say plainly why Claude was not used.
        return {"mode": "guide", "reply": (tips[0]["text"] if tips else ""), "tips": tips, "shared": [],
                "notice": f"Claude was not available ({exc.status_code}: {reason}). Pip answered in guide mode."}
    except anthropic.APIConnectionError as exc:
        raise AssistantError("Could not reach Claude from the server.") from exc
    if resp.stop_reason == "refusal":
        text = "I can't help with that one, but I'm happy to help you explore your data."
    else:
        text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text").strip()
    return {"mode": "claude", "source": source, "model": resp.model, "reply": text, "tips": tips, "shared": shared}

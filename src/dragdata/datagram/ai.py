"""Question answering over the workspace graph.

The reliable path is deterministic: the question is parsed into an explainable retrieval
plan (count, find, neighbours, path) that runs against the stored graph, and every answer
lists the objects and links it used. Nothing is invented: if no object matches, the answer
says so.

An external model is optional and off by default. It is used only when the server has a
provider configured *and* the workspace owner enabled external AI *and* the request asks for
it. Even then it receives only the retrieved objects' titles and properties (never uploaded
files) and the response names the provider that received them.
"""
from __future__ import annotations

import json
import re
import urllib.request
from datetime import date
from time import monotonic

import sqlalchemy as sa

from . import asked_numbers as N
from . import db as T
from . import graphops as G
from . import interfaces as I
from . import measures as M
from . import search as S
from . import valid_time as V
from .actions import ActionError
from .config import Settings
from .labels import closed_types
from .profiling import parse_date, tokens
from .visibility import View

STOP = {"the", "a", "an", "of", "for", "to", "in", "on", "with", "and", "or", "is", "are", "was", "which", "what",
        "who", "show", "me", "find", "list", "all", "any", "does", "do", "have", "has", "by", "from", "about",
        "that", "this", "there", "linked", "connected", "related", "please", "get", "give", "how", "many"}


class OutOfTime(Exception):
    """The caller gave a question only so long."""


def provider_status(settings: Settings) -> dict:
    configured = bool(settings.ai_provider and settings.ai_api_key and settings.ai_model)
    return {"configured": configured, "provider": settings.ai_provider or None, "model": settings.ai_model or None,
            "default_engine": "deterministic", "external_transmission": "opt-in per workspace" if configured else "none",
            "note": None if configured else "No model API key configured: AI assistance is unconfigured; "
                                            "deterministic search and graph queries still work."}


def _types(conn, ws):
    return G._type_map(conn, ws)


def _match_type(types: dict, word: str) -> dict | None:
    w = I.singular(word)
    return next((t for t in types.values() if I.singular(t["name"]) == w or t["concept"] == w), None)


_DATE = re.compile(r"\b(?:as of|as on|as at|on|at)\s+(\d{4}-\d{2}-\d{2}|\d{1,2}[\s/-][a-z0-9]+[\s/-]\d{4}|[a-z]+ \d{1,2},? \d{4})")
_TREND = re.compile(r"\b(trend\w*|history|over time|chang\w+|moved?|grow\w*|grew|gone (?:up|down))\b")


def _date_in(q: str) -> tuple[str | None, str]:
    """The day a question asks about, and the question without it."""
    m = _DATE.search(q)
    day = parse_date(re.sub(r"([a-z]{3})[a-z]*", r"\1", m.group(1)).title()) if m else None  # March -> Mar
    return (day[:10], q[:m.start()] + q[m.end():]) if m and day else (None, q)


def ask_question(conn, ws: str, question: str, settings: Settings, allow_external: bool, view: View,
                 until: float | None = None) -> dict:
    """``until`` is a reading of ``monotonic``: past it the search for a name, which can take hundreds of tries, is given up."""
    types = _types(conn, ws)
    # What a question can name: every type, and every interface as the types behind it.
    askable = {k: {**t, "ids": [k], "of": []} for k, t in types.items()}
    for shape in I.list_interfaces(conn, ws):
        if shape["problem"] is None:
            ids = [x["object_type_id"] for x in shape["implementations"]]
            askable[shape["id"]] = {"name": shape["name"], "concept": None, "ids": ids, "of": [types[x]["name"] for x in ids]}
    q = question.strip()
    ql = q.lower()
    plan: list[str] = []
    result: dict = {"question": q, "engine": "deterministic", "nodes": [], "edges": [], "answer": "", "plan": plan}

    m = re.search(r"(?:path|connect\w*|relat\w*|link\w*)\s+(?:between|from)\s+(.+?)\s+(?:and|to)\s+(.+?)\??$", ql)
    if m:
        a_term, b_term = m.group(1).strip(" '\""), m.group(2).strip(" '\"")
        plan.append(f"Find object matching '{a_term}' and object matching '{b_term}'")
        a, b = (S.find(conn, ws, term, view, 1, values=False) for term in (a_term, b_term))
        if not a or not b:
            result["answer"] = f"No object matches '{a_term if not a else b_term}'."
            return result
        plan.append("Shortest path over stored links (NetworkX on a workspace projection)")
        p = G.shortest_path(conn, ws, a[0].id, b[0].id, view)
        result.update(nodes=p["nodes"], edges=p["edges"])
        result["answer"] = (f"{a[0].title} reaches {b[0].title} in {len(p['edges'])} step(s): "
                            + " → ".join(n["title"] for n in p["nodes"])) if p["found"] else \
            f"No stored path connects {a[0].title} and {b[0].title}."
        return result

    day, rest = _date_in(ql)
    saved = M.match_question(conn, ws, rest if day else q, view, date.fromisoformat(day) if day else None)
    if saved:
        plan.append(f"Evaluate the saved {saved['kind']} '{saved['title']}' (version {saved['version']})"
                    + (f" with what was known at the end of {day}" if day else ""))
        result["measure"] = saved
        result["answer"] = (f"As known at the end of {day}, " if day and saved["result"] else "") + M.say(saved)
        if not day and saved["result"] and _TREND.search(ql):
            plan.append("Evaluate it again for earlier days")
            try:
                result["history"] = M.history(conn, ws, saved["name"], view)
                result["answer"] = M.say_history(result["history"])
            except ActionError as exc:
                result["answer"] += f" Its past cannot be shown: {exc}."
        result["nodes"] = (saved["result"] or {}).get("objects", [])
        result["sources"] = _sources(conn, ws, [n["id"] for n in result["nodes"]][:25])
        return result

    if not day and not _TREND.search(ql) and (number := N.answer(conn, ws, q, view, until)):
        result.update(number)
        result["sources"] = _sources(conn, ws, [n["id"] for n in result["nodes"]][:25])
        return result

    m = re.match(r"how many (\w+)", ql)
    if m:
        t = _match_type(askable, m.group(1))
        if t:
            plan.append(f"Count active objects of type {t['name']}" + (f" ({', '.join(t['of'])})" if t["of"] else ""))
            n = conn.execute(sa.select(sa.func.count()).select_from(T.objects).where(
                T.objects.c.object_type_id.in_(t["ids"]), T.objects.c.status == "active")).scalar()
            stubs = conn.execute(sa.select(sa.func.count()).select_from(T.objects).where(
                T.objects.c.object_type_id.in_(t["ids"]), T.objects.c.status == "active", T.objects.c.is_stub.is_(True))).scalar()
            result["answer"] = f"{n} {t['name']} object(s)" + (f", of which {stubs} are referenced but not yet described by their own file." if stubs else ".")
            return result

    if "conflict" in ql:
        plan.append("List objects whose sources disagree")
        rows = conn.execute(sa.select(T.objects).where(T.objects.c.workspace_id == ws, T.objects.c.status == "active",
                                                       sa.cast(T.objects.c.conflicts, sa.String) != "[]").limit(50)).all()
        result["nodes"] = [G.node_view(r, types) for r in rows]
        result["answer"] = f"{len(rows)} object(s) have conflicting values from different sources." if rows else "No conflicts are recorded."
        return result

    # "<property> of <term> on <date>"
    on, ql = _date_in(ql)

    # "<type> of/for/linked to <term>"
    words = re.findall(r"[\w@.\-]+", ql)
    target_type = next((t for w in words if (t := _match_type(askable, w))), None)
    terms = [w for w in words if w not in STOP and not _match_type(askable, w)]
    anchor = None
    for size in (3, 2, 1):
        for start in range(len(terms) - size + 1):
            if until is not None and monotonic() > until:
                raise OutOfTime
            phrase = " ".join(terms[start:start + size])
            found = S.find(conn, ws, phrase, view, 1, values=False)
            if found:
                anchor = found[0]
                break
        if anchor:
            break
    if anchor and on:
        plan.append(f"Resolve '{anchor.title}' ({types[anchor.object_type_id]['name']})")
        plan.append(f"Read the values and links that were true on {on}")
        then = (V.timeline(conn, ws, anchor.id, on, view) or {})["on"]
        said = [(k, x) for k, x in then["values"].items()
                if x["dated"] and k != types[anchor.object_type_id]["key_property"]]
        asked = [(k, x) for k, x in then["values"].items() if any(n in words for n in tokens(k) if n not in STOP)]
        linked = [x for x in then["links"] if x["dated"] and x["direction"] == "out"]
        if target_type and not asked:
            linked = [x for x in then["links"] if x["type"] in {target_type["name"], *target_type["of"]}]
            said = []
        elif asked:
            said, linked = asked, []
        facts = [f"{' '.join(tokens(k))} {x['value']}" + ("" if x["dated"] else " (from a source that gives no dates)") for k, x in said]
        facts += [f"{x['type']} {x['title']}" + ("" if x["dated"] else " (from a source that gives no dates)") for x in linked[:15]]
        result["nodes"] = [G.node_view(anchor, types)]
        result["answer"] = f"On {on}, {anchor.title}: {', '.join(facts)}." if facts else \
            f"Nothing in the files says what was true of {anchor.title} on {on}."
    elif anchor and target_type and anchor.object_type_id not in target_type["ids"]:
        plan.append(f"Resolve '{anchor.title}' ({types[anchor.object_type_id]['name']})")
        plan.append(f"Traverse links up to 2 steps and keep {target_type['name']} objects")
        nb = G.neighbors(conn, ws, anchor.id, depth=2)
        nodes = [n for n in nb["nodes"] if n["type_id"] in target_type["ids"]]
        keep = {anchor.id} | {n["id"] for n in nodes}
        result["nodes"] = [n for n in nb["nodes"] if n["id"] in keep]
        result["edges"] = [e for e in nb["edges"] if e["source"] in keep or e["target"] in keep]
        result["answer"] = (f"{len(nodes)} {target_type['name']} object(s) connected to {anchor.title}: "
                            + ", ".join(n["title"] for n in nodes[:15])) if nodes else \
            f"No {target_type['name']} objects are linked to {anchor.title} within two steps."
    elif anchor:
        plan.append(f"Resolve '{anchor.title}' and load its neighbourhood")
        nb = G.neighbors(conn, ws, anchor.id, depth=1)
        result["nodes"], result["edges"] = nb["nodes"], nb["edges"]
        others = [n for n in nb["nodes"] if n["id"] != anchor.id]
        result["answer"] = f"{anchor.title} ({types[anchor.object_type_id]['name']}) has {len(others)} directly linked object(s)."
    elif target_type:
        plan.append(f"List {target_type['name']} objects")
        rows = conn.execute(sa.select(T.objects).where(T.objects.c.object_type_id.in_(target_type["ids"]),
                                                       T.objects.c.status == "active").limit(50)).all()
        result["nodes"] = [G.node_view(r, types) for r in rows]
        result["answer"] = f"Showing {len(rows)} {target_type['name']} object(s)."
        if terms:  # without this, all items would pass for the items below their reorder level
            unused = ", ".join(f"“{t}”" for t in dict.fromkeys(terms))
            result["answer"] = (f"I did not find anything for {unused}, so this is not an answer to the whole question. "
                                f"These are {target_type['name']} objects of any kind: {len(rows)} shown.")
    else:
        plan.append("Keyword search across objects")
        result["answer"] = "No stored object matches this question. Try a name, an identifier, or 'how many <type>'."
    result["sources"] = _sources(conn, ws, [n["id"] for n in result["nodes"]][:25])

    # The titles of records are sent, so nothing is when a label closes a kind of record with its names.
    if allow_external and provider_status(settings)["configured"] and result["nodes"] and not closed_types(conn, ws, None):
        try:
            # What leaves is worked out again without any label or role, whoever asks.
            sent = ask_question(conn, ws, question, settings, False, View.load(conn, ws))
            if sent["nodes"]:
                result["ai_summary"] = _external_summary(settings, q, sent)
                result["engine"] = f"deterministic + {settings.ai_provider}"
                result["transmitted_to"] = settings.ai_provider
        except Exception as exc:  # the deterministic answer stands on its own
            result["ai_error"] = f"{type(exc).__name__}"
    return result


def _sources(conn, ws, ids: list[str]) -> list[dict]:
    if not ids:
        return []
    rows = conn.execute(sa.select(T.assertions.c.object_id, T.files.c.filename, T.assertions.c.location)
                        .select_from(T.assertions.join(T.files, T.files.c.id == T.assertions.c.file_id))
                        .where(T.assertions.c.object_id.in_(ids), T.assertions.c.active.is_(True)).limit(200)).all()
    seen, out = set(), []
    for r in rows:
        k = (r.object_id, r.filename)
        if k not in seen:
            seen.add(k)
            out.append({"object_id": r.object_id, "filename": r.filename, "location": r.location})
    return out


def _external_summary(settings: Settings, question: str, result: dict) -> str:  # pragma: no cover - network
    context = [{"title": n["title"], "type": n["type"]} for n in result["nodes"][:40]]
    body = {"model": settings.ai_model, "temperature": 0, "messages": [
        {"role": "system", "content": "Answer only from the provided graph objects. If they do not answer the "
                                      "question, say so. Do not invent records."},
        {"role": "user", "content": f"Question: {question}\nObjects: {json.dumps(context)}\n"
                                    f"Deterministic answer: {result['answer']}"}]}
    base = settings.ai_base_url or "https://openrouter.ai/api/v1"
    req = urllib.request.Request(base.rstrip("/") + "/chat/completions", data=json.dumps(body).encode(),
                                 headers={"content-type": "application/json",
                                          "authorization": f"Bearer {settings.ai_api_key}"})
    with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310
        data = json.loads(resp.read())
    return data["choices"][0]["message"]["content"][:2000]

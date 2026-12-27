"""Operational metrics for monitoring DataGram from outside (for example Grafana Cloud).

Only aggregate, content-free numbers leave this module: counts, durations and error codes.
No filenames, row values, workspace names or user details, so the endpoint can be polled by
an external dashboard without exposing customer data.
"""
from __future__ import annotations

import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from . import db as T

STARTED = time.time()
WINDOW_HOURS = 24
BUCKET_MINUTES = 15
MAX_JOBS = 5000


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    return round(s[min(len(s) - 1, int(round(q * (len(s) - 1))))], 3)


def _error_code(text: str | None) -> str:
    """The leading code of an error ("EXTRACTION_FAILED: ...") without the message text."""
    if not text:
        return "UNKNOWN"
    head = text.split(":", 1)[0].strip()
    return head if head.replace("_", "").isalnum() and head.upper() == head and len(head) <= 40 else "OTHER"


def ops_metrics(engine: Engine, worker: dict | None = None) -> dict:
    now = datetime.now(timezone.utc)
    since = now - timedelta(hours=WINDOW_HOURS)
    t0 = time.perf_counter()
    with engine.connect() as conn:
        conn.execute(sa.text("SELECT 1"))
        db_ms = round((time.perf_counter() - t0) * 1000, 1)
        files_by_status = dict(conn.execute(
            sa.select(T.files.c.status, sa.func.count()).where(T.files.c.deleted_at.is_(None))
            .group_by(T.files.c.status)).all())
        jobs_by_state = dict(conn.execute(sa.select(T.jobs.c.state, sa.func.count()).group_by(T.jobs.c.state)).all())
        recent = conn.execute(
            sa.select(T.jobs.c.id, T.jobs.c.state, T.jobs.c.attempts, T.jobs.c.error, T.jobs.c.created_at,
                      T.jobs.c.started_at, T.jobs.c.finished_at)
            .where(T.jobs.c.created_at >= since).order_by(T.jobs.c.created_at.desc()).limit(MAX_JOBS)).all()
        oldest_queued = conn.execute(sa.select(sa.func.min(T.jobs.c.created_at))
                                     .where(T.jobs.c.state == "QUEUED")).scalar()
        events = conn.execute(
            sa.select(T.job_events.c.job_id, T.job_events.c.state, T.job_events.c.created_at)
            .where(T.job_events.c.created_at >= since, T.job_events.c.job_id.is_not(None))
            .order_by(T.job_events.c.job_id, T.job_events.c.created_at, T.job_events.c.id).limit(MAX_JOBS * 12)).all()
        bytes_24h = conn.execute(sa.select(sa.func.coalesce(sa.func.sum(T.files.c.size_bytes), 0))
                                 .where(T.files.c.created_at >= since)).scalar()
        totals = {
            "workspaces": conn.execute(sa.select(sa.func.count()).select_from(T.workspaces)
                                       .where(T.workspaces.c.deleted_at.is_(None))).scalar(),
            "files": sum(files_by_status.values()),
            "objects": conn.execute(sa.select(sa.func.count()).select_from(T.objects)
                                    .where(T.objects.c.status == "active")).scalar(),
            "links": conn.execute(sa.select(sa.func.count()).select_from(T.links)
                                  .where(T.links.c.status == "active")).scalar(),
            "reviews_open": conn.execute(sa.select(sa.func.count()).select_from(T.review_tasks)
                                         .where(T.review_tasks.c.status == "open")).scalar(),
        }

    durations, waits = [], []
    failures: Counter = Counter()
    buckets: dict[datetime, Counter] = defaultdict(Counter)
    for j in recent:
        created, started, finished = _utc(j.created_at), _utc(j.started_at), _utc(j.finished_at)
        if started and created:
            waits.append((started - created).total_seconds())
        if finished and started:
            durations.append((finished - started).total_seconds())
        if j.state == "FAILED":
            failures[_error_code(j.error)] += 1
        ref = finished or created
        if ref:
            b = ref.replace(minute=ref.minute - ref.minute % BUCKET_MINUTES, second=0, microsecond=0)
            buckets[b]["completed" if j.state in ("COMPLETED", "PARTIALLY_COMPLETED") else
                       "failed" if j.state == "FAILED" else "other"] += 1

    stage_seconds: dict[str, list[float]] = defaultdict(list)
    prev = None
    for e in events:
        if prev is not None and prev.job_id == e.job_id:
            stage_seconds[prev.state].append((_utc(e.created_at) - _utc(prev.created_at)).total_seconds())
        prev = e

    def in_last(hours: int, states: set[str]) -> int:
        edge = now - timedelta(hours=hours)
        count = 0
        for j in recent:
            ref = _utc(j.finished_at) or _utc(j.created_at)
            if j.state in states and ref is not None and ref >= edge:
                count += 1
        return count

    timeline = []
    start = since.replace(minute=since.minute - since.minute % BUCKET_MINUTES, second=0, microsecond=0)
    t = start
    while t <= now:
        c = buckets.get(t, Counter())
        timeline.append({"time": t.isoformat(), "completed": c["completed"], "failed": c["failed"], "other": c["other"]})
        t += timedelta(minutes=BUCKET_MINUTES)

    done = {"COMPLETED", "PARTIALLY_COMPLETED"}
    return {
        "generated_at": now.isoformat(),
        "uptime_seconds": round(time.time() - STARTED),
        "database": {"ok": True, "up": 1, "latency_ms": db_ms},
        "worker": {"alive": bool((worker or {}).get("alive")), **{k: v for k, v in (worker or {}).items()
                                                                   if isinstance(v, (int, float, bool))}},
        "totals": totals,
        "files_by_status": [{"status": k, "count": v} for k, v in sorted(files_by_status.items())],
        "jobs_by_state": [{"state": k, "count": v} for k, v in sorted(jobs_by_state.items())],
        "jobs": {
            "queued": jobs_by_state.get("QUEUED", 0),
            "in_progress": sum(v for k, v in jobs_by_state.items() if k not in done | {"FAILED", "CANCELLED", "HELD",
                                                                                       "NEEDS_REVIEW", "QUEUED"}),
            "completed_1h": in_last(1, done), "completed_24h": in_last(24, done),
            "failed_1h": in_last(1, {"FAILED"}), "failed_24h": in_last(24, {"FAILED"}),
            "retried_24h": sum(1 for j in recent if (j.attempts or 0) > 1),
            "failure_rate_24h": round(in_last(24, {"FAILED"}) / max(1, in_last(24, done | {"FAILED"})), 4),
            "duration_seconds_p50": _pct(durations, 0.5), "duration_seconds_p95": _pct(durations, 0.95),
            "queue_wait_seconds_p95": _pct(waits, 0.95),
            "oldest_queued_age_seconds": round((now - _utc(oldest_queued)).total_seconds()) if oldest_queued else 0,
        },
        "bytes_ingested_24h": int(bytes_24h or 0),
        "failures_by_code_24h": [{"code": k, "count": v} for k, v in failures.most_common()],
        "stage_seconds_p95": [{"stage": k, "p95": _pct(v, 0.95), "count": len(v)}
                              for k, v in sorted(stage_seconds.items())],
        "timeline": timeline,
    }

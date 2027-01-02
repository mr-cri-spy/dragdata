"""Durable, database-backed job worker.

Jobs live in ``ingestion_jobs``. A worker claims one by writing its id and a lease expiry in a
conditional UPDATE, renews the lease with heartbeats while it runs, and clears it when done.
If the process stops (deploy, crash, free-tier spin-down) the lease expires and the next
worker that starts picks the job up again. A job in a terminal state is never claimed, so
completed work does not run twice, and jobs of one workspace run one at a time.

For the free demo this worker runs as a thread inside the API process. The same claim
protocol works unchanged for a separate worker service (``python -m dragdata.datagram.worker``).
"""
from __future__ import annotations

import logging
import os
import socket
import threading
import time
import traceback
from collections.abc import Callable
from datetime import timedelta

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from . import attached, attached_text
from . import automations as AU
from . import db as T
from . import drop_folder
from . import question_rounds as QR
from .cashflow_feed import check_day
from .config import Settings
from .matching import look_one
from .merging import merge_some
from .note_emails import mail_one
from .pipeline import ACTIVE_STATES, emit, process_job
from .sources import pull_one
from .storage import ObjectStore
from .valid_time import turn_the_page
from .webhooks import deliver_one

log = logging.getLogger("datagram.worker")
LEASE_SECONDS = 90


class Worker:
    def __init__(self, engine: Engine, store: ObjectStore, max_file_bytes: int, max_rows: int,
                 poll_seconds: float = 1.0, settings: Settings | None = None) -> None:
        self.engine = engine
        self.store = store
        self.max_file_bytes = max_file_bytes
        self.max_rows = max_rows
        self.poll = poll_seconds
        self.settings = settings
        self.owner = f"{socket.gethostname()}:{os.getpid()}:{id(self) % 10000}"
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self.current_job: str | None = None
        self.started_at = time.time()
        self.processed = 0
        self._next_dates = 0.0
        self._next_turn = 0.0

    # -- lifecycle -------------------------------------------------------
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="datagram-worker", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout)

    def notify(self) -> None:
        self._wake.set()

    def status(self) -> dict:
        return {"owner": self.owner, "alive": bool(self._thread and self._thread.is_alive()),
                "current_job": self.current_job, "processed": self.processed, "lease_seconds": LEASE_SECONDS,
                "mode": "embedded thread (demo); see docs for the dedicated worker route"}

    # -- claiming --------------------------------------------------------
    def claim(self) -> str | None:
        now = T.now()
        with self.engine.begin() as conn:
            busy_ws = set(conn.execute(sa.select(T.jobs.c.workspace_id).where(
                T.jobs.c.state.in_(ACTIVE_STATES[1:]), T.jobs.c.lease_expires_at > now)).scalars())
            candidates = conn.execute(sa.select(T.jobs.c.id, T.jobs.c.workspace_id, T.jobs.c.state,
                                                T.jobs.c.attempts, T.jobs.c.max_attempts)
                                      .where(T.jobs.c.state.in_(ACTIVE_STATES),
                                             sa.or_(T.jobs.c.lease_expires_at.is_(None), T.jobs.c.lease_expires_at < now))
                                      .order_by(T.jobs.c.created_at).limit(20)).all()
        for c in candidates:
            if c.workspace_id in busy_ws:
                continue
            if c.state != "QUEUED" and c.attempts >= c.max_attempts:
                self._give_up(c.id, c.workspace_id)
                continue
            with self.engine.begin() as conn:
                res = conn.execute(T.jobs.update().where(
                    T.jobs.c.id == c.id, T.jobs.c.state.in_(ACTIVE_STATES),
                    sa.or_(T.jobs.c.lease_expires_at.is_(None), T.jobs.c.lease_expires_at < now))
                    .values(lease_owner=self.owner, lease_expires_at=now + timedelta(seconds=LEASE_SECONDS),
                            heartbeat_at=now))
            if res.rowcount == 1:
                if c.state != "QUEUED":
                    emit(self.engine, c.workspace_id, c.id, None, "QUEUED",
                         f"Recovered unfinished job after an interrupted run (was {c.state})",
                         {"recovered_from": c.state, "attempts": c.attempts}, job_state=False)
                return c.id
        return None

    def _give_up(self, job_id: str, ws: str) -> None:
        with self.engine.begin() as conn:
            fid = conn.execute(sa.select(T.jobs.c.file_id).where(T.jobs.c.id == job_id)).scalar()
            conn.execute(T.jobs.update().where(T.jobs.c.id == job_id).values(
                state="FAILED", error="Gave up after repeated interrupted attempts", finished_at=T.now(),
                lease_owner=None, lease_expires_at=None))
        emit(self.engine, ws, job_id, fid, "FAILED", "Gave up after repeated interrupted attempts")

    def _heartbeat(self, job_id: str, done: threading.Event) -> None:
        while not done.wait(LEASE_SECONDS / 3):
            with self.engine.begin() as conn:
                conn.execute(T.jobs.update().where(T.jobs.c.id == job_id, T.jobs.c.lease_owner == self.owner)
                             .values(lease_expires_at=T.now() + timedelta(seconds=LEASE_SECONDS),
                                     heartbeat_at=T.now()))

    def run_one(self) -> str | None:
        job_id = self.claim()
        if not job_id:
            return None
        self.current_job = job_id
        done = threading.Event()
        hb = threading.Thread(target=self._heartbeat, args=(job_id, done), daemon=True)
        hb.start()
        try:
            process_job(self.engine, self.store, job_id, self.max_file_bytes, self.max_rows)
        except Exception as exc:  # unexpected: leave state for retry after lease expiry
            log.error("job %s failed unexpectedly: %s", job_id, traceback.format_exc(limit=5))
            with self.engine.begin() as conn:
                row = conn.execute(sa.select(T.jobs).where(T.jobs.c.id == job_id)).first()
                final = row.attempts >= row.max_attempts
                conn.execute(T.jobs.update().where(T.jobs.c.id == job_id).values(
                    state="FAILED" if final else "QUEUED", error=f"{type(exc).__name__}: {str(exc)[:300]}",
                    lease_owner=None, lease_expires_at=None,
                    finished_at=T.now() if final else None))
            emit(self.engine, row.workspace_id, job_id, row.file_id, "FAILED" if final else "QUEUED",
                 f"Processing error ({type(exc).__name__}); " + ("no retries left" if final else "will retry"))
        finally:
            done.set()
            self.current_job = None
            self.processed += 1
        self._look_again(job_id)
        return job_id

    def _look_again(self, job_id: str) -> None:
        """New data may match a rule. A failure here must not touch the finished job."""
        try:
            with self.engine.begin() as conn:
                ws = conn.execute(sa.select(T.jobs.c.workspace_id).where(T.jobs.c.id == job_id)).scalar()
                if ws:
                    AU.wake(conn, ws)
                    QR.wake(conn, ws)
        except Exception:
            log.error("could not wake the rules and checked questions: %s", traceback.format_exc(limit=5))

    def _dates(self) -> None:
        """Rows with a start or end date change what is true without a new file, so look now and then."""
        if time.monotonic() < self._next_dates:
            return
        try:
            more = turn_the_page(self.engine)
        except Exception:
            log.error("dated rows error: %s", traceback.format_exc(limit=5))
            more = None
        try:
            more = check_day(self.engine) or more
        except Exception:
            log.error("daily CashFlow check error: %s", traceback.format_exc(limit=5))
        self._next_dates = time.monotonic() + (0 if more else 300)

    def _rules(self) -> str | None:
        try:
            return AU.check_one(self.engine)
        except Exception:
            log.error("automatic request error: %s", traceback.format_exc(limit=5))
            return None

    def _beside(self, what: str, step: Callable[[], str | None], wait: float = 5) -> None:
        """Repeat a step that can take long on its own thread, so a slow one never holds up ingestion."""
        def loop() -> None:
            while not self._stop.is_set():
                try:
                    did = step()
                except Exception:
                    log.error("%s loop error: %s", what, traceback.format_exc(limit=5))
                    did = None
                if not did:
                    self._stop.wait(max(self.poll, wait))
        threading.Thread(target=loop, name=f"datagram-{what}", daemon=True).start()

    def _forget(self) -> None:
        from .fixed_lists import clear_away  # it builds on the runtime, which starts this
        clear_away(self.engine)

    def _erase(self) -> None:
        attached.erase_workspaces(self.engine, self.store)

    def _run(self) -> None:
        settings = self.settings
        if settings is not None:
            self._beside("webhooks", lambda: deliver_one(self.engine, settings))
            self._beside("sources", lambda: pull_one(self.engine, self.store, settings))
            if settings.folder:
                self._beside("folder", drop_folder.Watch(self.engine, settings).look, 3)
            self._beside("questions", lambda: QR.ask_one_round(self.engine, settings), 15)
            self._beside("duplicates", lambda: look_one(self.engine), 15)
            self._beside("merges", lambda: merge_some(self.engine), 15)
            self._beside("attached files", lambda: attached_text.read_one(self.engine, self.store), 15)
            self._beside("left-over files", lambda: attached.clear_away(self.engine, self.store), 3600)
            self._beside("lists for programs", self._forget, 300)
            self._beside("deleted workspaces", self._erase, 3600)
            if settings.emails:
                self._beside("emails", lambda: mail_one(self.engine, settings))
        while not self._stop.is_set():
            try:
                did = self.run_one()
            except Exception:
                log.error("worker loop error: %s", traceback.format_exc(limit=5))
                did = None
            # Rules and dates run between files too, once a minute, so a long upload cannot hold them up.
            if not did or time.monotonic() >= self._next_turn:
                self._dates()
                ruled = self._rules()
                self._next_turn = time.monotonic() + 60
                if did or ruled:
                    continue
                self._wake.wait(self.poll)
                self._wake.clear()


def main() -> None:  # pragma: no cover - dedicated worker entry point
    from .config import load_settings
    from .runtime import build_runtime

    rt = build_runtime(load_settings(), start_worker=False)
    w = Worker(rt.engine, rt.store, rt.settings.max_file_bytes, rt.settings.max_rows_per_file,
               settings=rt.settings)
    log.info("dedicated worker %s started", w.owner)
    w._run()


if __name__ == "__main__":  # pragma: no cover
    main()

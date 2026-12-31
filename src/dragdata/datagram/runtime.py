"""Process-wide wiring: settings, engine, object store and worker."""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.engine import Engine

from . import waking
from .config import Settings
from .db import make_engine, migrate
from .storage import LocalObjectStore, ObjectStore, S3ObjectStore
from .worker import Worker


@dataclass
class Runtime:
    settings: Settings
    engine: Engine
    store: ObjectStore
    worker: Worker | None


def build_store(settings: Settings) -> ObjectStore:
    if settings.storage_backend == "s3":
        return S3ObjectStore(settings.s3_endpoint, settings.s3_region, settings.s3_bucket,
                             settings.s3_access_key, settings.s3_secret_key)
    return LocalObjectStore(settings.local_storage_dir, settings.session_secret)


def build_runtime(settings: Settings, start_worker: bool = True) -> Runtime:
    engine = make_engine(settings.database_url)
    migrate(engine)
    engine.update_execution_options(datagram_settings=settings)  # for the keys of other systems that a function asks
    waking.install(engine)
    store = build_store(settings)
    worker = None
    if start_worker and settings.worker_enabled:
        worker = Worker(engine, store, settings.max_file_bytes, settings.max_rows_per_file, settings=settings)
    return Runtime(settings, engine, store, worker)

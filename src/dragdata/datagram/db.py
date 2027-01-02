"""Durable schema for DataGram Core (PostgreSQL in deployment, SQLite for local development).

The relational tables are the system of record. NetworkX graphs are built from them on demand
for algorithms (paths, neighbourhoods); nothing lives only in memory.
"""
from __future__ import annotations

import json
import random
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from hashlib import sha256
from itertools import count
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

SCHEMA_VERSION = 52
metadata = sa.MetaData()
_decode = json.JSONDecoder().decode


def now() -> datetime:
    return datetime.now(UTC)


def aware(t: datetime) -> datetime:
    """UTC with a time zone. SQLite returns naive datetimes; they are always UTC here."""
    return t.replace(tzinfo=UTC) if t.tzinfo is None else t.astimezone(UTC)


UNSUBMITTED = ("draft", "discarded")  # drafts that only the person who made them sees
_ids: ContextVar[Iterator[str] | None] = ContextVar("ids", default=None)


@contextmanager
def ids_from(seed: str) -> Iterator[None]:
    """Inside, new ids follow from ``seed``, so making a change again gives what it makes the same ids."""
    token = _ids.set(sha256(f"{seed}:{n}".encode()).hexdigest() for n in count())
    try:
        yield
    finally:
        _ids.reset(token)


def new_id(prefix: str) -> str:
    if given := _ids.get():
        return f"{prefix}_{next(given)[:20]}"
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


def row_id(prefix: str) -> str:
    """A new id that comes after the ones made before it. For what a load writes in hundreds of thousands: PostgreSQL then adds
    to the end of the index of ids, where random ones would touch all of it."""
    if _ids.get():
        return new_id(prefix)
    return f"{prefix}_{time.time_ns() // 1000:013x}{random.getrandbits(36):09x}"


def _ts(name: str, nullable: bool = False) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def _id() -> sa.Column:
    return sa.Column("id", sa.String(40), primary_key=True)


def _ws() -> sa.Column:
    return sa.Column("workspace_id", sa.String(40),
                     sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)


schema_migrations = sa.Table(
    "dg_schema_migrations", metadata,
    sa.Column("version", sa.Integer, primary_key=True), _ts("applied_at"))

users = sa.Table(
    "users", metadata, _id(),
    sa.Column("email", sa.String(320), nullable=False, unique=True),
    sa.Column("name", sa.String(200), nullable=False),
    sa.Column("password_hash", sa.String(300), nullable=False),
    sa.Column("is_admin", sa.Boolean, nullable=False, default=False),
    sa.Column("is_active", sa.Boolean, nullable=False, default=True),
    _ts("created_at"), _ts("last_login_at", True))

sessions = sa.Table(
    "sessions", metadata, _id(),
    sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
    _ts("created_at"), _ts("expires_at"), _ts("revoked_at", True),
    sa.Column("user_agent", sa.String(300)))

workspaces = sa.Table(
    "workspaces", metadata, _id(),
    sa.Column("name", sa.String(200), nullable=False),
    sa.Column("description", sa.Text, nullable=False, default=""),
    sa.Column("created_by", sa.String(40), sa.ForeignKey("users.id"), nullable=False),
    sa.Column("settings", sa.JSON, nullable=False, default=dict),
    _ts("created_at"), _ts("deleted_at", True))

workspace_secrets = sa.Table(
    "workspace_secrets", metadata,
    sa.Column("workspace_id", sa.String(40), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("name", sa.String(60), primary_key=True),
    sa.Column("ciphertext", sa.Text, nullable=False),
    sa.Column("hint", sa.String(12), nullable=False, default=""),
    sa.Column("set_by", sa.String(40), sa.ForeignKey("users.id"), nullable=True),
    _ts("set_at"))

memberships = sa.Table(
    "workspace_memberships", metadata,
    sa.Column("workspace_id", sa.String(40), sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
              primary_key=True),
    sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("role", sa.String(20), nullable=False),  # owner | editor | viewer
    _ts("created_at"))

batches = sa.Table(
    "ingestion_batches", metadata, _id(), _ws(),
    sa.Column("name", sa.String(200), nullable=False),
    sa.Column("created_by", sa.String(40), sa.ForeignKey("users.id"), nullable=False),
    _ts("created_at"))

files = sa.Table(
    "file_assets", metadata, _id(), _ws(),
    sa.Column("batch_id", sa.String(40), sa.ForeignKey("ingestion_batches.id"), index=True),
    sa.Column("filename", sa.String(300), nullable=False),
    sa.Column("format", sa.String(20), nullable=False),
    sa.Column("content_type", sa.String(120), nullable=False, default="application/octet-stream"),
    sa.Column("size_bytes", sa.BigInteger, nullable=False),
    sa.Column("declared_sha256", sa.String(64)),
    sa.Column("sha256", sa.String(64), index=True),
    sa.Column("storage_key", sa.String(500), nullable=False),
    sa.Column("status", sa.String(30), nullable=False),
    sa.Column("error", sa.Text),
    sa.Column("duplicate_of", sa.String(40)),
    sa.Column("supersedes", sa.String(40)),
    sa.Column("dataset_name", sa.String(200)),
    sa.Column("uploaded_by", sa.String(40), sa.ForeignKey("users.id"), nullable=False),
    sa.Column("extraction_version", sa.String(40)),
    sa.Column("summary", sa.JSON, nullable=False, default=dict),
    _ts("created_at"), _ts("updated_at"), _ts("deleted_at", True))

jobs = sa.Table(
    "ingestion_jobs", metadata, _id(), _ws(),
    sa.Column("file_id", sa.String(40), sa.ForeignKey("file_assets.id", ondelete="CASCADE"),
              nullable=False, index=True),
    sa.Column("kind", sa.String(20), nullable=False, default="ingest"),
    sa.Column("state", sa.String(30), nullable=False, index=True),
    sa.Column("attempts", sa.Integer, nullable=False, default=0),
    sa.Column("max_attempts", sa.Integer, nullable=False, default=3),
    sa.Column("lease_owner", sa.String(80)),
    _ts("lease_expires_at", True), _ts("heartbeat_at", True),
    sa.Column("cancel_requested", sa.Boolean, nullable=False, default=False),
    sa.Column("error", sa.Text),
    sa.Column("stats", sa.JSON, nullable=False, default=dict),
    _ts("created_at"), _ts("started_at", True), _ts("finished_at", True))

job_events = sa.Table(
    "job_events", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True), _ws(),
    sa.Column("job_id", sa.String(40), index=True),
    sa.Column("file_id", sa.String(40), index=True),
    sa.Column("state", sa.String(30), nullable=False),
    sa.Column("message", sa.String(500), nullable=False),
    sa.Column("detail", sa.JSON, nullable=False, default=dict),
    _ts("created_at"))

datasets = sa.Table(
    "datasets", metadata, _id(), _ws(),
    sa.Column("name", sa.String(300), nullable=False),
    sa.Column("kind", sa.String(20), nullable=False),  # table | document
    sa.Column("file_id", sa.String(40), sa.ForeignKey("file_assets.id", ondelete="SET NULL")),
    sa.Column("source_part", sa.String(200)),  # sheet name, table index, JSON path
    sa.Column("object_type_id", sa.String(40)),
    sa.Column("row_count", sa.Integer, nullable=False, default=0),
    sa.Column("columns", sa.JSON, nullable=False, default=list),
    sa.Column("profile", sa.JSON, nullable=False, default=dict),
    sa.Column("quality", sa.JSON, nullable=False, default=list),
    sa.Column("schema_version", sa.Integer, nullable=False, default=1),
    _ts("created_at"), _ts("updated_at"))

schema_versions = sa.Table(
    "dataset_schema_versions", metadata, _id(), _ws(),
    sa.Column("dataset_id", sa.String(40), sa.ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False),
    sa.Column("version", sa.Integer, nullable=False),
    sa.Column("columns", sa.JSON, nullable=False),
    sa.Column("file_id", sa.String(40)),
    _ts("created_at"))

object_types = sa.Table(
    "ontology_object_types", metadata, _id(), _ws(),
    sa.Column("name", sa.String(120), nullable=False),
    sa.Column("concept", sa.String(120), nullable=False),
    sa.Column("key_property", sa.String(120)),
    sa.Column("title_property", sa.String(120)),
    sa.Column("description", sa.Text, nullable=False, default=""),
    sa.Column("status", sa.String(20), nullable=False),  # auto_approved | approved | proposed | rejected
    sa.Column("origin", sa.String(20), nullable=False, default="discovered"),
    sa.Column("properties", sa.JSON, nullable=False, default=list),
    sa.Column("version", sa.Integer, nullable=False, default=1),
    _ts("created_at"), _ts("updated_at"),
    sa.UniqueConstraint("workspace_id", "concept", name="uq_object_type_concept"))

link_types = sa.Table(
    "ontology_link_types", metadata, _id(), _ws(),
    sa.Column("name", sa.String(160), nullable=False),
    sa.Column("source_type_id", sa.String(40), sa.ForeignKey("ontology_object_types.id", ondelete="CASCADE"),
              nullable=False),
    sa.Column("target_type_id", sa.String(40), sa.ForeignKey("ontology_object_types.id", ondelete="CASCADE"),
              nullable=False),
    sa.Column("via_property", sa.String(120)),
    sa.Column("status", sa.String(20), nullable=False),
    sa.Column("rationale", sa.Text, nullable=False, default=""),
    _ts("created_at"),
    sa.UniqueConstraint("workspace_id", "name", "source_type_id", "target_type_id", name="uq_link_type"))

link_goals = sa.Table(  # what the values of a property name, where that is not the key of the second type, see ``value_links``
    "link_goals", metadata,
    sa.Column("link_type_id", sa.String(40), sa.ForeignKey("ontology_link_types.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("property", sa.String(120), nullable=False))

mappings = sa.Table(
    "schema_mappings", metadata, _id(), _ws(),
    sa.Column("dataset_id", sa.String(40), sa.ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False),
    sa.Column("source_column", sa.String(200), nullable=False),
    sa.Column("kind", sa.String(20), nullable=False),  # key | property | link | ignored
    sa.Column("object_type_id", sa.String(40)),
    sa.Column("property_name", sa.String(120)),
    sa.Column("link_type_id", sa.String(40)),
    sa.Column("transform", sa.String(120), nullable=False, default="identity"),
    sa.Column("rationale", sa.Text, nullable=False, default=""),
    sa.Column("evidence", sa.JSON, nullable=False, default=dict),
    sa.Column("status", sa.String(20), nullable=False),
    _ts("created_at"))

ontology_changes = sa.Table(
    "ontology_versions", metadata, _id(), _ws(),
    sa.Column("version", sa.Integer, nullable=False),
    sa.Column("change", sa.JSON, nullable=False),
    sa.Column("actor", sa.String(80), nullable=False),
    _ts("created_at"))

objects = sa.Table(
    "graph_objects", metadata, _id(), _ws(),
    sa.Column("object_type_id", sa.String(40), sa.ForeignKey("ontology_object_types.id", ondelete="CASCADE"),
              nullable=False, index=True),
    sa.Column("key_value", sa.String(300), nullable=False),
    sa.Column("title", sa.String(400), nullable=False),
    sa.Column("properties", sa.JSON, nullable=False, default=dict),
    sa.Column("conflicts", sa.JSON, nullable=False, default=list),
    sa.Column("status", sa.String(20), nullable=False, default="active"),
    sa.Column("merged_into", sa.String(40)),
    sa.Column("version", sa.Integer, nullable=False, default=1),
    sa.Column("source_count", sa.Integer, nullable=False, default=0),
    sa.Column("is_stub", sa.Boolean, nullable=False, default=False),
    _ts("created_at"), _ts("updated_at"),
    sa.UniqueConstraint("workspace_id", "object_type_id", "key_value", name="uq_object_identity"))

# When an object that was only referred to first got a row of its own. Objects that always had one are not listed.
object_described = sa.Table(
    "graph_object_described", metadata, _id(),
    sa.Column("object_id", sa.String(40), sa.ForeignKey("graph_objects.id", ondelete="CASCADE"),
              nullable=False, index=True),
    _ts("since"))

object_versions = sa.Table(
    "graph_object_versions", metadata, _id(), _ws(),
    sa.Column("object_id", sa.String(40), sa.ForeignKey("graph_objects.id", ondelete="CASCADE"),
              nullable=False, index=True),
    sa.Column("version", sa.Integer, nullable=False),
    sa.Column("properties", sa.JSON, nullable=False),
    sa.Column("changed", sa.JSON, nullable=False, default=dict),
    sa.Column("job_id", sa.String(40)),
    sa.Column("reason", sa.String(200), nullable=False, default=""),
    _ts("created_at"))

links = sa.Table(
    "graph_links", metadata, _id(), _ws(),
    sa.Column("link_type_id", sa.String(40), sa.ForeignKey("ontology_link_types.id", ondelete="CASCADE"),
              nullable=False),
    sa.Column("source_id", sa.String(40), sa.ForeignKey("graph_objects.id", ondelete="CASCADE"),
              nullable=False, index=True),
    sa.Column("target_id", sa.String(40), sa.ForeignKey("graph_objects.id", ondelete="CASCADE"),
              nullable=False, index=True),
    sa.Column("status", sa.String(20), nullable=False, default="active"),
    sa.Column("evidence", sa.JSON, nullable=False, default=list),
    sa.Column("job_id", sa.String(40)),
    _ts("created_at"), _ts("updated_at"),
    sa.UniqueConstraint("link_type_id", "source_id", "target_id", name="uq_link"))

records = sa.Table(
    "extracted_records", metadata, _id(), _ws(),
    sa.Column("dataset_id", sa.String(40), sa.ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False),  # see ix_records_ds_row
    sa.Column("file_id", sa.String(40), sa.ForeignKey("file_assets.id", ondelete="CASCADE"),
              nullable=False, index=True),
    sa.Column("row_number", sa.Integer, nullable=False),
    sa.Column("location", sa.JSON, nullable=False),
    sa.Column("data", sa.JSON, nullable=False),
    sa.Column("normalized", sa.JSON, nullable=False),
    sa.Column("object_id", sa.String(40), index=True),
    sa.Column("job_id", sa.String(40)),
    _ts("created_at"))

assertions = sa.Table(
    "source_assertions", metadata, _id(), _ws(),
    sa.Column("object_id", sa.String(40), sa.ForeignKey("graph_objects.id", ondelete="CASCADE"), nullable=False),  # see ix_assert_obj_prop
    sa.Column("original_object_id", sa.String(40), nullable=False),
    sa.Column("property", sa.String(120), nullable=False),
    sa.Column("value", sa.JSON),
    sa.Column("record_id", sa.String(40), sa.ForeignKey("extracted_records.id", ondelete="CASCADE")),
    sa.Column("file_id", sa.String(40), sa.ForeignKey("file_assets.id", ondelete="CASCADE"), index=True),
    sa.Column("source_column", sa.String(200)),
    sa.Column("transform", sa.String(120), nullable=False, default="identity"),
    sa.Column("location", sa.JSON, nullable=False, default=dict),
    sa.Column("active", sa.Boolean, nullable=False, default=True),
    sa.Column("job_id", sa.String(40)),
    _ts("created_at"))

doc_blocks = sa.Table(
    "document_blocks", metadata, _id(), _ws(),
    sa.Column("file_id", sa.String(40), sa.ForeignKey("file_assets.id", ondelete="CASCADE"),
              nullable=False, index=True),
    sa.Column("object_id", sa.String(40)),
    sa.Column("location", sa.JSON, nullable=False),
    sa.Column("text", sa.Text, nullable=False),
    _ts("created_at"))

review_tasks = sa.Table(
    "review_tasks", metadata, _id(), _ws(),
    sa.Column("kind", sa.String(30), nullable=False),  # duplicate | conflict | mapping | scanned
    sa.Column("status", sa.String(20), nullable=False, index=True),
    sa.Column("title", sa.String(400), nullable=False),
    sa.Column("fingerprint", sa.String(120), nullable=False),
    sa.Column("payload", sa.JSON, nullable=False, default=dict),
    sa.Column("resolution", sa.JSON),
    sa.Column("resolved_by", sa.String(40)),
    _ts("created_at"), _ts("resolved_at", True),
    sa.UniqueConstraint("workspace_id", "fingerprint", name="uq_review_fingerprint"))

merges = sa.Table(
    "entity_merges", metadata, _id(), _ws(),
    sa.Column("survivor_id", sa.String(40), nullable=False),
    sa.Column("merged_id", sa.String(40), nullable=False),
    sa.Column("actor", sa.String(40), nullable=False),
    sa.Column("undo", sa.JSON, nullable=False),
    sa.Column("review_task_id", sa.String(40)),
    _ts("created_at"), _ts("undone_at", True))

action_types = sa.Table(
    "action_types", metadata, _id(), _ws(),
    sa.Column("name", sa.String(60), nullable=False),
    sa.Column("title", sa.String(120), nullable=False),
    sa.Column("object_type_id", sa.String(40), sa.ForeignKey("ontology_object_types.id", ondelete="CASCADE"),
              nullable=False),
    sa.Column("definition", sa.JSON, nullable=False),
    sa.Column("version", sa.Integer, nullable=False, default=1),
    sa.Column("status", sa.String(20), nullable=False, default="active"),  # active | retired
    sa.Column("created_by", sa.String(40)),
    _ts("created_at"), _ts("updated_at"),
    sa.UniqueConstraint("workspace_id", "name", name="uq_action_type_name"))

action_runs = sa.Table(
    "action_runs", metadata, _id(), _ws(),
    sa.Column("action_type_id", sa.String(40), sa.ForeignKey("action_types.id", ondelete="SET NULL")),
    sa.Column("action_name", sa.String(60), nullable=False),
    sa.Column("action_version", sa.Integer, nullable=False),
    sa.Column("object_id", sa.String(40), index=True),
    sa.Column("parameters", sa.JSON, nullable=False, default=dict),
    sa.Column("status", sa.String(20), nullable=False),  # waiting | applied | rejected | undone | withdrawn
    sa.Column("submitted_by", sa.String(320), nullable=False),
    sa.Column("submitted_by_id", sa.String(40)),
    sa.Column("via", sa.String(20), nullable=False),  # app | agent | rule
    sa.Column("decided_by", sa.String(40)),
    sa.Column("review_task_id", sa.String(40)),
    sa.Column("effects", sa.JSON, nullable=False, default=list),
    sa.Column("note", sa.Text, nullable=False, default=""),
    sa.Column("idempotency_key", sa.String(120)),
    _ts("created_at"), _ts("decided_at", True), _ts("undone_at", True),
    sa.UniqueConstraint("workspace_id", "idempotency_key", name="uq_action_run_key"))

measures = sa.Table(
    "measures", metadata, _id(), _ws(),
    sa.Column("kind", sa.String(20), nullable=False),  # metric | rule
    sa.Column("name", sa.String(60), nullable=False),
    sa.Column("title", sa.String(120), nullable=False),
    sa.Column("object_type_id", sa.String(40), nullable=False),  # an object type or an interface
    sa.Column("definition", sa.JSON, nullable=False),
    sa.Column("version", sa.Integer, nullable=False, default=1),
    sa.Column("created_by", sa.String(40)),
    _ts("created_at"), _ts("updated_at"),
    sa.UniqueConstraint("workspace_id", "name", name="uq_measure_name"))

# The metrics and rules a limited member gets, worked out over the objects they see.
member_measures = sa.Table(
    "member_measures", metadata,
    sa.Column("workspace_id", sa.String(40), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("measure_id", sa.String(40), sa.ForeignKey("measures.id", ondelete="CASCADE"), primary_key=True))

# A rule that asks for an action on each object that starts to match it.
automations = sa.Table(
    "automations", metadata, _id(), _ws(),
    sa.Column("measure_id", sa.String(40), nullable=False),  # the rule; it may be deleted later
    sa.Column("action_type_id", sa.String(40), sa.ForeignKey("action_types.id", ondelete="CASCADE"), nullable=False),
    sa.Column("parameters", sa.JSON, nullable=False, default=dict),
    sa.Column("active", sa.Boolean, nullable=False, default=True),
    _ts("next_check_at"), _ts("checked_at", True),
    _ts("lease_expires_at", True),  # set while a worker is checking it
    sa.Column("result", sa.JSON),  # what the last check found
    sa.Column("created_by", sa.String(40)),
    _ts("created_at"),
    sa.UniqueConstraint("measure_id", "action_type_id", name="uq_automation_pair"),
    sa.Index("ix_automation_due", "next_check_at"))

automation_matches = sa.Table(
    "automation_matches", metadata,
    sa.Column("automation_id", sa.String(40), sa.ForeignKey("automations.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("object_id", sa.String(40), primary_key=True),
    sa.Column("run_id", sa.String(40)),  # null when the action refused this object
    sa.Column("tried", sa.String(40), nullable=False),  # object version and action version at that time
    sa.Column("problem", sa.Text),
    _ts("created_at"))

interfaces = sa.Table(
    "ontology_interfaces", metadata, _id(), _ws(),
    sa.Column("name", sa.String(60), nullable=False),
    sa.Column("definition", sa.JSON, nullable=False),
    sa.Column("version", sa.Integer, nullable=False, default=1),
    sa.Column("created_by", sa.String(40)),
    _ts("created_at"), _ts("updated_at"),
    sa.UniqueConstraint("workspace_id", "name", name="uq_interface_name"))

webhooks = sa.Table(
    "webhooks", metadata, _id(), _ws(),
    sa.Column("name", sa.String(120), nullable=False),
    sa.Column("url", sa.String(1000), nullable=False),
    sa.Column("events", sa.JSON, nullable=False, default=list),
    sa.Column("ciphertext", sa.Text, nullable=False),  # signing secret, encrypted
    sa.Column("active", sa.Boolean, nullable=False, default=True),
    sa.Column("created_by", sa.String(40)),
    _ts("created_at"))

agent_tokens = sa.Table(
    "agent_tokens", metadata, _id(), _ws(),
    sa.Column("name", sa.String(120), nullable=False),
    sa.Column("token_hash", sa.String(64), nullable=False, unique=True),  # SHA-256; the token is never stored
    sa.Column("hint", sa.String(8), nullable=False),
    sa.Column("scopes", sa.JSON, nullable=False, default=list),  # read | propose
    sa.Column("created_by", sa.String(40), nullable=False),
    _ts("created_at"), _ts("expires_at"), _ts("revoked_at", nullable=True), _ts("last_used_at", nullable=True),
    sa.Column("calls", sa.Integer, nullable=False, default=0))

# What a token that opens only chosen parts of a workspace opens. Such a token has a prefix of its own, so a server that does
# not know this table refuses it instead of opening everything.
agent_token_reach = sa.Table(
    "agent_token_reach", metadata,
    sa.Column("token_id", sa.String(40), sa.ForeignKey("agent_tokens.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("chosen", sa.JSON, nullable=False))  # types by id, and actions, functions and metrics by name

# Which token asked for a run through the interface for programs. Two tokens can have one name.
token_runs = sa.Table(
    "token_runs", metadata,
    sa.Column("run_id", sa.String(40), sa.ForeignKey("action_runs.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("token_id", sa.String(40), sa.ForeignKey("agent_tokens.id", ondelete="CASCADE"), primary_key=True, index=True))

# The library for developers as a package. A version never changes, so its files are kept as they were made.
library_packages = sa.Table(
    "library_packages", metadata, _id(), _ws(),
    sa.Column("name", sa.String(60), nullable=False),
    sa.Column("chosen", sa.JSON(none_as_null=True)),  # as in agent_token_reach, or nothing for the whole workspace
    _ts("created_at"),
    sa.UniqueConstraint("workspace_id", "name", name="uq_library_package_name"))

library_versions = sa.Table(
    "library_versions", metadata, _id(),
    sa.Column("package_id", sa.String(40), sa.ForeignKey("library_packages.id", ondelete="CASCADE"), nullable=False),
    sa.Column("number", sa.String(30), nullable=False),
    sa.Column("what", sa.JSON, nullable=False),  # what programs.describe said, to tell what is different in the next one
    sa.Column("changes", sa.JSON, nullable=False),
    sa.Column("note", sa.Text, nullable=False, default=""),
    sa.Column("source", sa.String(64), nullable=False),  # SHA-256 of what the files were written from
    sa.Column("python", sa.LargeBinary), sa.Column("typescript", sa.LargeBinary), sa.Column("java", sa.LargeBinary),  # empty once withdrawn
    sa.Column("made_by", sa.String(40), sa.ForeignKey("users.id"), nullable=False),
    _ts("made_at"), _ts("withdrawn_at", nullable=True),
    sa.UniqueConstraint("package_id", "number", name="uq_library_version_number"))

# A long list that a program reads page by page as it was at one moment, for some minutes. See fixed_lists.py.
fixed_lists = sa.Table(
    "fixed_lists", metadata, _id(), _ws(),
    sa.Column("asked_by", sa.String(40), nullable=False, index=True),  # a person or a token
    sa.Column("asked", sa.String(64), nullable=False),  # SHA-256 of the question
    sa.Column("may_see", sa.String(64), nullable=False),  # and of what the reader could see
    _ts("created_at"))

fixed_pages = sa.Table(
    "fixed_pages", metadata,
    sa.Column("list_id", sa.String(40), sa.ForeignKey("fixed_lists.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("number", sa.Integer, primary_key=True),
    sa.Column("body", sa.LargeBinary, nullable=False))

# An agent that signs in gets a row in agent_tokens, the grant, and short-lived tokens here that lead to it.
oauth_codes = sa.Table(
    "oauth_codes", metadata, _id(), _ws(),
    sa.Column("code_hash", sa.String(64), nullable=False, unique=True),
    sa.Column("user_id", sa.String(40), nullable=False),
    sa.Column("client_id", sa.String(500), nullable=False),
    sa.Column("client_name", sa.String(120), nullable=False),
    sa.Column("redirect_uri", sa.String(1000), nullable=False),
    sa.Column("code_challenge", sa.String(64), nullable=False),
    sa.Column("scopes", sa.JSON, nullable=False),
    sa.Column("grant_days", sa.Integer, nullable=False),
    sa.Column("grant_id", sa.String(40)),
    _ts("created_at"), _ts("expires_at"), _ts("used_at", nullable=True))

oauth_tokens = sa.Table(
    "oauth_tokens", metadata, _id(), _ws(),
    sa.Column("grant_id", sa.String(40), sa.ForeignKey("agent_tokens.id", ondelete="CASCADE"), nullable=False, index=True),
    sa.Column("kind", sa.String(10), nullable=False),  # access | refresh
    sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
    sa.Column("client_id", sa.String(500), nullable=False),
    _ts("created_at"), _ts("expires_at"), _ts("used_at", nullable=True))

# A web page of a customer's own where members sign in. It reads with the rights of the person who uses it, and only the chosen parts.
own_pages = sa.Table(
    "own_pages", metadata, _id(), _ws(),
    sa.Column("name", sa.String(60), nullable=False),
    sa.Column("returns", sa.JSON, nullable=False),  # the addresses that people come back to, which also say where the page is
    sa.Column("chosen", sa.JSON, nullable=False),  # as in agent_token_reach
    sa.Column("created_by", sa.String(40), nullable=False),
    _ts("created_at"), _ts("closed_at", nullable=True))

page_sessions = sa.Table(
    "page_sessions", metadata, _id(), _ws(),
    sa.Column("page_id", sa.String(40), sa.ForeignKey("own_pages.id", ondelete="CASCADE"), nullable=False, index=True),
    sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
    _ts("created_at"), _ts("expires_at"), _ts("ended_at", nullable=True), _ts("last_used_at", nullable=True))

page_tokens = sa.Table(
    "page_tokens", metadata, _id(),
    sa.Column("session_id", sa.String(40), sa.ForeignKey("page_sessions.id", ondelete="CASCADE"), nullable=False, index=True),
    sa.Column("kind", sa.String(10), nullable=False),  # access | refresh
    sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
    _ts("created_at"), _ts("expires_at"), _ts("used_at", nullable=True))

property_visibility = sa.Table(
    "property_visibility", metadata, _id(), _ws(),
    sa.Column("object_type_id", sa.String(40), sa.ForeignKey("ontology_object_types.id", ondelete="CASCADE"),
              nullable=False),
    sa.Column("property", sa.String(120), nullable=False),
    sa.Column("visible_to", sa.String(10), nullable=False),  # editor | owner: the lowest role that sees the values
    _ts("created_at"),
    sa.UniqueConstraint("object_type_id", "property", name="uq_property_visibility"))

# A security label, such as "Payroll". See labels.py.
labels = sa.Table(
    "security_labels", metadata, _id(), _ws(),
    sa.Column("name", sa.String(60), nullable=False),
    sa.Column("kinds", sa.JSON, nullable=False),  # kinds of content it covers by itself, also in files that come later
    _ts("created_at"),
    sa.UniqueConstraint("workspace_id", "name", name="uq_security_label_name"))

label_properties = sa.Table(
    "security_label_properties", metadata,
    sa.Column("label_id", sa.String(40), sa.ForeignKey("security_labels.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("object_type_id", sa.String(40), sa.ForeignKey("ontology_object_types.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("property", sa.String(120), primary_key=True))

# Whole files that a label covers, by name, so that the next version of a file is covered before it is read.
label_files = sa.Table(
    "security_label_files", metadata,
    sa.Column("label_id", sa.String(40), sa.ForeignKey("security_labels.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("filename", sa.String(300), primary_key=True))

# Folders for files. A name is in one at most, with every version of the file. See folders.py.
folders = sa.Table(
    "folders", metadata, _id(), _ws(),
    sa.Column("name", sa.String(80), nullable=False),
    sa.Column("parent_id", sa.String(40), sa.ForeignKey("folders.id"), index=True),
    _ts("created_at"))

folder_names = sa.Table(
    "folder_names", metadata,
    sa.Column("workspace_id", sa.String(40), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("name", sa.String(900), primary_key=True),  # without capitals, which can take more letters
    sa.Column("folder_id", sa.String(40), sa.ForeignKey("folders.id", ondelete="CASCADE"), nullable=False, index=True))

# The people who may change what is in a folder and in those inside it, whatever their role here.
folder_people = sa.Table(
    "folder_people", metadata,
    sa.Column("folder_id", sa.String(40), sa.ForeignKey("folders.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True))

# Folders where only those people and the owners may change something.
folders_closed = sa.Table(
    "folders_closed", metadata,
    sa.Column("folder_id", sa.String(40), sa.ForeignKey("folders.id", ondelete="CASCADE"), primary_key=True))

# Folders that a label covers, with everything that is or comes in them.
label_folders = sa.Table(
    "security_label_folders", metadata,
    sa.Column("label_id", sa.String(40), sa.ForeignKey("security_labels.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("folder_id", sa.String(40), sa.ForeignKey("folders.id", ondelete="CASCADE"), primary_key=True))

# Whole kinds of records that a label covers, names included. "*" stands for all of them, also those that come later.
label_types = sa.Table(
    "security_label_types", metadata,
    sa.Column("label_id", sa.String(40), sa.ForeignKey("security_labels.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("object_type_id", sa.String(40), primary_key=True))

# What the columns of a file filled before they were read as something else. A label on the file covers that too.
former_mappings = sa.Table(
    "former_mappings", metadata,
    sa.Column("file_id", sa.String(40), sa.ForeignKey("file_assets.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("object_type_id", sa.String(40), primary_key=True),
    sa.Column("property", sa.String(200), primary_key=True))

label_people = sa.Table(
    "security_label_people", metadata,
    sa.Column("label_id", sa.String(40), sa.ForeignKey("security_labels.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True))

# Who looks after a label. A label with keepers also closes to owners who do not hold it, and only they change it. A person
# who keeps one cannot be deleted, or the label would open by itself.
label_keepers = sa.Table(
    "security_label_keepers", metadata,
    sa.Column("label_id", sa.String(40), sa.ForeignKey("security_labels.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id"), primary_key=True))

# A label that opens only to someone who said why, for so many hours, and what they said.
label_asks = sa.Table(
    "security_label_asks", metadata,
    sa.Column("label_id", sa.String(40), sa.ForeignKey("security_labels.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("hours", sa.Integer, nullable=False))

label_openings = sa.Table(
    "security_label_openings", metadata, _id(),
    sa.Column("label_id", sa.String(40), sa.ForeignKey("security_labels.id", ondelete="CASCADE"), nullable=False, index=True),
    sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    sa.Column("reason", sa.String(500), nullable=False),
    _ts("opened_at"), _ts("until"))

# Kinds of work, the labels that stay open during each, what each person chose, and who has to choose. See working.py.
works = sa.Table(
    "works", metadata, _id(), _ws(),
    sa.Column("name", sa.String(60), nullable=False),
    _ts("created_at"),
    sa.UniqueConstraint("workspace_id", "name", name="uq_work_name"))

work_labels = sa.Table(
    "work_labels", metadata,
    sa.Column("work_id", sa.String(40), sa.ForeignKey("works.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("label_id", sa.String(40), sa.ForeignKey("security_labels.id", ondelete="CASCADE"), primary_key=True))

work_choices = sa.Table(
    "work_choices", metadata,
    sa.Column("workspace_id", sa.String(40), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("work_id", sa.String(40), nullable=False),  # no foreign key: when the work is deleted, the choice stays and opens nothing
    _ts("chosen_at"))

work_rules = sa.Table(
    "work_rules", metadata,
    sa.Column("workspace_id", sa.String(40), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("must", sa.String(10), nullable=False))  # nobody | members | everyone

# Labels that a rule of the company directory gave, so that it takes back those and not what an owner gave by hand.
directory_labels = sa.Table(
    "directory_labels", metadata,
    sa.Column("label_id", sa.String(40), sa.ForeignKey("security_labels.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True))

# Someone who signs in with a company account. See directory.py.
directory_accounts = sa.Table(
    "directory_accounts", metadata, _id(),
    sa.Column("issuer", sa.String(300), nullable=False),
    sa.Column("subject", sa.String(300), nullable=False),  # the directory's own id, which never changes hands
    sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
    sa.Column("groups", sa.JSON, nullable=False),  # at their last sign-in
    _ts("created_at"), _ts("last_at"),
    sa.UniqueConstraint("issuer", "subject", name="uq_directory_account"))

directory_rules = sa.Table(
    "directory_rules", metadata, _id(), _ws(),
    sa.Column("position", sa.Integer, nullable=False),
    sa.Column("directory_group", sa.String(200), nullable=False),
    sa.Column("note", sa.String(200), nullable=False),
    sa.Column("role", sa.String(20), nullable=False),  # viewer | editor
    sa.Column("group_id", sa.String(40), sa.ForeignKey("member_groups.id")),  # a group with a rule cannot be deleted
    sa.Column("labels", sa.JSON, nullable=False),
    _ts("created_at"))

# Members who are here because of a rule, not because an owner added them.
directory_members = sa.Table(
    "directory_members", metadata,
    sa.Column("workspace_id", sa.String(40), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True))

# A property worked out from others when it is read. See formulas.py.
calculated_properties = sa.Table(
    "calculated_properties", metadata, _id(), _ws(),
    sa.Column("object_type_id", sa.String(40), sa.ForeignKey("ontology_object_types.id", ondelete="CASCADE"),
              nullable=False, index=True),
    sa.Column("name", sa.String(80), nullable=False),
    sa.Column("formula", sa.Text, nullable=False),
    sa.Column("description", sa.String(300), nullable=False),
    sa.Column("created_by", sa.String(40)),
    _ts("created_at"), _ts("updated_at"),
    sa.UniqueConstraint("object_type_id", "name", name="uq_calculated_property"))

# Functions written in code. One row for each version, and the highest one counts. See code_functions.py.
code_functions = sa.Table(
    "code_functions", metadata, _id(), _ws(),
    sa.Column("name", sa.String(80), nullable=False),
    sa.Column("version", sa.Integer, nullable=False),
    sa.Column("code", sa.Text, nullable=False),
    sa.Column("examples", sa.JSON, nullable=False),
    sa.Column("deleted", sa.Boolean, nullable=False),
    sa.Column("created_by", sa.String(320)),
    _ts("created_at"),
    sa.UniqueConstraint("workspace_id", "name", "version", name="uq_code_function_version"))

# The steps that a version of a function was put together from, for one that was not written as code. See by_steps.py.
function_steps = sa.Table(
    "function_steps", metadata,
    sa.Column("function_id", sa.String(40), sa.ForeignKey("code_functions.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("definition", sa.JSON, nullable=False))

function_cases = sa.Table(  # what a function that reads records or asks elsewhere has to give, see ``function_cases``
    "function_cases", metadata, _id(), _ws(),
    sa.Column("function", sa.String(80), nullable=False),
    sa.Column("definition", sa.JSON, nullable=False),  # what goes in, and what has to come out
    sa.Column("updated_by", sa.String(320)),
    _ts("created_at"), _ts("updated_at"))

function_case_tries = sa.Table(  # how each came out the last time with a version. Never what it gave
    "function_case_tries", metadata,
    sa.Column("case_id", sa.String(40), sa.ForeignKey("function_cases.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("version", sa.Integer, primary_key=True),
    sa.Column("right", sa.Boolean, nullable=False),
    _ts("tried_at"))

outside_systems = sa.Table(  # what a function in code can ask, see ``outside``
    "outside_systems", metadata, _id(), _ws(),
    sa.Column("name", sa.String(40), nullable=False),
    sa.Column("definition", sa.JSON, nullable=False),  # the address, what is filled in, and how long an answer is kept
    sa.Column("ciphertext", sa.Text, nullable=False),  # the key, encrypted, or nothing
    sa.Column("version", sa.Integer, nullable=False),
    sa.Column("created_by", sa.String(40)), sa.Column("updated_by", sa.String(40)),
    _ts("created_at"), _ts("updated_at"),
    sa.UniqueConstraint("workspace_id", "name", name="uq_outside_system_name"))

dashboards = sa.Table(
    "dashboards", metadata, _id(), _ws(),
    sa.Column("name", sa.String(80), nullable=False),
    sa.Column("definition", sa.JSON, nullable=False),  # tiles and filters; never a number
    sa.Column("version", sa.Integer, nullable=False),
    sa.Column("created_by", sa.String(40)), sa.Column("updated_by", sa.String(40)),
    _ts("created_at"), _ts("updated_at"),
    sa.UniqueConstraint("workspace_id", "name", name="uq_dashboard_name"))

model_answers = sa.Table(  # what a language model answered a function, see ``ask_model``
    "model_answers", metadata,
    sa.Column("id", sa.String(64), primary_key=True),  # a digest of the whole question
    _ws(),
    sa.Column("answer", sa.Text, nullable=False),
    _ts("created_at"))

# The folder of a dashboard. One without a row is in none.
folder_boards = sa.Table(
    "folder_boards", metadata,
    sa.Column("dashboard_id", sa.String(40), sa.ForeignKey("dashboards.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("folder_id", sa.String(40), sa.ForeignKey("folders.id", ondelete="CASCADE"), nullable=False, index=True))

# The same for a kind of record, for a metric or rule, and for an action.
folder_types = sa.Table(
    "folder_types", metadata,
    sa.Column("object_type_id", sa.String(40), sa.ForeignKey("ontology_object_types.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("folder_id", sa.String(40), sa.ForeignKey("folders.id", ondelete="CASCADE"), nullable=False, index=True))

folder_measures = sa.Table(
    "folder_measures", metadata,
    sa.Column("measure_id", sa.String(40), sa.ForeignKey("measures.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("folder_id", sa.String(40), sa.ForeignKey("folders.id", ondelete="CASCADE"), nullable=False, index=True))

folder_actions = sa.Table(
    "folder_actions", metadata,
    sa.Column("action_type_id", sa.String(40), sa.ForeignKey("action_types.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("folder_id", sa.String(40), sa.ForeignKey("folders.id", ondelete="CASCADE"), nullable=False, index=True))

explorations = sa.Table(
    "explorations", metadata, _id(), _ws(),
    sa.Column("name", sa.String(80), nullable=False),
    sa.Column("definition", sa.JSON, nullable=False),  # steps, comparison, charts and columns; never a result
    sa.Column("updated_by", sa.String(320)),
    _ts("created_at"), _ts("updated_at"),
    sa.UniqueConstraint("workspace_id", "name", name="uq_exploration_name"))

saved_queries = sa.Table(
    "saved_queries", metadata, _id(), _ws(),
    sa.Column("name", sa.String(80), nullable=False),
    sa.Column("definition", sa.JSON, nullable=False),  # description, query and inputs; never a result
    sa.Column("updated_by", sa.String(320)),
    _ts("created_at"), _ts("updated_at"),
    sa.UniqueConstraint("workspace_id", "name", name="uq_saved_query_name"))

checked_questions = sa.Table(
    "checked_questions", metadata, _id(), _ws(),
    sa.Column("question", sa.String(500), nullable=False),
    sa.Column("definition", sa.JSON, nullable=False),  # what the answer must say, find and never have, and as whom it is asked
    sa.Column("updated_by", sa.String(320)),
    _ts("created_at"), _ts("updated_at"))

question_rounds = sa.Table(  # when they are asked again on their own, see ``question_rounds``
    "question_rounds", metadata, _id(),
    sa.Column("workspace_id", sa.String(40), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, unique=True),
    sa.Column("every", sa.String(20)),  # hour, day, week or arrival. NULL is never
    sa.Column("next_at", sa.DateTime(timezone=True), index=True),
    sa.Column("lease_until", sa.DateTime(timezone=True)),  # while a round runs
    sa.Column("last_at", sa.DateTime(timezone=True)),
    sa.Column("found", sa.JSON, nullable=False),  # for each question: right or wrong, for which wording, when, and whether owners were told
    sa.Column("updated_by", sa.String(320)),
    _ts("updated_at"))

member_limits = sa.Table(
    "member_limits", metadata,
    sa.Column("workspace_id", sa.String(40), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("sees", sa.JSON, nullable=False),  # [{object_type_id, property or null, values}]; empty shows nothing
    _ts("created_at"))

# Several members with one limit. ``sees`` is written to member_limits for each of them.
member_groups = sa.Table(
    "member_groups", metadata, _id(), _ws(),
    sa.Column("name", sa.String(120), nullable=False),
    sa.Column("sees", sa.JSON, nullable=False),
    sa.Column("measures", sa.JSON, nullable=False),  # ids; one may have been deleted since
    _ts("created_at"),
    sa.UniqueConstraint("workspace_id", "name", name="uq_member_group_name"))

group_members = sa.Table(
    "group_members", metadata,
    sa.Column("workspace_id", sa.String(40), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("group_id", sa.String(40), sa.ForeignKey("member_groups.id", ondelete="CASCADE"), nullable=False, index=True))

link_limits = sa.Table(
    "ontology_link_limits", metadata, _id(), _ws(),
    sa.Column("link_type_id", sa.String(40), sa.ForeignKey("ontology_link_types.id", ondelete="CASCADE"),
              nullable=False, unique=True),
    sa.Column("one_target", sa.Boolean, nullable=False),  # each source has at most one target
    sa.Column("one_source", sa.Boolean, nullable=False),
    _ts("created_at"))

matching = sa.Table(  # how duplicates of one type are found, see ``matching``
    "ontology_matching", metadata, _id(), _ws(),
    sa.Column("object_type_id", sa.String(40), sa.ForeignKey("ontology_object_types.id", ondelete="CASCADE"), nullable=False, unique=True),
    sa.Column("definition", sa.JSON, nullable=False),
    sa.Column("learned", sa.JSON),  # from people's decisions
    _ts("look_at", True), _ts("lease_until", True),  # when all its records are compared again, and by whom until when
    sa.Column("looked", sa.JSON),  # what the last time found
    sa.Column("updated_by", sa.String(320), nullable=False), _ts("updated_at"))

merge_runs = sa.Table(  # many duplicates of one type merged at once, see ``merging``
    "ontology_merge_runs", metadata, _id(), _ws(),
    sa.Column("object_type_id", sa.String(40), sa.ForeignKey("ontology_object_types.id", ondelete="CASCADE"), nullable=False, index=True),
    sa.Column("definition", sa.JSON, nullable=False),
    sa.Column("status", sa.String(20), nullable=False, index=True),  # merging | merged | undoing | undone | stopped
    sa.Column("counts", sa.JSON, nullable=False),  # how far it is
    sa.Column("created_by", sa.String(320), nullable=False), sa.Column("actor", sa.String(40), nullable=False),
    _ts("created_at"), _ts("finished_at", True))

merge_run_pairs = sa.Table(  # what one of them merged, in this order
    "ontology_merge_run_pairs", metadata, sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("run_id", sa.String(40), sa.ForeignKey("ontology_merge_runs.id", ondelete="CASCADE"), nullable=False, index=True),
    sa.Column("merge_id", sa.String(40), sa.ForeignKey("entity_merges.id", ondelete="CASCADE"), nullable=False, index=True))

detailed_links = sa.Table(  # a link read through the records in between, see ``detailed_links``
    "ontology_detailed_links", metadata, _id(), _ws(),
    sa.Column("name", sa.String(80), nullable=False),
    sa.Column("through", sa.String(40), sa.ForeignKey("ontology_object_types.id", ondelete="CASCADE"), nullable=False),
    sa.Column("from_link", sa.String(40), sa.ForeignKey("ontology_link_types.id", ondelete="CASCADE"), nullable=False),
    sa.Column("to_link", sa.String(40), sa.ForeignKey("ontology_link_types.id", ondelete="CASCADE"), nullable=False),
    _ts("created_at"),
    sa.UniqueConstraint("workspace_id", "name", name="uq_detailed_link"))

shared_properties = sa.Table(  # one property that several types have, see ``shared_properties``
    "ontology_shared_properties", metadata, _id(), _ws(),
    sa.Column("name", sa.String(80), nullable=False),
    sa.Column("definition", sa.JSON, nullable=False),  # name, type, description and the ids of the types
    _ts("created_at"), _ts("updated_at"),
    sa.UniqueConstraint("workspace_id", "name", name="uq_shared_property"))

notices = sa.Table(  # a note to one member, see ``notices``
    "notices", metadata, _id(), _ws(),
    sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    sa.Column("about", sa.String(200), nullable=False),  # the same subject again only raises the count
    sa.Column("title", sa.String(400), nullable=False),
    sa.Column("text", sa.Text, nullable=False),
    # What it is about: a run of an action, or a source whose pull needs a look.
    sa.Column("run_id", sa.String(40), sa.ForeignKey("action_runs.id", ondelete="CASCADE")),
    sa.Column("source_id", sa.String(40), sa.ForeignKey("data_sources.id", ondelete="CASCADE")),
    sa.Column("object_id", sa.String(40)),
    sa.Column("count", sa.Integer, nullable=False, default=1),
    _ts("created_at"), _ts("read_at", True),
    sa.Index("ix_notice_reader", "workspace_id", "user_id", "read_at"))

note_emails = sa.Table(  # a member who wants an email when notes wait, see ``note_emails``
    "note_emails", metadata, _id(), _ws(),
    sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
    _ts("told_until"),  # notes up to here were in an email, or came before the person asked for them
    _ts("next_at"),  # not before this, also while a worker is sending one
    sa.Column("attempts", sa.Integer, nullable=False, default=0),
    sa.Column("last_error", sa.Text, nullable=False, default=""),
    _ts("created_at"),
    sa.UniqueConstraint("workspace_id", "user_id", name="uq_note_email"))

webhook_deliveries = sa.Table(
    "webhook_deliveries", metadata, _id(), _ws(),
    sa.Column("webhook_id", sa.String(40), sa.ForeignKey("webhooks.id", ondelete="CASCADE"), nullable=False, index=True),
    sa.Column("event", sa.String(40), nullable=False),
    sa.Column("payload", sa.JSON, nullable=False),
    sa.Column("status", sa.String(20), nullable=False),  # pending | delivered | failed
    sa.Column("attempts", sa.Integer, nullable=False, default=0),
    sa.Column("last_status", sa.Integer),
    sa.Column("last_error", sa.Text, nullable=False, default=""),
    _ts("next_attempt_at"), _ts("created_at"), _ts("delivered_at", True),
    sa.Index("ix_webhook_due", "status", "next_attempt_at"))

data_sources = sa.Table(
    "data_sources", metadata, _id(), _ws(),
    sa.Column("name", sa.String(80), nullable=False),
    sa.Column("config", sa.JSON, nullable=False),
    sa.Column("ciphertext", sa.Text, nullable=False),  # password or token, encrypted
    sa.Column("every", sa.String(10)),  # hour | day | week | change (of a table it reads) | arrival (of rows), or null for by hand only
    _ts("next_run_at", True),
    sa.Column("accept_changes", sa.Boolean, nullable=False, default=False),  # an owner said to load a held pull
    sa.Column("failures", sa.Integer, nullable=False, default=0),
    sa.Column("created_by", sa.String(40), sa.ForeignKey("users.id"), nullable=False),
    _ts("created_at"),
    sa.Index("ix_source_due", "next_run_at"))

# From when to when a row of a history file is true. Only rows of tables that say so are here.
value_periods = sa.Table(
    "value_periods", metadata,
    sa.Column("record_id", sa.String(40), sa.ForeignKey("extracted_records.id", ondelete="CASCADE"), primary_key=True),
    _ws(),
    sa.Column("file_id", sa.String(40), nullable=False, index=True),
    sa.Column("object_id", sa.String(40), nullable=False, index=True),  # as loaded; a later merge does not change it
    sa.Column("valid_from", sa.String(10)),
    sa.Column("valid_to", sa.String(10)),  # the last day it is true
    sa.Column("due", sa.String(10), index=True))  # the next day it starts or ends

# A list of how things stood on one day, and the last day it is true because a later one of its kind came, see ``day_sheets``.
day_sheets = sa.Table(
    "day_sheets", metadata,
    sa.Column("dataset_id", sa.String(40), sa.ForeignKey("datasets.id", ondelete="CASCADE"), primary_key=True),
    _ws(),
    sa.Column("file_id", sa.String(40), sa.ForeignKey("file_assets.id", ondelete="CASCADE"), nullable=False, index=True),
    sa.Column("series", sa.String(100), nullable=False),
    sa.Column("day", sa.String(10), nullable=False),
    sa.Column("until", sa.String(10)))

# While a value, or every value of a file, did not count. Without ``until`` it still does not.
knowledge_gaps = sa.Table(
    "knowledge_gaps", metadata, _id(), _ws(),
    sa.Column("assertion_id", sa.String(40), sa.ForeignKey("source_assertions.id", ondelete="CASCADE"), index=True),
    sa.Column("file_id", sa.String(40), sa.ForeignKey("file_assets.id", ondelete="CASCADE"), index=True),
    _ts("since"), _ts("until", True),
    sa.Column("lost", sa.Boolean, nullable=False, default=False))  # what it said then was overwritten

attached_files = sa.Table(  # files on a record that are kept as they are; see attached.py
    "attached_files", metadata, _id(), _ws(),
    sa.Column("object_id", sa.String(40), nullable=False, index=True),  # the record it was attached to, which can be merged since
    sa.Column("property", sa.String(120), nullable=False),
    sa.Column("filename", sa.String(300), nullable=False),
    sa.Column("size_bytes", sa.BigInteger, nullable=False),
    sa.Column("sha256", sa.String(64), nullable=False),
    sa.Column("storage_key", sa.String(500), nullable=False),
    sa.Column("uploaded_by", sa.String(320)),
    _ts("created_at"), _ts("deleted_at", True))

link_states = sa.Table(  # what a link was until it changed; see link_history.py
    "link_states", metadata, _id(), _ws(),
    sa.Column("link_id", sa.String(40), nullable=False, index=True),  # the link itself may be gone
    sa.Column("link_type_id", sa.String(40), nullable=False),
    sa.Column("source_id", sa.String(40), nullable=False, index=True),
    sa.Column("target_id", sa.String(40), nullable=False, index=True),
    sa.Column("status", sa.String(20), nullable=False),
    sa.Column("evidence", sa.JSON, nullable=False, default=list),
    sa.Column("first", sa.Integer),  # set when its evidence is the first so many items of the state after it
    _ts("made"), _ts("since"), _ts("until"))  # when the link was made, and from when until when it was like this

source_runs = sa.Table(
    "source_runs", metadata, _id(), _ws(),
    sa.Column("source_id", sa.String(40), sa.ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False, index=True),
    sa.Column("status", sa.String(20), nullable=False),  # loaded | unchanged | held | failed
    sa.Column("message", sa.Text, nullable=False, default=""),
    sa.Column("rows", sa.Integer),
    sa.Column("columns", sa.JSON, nullable=False, default=list),
    sa.Column("file_id", sa.String(40)),
    _ts("started_at"), _ts("finished_at"))

# The words in attached files (attached_text.py), and how reading each one went.
attached_readings = sa.Table(
    "attached_readings", metadata,
    sa.Column("attached_id", sa.String(40), sa.ForeignKey("attached_files.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("state", sa.String(20), nullable=False),  # waiting | read | no words | failed | other
    sa.Column("tries", sa.Integer, nullable=False),
    _ts("started_at"))

attached_passages = sa.Table(
    "attached_passages", metadata,
    sa.Column("attached_id", sa.String(40), sa.ForeignKey("attached_files.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("place", sa.Integer, primary_key=True),
    _ws(),
    sa.Column("location", sa.JSON, nullable=False),
    sa.Column("text", sa.Text, nullable=False))

# A table that another system sends rows to (intake.py), as it is now.
pushed_tables = sa.Table(
    "pushed_tables", metadata,
    sa.Column("source_id", sa.String(40), sa.ForeignKey("data_sources.id", ondelete="CASCADE"), primary_key=True),
    _ws(),
    sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
    sa.Column("hint", sa.String(8), nullable=False),  # the end of the token, to tell two apart
    sa.Column("made_by", sa.String(40), nullable=False),  # who made the token; it works while they are an owner
    _ts("made_at"),
    sa.Column("columns", sa.JSON, nullable=False, default=list),  # in the order they first came
    sa.Column("rows", sa.Integer, nullable=False, default=0),
    sa.Column("bytes", sa.BigInteger, nullable=False, default=0),
    _ts("last_at", True))  # when rows came last; null: never

pushed_rows = sa.Table(
    "pushed_rows", metadata,
    sa.Column("source_id", sa.String(40), sa.ForeignKey("data_sources.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("key", sa.String(64), primary_key=True),  # the digest of what tells rows apart
    sa.Column("row", sa.JSON, nullable=False),
    sa.Column("size", sa.Integer, nullable=False))

# What must be true of the rows before they replace the earlier ones (source_checks.py), and what the last pull gave.
source_checks = sa.Table(
    "source_checks", metadata,
    sa.Column("source_id", sa.String(40), sa.ForeignKey("data_sources.id", ondelete="CASCADE"), primary_key=True),
    _ws(),
    sa.Column("version", sa.String(40), nullable=False),  # new when an owner changes them
    sa.Column("checks", sa.JSON, nullable=False),
    sa.Column("kinds", sa.JSON, nullable=False),  # column -> how its cells are read, settled when they were saved
    sa.Column("results", sa.JSON),  # one for each check, in the same order
    _ts("checked_at", True))

# The same for files that people upload (file_checks.py), by the name of the file.
file_checks = sa.Table(
    "file_checks", metadata, _id(), _ws(),
    sa.Column("files", sa.String(300), nullable=False),  # a file name, in which * stands for anything
    sa.Column("part", sa.String(200)),  # the sheet or table; null: the only one
    sa.Column("sheet", sa.String(200)),  # what the table was called when the checks were set, also if it was the only one
    sa.Column("version", sa.String(40), nullable=False),
    sa.Column("checks", sa.JSON, nullable=False),
    sa.Column("kinds", sa.JSON, nullable=False),
    sa.Column("results", sa.JSON),
    _ts("checked_at", True))

# How the rows of a source are read: its cleaning steps, and where the last pull stopped when only changes are read.
source_readings = sa.Table(
    "source_readings", metadata,
    sa.Column("source_id", sa.String(40), sa.ForeignKey("data_sources.id", ondelete="CASCADE"), primary_key=True),
    _ws(),
    sa.Column("version", sa.String(40), nullable=False),  # new when an owner changes it, so a running pull cannot mark it as read
    sa.Column("reading", sa.JSON, nullable=False),
    sa.Column("kinds", sa.JSON, nullable=False),  # column -> how its cells are read, settled when it was saved
    sa.Column("mark", sa.String(60)),  # rows changed before this were read; null: read everything
    sa.Column("columns", sa.JSON, nullable=False, default=list),  # of the source, before cleaning
    sa.Column("left_out", sa.Text, nullable=False, default=""),  # which rows of the source are not in the file, as short hashes
    sa.Column("file_id", sa.String(40)),
    _ts("whole_at", True))  # null: no pull has used it yet

# A file made from other tables (combine.py), and where its rows and columns come from.
made_files = sa.Table(
    "made_files", metadata,
    sa.Column("file_id", sa.String(40), sa.ForeignKey("file_assets.id", ondelete="CASCADE"), primary_key=True),
    _ws(),
    sa.Column("source_id", sa.String(40), nullable=False, index=True),
    sa.Column("origins", sa.LargeBinary),  # the records each line was made from, compressed; only of the version in use
    sa.Column("columns", sa.JSON, nullable=False),  # column -> the properties it was worked out from
    sa.Column("conditions", sa.JSON, nullable=False),  # the properties that decided which rows there are
    sa.Column("used", sa.JSON, nullable=False),  # those, and the ones that rows were matched by
    sa.Column("hidden", sa.JSON, nullable=False),  # the columns that not everyone could see when it was made
    _ts("made_at"))

# A property that was worked out from another one, which may be hidden from some people.
derived_properties = sa.Table(
    "derived_properties", metadata, _ws(),
    sa.Column("object_type_id", sa.String(40), primary_key=True),  # written before the type itself, so no foreign key
    sa.Column("property", sa.String(120), primary_key=True),
    sa.Column("from_type_id", sa.String(40), primary_key=True),
    sa.Column("from_property", sa.String(120), primary_key=True))

# What the rows of a source are to CashFlow. Each pull then replaces the records of the one before it.
cashflow_feeds = sa.Table(
    "cashflow_feeds", metadata,
    sa.Column("source_id", sa.String(40), sa.ForeignKey("data_sources.id", ondelete="CASCADE"), primary_key=True),
    _ws(),
    sa.Column("record_type", sa.String(30), nullable=False),
    sa.Column("mapping", sa.JSON, nullable=False),  # CashFlow field -> column of the source
    sa.Column("created_by", sa.String(40), sa.ForeignKey("users.id"), nullable=False),
    _ts("created_at"))

# The last day the CashFlow checks ran because a day passed.
cashflow_days = sa.Table(
    "cashflow_days", metadata,
    sa.Column("workspace_id", sa.String(40), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("checked_on", sa.String(10), nullable=False))

audit_events = sa.Table(
    "audit_events", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("workspace_id", sa.String(40), index=True),
    sa.Column("actor_id", sa.String(40)),
    sa.Column("action", sa.String(80), nullable=False),
    sa.Column("target", sa.String(120)),
    sa.Column("detail", sa.JSON, nullable=False, default=dict),
    _ts("created_at"))


cashflow_records = sa.Table(
    "cashflow_records", metadata, _id(), _ws(),
    sa.Column("record_type", sa.String(30), nullable=False),
    sa.Column("external_id", sa.String(120), nullable=False),
    sa.Column("source_file", sa.String(300), nullable=False),
    sa.Column("origin", sa.String(20), nullable=False, default="imported"),
    sa.Column("attributes", sa.JSON, nullable=False, default=dict),
    _ts("created_at"),
    sa.UniqueConstraint("workspace_id", "record_type", "external_id", name="uq_cashflow_record_identity"))

cashflow_exceptions = sa.Table(
    "cashflow_exceptions", metadata, _id(), _ws(),
    sa.Column("fingerprint", sa.String(64), nullable=False),
    sa.Column("kind", sa.String(50), nullable=False, index=True),
    sa.Column("title", sa.String(300), nullable=False),
    sa.Column("customer", sa.String(200), nullable=False, default=""),
    sa.Column("reference", sa.String(120), nullable=False, default=""),
    sa.Column("order_ref", sa.String(120), nullable=False, default=""),
    sa.Column("exposure", sa.Float, nullable=False, default=0),
    sa.Column("age_days", sa.Integer, nullable=False, default=0),
    sa.Column("priority_score", sa.Integer, nullable=False, default=0),
    sa.Column("priority", sa.String(12), nullable=False, default="low"),
    sa.Column("score_factors", sa.JSON, nullable=False, default=dict),
    sa.Column("evidence", sa.JSON, nullable=False, default=list),
    sa.Column("explanation", sa.Text, nullable=False, default=""),
    sa.Column("recommendation", sa.Text, nullable=False, default=""),
    sa.Column("status", sa.String(20), nullable=False, default="open", index=True),
    sa.Column("resolved_by", sa.String(40), sa.ForeignKey("users.id")),
    _ts("created_at"), _ts("updated_at"), _ts("resolved_at", True),
    sa.UniqueConstraint("workspace_id", "fingerprint", name="uq_cashflow_exception_fingerprint"))

cashflow_events = sa.Table(
    "cashflow_events", metadata, _id(), _ws(),
    sa.Column("exception_id", sa.String(40), sa.ForeignKey("cashflow_exceptions.id", ondelete="CASCADE"),
              nullable=False, index=True),
    sa.Column("actor_id", sa.String(40), sa.ForeignKey("users.id")),
    sa.Column("action", sa.String(40), nullable=False),
    sa.Column("note", sa.Text, nullable=False, default=""),
    sa.Column("detail", sa.JSON, nullable=False, default=dict),
    _ts("created_at"))

cashflow_checks = sa.Table(
    "cashflow_checks", metadata, _id(), _ws(),
    sa.Column("version", sa.Integer, nullable=False),
    sa.Column("definition", sa.JSON, nullable=False),
    sa.Column("created_by", sa.String(40), sa.ForeignKey("users.id")),
    _ts("created_at"),
    sa.UniqueConstraint("workspace_id", "version", name="uq_cashflow_checks_version"))

# TDS recovery (tds.py). One row per tax year: the lines of the last tax credit statement, or of the TDS in the books.
tds_files = sa.Table(
    "tds_files", metadata, _id(), _ws(),
    sa.Column("kind", sa.String(20), nullable=False),  # statement | books | records (invoices and receipts of the example)
    sa.Column("year", sa.String(7), nullable=False),  # 2025-26
    sa.Column("source_file", sa.String(300), nullable=False),
    sa.Column("origin", sa.String(20), nullable=False, default="imported"),
    sa.Column("made_on", sa.String(10)),  # the day the statement was made, as it says or as the person said
    sa.Column("lines", sa.JSON, nullable=False),
    sa.Column("unread", sa.Integer, nullable=False, default=0),  # lines that a person agreed to leave out
    sa.Column("read_by", sa.String(40), sa.ForeignKey("users.id")),
    _ts("read_at"),
    sa.UniqueConstraint("workspace_id", "kind", "year", name="uq_tds_file_year"))

# Which customer a tax deduction number (TAN) belongs to, as a person said. No customer: not one, such as a bank.
tds_links = sa.Table(
    "tds_links", metadata, _id(), _ws(),
    sa.Column("tan", sa.String(20), nullable=False),
    sa.Column("customer", sa.String(200), nullable=False),
    sa.Column("made_by", sa.String(40), sa.ForeignKey("users.id")),
    _ts("made_at"),
    sa.UniqueConstraint("workspace_id", "tan", name="uq_tds_link"))

# Each time a person recorded that a customer was asked.
tds_asks = sa.Table(
    "tds_asks", metadata, _id(), _ws(),
    sa.Column("customer", sa.String(200), nullable=False),
    sa.Column("year", sa.String(7), nullable=False),
    sa.Column("amount", sa.Float, nullable=False),
    sa.Column("note", sa.Text, nullable=False, default=""),
    sa.Column("asked_by", sa.String(40), sa.ForeignKey("users.id")),
    _ts("asked_at"))

# Where to write to a customer about TDS, as a person said when a letter was sent.
tds_contacts = sa.Table(
    "tds_contacts", metadata, _id(), _ws(),
    sa.Column("customer_key", sa.String(200), nullable=False),
    sa.Column("email", sa.String(500), nullable=False),
    sa.UniqueConstraint("workspace_id", "customer_key", name="uq_tds_contact"))

# What a person puts under the letters.
tds_signatures = sa.Table(
    "tds_signatures", metadata,
    sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("text", sa.String(500), nullable=False))

# One client's row in the list of all clients, worked out once (tds_summary.py). It can be deleted at any time.
tds_summaries = sa.Table(
    "tds_summaries", metadata,
    sa.Column("workspace_id", sa.String(40), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("rules", sa.String(64), nullable=False),  # the code that worked it out
    sa.Column("until", sa.String(10), nullable=False),  # the last day on which it is right
    sa.Column("content", sa.JSON, nullable=False))

sa.Index("ix_cashflow_priority", cashflow_exceptions.c.workspace_id, cashflow_exceptions.c.status,
         cashflow_exceptions.c.priority_score)
sa.Index("ix_cashflow_records_type", cashflow_records.c.workspace_id, cashflow_records.c.record_type)

sa.Index("ix_records_ds_row", records.c.dataset_id, records.c.row_number)
sa.Index("ix_assert_obj_prop", assertions.c.object_id, assertions.c.property)
# Deleting a row looks for the values read from it. Without this, deleting a file took 27 s for 12,000 rows.
assert_record = sa.Index("ix_assert_record", assertions.c.record_id)
merge_survivor = sa.Index("ix_merges_survivor", merges.c.survivor_id)  # what a record took in is asked whenever it is worked out
sa.Index("ix_objects_title", objects.c.workspace_id, objects.c.title)
sa.Index("ix_events_ws_id", job_events.c.workspace_id, job_events.c.id)


def _read_json(v: str | bytes) -> Any:
    """What ``json.loads`` gives. That one first looks at the bytes to guess their encoding, which is always UTF-8 here."""
    text = v if isinstance(v, str) else str(v, "utf-8")
    return [] if text == "[]" else _decode(text)  # most records have no conflicts


def make_engine(url: str) -> Engine:
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    if url.startswith("sqlite"):
        from pathlib import Path

        path = url.split("///", 1)[-1]
        if path and path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        engine = sa.create_engine(url, connect_args={"check_same_thread": False}, json_deserializer=_read_json)

        @sa.event.listens_for(engine, "connect")
        def _pragmas(dbapi_conn, _):  # pragma: no cover - trivial
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA journal_mode=WAL")
            cur.close()
        return engine
    return sa.create_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=5, pool_recycle=300, json_deserializer=_read_json)


@contextmanager
def one_moment(engine: Engine) -> Iterator[Connection]:
    """For several questions about the same moment, whatever others change meanwhile. It is only for reading."""
    how = {"isolation_level": "REPEATABLE READ"} if engine.dialect.name == "postgresql" else {}
    with engine.connect().execution_options(**how) as conn:
        if not how:
            conn.exec_driver_sql("BEGIN")  # else each SELECT is a transaction of its own on SQLite
        yield conn


def hold(conn: Connection, table: sa.Table, *which: sa.ColumnElement[bool]) -> bool:
    """Whether there is such a row, which then nobody else changes or deletes until this transaction ends. SQLite has no lock on a row,
    and a read there does not even begin a transaction, so a write that changes nothing takes its one lock. Read what depends on
    the row after this."""
    key = next(iter(table.primary_key))
    if conn.dialect.name == "sqlite":
        return conn.execute(table.update().where(*which).values({key: key})).rowcount > 0
    return conn.execute(sa.select(key).where(*which).with_for_update(key_share=True)).first() is not None


# Indexes of before version 41. Others start with the same column, so these were only work for every row that is loaded.
COVERED = ("ix_source_assertions_object_id", "ix_extracted_records_dataset_id")


def migrate(engine: Engine) -> None:
    """Create tables (and two indexes) that do not exist, drop indexes that others cover, and record the schema version (idempotent)."""
    with engine.begin() as conn:
        if conn.dialect.name == "postgresql":  # the web service and the worker can start together
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(7265198)"))
        metadata.create_all(conn)
        assert_record.create(conn, checkfirst=True)  # added later, and create_all leaves existing tables alone
        merge_survivor.create(conn, checkfirst=True)
        for name in COVERED:
            conn.exec_driver_sql(f"DROP INDEX IF EXISTS {name}")
        have = conn.execute(sa.select(schema_migrations.c.version)).scalars().all()
        if SCHEMA_VERSION not in have:
            conn.execute(schema_migrations.insert().values(version=SCHEMA_VERSION, applied_at=now()))

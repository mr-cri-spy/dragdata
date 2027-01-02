"""Runtime settings for DataGram, read from the environment once at startup."""
from __future__ import annotations

import os
import re
import secrets
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path


def _bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    value = int(raw)
    if value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


@dataclass(frozen=True)
class Settings:
    enabled: bool
    database_url: str
    storage_backend: str  # "local" or "s3"
    local_storage_dir: Path
    s3_endpoint: str
    s3_region: str
    s3_bucket: str
    s3_access_key: str
    s3_secret_key: str
    session_secret: str
    max_file_bytes: int
    max_files_per_request: int
    workspace_quota_bytes: int
    max_rows_per_file: int
    allow_signup: bool
    cookie_secure: bool
    bootstrap_email: str
    bootstrap_password: str
    bootstrap_name: str
    worker_enabled: bool
    ai_provider: str
    ai_api_key: str = field(repr=False, default="")
    ai_model: str = ""
    anthropic_api_key: str = field(repr=False, default="")
    assistant_model: str = "claude-opus-5-5"
    secrets_key: str = field(repr=False, default="")
    metrics_token: str = field(repr=False, default="")
    ai_base_url: str = ""
    tally: bool = False  # may ask Tally on this same computer. Only on an office computer, see tally.py
    folder: str = ""  # files left in it can be loaded. See drop_folder.py
    public_url: str = ""
    # Signing in with a company account. See directory.py.
    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: str = field(repr=False, default="")
    oidc_domains: tuple[str, ...] = ()
    oidc_name: str = ""
    oidc_scopes: str = "openid email profile"
    oidc_groups_claim: str = "groups"
    oidc_trust_email: bool = False
    oidc_only: bool = False
    # Emails that say notes are waiting. See note_emails.py.
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = field(repr=False, default="")
    smtp_security: str = "starttls"  # or "tls", or "none" for a mail server on this computer
    email_from: str = ""

    @property
    def emails(self) -> bool:
        """Where anyone can sign up, nobody has shown that an address is theirs, so nothing is sent to it."""
        return bool(self.smtp_host) and not self.signup_open

    @property
    def signup_open(self) -> bool:
        """Signing up makes an account with a password, which only administrators use when ``oidc_only`` is set."""
        return self.allow_signup and not self.oidc_only


def public_url(raw: str) -> str:
    """The address people use to open DataGram, such as https://datagram.example.com. Empty when unknown."""
    url = raw.strip().rstrip("/")
    if not url:
        return ""
    u = urllib.parse.urlsplit(url)
    local = u.scheme == "http" and u.hostname in ("localhost", "127.0.0.1")
    if (u.scheme != "https" and not local) or not u.hostname or url != f"{u.scheme}://{u.netloc}" or "@" in u.netloc:
        raise ValueError("DATAGRAM_PUBLIC_URL must look like https://datagram.example.com")
    return url.lower()


def _directory(address: str) -> dict:
    """The company directory's settings, all of them or none."""
    issuer = os.environ.get("DATAGRAM_OIDC_ISSUER", "").strip().rstrip("/")
    if not issuer:
        return {}
    u = urllib.parse.urlsplit(issuer)
    if u.scheme != "https" and not (u.scheme == "http" and u.hostname in ("localhost", "127.0.0.1")):
        raise ValueError("DATAGRAM_OIDC_ISSUER must start with https://")
    found = {k: os.environ.get(f"DATAGRAM_OIDC_{k.upper()}", "").strip() for k in ("client_id", "client_secret", "domains")}
    if missing := [f"DATAGRAM_OIDC_{k.upper()}" for k, v in found.items() if not v] + ([] if address else ["DATAGRAM_PUBLIC_URL"]):
        raise ValueError(f"Signing in with a company account also needs {', '.join(missing)}")
    return {"oidc_issuer": issuer, "oidc_client_id": found["client_id"], "oidc_client_secret": found["client_secret"],
            "oidc_domains": tuple(d.strip().lower().lstrip("@") for d in found["domains"].split(",") if d.strip()),
            "oidc_name": os.environ.get("DATAGRAM_OIDC_NAME", "").strip() or "your company account",
            "oidc_scopes": os.environ.get("DATAGRAM_OIDC_SCOPES", "").strip() or "openid email profile",
            "oidc_groups_claim": os.environ.get("DATAGRAM_OIDC_GROUPS_CLAIM", "").strip() or "groups",
            "oidc_trust_email": _bool("DATAGRAM_OIDC_TRUST_EMAIL"), "oidc_only": _bool("DATAGRAM_OIDC_ONLY")}


def _mail(address: str) -> dict:
    """The mail server's settings. Without a server, no email is sent."""
    host = os.environ.get("DATAGRAM_SMTP_HOST", "").strip()
    if not host:
        return {}
    sender = os.environ.get("DATAGRAM_EMAIL_FROM", "").strip()
    if missing := ([] if sender else ["DATAGRAM_EMAIL_FROM"]) + ([] if address else ["DATAGRAM_PUBLIC_URL"]):
        raise ValueError(f"Sending email also needs {', '.join(missing)}")
    if not re.fullmatch(r"[^\s@<>,;\"]+@[^\s@<>,;\"]+", sender):
        raise ValueError("DATAGRAM_EMAIL_FROM must be one plain address, such as datagram@example.com")
    port = _int("DATAGRAM_SMTP_PORT", 587)
    security = os.environ.get("DATAGRAM_SMTP_SECURITY", "").strip().lower() or ("tls" if port == 465 else "starttls")
    if security not in ("starttls", "tls") and not (security == "none" and host in ("localhost", "127.0.0.1")):
        raise ValueError("DATAGRAM_SMTP_SECURITY must be starttls or tls. none works only for a mail server on this computer")
    return {"smtp_host": host, "smtp_port": port, "smtp_security": security, "email_from": sender,
            "smtp_user": os.environ.get("DATAGRAM_SMTP_USER", "").strip(), "smtp_password": os.environ.get("DATAGRAM_SMTP_PASSWORD", "")}


def load_settings() -> Settings:
    backend = os.environ.get("DATAGRAM_STORAGE", "local").strip().lower()
    if backend not in {"local", "s3"}:
        raise ValueError("DATAGRAM_STORAGE must be 'local' or 's3'")
    secret = os.environ.get("DATAGRAM_SESSION_SECRET", "").strip()
    if not secret:
        # Sessions are stored server-side by token digest; this secret signs local storage
        # upload tokens. A random per-process value is safe for local development only.
        secret = secrets.token_urlsafe(32)
    address = public_url(os.environ.get("DATAGRAM_PUBLIC_URL", "") or os.environ.get("RENDER_EXTERNAL_URL", ""))
    return Settings(
        enabled=_bool("DATAGRAM_ENABLED"),
        database_url=os.environ.get("DATABASE_URL", "").strip()
        or os.environ.get("DATAGRAM_DATABASE_URL", "").strip()
        or "sqlite:///./.datagram/datagram.db",
        storage_backend=backend,
        local_storage_dir=Path(os.environ.get("DATAGRAM_LOCAL_STORAGE_DIR", "./.datagram/objects")),
        s3_endpoint=os.environ.get("DATAGRAM_S3_ENDPOINT", "").strip().rstrip("/"),
        s3_region=os.environ.get("DATAGRAM_S3_REGION", "us-east-1").strip(),
        s3_bucket=os.environ.get("DATAGRAM_S3_BUCKET", "").strip(),
        s3_access_key=os.environ.get("DATAGRAM_S3_ACCESS_KEY_ID", "").strip(),
        s3_secret_key=os.environ.get("DATAGRAM_S3_SECRET_ACCESS_KEY", "").strip(),
        session_secret=secret,
        max_file_bytes=_int("DATAGRAM_MAX_FILE_BYTES", 25 * 1024 * 1024),
        max_files_per_request=_int("DATAGRAM_MAX_FILES_PER_REQUEST", 100),
        workspace_quota_bytes=_int("DATAGRAM_WORKSPACE_QUOTA_BYTES", 250 * 1024 * 1024),
        max_rows_per_file=_int("DATAGRAM_MAX_ROWS_PER_FILE", 50_000),
        allow_signup=_bool("DATAGRAM_ALLOW_SIGNUP"),
        cookie_secure=_bool("DATAGRAM_COOKIE_SECURE", True),
        bootstrap_email=os.environ.get("DATAGRAM_BOOTSTRAP_EMAIL", "").strip().lower(),
        bootstrap_password=os.environ.get("DATAGRAM_BOOTSTRAP_PASSWORD", ""),
        bootstrap_name=os.environ.get("DATAGRAM_BOOTSTRAP_NAME", "Administrator"),
        worker_enabled=_bool("DATAGRAM_WORKER", True),
        ai_provider=os.environ.get("DATAGRAM_AI_PROVIDER", "").strip().lower(),
        ai_api_key=os.environ.get("DATAGRAM_AI_API_KEY", "").strip(),
        ai_model=os.environ.get("DATAGRAM_AI_MODEL", "").strip(),
        anthropic_api_key=os.environ.get("ANTHROPIC_API_KEY", "").strip(),
        assistant_model=os.environ.get("DATAGRAM_ASSISTANT_MODEL", "").strip() or "claude-opus-5-5",
        secrets_key=os.environ.get("DATAGRAM_SECRETS_KEY", "").strip(),
        metrics_token=os.environ.get("DATAGRAM_METRICS_TOKEN", "").strip(),
        ai_base_url=os.environ.get("DATAGRAM_AI_BASE_URL", "").strip(),
        tally=_bool("DATAGRAM_TALLY"),
        folder=os.environ.get("DATAGRAM_FOLDER", "").strip(),
        public_url=address,
        **_directory(address),
        **_mail(address),
    )

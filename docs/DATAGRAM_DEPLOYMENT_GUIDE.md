# Deploying DataGram

DataGram ships inside the existing `dragdata` image. It is switched on with one variable. The
original synthetic tax demo (`render.yaml` service `dragdata-demo`) is unaffected: it does not set
`DATAGRAM_ENABLED`, so it keeps its routes and `/health` mode.

## On a company's own computer

One command, with the data staying on that computer: [DATAGRAM_OWN_COMPUTER.md](DATAGRAM_OWN_COMPUTER.md).
On Windows without Docker: [DATAGRAM_ON_WINDOWS.md](DATAGRAM_ON_WINDOWS.md).

## Local development

```bash
pip install -e ".[dev]"
python scripts/make_datagram_demo_data.py            # synthetic sample files into examples/datagram/
cd frontend && npm ci && npm run build && cd ..      # builds into src/dragdata/static/app
DATAGRAM_ENABLED=true DATAGRAM_COOKIE_SECURE=false \
DATAGRAM_BOOTSTRAP_EMAIL=admin@example.com DATAGRAM_BOOTSTRAP_PASSWORD='choose-a-long-one' \
uvicorn dragdata.api:app --port 8765
# open http://127.0.0.1:8765/  → redirects to /app/
```

The defaults use SQLite in `./.datagram/` and local signed-token storage. Run the tests against
Postgres with `DATAGRAM_TEST_DATABASE_URL=postgresql://<user>:<password>@localhost/<db> pytest tests/datagram`.

## Free staging stack (what is deployed)

| Piece | Service | Plan |
|---|---|---|
| Web + API + worker | Render web service, Docker runtime, Singapore | Free |
| Database | Neon Postgres 17, `aws-ap-southeast-1` | Free |
| File storage | Neon object storage (S3-compatible, private bucket `datagram-files`) | Free (5 GB) |

None of these needed a payment method. Render Free Postgres was **not** used, because it is not
durable long-term storage. Nothing is stored on the Render filesystem.

### Environment variables (set in the Render dashboard, never in git)

| Variable | Value |
|---|---|
| `DATAGRAM_ENABLED` | `true` |
| `DATABASE_URL` | Neon pooled connection string (`sslmode=require`) |
| `DATAGRAM_STORAGE` | `s3` |
| `DATAGRAM_S3_ENDPOINT` / `_REGION` / `_BUCKET` | Neon storage endpoint, `ap-southeast-1`, `datagram-files` |
| `DATAGRAM_S3_ACCESS_KEY_ID` / `_SECRET_ACCESS_KEY` | Neon storage credential (scopes `storage:read`, `storage:write`) |
| `DATAGRAM_SESSION_SECRET` | random, at least 32 bytes |
| `DATAGRAM_SECRETS_KEY` | random, at least 32 bytes (encrypts owners' Anthropic keys; do not rotate without re-entering keys) |
| `DATAGRAM_PUBLIC_URL` | the address people open, such as `https://datagram.example.com`. Turns on sign-in for AI apps. On Render it can be left out, because Render provides the address; set it when you use your own domain |
| `DATAGRAM_OIDC_ISSUER` and others | optional: [sign-in with a company account](DATAGRAM_COMPANY_SIGN_IN.md) |
| `DATAGRAM_SMTP_HOST` and others | optional: [emails that say notes wait](#email) |
| `DATAGRAM_BOOTSTRAP_EMAIL` / `_PASSWORD` / `_NAME` | first administrator (created once). Changing the password here later has no effect: change it in the app |
| `DATAGRAM_COOKIE_SECURE` | `true` |
| `DATAGRAM_ALLOW_SIGNUP` | `false` |
| `DRAGDATA_RATE_LIMIT_PER_MINUTE` / `_BURST` | `600` / `120` (the app makes many small API calls) |
| `ANTHROPIC_API_KEY` | optional: turns Pip's Claude mode on for every workspace |
| `DATAGRAM_ASSISTANT_MODEL` | optional, default `claude-opus-5-5` |

Optional limits: `DATAGRAM_MAX_FILE_BYTES` (25 MB), `DATAGRAM_MAX_FILES_PER_REQUEST` (100),
`DATAGRAM_WORKSPACE_QUOTA_BYTES` (250 MB), `DATAGRAM_MAX_ROWS_PER_FILE` (50,000).
100,000 rows were tested. They need about 480 MB of memory while loading, so raise the limit only on a host with 1 GB.

### Email

Members can ask for an [email when notes wait for them](DATAGRAM_ACTIONS.md#telling-people). For that, set:

| Variable | Value |
|---|---|
| `DATAGRAM_SMTP_HOST` | the mail server of your mail service. Without it no email is sent |
| `DATAGRAM_EMAIL_FROM` | one plain address that the service lets you send from |
| `DATAGRAM_SMTP_USER` / `DATAGRAM_SMTP_PASSWORD` | the sign-in the service gave you |
| `DATAGRAM_SMTP_PORT` | default `587` |
| `DATAGRAM_SMTP_SECURITY` | `starttls` (default) or `tls` (default on port 465) |

It also needs `DATAGRAM_PUBLIC_URL` for the link. The connection is always encrypted, except to a mail server on the same
computer (`none`). The worker sends the emails, so a separate worker needs these settings too.

A free web service on Render [cannot use ports 25, 465 and 587](https://render.com/articles/can-i-send-email-over-smtp-from-render).
There, pick a mail service that also listens on another port, such as 2525. We have not tried one yet.

### Object storage CORS

Browsers upload directly to the bucket with presigned `PUT` requests. Buckets that Neon creates
allow all origins by default. On another S3-compatible store, allow `PUT` and `GET` from the
service origin with the `Content-Type` header.

### Deploy and verify

1. Push the branch; Render builds the Dockerfile (Node stage builds the web app; runtime stays Python-only).
2. `GET /health` returns `{"status":"ok","mode":"datagram",...}`.
3. Open `/` → `/app/`, sign in as the bootstrap admin, create a workspace, download a sample pack, upload it and watch the per-file status reach COMPLETED.
4. Trigger a manual redeploy, sign in again and confirm the workspace, files and graph are still there (persistence).

### Worker

By default the worker runs as a thread in the web process (`DATAGRAM_WORKER=true`). To run it
separately, set `DATAGRAM_WORKER=false` on the web service and run
`python -m dragdata.datagram.worker` as a background worker with the same environment. Jobs are
leased in the database, so several workers can run safely.

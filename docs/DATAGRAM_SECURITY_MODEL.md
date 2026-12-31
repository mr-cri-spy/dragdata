# DataGram security model

This describes a **staging demonstration** for synthetic data. It is not a production security
certification. The gaps are listed in `DATAGRAM_PRODUCTION_GAPS.md`.

## Identity and sessions

- Passwords are hashed with **scrypt** (per-user salt) and must be at least 10 characters. People change their own under *Password* at the foot of the menu. The old one is asked for, wrong tries count towards the sign-in limit, and every other sign-in of the account ends. Access given to agents and programs is separate and stays. Unknown emails still run a dummy verification, so timing does not reveal which accounts exist.
- A login returns a random 256-bit token in the `dg_session` cookie (`HttpOnly`, `SameSite=Lax`, `Secure` on staging). The database stores only the token's **SHA-256 digest**, and sessions expire after 12 hours. Logging out deletes the session row (tested).
- Failed logins are throttled per email and per client: 8 failures in 10 minutes gives HTTP 429 (tested).
- Self sign-up is **off** by default (`DATAGRAM_ALLOW_SIGNUP=false`). Accounts come from the bootstrap administrator or `POST /api/dg/admin/users`.
- People can sign in with a [company account](DATAGRAM_COMPANY_SIGN_IN.md) (OpenID Connect with PKCE). An account made that way has no password here and is known by the directory's id, never by its email. An account that already had a password and is then connected keeps it, unless `DATAGRAM_OIDC_ONLY=true` leaves passwords to administrators. That setting also closes self sign-up.

## Request integrity

- Every state-changing request (POST, PUT, PATCH, DELETE) must carry `X-DataGram-Client: web`, a custom header that a cross-site form cannot set. This works together with SameSite cookies as CSRF protection (tested).
- The app's existing security middleware still applies: security headers, a per-client rate limit, and request-body size limits. Only `/api/dg/local-store/` (the local-storage upload path, unused on staging) gets a per-path limit equal to the per-file maximum. The limit was raised for that path only, not turned off.
- The SPA is served with its own Content Security Policy: `default-src 'none'`, scripts from self only, `connect-src` limited to self and the object-storage origin, `frame-ancestors 'none'`.

## Authorisation and tenant isolation

- Roles per workspace: **viewer** (read, export) < **editor** (upload, review, merge, edit ontology) < **owner** (members, delete, assistant key). Administrators manage users.
- Every workspace route resolves membership first. **Non-members get 404, not 403**, so workspace IDs cannot be probed. Every query is filtered by `workspace_id`, including look-ups by object, file and dataset ID. An ID from another workspace returns 404 even through the attacker's own workspace (tested on 19 read routes and 4 write routes, plus path, link and search).

## Files

- Uploads use presigned URLs that expire after 10 minutes and are scoped to one object key (`ws/<workspace>/files/<file>/<name>`). Credentials never reach the browser.
- **Finalize** reads the object back and checks its size and SHA-256 against what the client declared. On a mismatch the object is deleted and the file is rejected. Only the user who started the upload can finalize it (tested).
- Before anything is stored: an extension and content-type allow-list, the per-file size limit (25 MB), files per request (100), and the workspace quota (250 MB). After that: a zip-bomb guard (200 MB uncompressed, ratio 100), detection of encrypted Office files, a row limit (50,000 per file), and `defusedxml` for XML.
- Downloads use signed GET URLs that expire after 2 minutes, served with `Content-Disposition: attachment`.
- CSV exports neutralise spreadsheet formula injection: cells starting with `= + - @` and tab or CR are prefixed (tested).
- Local-store tokens are HMAC-signed and bound to method and key. A forged signature, or a PUT token used for a GET, gets 403 (tested).

## Secrets

- All secrets come from environment variables set in the hosting dashboard: database URL, storage keys, session secret, secrets key, bootstrap password and the optional Anthropic key. None are in git, frontend JavaScript or logs.
- A workspace owner's own Anthropic key is encrypted with Fernet, using a key derived from `DATAGRAM_SECRETS_KEY`. It is write-only from the browser: the API returns only "set", "readable" and the last four characters (tested).

## AI apps that connect

- An app connects with a token that an owner creates, or by sending an owner to a consent page (OAuth 2.1 with PKCE). It gets one workspace, reads what a viewer can see, and can at most propose changes that a person approves.
- A [web page of a customer's own](DATAGRAM_LIBRARY.md#a-web-page-where-people-sign-in) holds no secret. An owner registers its exact addresses and the parts it may use, each member signs in and consents, and the session reads and acts with that member's rights for 12 hours at most. Only registered sites are named to browsers (CORS), without cookies (tested).
- Tokens and codes are stored only as SHA-256 digests. A connection expires, can be revoked at once, and stops when the owner who made it loses that role (tested).
- The app chooses its own name, so the consent page shows the address that published it and the address the person returns to. Details: `DATAGRAM_SEMANTIC_EXPORTS_AND_MCP.md`, section 4.

## AI and data leaving the system

- **Ask** is deterministic and runs locally. An external AI summary needs a configured provider, the workspace's `external_ai` setting, **and** a per-request opt-in.
- **Pip** works without any key (guide mode). With a key, Claude receives the product brief, the page name and the user's own messages. Workspace type names, property names and counts are added **only** when the user ticks "share workspace summary" for that message. Row values and document text are never sent (tested). Each Claude call is audited, and calls are throttled to 20 per user per 10 minutes.
- **Functions in code** can ask Claude with `ask_model`, only in a workspace where an owner switched on `functions_ask_model` (off by default, apart from `external_ai`). The values that the function hands over are sent, and these can be row values. Properties hidden from some members and kinds of records closed by a label are refused. Agents and programs cannot set it off. Each request to Claude is audited, also when the run failed or changed nothing. A run that uses an answer kept from before sends nothing and is not noted again, and if the database fails while the note is written, the note is only in the server's log. Text in the values can still mislead the model, so actions that matter should need approval.

## Audit

Uploads, finalizes, retries, reprocessing, deletes, merges and undos, review decisions, ontology edits, exports, member changes, assistant key changes and Claude calls are written to `audit_events` with actor and time. Workspace members can read the log.

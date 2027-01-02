---
author: NXT Jidoku
---

# OWASP ASVS 4.0.3 Level 2: where Meridian meets it

This page maps the fourteen chapters of the OWASP Application Security Verification Standard 4.0.3 at Level 2 to the code and tests in this repository. Each requirement number and its wording were checked against the standard's own text at the `v4.0.3` tag of the OWASP ASVS repository (`4.0/en/0x10-V1-Architecture.md` to `4.0/en/0x22-V14-Config.md`, https://github.com/OWASP/ASVS/tree/v4.0.3/4.0/en). A requirement this page does not list has not been assessed: that is not a claim that it is met.

Status words:

- **Met**: code enforces it, and a named test fails if the code stops enforcing it.
- **Met, no test**: code enforces it, but no test proves it. Read the code to confirm.
- **Partly**: enforced in some places, or dependent on deployment choices. The gap is stated.
- **Gap**: not met today.
- **Not applicable**: the feature the requirement is about does not exist in Meridian.

Paths are relative to the repository root. This is a self-assessment written with the code open; it is not an audit, and no third party has verified it.

## V1 Architecture, design and threat modelling

| Req. | Status | Where |
|---|---|---|
| 1.4.1, 1.4.4 | Met | Access control runs in the API, never in the browser: `require_permission` in `api/services/rbac.py`, and `api/middleware/local_auth.py`. `tests/test_all_routes_guarded.py` fails when a route has no guard, and `tests/test_rbac_matrix.py` checks each role against each route. |
| 1.4.5 | Met | Permissions are per feature (`manage_systems`, `approve_live_write` and others) and are granted to roles: `api/services/rbac.py`, `tests/test_rbac_sensitive_routes.py`. |
| 1.6.1 | Partly | Key lifecycle: `docs/CUSTOMER_INSTALL_GUIDE.md` (generating `MERIDIAN_DATA_KEY`) and `api/services/crypto.py` (`reseal_all`, which moves every sealed secret to the current `MERIDIAN_DATA_KEY` at start). There is no written policy that follows NIST SP 800-57. |
| 1.6.2 | Gap | Keys reach the containers as environment variables from `.env`. There is no key vault. |
| 1.6.3 | Met | Every sealed secret can be replaced and sealed again: JWT signing secrets, SAP read credentials, SAP write credentials (`system_write_credentials`, migration 268) and OAuth client secrets. `tests/test_data_key_reseal_pg.py` and `tests/test_write_credential_pg.py::test_reseal_all_moves_the_write_credential_to_the_data_key`. An administrator rotates a write credential on the system page. |
| 1.6.4 | Met, no test | The browser holds only the session cookie and the CSRF token. SAP secrets are never returned by the API (`api/routes/systems.py`: the write-credential read lists secret names only). |

Threat model: `docs/security/THREAT_MODEL.md`. Data flow: `docs/security/DATA_FLOW.md`.

## V2 Authentication

| Req. | Status | Where |
|---|---|---|
| 2.1.1 | Met | `MIN_PASSWORD_LENGTH = 12` in `api/services/local_auth.py`. Tested by `tests/test_admin_set_password.py`. |
| 2.2.1 | Met | Per-address rate limit (`api/services/rate_limiter.py`, `tests/test_rate_limiter.py`) and per-account lockout after repeated wrong passwords (`api/routes/auth.py`, `tests/test_auth_lockout_pg.py`). |
| 2.2.2 | Met, no test | Sign-in uses a password with a TOTP second factor (`api/services/totp.py`). Email is used for invitations and password resets, never as a second factor. |
| 2.2.3 | Unverified | Whether every change to authentication details sends a notice has not been traced route by route. |
| 2.4.1 | Met | Argon2 (`argon2.PasswordHasher`) in `api/services/local_auth.py`. |
| 2.8.1, 2.8.3, 2.8.4 | Met | `api/services/totp.py`: 30-second steps and HMAC-SHA1 as RFC 6238 specifies. A code for a step at or before the last one used (`users.mfa_last_step`) is refused. `tests/test_mfa_totp.py` checks the RFC 6238 appendix B vectors. |
| 2.8.2 | Partly | TOTP secrets are sealed with `MERIDIAN_DATA_KEY`, not held in an HSM (see 1.6.2). |

More detail: `docs/security/mfa-sessions.md`.

## V3 Session management

| Req. | Status | Where |
|---|---|---|
| 3.2.1, 3.2.3 | Met | A new signed token is issued at each sign-in and stored in an HttpOnly cookie: `api/routes/auth.py`, `tests/test_session_cookie_csrf_pg.py::test_login_sets_httponly_session_and_readable_csrf_cookie`. |
| 3.3.1 | Met | Sign-out clears the cookies and raises `users.token_version`, which invalidates every earlier token: `tests/test_session_revocation_pg.py`, `tests/test_session_cookie_csrf_pg.py::test_logout_clears_both_cookies_and_needs_no_csrf`. |
| 3.3.2 | Met | Twelve-hour absolute and thirty-minute idle limits by default, configurable per tenant within those bounds: `api/services/local_auth.py`, `tests/test_mfa_sessions_pg.py`. |
| 3.3.3, 3.3.4 | Partly | A password change raises the token version, which ends the other sessions. There is no screen that lists a user's active sessions. |
| 3.4.1, 3.4.2, 3.4.3 | Met | `secure` follows the request scheme (`cookie_secure`), with `HttpOnly` and `SameSite=Lax` (`api/routes/auth.py`). |
| 3.4.4 | Gap | The session cookie does not use the `__Host-` prefix. |
| 3.5.3 | Met | Tokens are HS256-signed with a per-tenant secret sealed at rest (migration 260). The tenant claim is checked against that tenant's own secret: `tests/test_tenant_isolation_api_pg.py`. |
| 3.7.1 | Met | A step-up sign-in within five minutes is required before sensitive actions: `api/services/step_up.py`. `tests/test_step_up_routes.py` lists every route that needs one, including approving a live write, opening a production system to writes, and setting or rotating a SAP write credential (`PUT /api/v1/systems/{id}/write-credential`). |

## V4 Access control

| Req. | Status | Where |
|---|---|---|
| 4.1.1, 4.1.2 | Met | The role and tenant come from the verified token, never from the request body. Postgres row-level security is enabled on every tenant table and forced on all but `audit_chain_head`, and the app role has no BYPASSRLS. See `tests/test_rls_conformance.py` and `tests/test_rbac_escalation_pg.py`. |
| 4.1.3 | Met | Least privilege, in four places. **App:** roles and scopes (`tests/test_rbac_scopes.py`). **Database:** the app role is not the owner (`api/services/db_role_guard.py`). **SAP extraction:** the extraction user has display rights only. **SAP writes:** writes use a separate write user, held per system in `system_write_credentials`. The live-write gate (`api/services/live_write_gate.py`) refuses any live write when the target has no write credential. The SAP role templates split read from write (`sap/authorisations.py`, `docs/sap/authorisations.md`). Tests: `tests/test_live_write_gate.py::test_every_kind_is_refused_without_a_write_credential`, `tests/sap/test_authorisations.py`, `tests/test_write_credential_pg.py`. |
| 4.1.5 | Met | The gate fails closed: an unreadable credential, a failed preflight or a lock held elsewhere refuses the write before anything is sent. `tests/test_live_write_gate.py`. |
| 4.2.1 | Met | Row-level security scopes every read and write to the caller's tenant. `tests/test_tenant_isolation_api_pg.py` proves that a token cannot reach another tenant's rows. |
| 4.2.2 | Met | Double-submit CSRF token on cookie-authenticated mutations: `api/middleware/local_auth.py`, `tests/test_session_cookie_csrf_pg.py`. |
| 4.3.1 | Partly | TOTP exists and tenants can require it (`docs/security/mfa-sessions.md`). It is not forced on administrators by default. |
| 4.3.3 | Met | Live writes need a second user's approval, bound to a fingerprint of the target: its endpoint and the write user's name. Changing either voids the approval. See `api/services/live_write_gate.py` and `tests/test_write_credential_pg.py::test_the_approval_binds_the_write_user_name_not_its_password`. |

## V5 Validation, sanitisation and encoding

| Req. | Status | Where |
|---|---|---|
| 5.1.2, 5.1.4 | Met, no test | Request bodies are Pydantic models, so unknown fields cannot set model attributes. `tests/test_route_schema_ratchet.py` stops the number of routes without a typed body from growing; it does not prove each route. |
| 5.1.5 | Unverified | Redirect targets have not been traced. |
| 5.2.4 | Partly | Rule expressions use `pandas.DataFrame.eval` on column names from YAML written by administrators (`checks/types`). There is no `eval()` on request input. |
| 5.2.6 | Met | Outbound URLs that users supply (webhooks, connections) must resolve to public addresses. Private, loopback, link-local (cloud metadata included) and reserved addresses are refused. See `api/services/outbound_url.py` and `tests/test_outbound_url.py`. |
| 5.3.4 | Met, no test | Queries use SQLAlchemy with bound parameters. SQL into the Migration Cockpit staging schema quotes identifiers from the destination's own catalogue, never from request input (`api/services/migration/staging_hana.py`). |
| 5.3.8 | Met, no test | No shell is used with request input. The few `subprocess` calls use argument lists. |
| 5.3.10 | Met, no test | XML in uploaded workbooks is parsed with `defusedxml` (`api/services/migration/workbook_formats.py`). |
| Spreadsheet formula injection (not an ASVS number) | Met | Exported cells that start with a formula character are neutralised, except SAP-mapped columns: `tests/test_upload_formula_guard.py`. |

## V6 Stored cryptography

| Req. | Status | Where |
|---|---|---|
| 6.2.1, 6.2.2, 6.2.3 | Met | Fernet (AES-128-CBC with HMAC-SHA256, from the `cryptography` library) for secrets at rest (`api/services/crypto.py`, `api/services/credential_store.py`). No cryptography is written by hand. See `tests/test_data_key_crypto.py`. |
| 6.4.1, 6.4.2 | Gap | See 1.6.2. Secrets are sealed in Postgres with a key from the environment, not held in a vault. |

## V7 Error handling and logging

| Req. | Status | Where |
|---|---|---|
| 7.1.1, 7.1.2 | Met | Audit rows never hold secrets. The write-credential routes record only the user name and the names of the secrets changed: `tests/test_write_credential_pg.py::test_the_system_page_sets_rotates_and_removes_it`. Personal data in logs is redacted: `api/utils/pii_fields.py`, `tests/test_pii_redaction.py`. A failed SAP sign-on message is replaced before it is stored, so a secret echoed by the server is not kept: `workers/tasks/run_instance_move.py`, `tests/test_write_credential.py`. |
| 7.1.3, 7.1.4 | Met | Sign-in success and failure, lockout, step-up and live-write refusals are audited with time, user and tenant: `api/middleware/audit.py`, `tests/test_auth_lockout_pg.py`. |
| 7.3.3 | Met | The audit log is hash-chained, and edits, deletes and truncates are refused: `api/services/audit_chain.py`, `tests/test_audit_chain_pg.py`. |
| 7.4.1, 7.4.3 | Met | A last-resort handler returns a generic message with no stack trace: `api/server_error.py`, `tests/test_server_error_handler.py`. |

## V8 Data protection

| Req. | Status | Where |
|---|---|---|
| 8.1.4 | Partly | Requests are rate-limited (`api/services/rate_limiter.py`). There is no alert on abnormal request volume. |
| 8.3.1 | Met, no test | Tokens travel in cookies or the `Authorization` header, never in the query string. |
| 8.3.2 | Met | Data subject export and erasure: `api/routes/subject_requests.py` and the erasure path in `tests/test_audit_chain_pg.py::test_erasure_may_null_payloads_and_nothing_else`. |

## V9 Communication

| Req. | Status | Where |
|---|---|---|
| 9.1.1 | Partly | The bundled nginx (`docker/nginx/meridian.conf`) terminates TLS when the HTTPS block is enabled. Plain HTTP is the default for an internal install. |
| 9.2.2, 9.2.3 | Partly | Outbound SAP, SuccessFactors and other cloud calls use HTTPS (`sap/`). The database connection supports `verify-full` TLS (`db/tls.py`, `docs/ops/database-tls.md`, `tests/test_db_tls.py`), but the default is unchanged (no TLS) on the private container network. Redis has no TLS setting. |

## V10 Malicious code

| Req. | Status | Where |
|---|---|---|
| 10.3.1 | Partly | Licences are signature-checked before use (`tests/test_licence_signing.py`). Whether the updater (`updater/main.py`) verifies a signature on the images it pulls is unverified. |
| 10.3.2 | Partly | Images carry an SBOM (`.github/workflows/build-and-deploy.yml`). Image signing is not verified at install. |

## V11 Business logic

| Req. | Status | Where |
|---|---|---|
| 11.1.1, 11.1.5 | Met | A live write passes every step of the gate in order, and no step can be skipped: switch, sandbox, target, write credential, approval, lock, preflight. See `api/services/live_write_gate.py` and `tests/test_live_write_gate.py`. |
| 11.1.4 | Met | Upload limits: 100 MB per file (`api/routes/upload.py`). Archive limits on every zip, xlsx and docx opened from an upload: entry count, total unpacked size, compression ratio, nested archives. See `api/services/zip_guard.py` and `tests/test_zip_guard.py`. |
| 11.1.6 | Met | One live write per run at a time (run lock in the gate), and the approval is checked against the exact rows being sent (`tests/test_staging_load.py::test_route_load_refuses_rows_other_than_the_approved`). |

## V12 Files and resources

| Req. | Status | Where |
|---|---|---|
| 12.1.1 | Met | `MAX_FILE_SIZE` in `api/routes/upload.py`; `tests/test_upload_parse.py`. |
| 12.1.2 | Met | `api/services/zip_guard.py` reads an archive's central directory and refuses it before any member is decompressed when it breaks a limit: entry count (`MERIDIAN_UPLOAD_ZIP_MAX_ENTRIES`), total unpacked size (`MERIDIAN_UPLOAD_ZIP_MAX_UNPACKED_MB`) or compression ratio (`MERIDIAN_UPLOAD_ZIP_MAX_RATIO`). Nested archives share one size budget. `tests/test_zip_guard.py` uses crafted archives. An AST scan in that file fails when a module opens a workbook or zip without the guard. |
| 12.1.3 | Unverified | There is no per-user quota on stored files. |
| 12.3.1, 12.3.2 | Met | Archive members named with absolute paths, `..`, backslashes or drive letters are refused (`tests/test_zip_guard.py`). Stored uploads are named by the server, not by the client. |
| 12.4.1 | Met, no test | Uploads are stored in object storage or the database, never under a web root. |
| 12.4.2 | Gap | Uploaded files are not scanned by an antivirus engine. |

## V13 API and web service

| Req. | Status | Where |
|---|---|---|
| 13.1.3 | Met, no test | No secret or token appears in an API path or query string. |
| 13.1.4 | Met | Authorisation is checked twice: on the route (permission dependency) and on the row (row-level security). |
| 13.2.1 | Met | Each method has its own permission. For example, reading a write credential needs `view`, while setting one needs `manage_systems` and a step-up. See `tests/test_rbac_matrix.py` and `tests/test_write_credential_pg.py`. |
| 13.2.2 | Met | Pydantic validates JSON bodies. The OpenAPI snapshot (`frontend/lib/api/v2/fixtures/openapi.json`) is checked by `tests/test_openapi_snapshot.py` and by the frontend contract test. |
| 13.2.3 | Met | See 4.2.2. |

## V14 Configuration

| Req. | Status | Where |
|---|---|---|
| 14.1.1, 14.1.4 | Met | CI builds, tests and deploys (`.github/workflows`). The install and update scripts are in `scripts/`. |
| 14.1.3 | Met | Containers drop all capabilities and run read-only with `no-new-privileges`. Each service has a process-count limit (`pids_limit`) and an open-file limit (`ulimits.nofile`). See both compose files, `docs/ops/container-hardening.md` and `tests/test_container_hardening.py`. |
| 14.2.1 | Met | `pip-audit` and `npm audit` gate in `.github/workflows/dependency-audit.yml`, image scan in `image-scan.yml`. |
| 14.3.2 | Met | API docs are off in production: `tests/test_security.py::test_docs_hidden_in_production`. |
| 14.4.3, 14.4.4, 14.4.6, 14.4.7 | Met, no test | The API sets these headers (`api/main.py`): Content-Security-Policy, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer` and `X-Frame-Options: DENY`. nginx sets its own set for the frontend. |
| 14.4.5 | Partly | HSTS is in the nginx HTTPS block, which is commented out until TLS is configured. |
| 14.5.3 | Partly | CORS defaults to `*` without credentials, because the API port is internal and the browser goes through the same-origin frontend. An exposed API must set `CORS_ORIGINS`. |

## What this page does not cover

- **Chapters assessed only in part:** V1.1 to V1.3, V1.5, V1.7 to V1.14, V2.3, V2.5 to V2.7, V2.9, V2.10, V6.1, V6.3, V8.2 and V10.2. Treat every requirement in those sections as unverified.
- **Deployment settings:** the TLS version and cipher suites of a customer's certificate (9.1.2, 9.1.3) depend on the deployment and were not measured.

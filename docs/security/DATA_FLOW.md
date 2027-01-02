# Meridian — Data flow

_Companion to THREAT_MODEL.md. Describes every network hop, what travels over it, how it's authenticated, and how it's encrypted._

## 1. Customer → Meridian dashboard (hot path)

```
Browser → (nginx TLS 1.3) → Next.js frontend → FastAPI → Postgres
                                          └→ Garage (S3)
                                          └→ Redis
                                          └→ Celery queue
                                          └→ SAP connector → customer SAP
                                          └→ LLM provider (tier-dependent)
```

| Hop | Protocol | Auth | TLS |
|---|---|---|---|
| Browser → nginx | HTTPS | — | Customer cert |
| nginx → Next.js | HTTP (docker network) | — | n/a — internal only |
| Next.js → FastAPI | HTTP (docker network) | Bearer JWT | n/a — internal only |
| FastAPI → Postgres | Postgres wire | `meridian_app` non-superuser role | Customer-configurable (`sslmode=require` via env) |
| FastAPI → Garage | S3 HTTPS | S3 access/secret key (from `.env`) | Customer-configurable |
| FastAPI → Redis | Redis resp | No auth on internal network (tested at install time) | n/a |
| API and worker → SAP | OData/REST/RFC | Stored per-system in `system_credentials` (AES-256-GCM at rest, decrypted in the process that makes the call: the worker for extraction and queued loads, the API for loads that run in the request, connection tests and write-back checks) | Customer-controlled cert pinning; RFC over SNC when configured |
| Worker → LLM | HTTPS | API key per provider | Provider-managed |

## 1a. Meridian → SAP: what is read and what is written

Reading is the default; writing is a separate, guarded path. Both go only to SAP systems the customer registered.

| Direction | Destination | Protocol | Runs in | What travels | Code |
|---|---|---|---|---|---|
| Read | ECC, S/4HANA on-premise, EWM | RFC (table reader, ODP optional), OData for S/4HANA on-premise | worker | table rows and DDIC metadata | `sap/rfc.py`, `sap/s4hana_onprem.py`, `workers/tasks/run_extraction.py` |
| Read | SuccessFactors, S/4HANA Cloud, BTP, Ariba, Concur, Fieldglass | OData V2/V4, REST | worker (extraction); API (catalogue and target-value reads for target rules) | entity sets, `$metadata`, picklists | `sap/successfactors.py`, `sap/s4hana_cloud.py`, `sap/btp.py`, `sap/ariba.py`, `sap/concur.py`, `sap/fieldglass.py` |
| Write | SuccessFactors | OData V2 `/upsert`, module APIs | worker | approved move records; before-images read first | `api/services/migration/instance_move.py`, `workers/tasks/run_instance_move.py` |
| Write | ECC, S/4HANA on-premise (Migration Cockpit staging) | RFC to a customer-named function module | API request | approved staging rows | `api/services/migration/staging_load.py`, `api/routes/staging_load.py` |
| Write | ECC, S/4HANA on-premise (BAPI) | RFC, simulate then commit | worker | approved field fixes and creates | `sap/bapi_writeback.py`, `sap/bapi_create.py` |
| Write | S/4HANA Cloud | OData `$batch` to released APIs | API request | approved records (hash bound to the approval) | `sap/s4_load.py`, `api/routes/s4_load.py` |
| Write | Ariba, Concur | REST APIs and import files | API request | approved records and files | `sap/ariba_load.py`, `sap/concur_load.py`, `api/routes/cloud_load.py` |
| Write | Fieldglass | REST upload connector (CSV) | API request | approved files | `sap/fieldglass.py`, `api/routes/fieldglass_load.py` |
| File | EWM | none: Meridian produces the upload file, the customer posts it | API request | a file to the user's browser | `api/routes/ewm_load.py` |

Every write path is off until `MERIDIAN_LIVE_WRITEBACK_ENABLED` is set, is held in sandbox mode, and needs an
approval bound to a hash of what will be sent; the full guard matrix per path (production refusal, authentication
preflight, re-check at send time) and the gaps in it are in [../load/architecture.md](../load/architecture.md).
Every write is read back by a reconcile that only reads.

## 2. Customer → Meridian HQ (licence validation)

```
Customer API ── POST https://licence.meridian.vantax.co.za/api/licence/validate ──→ Licence Worker → D1
                   body: {licenceKey, machineFingerprint}
                   response: {tenant_id, modules, features, rules, field_mappings}
```

Single call per startup + every 6 hours thereafter. Outbound only. Payload contains:
- The customer's licence key (bearer-equivalent secret)
- A non-sensitive machine fingerprint (hostname + MAC SHA-256)

Response contains:
- No customer data
- Licence manifest: tier, expiry, enabled modules, rule defaults

The licence worker **never receives customer SAP data** — only a key + fingerprint.

## 3. HQ portal operator → HQ stack

```
Operator browser → (Cloudflare Pages TLS) → Portal (Next.js) → (CF network) → Licence Worker → D1
```

| Hop | Auth |
|---|---|
| Operator → Portal | Portal session cookie (short-lived) |
| Portal → Licence Worker | Bearer JWT from `/api/admin/login` (8h, with optional TOTP) + revocation check |

## 4. At-rest encryption

| Data | Location | Scheme |
|---|---|---|
| SAP passwords (`system_credentials.encrypted_password`) | Customer Postgres | AES-256-GCM with `CREDENTIAL_MASTER_KEY`-derived per-tenant key |
| User passwords (`users.password_hash`) | Customer Postgres | PBKDF2-SHA256 (120k iterations) + salt |
| Admin passwords (`admins.password_hash`) | HQ D1 | PBKDF2-SHA256 + per-row salt |
| Tenant-user passwords (`tenant_users.password_hash`) | HQ D1 | PBKDF2 (migration 002+); legacy SHA-256 rows upgrade on next login |
| LLM API keys (`tenants.llm_config.api_key`) | Customer Postgres | Fernet (AES-128-CBC + HMAC) with `LLM_KEK` |
| Licence keys on the customer | Not stored — only submitted at runtime | — |
| Licence keys in HQ D1 | SHA-256 hash only | Key material never at rest |
| Audit logs | Customer Postgres `audit_log` + HQ D1 `admin_audit` | Native DB-level encryption if enabled at filesystem/cluster level |
| Findings / SAP extracts | Customer Postgres + object storage (Garage) | Plain (customer's storage encryption applies) |
| Reports (JSON + PDF) | Customer Postgres / object storage | Same as findings |
| Backups | Customer filesystem | Optional GPG-symmetric (AES-256) via `backup.sh --encrypt` |

Volume-level encryption (LUKS / ebs-encryption / cloud provider) is a customer responsibility; it's called out in the pre-install checklist.

## 5. In-flight encryption

All external hops use TLS 1.2 or 1.3. Internal docker-network hops (api ↔ db, api ↔ storage, etc.) are unencrypted by design — they never leave the host. Customers running on a multi-host Swarm / Kubernetes are expected to configure network-level TLS (mesh, cilium, etc.).

## 6. PII in logs

- Application logs (JSON) include `tenant_id`, `request_id`, `path`, `method`, `status`, `latency`. **Never**: passwords, licence keys, SAP row data.
- Audit log `before_json` / `after_json` columns can contain request/response bodies. Password-change endpoints do NOT store the request body (`before_json=null`). Future audit helpers should follow the same pattern — treat any field named `password*`, `secret*`, `token*`, or `*_key` as sensitive and strip before storing.

## 7. Data retention

| Store | Default retention | Configurable |
|---|---|---|
| `audit_log` | forever unless the tenant sets `audit_days` (30 to 3,650) | Compliance screen or `PUT /api/v1/settings/retention`; enforced by the nightly purge after 7 days of dry runs with `MERIDIAN_PURGE_ENABLED` on (see `docs/diligence/data-governance.md`) |
| `admin_audit` | forever | — |
| Celery task results (Redis) | 24h | `CELERY_RESULT_EXPIRES` |
| Prometheus metrics | 30 days | `--storage.tsdb.retention.time` |
| Backups | Customer-controlled; default cron example retains 14 days | `find -mtime +N` in cron |

## 8. Data subject access / deletion

Admin > Data subject requests (`api/services/subject_requests.py`, migration 134) searches one record key, exports
what is held, and erases it in two steps (a dry run, then a confirmed execute with a reason); erasure also writes a
keyed-hash suppression list (`api/services/suppression.py`, migration 138) so a later extraction drops the record.
Coverage and open limits are in `docs/diligence/data-governance.md` and `docs/sustain/data-subject-coverage.md`.
Erase in SAP too: Meridian's erasure does not reach the source system.

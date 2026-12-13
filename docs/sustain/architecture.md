# Architecture

This page shows how Meridian is built and how data moves through it. The component table (what each container does, its health check and its settings) is in [service-overview.md](service-overview.md). This page does not repeat it.

## Components at a glance

All components run as containers on one host, from `docker/docker-compose.customer.yml`.

| Group | Containers | Image |
|---|---|---|
| Front door | nginx (ports 80 and 443) | `ghcr.io/vantax-org/meridian-nginx` |
| Application | api, frontend | `meridian-api`, `meridian-frontend` |
| Background jobs | worker, beat (same image, different command) | `meridian-worker` |
| Data | db (PostgreSQL 16), redis (Redis 7.2), storage (Garage) | public images and `meridian-garage` |
| Engine | aletheia (compose profile `aletheia`) | `${MERIDIAN_ALETHEIA_IMAGE}`, default `cortex0:1.7.0` |
| Updates | updater (overlay `docker/docker-compose.updater.yml`) | `meridian-updater` |

The six Meridian images (api, frontend, worker, garage, nginx, updater) are built by CI on each release and share one version tag, `MERIDIAN_VERSION`.

## Diagram

```mermaid
flowchart LR
  user([Browser]) -->|80 / 443| nginx
  nginx --> frontend
  nginx -->|/api| api
  frontend -->|INTERNAL_API_URL| api
  api --> db[(PostgreSQL\npostgres_data)]
  api --> redis[(Redis\nqueue and cache)]
  api --> storage[(Garage\nuploads and reports)]
  api -->|ALETHEIA_URL| aletheia
  beat -->|scheduled jobs| redis
  redis --> worker
  worker --> db
  worker --> storage
  worker -->|RFC| sap[(SAP ECC / S/4HANA)]
  worker -->|OData API| sf[(SuccessFactors)]
  worker -->|JSONL records| aletheiavol[(aletheia_data\n/aletheia-data/records)]
  aletheiavol --> aletheia
  aletheiavol -.->|read-only| api
  updater -.->|docker socket, update.sh| api
  api -.->|licence check| licence[(Licence server\nonline mode only)]
```

## Request flow

1. The browser loads the frontend through nginx.
2. The frontend calls the api under `/api/v1/...`. The api checks the session, the tenant, the user's role and object assignment, and the licence.
3. Short requests are answered directly from PostgreSQL.
4. Long work (an extraction, a scoring run, an export, a load) is put on the Redis queue. The api returns at once. The screen follows progress by polling.
5. The worker picks the job from the queue and writes results to PostgreSQL and Garage.

## Extract pipeline

The extraction task is `workers/tasks/run_extraction.py`. Connections are managed in `api/services/connectivity_manager.py`, and RFC reads in `sap/rfc.py`.

1. **Plan.** The worker reads the system connection and the module's table list. Where a migration workbook is loaded, its columns decide which fields are read.
2. **Read.** For each table, the worker reads in pages over RFC. If SAP runs out of memory, the page size is reduced. If the connection drops, the worker reconnects and resumes from the last row. SuccessFactors objects are read over the SF API.
3. **Check completeness.** After each table, the worker compares what it read with the source. A table is marked `complete=False` when it was cut at `MERIDIAN_EXTRACT_MAX_ROWS` (default 5,000,000), when duplicate keys show that paging drifted, when the row count does not match the source count, or when a slice was cut. Any incomplete table marks the module "partial". The version stores `extraction_complete` and the list of `truncated_tables`.
4. **Profile and analyse.** The worker profiles each table, detects anomalies, then runs the rules (now or on request, depending on the setting).
5. **Score.** Scoring writes the raw and composite score per object and per dimension. See [system-overview.md](system-overview.md#how-the-score-works).
6. **Feed Aletheia.** The worker writes the object's records as JSONL to `ALETHEIA_RECORDS_DIR`, per tenant and object, unless the object is listed in `ALETHEIA_RECORD_SEND_OFF`.

The log lines that trace each step are listed in [troubleshooting.md](troubleshooting.md#read-the-extraction-log).

## Clean, upload and load

- **Excel round-trip.** The api builds a workbook of the failing rows, with suggested values where the rules or Aletheia can derive one. The steward edits it and uploads it. The api validates the upload, stores the file in Garage, and starts a re-score.
- **Fixes on screen.** Fixes applied on screen are recorded with who made them and when, and feed the same re-score.
- **Load.** The load area produces load files in the target format and follows the load. For SuccessFactors the customer's migration workbook is the input format and the export keeps that format.

## Where data lives

| Data | Where | Backed up by `scripts/backup.sh` |
|---|---|---|
| Users, tenants, systems, versions, runs, findings, scores, audit trail | PostgreSQL, volume `postgres_data` | Yes |
| Uploaded workbooks, reports, exports | Garage storage, volume `storage_data`, buckets `MINIO_BUCKET_UPLOADS` and `MINIO_BUCKET_REPORTS` | Yes, all buckets as `objects.tar` (skipped with `--database-only`) |
| Job queue and cache | Redis, volume `redis_data` | No (rebuilt on start) |
| Records for the Aletheia engine | Volume `aletheia_data`, under `records/` | No. The worker rewrites them on the next extraction (to confirm that this is acceptable) |
| Settings and secrets | The install directory `.env` file, readable by root only | Yes, GPG-encrypted as `env.gpg` |
| Licence | The `.env` (key or token) | As above |

Data is separated per tenant with PostgreSQL row-level security. The CI workflow `rls-tests.yml` tests it.

## Security boundaries

- Only nginx publishes host ports. Every other container is internal.
- The api and worker have no Docker control. Only the updater holds the Docker socket.
- The Aletheia engine runs on the same host. Records do not leave the host. What the engine answers is filtered by the asking user's object access (`api/services/aletheia_records.py`).
- Full data-flow and threat model: [docs/security/DATA_FLOW.md](../security/DATA_FLOW.md) and [docs/security/THREAT_MODEL.md](../security/THREAT_MODEL.md).

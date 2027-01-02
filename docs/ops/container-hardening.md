---
author: NXT Jidoku
---

# Container hardening, secrets and image integrity

This runbook describes how a Meridian installation is confined at run time, how its secrets reach the containers, and how the images it runs are identified. `tests/test_container_hardening.py` holds every rule below against the compose files, the Dockerfiles and the Helm chart, so a change that breaks one fails CI.

## What each container may do

Meridian's own images (api, worker, updater, RFC overlay) run as the numeric user 10001; the frontend runs as 1001. A numeric user lets Kubernetes verify `runAsNonRoot`.

Every compose service runs with:

- `read_only: true`: the image itself cannot be changed. Each service mounts only the places it writes: tmpfs for small runtime files, and disk volumes for scratch that can grow large.
- `cap_drop: [ALL]`: no Linux capabilities. Three stock images add back the few their own entrypoints need, each measured by running the image with less: Postgres (CHOWN, DAC_READ_SEARCH, FOWNER, SETGID, SETUID), Redis (CHOWN, SETGID, SETUID) and nginx (CHOWN, NET_BIND_SERVICE, SETGID, SETUID).
- `no-new-privileges`: no privilege gain through a setuid binary.
- `pids_limit`: at most 512 processes and threads (threads count against the same cgroup limit), so a fork bomb or a thread leak stops inside the service. Four services are allowed more, each for a reason named beside it in the compose file: the database (2048, one backend process per connection), the api (2048, uvicorn workers with their thread pools and DuckDB threads), the worker (4096, prefork children with DuckDB, BLAS and RFC threads), and the Aletheia and Ollama sidecars (1024). If a busy host logs `fork: Resource temporarily unavailable` or `can't start new thread` in one service, raise that service's `pids_limit` in a compose override.
- `ulimits.nofile`: 65536 open files, soft and hard, instead of the daemon's default. There is no `nproc` limit: that one counts every process of the same user id across the whole host, so it would couple unrelated containers.

The api and worker keep their scratch files (uploads spooled to disk, SuccessFactors pages, DuckDB spill) on the `api_tmp` and `worker_tmp` volumes, never in memory. The one-shot `volume-init` service gives those volumes, and the engine's records folder, to user 10001 before the api and worker start. It also removes scratch files older than 7 days. It runs as root with only CHOWN, DAC_OVERRIDE and FOWNER, and without a network.

There are three exceptions, each named in the test:

- The updater runs as root because it drives the host's Docker daemon, which is root-equivalent in any case, and rewrites the root-owned install directory. It keeps a read-only filesystem, drops every capability except CHOWN, DAC_OVERRIDE and FOWNER, and cannot gain privileges.
- The Aletheia engine sidecar and the Tier 2 Ollama image drop every capability and cannot gain privileges. Their root filesystems stay writable until their write paths have been measured.

The Helm chart applies the same rules through `meridian.podSecurityContext` and `meridian.containerSecurityContext` (`helm/meridian/templates/_helpers.tpl`): non-root, the RuntimeDefault seccomp profile, no privilege escalation, a read-only root filesystem and no capabilities.

## Which variables each container gets

No service is given the whole `.env`. Each compose service lists the variables it reads. A variable listed without a value takes its value from `.env`, and stays unset when `.env` does not have it, which is how `env_file` behaved.

| Service | Gets |
|---|---|
| frontend | `INTERNAL_API_URL`, `AUTH_MODE` only. No key, no database URL, no Redis URL. |
| api, worker | the application settings, the database and Redis URLs, and the keys (`CREDENTIAL_MASTER_KEY`, `MERIDIAN_DATA_KEY`, LLM and mail credentials) |
| beat | the application settings and the database and Redis URLs; no key |
| migrate (one-shot) | `DATABASE_URL_MIGRATE` (the owner role, exempt from row-level security), `MERIDIAN_APP_PASSWORD`, the data key. No other service holds the owner URL. |
| db, redis, storage | their own passwords only |

The settings list is derived from the code. The test scans `api`, `workers`, `llm`, `sap`, `agents`, `checks` and `db` for every variable read, and fails when the api or worker is not given one.

Migrations run only in the `migrate` job: on a fresh install (`meridian-deploy.sh`), on every update (`update.sh` runs `docker compose run --rm migrate`), and before the api starts (the api waits for it to finish). The api image still migrates on start when it is given `DATABASE_URL_MIGRATE`, so a hand-made deployment keeps working.

## Secrets as files

Every secret the application reads can also come from a file: set `NAME_FILE=/path` instead of `NAME` (`api/secret_files.py`). This works for the keys, the database and Redis URLs, the migration password and the mail and LLM credentials. The file is read inside the process, so `docker inspect` shows only the path. A configured file that is missing or empty stops the process. It never falls back to another value.

To move an installation's keys and connection URLs out of `.env`:

```bash
sudo bash scripts/secrets-to-files.sh /opt/meridian/docker
sudo bash scripts/update.sh
```

The script writes one file per secret under `docker/secrets/` (owner root, group 10001, mode 0440) and removes the values from both `.env` files. `update.sh` and `meridian-deploy.sh` add `docker-compose.secrets.yml` whenever that folder exists. Back up `secrets/` together with `.env`: without it the stored SAP credentials and session secrets cannot be opened.

On Kubernetes, mount a Secret as a volume and set the `*_FILE` variables to its paths.

## Keys the installer generates

`scripts/ensure-secrets.sh` runs on every install and at the start of every update. It never changes a value that is already set:

- `MERIDIAN_DATA_KEY` seals the stored session signing secrets (`tenants.jwt_secret`, from migration 260), the SSO client secret and the tenant LLM key.
- `CREDENTIAL_MASTER_KEY` seals SAP credentials. It is generated only when absent.
- `REDIS_PASSWORD` is required by Redis. A `REDIS_URL` that still points at the bundled Redis without credentials is rewritten to carry the password.

Outside `MERIDIAN_ENV=development`, the api refuses to start without `MERIDIAN_DATA_KEY` or `CREDENTIAL_MASTER_KEY`.

## Networks

The Aletheia engine sidecar receives every run's records. It sits on its own network, `meridian-engine`, shared only with the api and worker. It has no route to Postgres, Redis or object storage.

## Image integrity

**Pinned by digest.** Base images and stock services are pinned by digest in the Dockerfiles and compose files. The engine sidecar is named by tag in the source. The release workflow resolves that tag to its digest (`Pin the engine sidecar by digest` in `.github/workflows/build-and-deploy.yml`) and writes the digest into the compose file that ships inside the api image. `update.sh` copies that file onto each host, so a re-pushed tag cannot change what runs. The step fails the release when the digest cannot be read. The repository then needs read access to the engine package (package settings, Manage Actions access).

**Signing (not yet in place).** Meridian's own images are not yet signed. The plan:

1. In the release workflow, sign each pushed image by digest with Sigstore cosign, keyless, using the workflow's OIDC identity (`id-token: write`). Attach the CycloneDX SBOM the workflow already produces as a signed attestation.
2. Publish a release manifest with the digest of each image, signed the same way.
3. `update.sh` and the updater verify the manifest signature against the workflow identity (issuer `https://token.actions.githubusercontent.com`, subject this repository's release workflow), pull each image by its digest from the manifest, and refuse any image whose signature or digest does not match.

Steps 1 to 3 need the signing identity configured in the release workflow and a verification key or identity policy distributed to hosts. Until then, digest pinning at release is the integrity control.

## Upgrading an existing installation

`sudo bash scripts/update.sh` does everything below. Nothing needs to be done by hand.

1. It adds `MERIDIAN_DATA_KEY` and `REDIS_PASSWORD` to `docker/.env` when they are missing, and rewrites a `REDIS_URL` that still points at the bundled Redis without credentials. Back up the new `.env`.
2. It runs the migrations through the `migrate` job. Migration 260 seals every stored `jwt_secret` with the data key. Sessions and signatures made before the upgrade stay valid, because the secret's value does not change.
3. `volume-init` gives the engine records folder (and, on source installs, the EWM flash folder) to user 10001. The api and worker then start on the hardened images.
4. Redis restarts with its password. Queued tasks survive, because the append-only file is kept.

A rollback with `update.sh --rollback --with-db` downgrades migration 260 first, which opens the sealed secrets back to plain text for the older release. If the data key is missing at that point, the downgrade refuses to run.

Helm installations must set `secrets.credentialMasterKey`, `secrets.dataKey` and `secrets.redisPassword`; the chart refuses to render without them.

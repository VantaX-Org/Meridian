# Meridian: updating a deployed platform

An installed Meridian is updated in place by `scripts/update.sh` in the install directory (`/opt/meridian` by
default), either from Administration (**Update to X.Y.Z**, which runs it through the updater sidecar) or by hand over
SSH. The script installs one named release and pins the stack to it; it never follows a moving `:latest` tag.

## How a release reaches an install

1. A release build (`.github/workflows/build-and-deploy.yml`) tags the repository `vX.Y.Z`, pushes the six images
   as `ghcr.io/vantax-org/meridian-{api,worker,frontend,nginx,garage,updater}:vX.Y.Z` and sets `latest_version`
   in Meridian HQ.
2. Each install reads `latest_version` with its licence validation. Administration shows **Update available**
   when it is newer than the running version.

## Run an update

From Administration, **Update to X.Y.Z** asks the updater sidecar to install exactly the release HQ offered.

By hand:

```bash
cd /opt/meridian
sudo bash scripts/update.sh                  # the release Meridian HQ names as latest
sudo bash scripts/update.sh --version 2.4.1  # one release (also accepts v2.4.1); use it offline or to reinstall
```

Without `--version` the script asks Meridian HQ through the running api's licence client. When HQ cannot
answer (an offline or air-gapped install, or the api is down), it stops before changing anything and asks for
`--version`.

An update refuses while the worker is busy or has queued tasks, because recreating the worker kills a running task
and queued tasks would start on the new code mid-update. It names what it is waiting for; wait for it to finish and
run the update again. `sudo bash scripts/update.sh --force`, or `MERIDIAN_UPDATE_FORCE=1`, updates anyway: any task the
worker is running is killed.

What it does, in order:

1. Refuses to run while the worker is executing an extraction or a run, or has tasks queued (`--force` or
   `MERIDIAN_UPDATE_FORCE=1` overrides; see below).
2. Resolves the release and snapshots the images of the running release as `:rollback`.
3. Pulls the release's images by tag (`vX.Y.Z`), then copies that release's deployment files (compose file,
   nginx configuration, scripts) out of its api image; when `update.sh` itself changed it continues with the new
   one.
4. Backs up the database (`backups/pre-update-<time>.dump`) and records the alembic revision before the update, the
   dump's path and the tags in `backups/schema-state`. The revision after the update is added when it ends.
5. Pins the release: writes `MERIDIAN_VERSION=vX.Y.Z` to the install's `.env` (beside the compose file,
   `docker/.env` on a customer install) and keeps the tag it replaced as `MERIDIAN_PREVIOUS_VERSION`. Every
   other line of `.env`, its owner and its mode are kept.
6. Recreates api, worker, beat, frontend and nginx on the release, runs the database migrations and waits up to
   300 seconds for `/health` and the front door. Postgres, Redis and object storage stay untouched (the one
   exception is the first update onto Garage, which copies MinIO's files over and verifies each one; see
   `docs/ops/pilot-upgrade-runbook.md`).

Local nginx tuning goes in `nginx/local/` beside the compose file, never in `nginx/meridian.conf`. The update
replaces `meridian.conf` with the release copy (keeping a `.bak` of a changed one) but never writes to
`nginx/local/`. Files named `http-*.conf` load at http level; files named `server-*.conf` load inside both the
port 80 and the HTTPS server block. A directive set inside a `location` in `meridian.conf` still wins over a
server-level override. Run `docker compose exec nginx nginx -t` after adding a file, then
`docker compose exec nginx nginx -s reload`.

If the migration or the health check fails, the script rolls back on its own: the `:rollback` images are the
running release again, `.env` names that release, and the services are recreated on it. The database is not
restored automatically. When it rolls back, the script prints the revision before and after, the
`alembic downgrade <revision>` command and the `pg_restore` line for the dump. If the database had already
migrated, run one of them, or take the schema back with the down-migrations in
[runbooks section 3](sustain/runbooks.md#3-update-with-updatesh-and-roll-back).

### Settings to check after updating to v0.0.858

- Add `MERIDIAN_DATA_KEY` to `.env` (`openssl rand -hex 32`, kept with your backups, never removed). The API
  re-seals the stored LLM API key and SSO client secret with it at its next start. Without it nothing breaks; the
  API logs a warning that the older jwt_secret-derived key is still in use.
  Rolling back below v0.0.858 after the API has re-sealed with `MERIDIAN_DATA_KEY` breaks SSO sign-in and the tenant LLM key: older releases read only the jwt_secret-derived key. After such a rollback, re-enter the SSO client secret and the LLM API key, or set `MERIDIAN_DATA_KEY` only once a rollback is no longer needed.
- The API, workers and beat now refuse to start if `DATABASE_URL` or `DATABASE_URL_SYNC` connects as a superuser
  or a BYPASSRLS role (both URLs are checked). A standard install connects as `meridian_app` and is unaffected. If the update fails its health
  check with "row-level security is OFF" in `docker compose logs api`, fix the connection string;
  `MERIDIAN_ALLOW_RLS_BYPASS_ROLE=1` is an emergency override only.
- Webhook, alert-channel and OpenLineage URLs that point inside your network or use `http://` now fail at send
  time. Allow such receivers with `MERIDIAN_OUTBOUND_ALLOWED_HOSTS` (and `MERIDIAN_OUTBOUND_ALLOW_HTTP=1` for http).
- `/health` now answers only `status` and `version`; monitoring that read other fields should use
  `GET /api/v1/system/health` with an administrator's token.

## Roll back

```bash
sudo bash scripts/update.sh --rollback
```

This restores the previous release: `MERIDIAN_VERSION` goes back to `MERIDIAN_PREVIOUS_VERSION`, the `:rollback`
images are tagged as that release, and the services are recreated on it. The release rolled back from becomes the
previous one, so a second `--rollback` returns to it.

Swapping images does not touch the database, and the older image may not ship the newer alembic revisions. So when
the live revision differs from the one recorded before the update (`backups/schema-state`), `--rollback` stops before
changing anything and prints the commands. Choose one:

```bash
sudo bash scripts/update.sh --rollback --with-db       # downgrade the schema first, then swap the images
sudo bash scripts/update.sh --rollback --images-only   # swap the images only; the commands are printed at the end
```

`--with-db` stops worker and beat, takes a fresh dump, runs `alembic downgrade <revision before the update>` in the
current api container (the image that still has the newer revisions), and only then swaps the images. If the
downgrade fails nothing is swapped. To do it by hand, in this order:

```bash
docker compose exec api alembic downgrade <revision before the update>   # while the newer image still runs
sudo bash scripts/update.sh --rollback --images-only
```

A down-migration can drop data. If the newer release also moved data, restore the pre-update dump instead:
`docker compose exec -T db pg_restore -U meridian -d meridian --clean --if-exists < backups/pre-update-<time>.dump`
(`backups/schema-state` holds the exact path). Nothing is downgraded silently.

## Check what is running

```bash
grep MERIDIAN_VERSION /opt/meridian/docker/.env        # the pinned release and the one before it
docker compose -f docker/docker-compose.customer.yml ps
curl -s http://127.0.0.1/health                         # reports the running version
```

## Troubleshooting

**The pull fails.** The release may not be published yet, or the host cannot reach `ghcr.io`. The running stack
is untouched; check the release exists, `docker login ghcr.io`, and free disk space (the script needs 10 GB).

**"Meridian HQ did not give a latest version".** The install is offline or the api is not running. Name the
release: `sudo bash scripts/update.sh --version X.Y.Z`.

**A migration fails.** The script has already rolled back to the running release, but not the database. Read the
cause with `docker compose -f docker/docker-compose.customer.yml logs api --tail 100`. If the schema had partly
migrated, restore the pre-update dump the script named:
`docker compose -f docker/docker-compose.customer.yml exec -T db pg_restore -U meridian -d meridian --clean --if-exists < <dump>`.

**Services are unhealthy after the update.** Some services take longer to start. Wait 30 seconds and check
`docker compose -f docker/docker-compose.customer.yml ps`; if it stays unhealthy, roll back.

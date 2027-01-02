#!/usr/bin/env bash
# =========================================================
# Meridian Platform — Update script with canary + rollback
# scripts/update.sh
#
# Usage:
#   sudo bash scripts/update.sh                    # update to Meridian HQ's latest release
#   sudo bash scripts/update.sh --version 2.4.1    # update to (or reinstall) one release
#   sudo bash scripts/update.sh --rollback         # roll back to the previous release. When the
#                                                   # update moved the schema, this stops and prints
#                                                   # the database commands unless you pass one of:
#   sudo bash scripts/update.sh --rollback --with-db       # first downgrade the schema to the
#                                                   # pre-update revision (current image, before
#                                                   # the swap), then swap the images
#   sudo bash scripts/update.sh --rollback --images-only   # swap the images only; the database
#                                                   # commands are printed at the end
#   sudo bash scripts/update.sh --no-verify        # skip the /health probe
#   sudo bash scripts/update.sh --force            # update even while the worker
#                                                   # is running a task (or does
#                                                   # not answer): the task is
#                                                   # killed. Same as
#                                                   # MERIDIAN_UPDATE_FORCE=1.
#   sudo bash scripts/update.sh --include-updater  # also upgrade the updater
#                                                   # sidecar's own image, as
#                                                   # the very last step,
#                                                   # after the rest of the
#                                                   # update has already
#                                                   # verified healthy. Rare,
#                                                   # operator-driven — never
#                                                   # passed by the sidecar's
#                                                   # own POST /update.
#
# The release is pinned: the script pulls the images of one release tag
# (vX.Y.Z), writes MERIDIAN_VERSION=vX.Y.Z to the install's .env (beside the
# compose file) and keeps the tag it replaced as MERIDIAN_PREVIOUS_VERSION.
# Without --version it asks Meridian HQ for latest_version (through the
# running api's licence client). Rollback restores the previous tag.
# =========================================================
set -euo pipefail

GREEN='\033[0;32m'; RED='\033[0;31m'; YELLOW='\033[1;33m'; NC='\033[0m'
info()  { echo -e "${GREEN}[INFO]${NC}  $*"; }
warn()  { echo -e "${YELLOW}[WARN]${NC}  $*"; }
# error also records the failure for the sidecar (a no-op without MERIDIAN_UPDATE_STATUS_FILE), unless a terminal
# state (failed / rolled_back / done) is already written: a rollback that ends in error() stays "rolled_back".
error() {
    echo -e "${RED}[ERROR]${NC} $*"
    if [[ -z "${STATUS_TERMINAL:-}" ]]; then write_status failed "$*"; fi
    exit 1
}

# write_status <state> <message>
# Lets the updater sidecar (updater/main.py) surface progress via GET
# /status. A complete no-op unless MERIDIAN_UPDATE_STATUS_FILE is set, so a
# human running this script directly (no sidecar, no env var) sees zero
# behavior change. Writes atomically (tmp file + mv) since the sidecar reads
# this file's contents directly for its API response — a torn write would
# corrupt it. `state == "pulling"` always resets started_at to now: it's
# structurally the first write of every run (see the main flow below), so
# this is how a fresh run's timestamp is distinguished from a stale one left
# over by a previous run.
write_status() {
    local state="$1" message="$2"
    case "$state" in failed|rolled_back|done) STATUS_TERMINAL=1 ;; esac
    [[ -z "${MERIDIAN_UPDATE_STATUS_FILE:-}" ]] && return 0
    python3 - "$MERIDIAN_UPDATE_STATUS_FILE" "$state" "$message" <<'PYEOF' 2>/dev/null || true
import json
import os
import sys
from datetime import datetime, timezone

path, state, message = sys.argv[1], sys.argv[2], sys.argv[3]
now = datetime.now(timezone.utc).isoformat()

started_at = now
if state != "pulling" and os.path.exists(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            existing = json.load(f)
        started_at = existing.get("started_at") or now
    except Exception:
        started_at = now

data = {"state": state, "message": message, "started_at": started_at, "updated_at": now}
tmp = f"{path}.tmp"
with open(tmp, "w", encoding="utf-8") as f:
    json.dump(data, f)
os.replace(tmp, path)
PYEOF
}

ORIGINAL_ARGS=("$@")
ACTION=update
VERIFY=true
INCLUDE_UPDATER=false
FORCE=false
WITH_DB=false
IMAGES_ONLY=false
REQUESTED_VERSION="${MERIDIAN_TARGET_VERSION:-}"

while [[ $# -gt 0 ]]; do
    case "$1" in
        --rollback)         ACTION=rollback; shift ;;
        --with-db)          WITH_DB=true; shift ;;
        --images-only)      IMAGES_ONLY=true; shift ;;
        --version)          [[ $# -ge 2 ]] || { echo "--version needs a release, e.g. --version 2.4.1" >&2; exit 2; }
                            REQUESTED_VERSION="$2"; shift 2 ;;
        --version=*)        REQUESTED_VERSION="${1#--version=}"; shift ;;
        --no-verify)        VERIFY=false; shift ;;
        --include-updater)  INCLUDE_UPDATER=true; shift ;;
        --force)            FORCE=true; shift ;;
        -h|--help)          grep '^# ' "$0" | sed 's/^# //'; exit 0 ;;
        *)                  echo "Unknown flag: $1" >&2; exit 2 ;;
    esac
done

# Compose file discovery — use a function so -f is always passed correctly.
if [[ -f "docker/docker-compose.customer.yml" ]]; then
    COMPOSE_FILE="docker/docker-compose.customer.yml"
elif [[ -f "docker-compose.yml" ]]; then
    COMPOSE_FILE="docker-compose.yml"
else
    error "No docker-compose file found"
fi

# SAP RFC overlay (scripts/build-rfc-overlay.sh) — present only on hosts that
# built the NW RFC SDK into api/worker/beat. Rebuilt after every pull below.
RFC_OVERLAY="$(dirname "$COMPOSE_FILE")/docker-compose.rfc.yml"
# Container DNS overlay (scripts/dns-overlay.sh) — present only when .env sets MERIDIAN_DNS_1/2.
DNS_OVERLAY="$(dirname "$COMPOSE_FILE")/docker-compose.dns.yml"
# Secrets kept as files (scripts/secrets-to-files.sh) — the overlay is used whenever secrets/ exists.
SECRETS_OVERLAY="$(dirname "$COMPOSE_FILE")/docker-compose.secrets.yml"

# The install's .env: compose reads it from the directory of the first compose file.
ENV_FILE="$(dirname "$COMPOSE_FILE")/.env"

# get_env <key>: the key's value in .env (last assignment wins, quotes dropped); empty when unset.
get_env() {
    [[ -f "$ENV_FILE" ]] || return 0
    sed -n "s/^${1}=//p" "$ENV_FILE" | tail -1 | sed -e 's/^["'\'']//' -e 's/["'\'']$//'
}

# set_env <key> <value>: replace the key's line (or add it; an empty value removes it), keeping every other
# line, the file's owner and mode.
set_env() {
    local tmp="${ENV_FILE}.tmp.$$"
    if [[ -f "$ENV_FILE" ]]; then grep -v "^${1}=" "$ENV_FILE" > "$tmp" || true; else : > "$tmp"; fi
    [[ -n "$2" ]] && printf '%s=%s\n' "$1" "$2" >> "$tmp"
    cat "$tmp" > "$ENV_FILE"
    rm -f "$tmp"
}

# release_tag <version>: the image tag of a release (2.4.1, v2.4.1 -> v2.4.1); fails on anything else.
release_tag() {
    local v="${1#v}"
    [[ "$v" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || return 1
    echo "v${v}"
}

dc() {
    local files=(-f "$COMPOSE_FILE")
    [[ -f "$RFC_OVERLAY" ]] && files+=(-f "$RFC_OVERLAY")
    [[ -f "$DNS_OVERLAY" ]] && files+=(-f "$DNS_OVERLAY")
    [[ -d "$(dirname "$COMPOSE_FILE")/secrets" && -f "$SECRETS_OVERLAY" ]] && files+=(-f "$SECRETS_OVERLAY")
    docker compose "${files[@]}" "$@"
}

# Recreate the long-running services on the pinned images. The volume hand-over to the non-root uid runs first;
# --no-deps so the migrate job is not started again here: migrations run once, with `dc run migrate`, and an
# image rolled back to may predate that job.
restart_app() {
    dc run --rm --no-deps -T volume-init >/dev/null 2>&1 \
        || warn "volume-init did not finish: the api or worker may not be able to write their volumes (docker compose logs volume-init)"
    dc up -d --no-deps --force-recreate api worker beat frontend nginx 2>/dev/null || true
}

# Secrets this release needs (MERIDIAN_DATA_KEY, REDIS_PASSWORD and a REDIS_URL carrying it), before any compose
# command reads the compose file, which refuses to start Redis without its password.
if [[ -f "$ENV_FILE" && -f scripts/ensure-secrets.sh ]]; then
    bash scripts/ensure-secrets.sh "$ENV_FILE" || error "Could not add the required secrets to $ENV_FILE"
fi

# The `updater` service is defined only in the docker-compose.updater.yml
# overlay, never in $COMPOSE_FILE itself — so it needs its own explicit -f
# merge, used only by the --include-updater step at the very end. It is
# deliberately NOT part of dc()/$COMPOSE_FILE: every other `dc ...` call in
# this script (pulls, --force-recreate) must never be able to touch the
# updater service, or it could kill the very process running this update.
UPDATER_OVERLAY="docker/docker-compose.updater.yml"
[[ -f "$UPDATER_OVERLAY" ]] || UPDATER_OVERLAY=""

IMAGES=(
    "ghcr.io/vantax-org/meridian-api"
    "ghcr.io/vantax-org/meridian-worker"
    "ghcr.io/vantax-org/meridian-frontend"
    "ghcr.io/vantax-org/meridian-nginx"
    "ghcr.io/vantax-org/meridian-garage"
)

# Locally built RFC overlay images (scripts/build-rfc-overlay.sh) are
# snapshotted/restored alongside the registry images.
RFC_LOCAL_IMAGES=("meridian-api" "meridian-worker")
retag_rfc() {  # retag_rfc <from-tag> <to-tag>
    for img in "${RFC_LOCAL_IMAGES[@]}"; do
        if docker image inspect "${img}:$1" >/dev/null 2>&1; then
            docker tag "${img}:$1" "${img}:$2"
        fi
    done
}

# The tag the stack runs now: MERIDIAN_VERSION from .env, else latest (the compose default).
CURRENT_TAG="$(get_env MERIDIAN_VERSION)"
CURRENT_TAG="${CURRENT_TAG:-latest}"
PREVIOUS_BEFORE="$(get_env MERIDIAN_PREVIOUS_VERSION)"

snapshot_rollback_tags() {
    retag_rfc rfc-local rfc-rollback
    info "Snapshotting current images (:${CURRENT_TAG}) as :rollback..."
    for img in "${IMAGES[@]}"; do
        if docker image inspect "${img}:${CURRENT_TAG}" >/dev/null 2>&1; then
            docker tag "${img}:${CURRENT_TAG}" "${img}:rollback"
            info "  ${img}: :${CURRENT_TAG} → :rollback"
        else
            warn "  ${img}:${CURRENT_TAG} not present — no snapshot for this image"
        fi
    done
}

# The release to install: --version (or MERIDIAN_TARGET_VERSION from the updater sidecar), else Meridian HQ's
# latest_version, asked through the running api's licence client. Nothing is changed when neither answers.
resolve_target() {
    local v="$REQUESTED_VERSION"
    if [[ -z "$v" ]]; then
        info "Asking Meridian HQ for the latest release..."
        v=$(dc exec -T api python -c "
import asyncio
from api.middleware.licence import revalidate
result, _ = asyncio.run(revalidate())
print('MERIDIAN_LATEST=' + str((result or {}).get('latest_version') or ''))
" 2>/dev/null | sed -n 's/^MERIDIAN_LATEST=//p' | tail -1 || true)
        [[ -n "$v" ]] || error "Meridian HQ did not give a latest version (offline, or the api is not running). Nothing was changed. Rerun with --version X.Y.Z."
    fi
    TARGET_TAG=$(release_tag "$v") || error "'$v' is not a release version (X.Y.Z). Nothing was changed."
    info "Installing release ${TARGET_TAG} (running: ${CURRENT_TAG})"
}

# Pin the stack to the new release before it is recreated; the tag it replaces is kept for --rollback.
pin_release() {
    set_env MERIDIAN_VERSION "$TARGET_TAG"
    if [[ "$CURRENT_TAG" != "$TARGET_TAG" ]]; then
        set_env MERIDIAN_PREVIOUS_VERSION "$CURRENT_TAG"
    fi
    info "Pinned MERIDIAN_VERSION=${TARGET_TAG} in ${ENV_FILE}"
}

# Back to the tag the stack ran before: the :rollback snapshot is that tag again, and .env names it.
restore_release() {  # restore_release <tag>
    local img
    for img in "${IMAGES[@]}"; do
        if docker image inspect "${img}:rollback" >/dev/null 2>&1; then
            docker tag "${img}:rollback" "${img}:$1"
            info "  ${img}: :$1 ← :rollback"
        fi
    done
    retag_rfc rfc-rollback rfc-local
    set_env MERIDIAN_VERSION "$1"
}

# Custom-format dump of the whole database, taken before any migration runs.
# Rolling images back cannot un-migrate a schema; this file can
# (pg_restore --clean). Grants are kept so the app role still works after a restore.
backup_database() {
    mkdir -p backups
    PRE_UPDATE_DUMP="backups/pre-update-$(date -u +%Y%m%dT%H%M%SZ).dump"
    # A dump that runs out of disk half way leaves no backup and a full disk under Postgres.
    # 1.2x the live size is conservative for a compressed custom-format dump, on purpose.
    local size free
    size="$(dc exec -T db psql -U meridian -d meridian -t -A -c "SELECT pg_database_size('meridian')" 2>/dev/null || true)"
    size="${size//[^0-9]/}"
    free="$(df -Pk backups | awk 'NR==2{print $4}')"
    if [[ -z "$size" ]]; then
        warn "Could not read the database size; skipping the free-space check for the backup."
    elif (( free * 1024 < size * 12 / 10 )); then
        error "Not enough free space for the pre-update backup: $(awk -v b="$free" 'BEGIN{printf "%.1f", b/1048576}') GB free on the filesystem holding $(pwd)/backups, need $(awk -v b="$size" 'BEGIN{printf "%.1f", b*1.2/1073741824}') GB (database $(awk -v b="$size" 'BEGIN{printf "%.1f", b/1073741824}') GB x 1.2).
        Free space there (old backups/pre-update-*.dump files, docker image prune) and re-run. Nothing was changed."
    fi
    info "Backing up the database to ${PRE_UPDATE_DUMP}..."
    if ! dc exec -T db pg_dump -U meridian --format=custom --no-owner meridian > "$PRE_UPDATE_DUMP" \
            || [[ ! -s "$PRE_UPDATE_DUMP" ]]; then
        rm -f "$PRE_UPDATE_DUMP"
        error "Database backup failed — update aborted. Nothing was changed."
    fi
    info "Database backed up ($(du -h "$PRE_UPDATE_DUMP" | cut -f1))"
    prune_backups
}

# Keep only the newest pre-update dumps (BACKUP_KEEP, default 5). Names sort by
# UTC timestamp, so a name sort is a date sort. Other dumps are never touched.
prune_backups() {
    local keep="${BACKUP_KEEP:-5}" old
    old=$(ls -1 backups/pre-update-*.dump 2>/dev/null | sort -r | tail -n "+$((keep + 1))")
    [[ -z "$old" ]] && return 0
    info "Removing $(wc -l <<<"$old" | tr -d ' ') old pre-update backups, keeping the newest ${keep}."
    xargs rm -f <<<"$old"
}

# Copy this release's deployment files (baked into the api image under /deploy)
# onto the host. When update.sh itself changed, re-run the new version so the
# rest of the update follows the new release's procedure.
place() {  # place <src> <dest> <mode> — keeps a .bak of a locally changed file
    if [[ -f "$2" ]] && ! cmp -s "$1" "$2"; then cp -p "$2" "$2.bak"; fi
    mkdir -p "$(dirname "$2")" && install -m "$3" "$1" "$2"  # not install -D: GNU-only
}

# Tier 2 installs run Ollama from a resolved copy of the overlay (the model tag
# substituted in at deploy time). Re-resolve it from the new release, keeping
# the installed model tag, and recreate only the ollama container when its
# definition changed. Installs without a resolved overlay are left alone.
sync_ollama_overlay() {  # sync_ollama_overlay <stage> <compose_dir>
    local template="$1/docker/docker-compose.customer.ollama.yml"
    local resolved="$2/docker-compose.customer.ollama.resolved.yml" tag
    [[ -f "$template" && -f "$resolved" ]] || return 0
    tag=$(sed -n 's|.*image: *ghcr.io/vantax-org/meridian-ollama:||p' "$resolved" | head -1)
    [[ -n "$tag" ]] || { warn "Could not read the Ollama model tag — keeping the current Ollama overlay"; return 0; }
    place "$template" "$2/docker-compose.customer.ollama.yml" 0644
    sed "s|{{MODEL_TAG}}|${tag}|g" "$template" > "$resolved.new"
    if cmp -s "$resolved.new" "$resolved"; then rm -f "$resolved.new"; return 0; fi
    mv "$resolved.new" "$resolved"
    docker compose -f "$COMPOSE_FILE" -f "$resolved" up -d --no-deps ollama >/dev/null \
        && info "Ollama settings updated from the new release" \
        || warn "Ollama overlay updated but the container was not recreated — run: docker compose -f $COMPOSE_FILE -f $resolved up -d ollama"
}

# The release's meridian.conf ships with HTTPS commented out. An install that
# has certificates (SSL mode 2 or 3) gets HTTPS and the port 80 redirect back
# after the files are synced; nginx-https.sh is idempotent. Runs outside
# sync_deployment_files so it also runs after update.sh re-executes itself.
reapply_https_nginx() {
    local compose_dir conf
    compose_dir=$(dirname "$COMPOSE_FILE")
    conf="$compose_dir/nginx/meridian.conf"
    [[ -s "$compose_dir/nginx/certs/fullchain.pem" && -f "$conf" ]] || return 0
    [[ -f scripts/nginx-https.sh ]] || { warn "scripts/nginx-https.sh missing - HTTPS not re-applied to $conf"; return 0; }
    bash scripts/nginx-https.sh "$conf" && info "HTTPS kept enabled in nginx" \
        || warn "Could not re-apply HTTPS to $conf"
}

sync_deployment_files() {
    [[ -n "${MERIDIAN_UPDATE_REEXEC:-}" ]] && return 0
    local stage cid compose_dir changed_self=false
    stage=$(mktemp -d "${TMPDIR:-/tmp}/meridian-update.XXXXXX")  # BSD mktemp -d ignores TMPDIR
    cid=$(docker create "ghcr.io/vantax-org/meridian-api:${TARGET_TAG}") \
        || { warn "Could not read deployment files from the new image — keeping current ones"; return 0; }
    if ! docker cp "$cid:/deploy/." "$stage/" 2>/dev/null; then
        docker rm "$cid" >/dev/null
        warn "New image carries no deployment bundle — keeping current deployment files"
        return 0
    fi
    docker rm "$cid" >/dev/null
    compose_dir=$(dirname "$COMPOSE_FILE")
    [[ "$COMPOSE_FILE" == *customer.yml ]] && place "$stage/docker/docker-compose.customer.yml" "$COMPOSE_FILE" 0644
    place "$stage/docker/docker-compose.updater.yml" "$compose_dir/docker-compose.updater.yml" 0644
    [[ -f "$stage/docker/docker-compose.secrets.yml" ]] \
        && place "$stage/docker/docker-compose.secrets.yml" "$compose_dir/docker-compose.secrets.yml" 0644
    place "$stage/docker/Dockerfile.rfc" "$compose_dir/Dockerfile.rfc" 0644
    place "$stage/docker/nginx/meridian.conf" "$compose_dir/nginx/meridian.conf" 0644
    place "$stage/docker/nginx/nginx.conf" "$compose_dir/nginx/nginx.conf" 0644
    mkdir -p "$compose_dir/nginx/local"  # local tuning, never overwritten
    sync_ollama_overlay "$stage" "$compose_dir"
    for f in "$stage"/scripts/*.sh; do
        name=$(basename "$f")
        [[ "$name" == "update.sh" ]] && ! cmp -s "$f" scripts/update.sh && changed_self=true
        place "$f" "scripts/$name" 0755
    done
    rm -rf "$stage"
    info "Deployment files synced from the new release (changed local files kept as *.bak)"
    if [[ "$changed_self" == "true" ]]; then
        info "update.sh changed in this release — continuing with the new version"
        exec env MERIDIAN_UPDATE_REEXEC=1 MERIDIAN_TARGET_VERSION="$TARGET_TAG" \
            bash scripts/update.sh ${ORIGINAL_ARGS[@]+"${ORIGINAL_ARGS[@]}"}
    fi
}

rebuild_rfc_overlay() {
    [[ -f "$RFC_OVERLAY" ]] || return 0
    info "Rebuilding the SAP RFC overlay on the new images..."
    # Build on the release just pulled, not :latest (which a pinned update never moves).
    MERIDIAN_BASE_TAG="$TARGET_TAG" bash scripts/build-rfc-overlay.sh \
        || error "RFC overlay rebuild failed — update aborted before any restart. Running stack is untouched."
}

# One time, on installs that still run MinIO: copy every object into Garage
# (api.services.storage_migration verifies each copy by SHA-256) before the
# stack is switched over. The old MinIO volume is never touched, so the data
# stays recoverable until an operator removes it.
STORAGE_MARKER=".storage-migrated"
migrate_object_storage() {
    [[ -f "$STORAGE_MARKER" ]] && return 0
    local cfg project net old vol apps old_env
    cfg=$(dc config --format json 2>/dev/null | python3 -c \
        'import json,sys; c=json.load(sys.stdin); print(c["name"], c["networks"]["meridian-net"]["name"])' 2>/dev/null) \
        || error "Could not read the compose configuration — update aborted before any restart."
    read -r project net <<<"$cfg"
    old=$(docker ps -aq --filter "label=com.docker.compose.project=${project}" \
        --filter "label=com.docker.compose.service=minio" | head -1)
    if [[ -z "$old" ]]; then
        if docker volume inspect "${project}_minio_data" >/dev/null 2>&1 \
                && ! docker volume inspect "${project}_storage_data" >/dev/null 2>&1; then
            error "MinIO data (volume ${project}_minio_data) found but no MinIO container to copy it from — update aborted, nothing changed."
        fi
        return 0
    fi
    info "Moving object storage from MinIO to Garage (one time; every object is verified)..."
    # Read with the old MinIO's own credentials, so .env may already carry new (16+ char) ones.
    old_env=$(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$old")
    export STORAGE_SOURCE_ACCESS_KEY STORAGE_SOURCE_SECRET_KEY
    STORAGE_SOURCE_ACCESS_KEY=$(sed -n 's/^MINIO_ROOT_USER=//p' <<<"$old_env")
    STORAGE_SOURCE_SECRET_KEY=$(sed -n 's/^MINIO_ROOT_PASSWORD=//p' <<<"$old_env")
    write_status "migrating_storage" "Copying object storage from MinIO to Garage..."
    apps=$(dc ps -q api worker beat)
    [[ -n "$apps" ]] && docker stop $apps >/dev/null
    docker start "$old" >/dev/null
    # The old MinIO answers only as meridian-minio-migrate; "minio" becomes Garage.
    docker network disconnect "$net" "$old" 2>/dev/null || true
    docker network connect --alias meridian-minio-migrate "$net" "$old"
    if dc up -d --wait storage \
            && dc run --rm --no-deps -T -e STORAGE_SOURCE_ACCESS_KEY -e STORAGE_SOURCE_SECRET_KEY \
                --entrypoint python api \
                -m api.services.storage_migration --source-endpoint meridian-minio-migrate:9000; then
        vol=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}' "$old")
        docker rm -f "$old" >/dev/null
        date -u +%FT%TZ > "$STORAGE_MARKER"
        info "Object storage moved to Garage ✓"
        warn "The old MinIO volume ${vol} is kept for rollback. Once Meridian checks out, free it with: docker volume rm ${vol}"
        return 0
    fi
    dc logs --no-log-prefix storage 2>/dev/null | grep '^storage:' | tail -5 >&2 || true
    dc rm -sf storage >/dev/null 2>&1 || true
    docker network disconnect "$net" "$old" 2>/dev/null || true
    docker network connect --alias minio "$net" "$old"
    [[ -n "$apps" ]] && docker start $apps >/dev/null
    set_env MERIDIAN_VERSION "$CURRENT_TAG"  # the stack stays on the release it ran
    set_env MERIDIAN_PREVIOUS_VERSION "$PREVIOUS_BEFORE"
    write_status "failed" "Object storage copy to Garage failed — still running on MinIO."
    error "Copying object storage to Garage failed — update aborted; Meridian keeps running on MinIO and the previous images. Reason in the log lines above."
}

pull_images() {
    # Meridian images first, by name — independent of the (possibly outdated)
    # compose file on this host, which is refreshed from the new image next.
    info "Pulling the images of release ${TARGET_TAG}..."
    # Docker's own root and containerd's content store (used by the containerd image store) can sit on
    # different filesystems; an image pull fills whichever one holds the layers.
    local d free
    for d in "$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || echo /var/lib/docker)" /var/lib/containerd; do
        [[ -d "$d" ]] || continue
        free=$(df -Pk "$d" | awk 'NR==2{print int($4/1048576)}')
        [[ "${free:-0}" -ge 10 ]] \
            || error "Only ${free:-?} GB free on ${d}. Running stack is untouched. Free space (docker image prune -f; docker builder prune -f) and rerun."
    done
    local out
    for img in "${IMAGES[@]}"; do
        if ! out=$(docker pull "${img}:${TARGET_TAG}" 2>&1 >/dev/null); then
            echo "$out" | tail -3 >&2
            if grep -q 'no space left on device' <<<"$out"; then
                error "Pull of ${img} failed: disk full. Running stack is untouched. Free space (docker image prune -f; docker builder prune -f) and rerun."
            fi
            error "Pull of ${img}:${TARGET_TAG} failed. Running stack is untouched. Check network / docker login ghcr.io, and that release ${TARGET_TAG} exists."
        fi
    done
    info "Images pulled successfully"
}

pull_dependencies() {
    # Postgres / Redis as pinned by this release's compose file (object storage is a Meridian image). A
    # failure here never blocks the update: running containers keep their image.
    docker compose -f "$COMPOSE_FILE" pull --ignore-pull-failures db redis >/dev/null 2>&1 \
        || warn "Could not pull db/redis images — the running ones are kept."
    # The Aletheia engine sidecar: best effort, Meridian runs without it (the screens say so).
    docker compose -f "$COMPOSE_FILE" pull --ignore-pull-failures aletheia >/dev/null 2>&1 \
        || warn "Could not pull the Aletheia engine image — Meridian keeps running without it."
}

start_engine() {
    # Never part of the --force-recreate list: no licence token, or no image, must not fail an update.
    dc up -d aletheia >/dev/null 2>&1 || warn "Aletheia engine sidecar not started — Meridian runs without it."
}

# `docker compose up -d` recreates a container whose configuration changed; it does NOT
# start one left merely in the `Created` state, which is what an interrupted update leaves
# behind. Observed on this deployment (2026-10-16): api, worker, beat and frontend came up
# while nginx stayed `Created` through both the roll-forward and the rollback, so the site was
# down even though the API itself was healthy - and verify_health, which polls only the API,
# could not see it. Start anything left behind before judging health.
ensure_started() {
    local stuck
    stuck=$(docker ps -a --filter "status=created" --format "{{.Names}}" \
        | grep -E "^docker-(api|worker|beat|frontend|nginx)-1$" || true)
    if [[ -n "$stuck" ]]; then
        warn "Containers left in 'created' by an earlier attempt, starting them:"
        for c in $stuck; do
            warn "  $c"
            docker start "$c" >/dev/null 2>&1 || true
        done
    fi
}

# `verify_health` talks to the api, so it passed while nginx was stopped and the site was
# unreachable. This checks the entry point end to end, from wherever the script is running:
# the updater container is on the same docker network (alias `nginx`) and the host reaches it
# on loopback. It reports rather than fails on a deployment whose network layout differs.
verify_entrypoint() {
    # An HTTP 200 from the front door is the only conclusive evidence, so it is tried first and
    # decides on its own. Container state is a tiebreaker for the case where HTTP cannot be
    # reached: stopped is a real failure, anything else (unknown, or a docker the caller cannot
    # query) is reported rather than failed - the script must not call an update broken because
    # it could not ask the question.
    local code="" url
    for url in http://nginx/health http://127.0.0.1/health; do
        if command -v curl >/dev/null 2>&1; then
            code=$(curl -s -o /dev/null -w "%{http_code}" --max-time 8 "$url" 2>/dev/null || true)
        elif command -v python3 >/dev/null 2>&1; then
            code=$(python3 - "$url" <<'PYEOF' 2>/dev/null || true
import sys, urllib.request
try:
    with urllib.request.urlopen(sys.argv[1], timeout=8) as r:
        print(r.status)
except Exception:
    print("")
PYEOF
)
        fi
        if [[ "$code" == "200" ]]; then
            info "Entry point reachable at $url (200) ✓"
            return 0
        fi
    done

    # Checked by container state, not `dc ps`: compose reads .env for `ps` and this runs in
    # contexts where it cannot (measured: "open /opt/meridian/docker/.env: permission denied"),
    # which made `dc ps nginx` print nothing and look like a stopped container.
    local state
    state=$(docker inspect --format '{{.State.Status}}' docker-nginx-1 2>/dev/null || true)
    if [[ "$state" == "exited" || "$state" == "dead" || "$state" == "created" ]]; then
        # not error(): that exits before the caller can roll back
        echo -e "${RED}[ERROR]${NC} nginx is $state after the update — the site is unreachable even if the api is healthy"
        return 1
    fi
    warn "Could not confirm the entry point over HTTP (last code: '${code:-none}', nginx state: '${state:-unknown}'). Check it from your network."
    return 0
}

verify_health() {
    ensure_started
    # 120s was too tight. The api runs `alembic upgrade head` before it serves, which on this
    # 8-core box took ~90s on its own, leaving almost no room for the container to be
    # recreated and nginx to come up behind it.
    info "Verifying /health for up to 300s..."
    local timeout=300 interval=5 elapsed=0
    while [[ $elapsed -lt $timeout ]]; do
        if dc exec -T api curl -sf http://localhost:8000/health 2>/dev/null | grep -q '"status":"ok"'; then
            info "API healthy ✓"
            verify_entrypoint || return 1
            return 0
        fi
        sleep "$interval"
        elapsed=$((elapsed + interval))
        printf "."
    done
    echo ""
    return 1
}

rollback() {
    local previous img missing=0
    previous="$(get_env MERIDIAN_PREVIOUS_VERSION)"
    previous="${previous:-latest}"
    info "Rolling back from ${CURRENT_TAG} to the previously-running release (${previous})..."
    for img in "${IMAGES[@]}"; do
        if ! docker image inspect "${img}:rollback" >/dev/null 2>&1; then
            warn "  ${img}:rollback not found — skipping"
            missing=$((missing + 1))
        fi
    done
    if [[ "$missing" -eq "${#IMAGES[@]}" ]]; then
        error "No :rollback tags found — nothing to roll back to."
    fi
    local before after now dump
    before="$(schema_get schema_before)"; after="$(schema_get schema_after)"; dump="$(schema_get dump)"
    now="$(schema_rev)"
    if [[ -z "$before" || -z "$now" ]]; then
        [[ "$WITH_DB" == "true" ]] && error "--with-db needs the pre-update revision and the live one, and one is unknown (before: '${before}', now: '${now}'). Nothing was changed. Use --images-only, or downgrade by hand."
        warn "No schema record for the last update (or the database did not answer): cannot tell whether the schema moved."
    elif [[ "$now" != "$before" ]]; then
        if [[ "$WITH_DB" == "true" ]]; then
            info "Schema is at ${now}, the pre-update revision is ${before}: downgrading the database first (current image)..."
            dc stop worker beat 2>/dev/null || true
            # a downgrade can drop columns: keep a dump of what is there now. backup_database calls error() on failure,
            # so a trap starts worker and beat again on any exit before the images are swapped.
            trap 'dc start worker beat >/dev/null 2>&1 || true' EXIT
            backup_database
            # a one-off container of the pinned (current) image, as the migrate step does: works with a crash-looping api
            if ! dc run --rm --no-deps -T migrate bash -c "cd /app && alembic downgrade ${before}"; then
                warn "alembic downgrade ${before} failed. The images were NOT swapped, the schema may be part way, worker and beat are being started again."
                error "Downgrade failed: nothing swapped. Pre-update backup: ${dump:-unknown}"
            fi
            trap - EXIT
            dc start worker beat >/dev/null 2>&1 || true
        elif [[ "$IMAGES_ONLY" != "true" ]]; then
            print_db_rollback "$before" "$now" "$dump" "$CURRENT_TAG"
            error "The update moved the schema (${before} -> ${now}) and the old image may not know the newer revisions. Nothing was changed. Re-run with --with-db to downgrade first, or --images-only to swap the images alone."
        fi
    fi
    restore_release "$previous"
    # the release rolled back from becomes the previous one, so a second --rollback returns to it
    [[ "$CURRENT_TAG" != "$previous" ]] && set_env MERIDIAN_PREVIOUS_VERSION "$CURRENT_TAG"
    info "Restored MERIDIAN_VERSION=${previous} in ${ENV_FILE}"
    info "Restarting services on rolled-back images..."
    restart_app
    if [[ "$VERIFY" == "true" ]]; then
        if ! verify_health; then
            error "Rollback completed but health check still failing — check: docker compose logs api"
        fi
    fi
    info "Rollback complete."
    if [[ -n "$before" && "$now" != "$before" && "$WITH_DB" != "true" ]]; then
        print_db_rollback "$before" "$now" "$dump" "$CURRENT_TAG" swapped
    elif [[ "$WITH_DB" == "true" && -n "$before" && -n "$dump" ]]; then
        info "Schema downgraded to ${before}. If anything looks wrong, the pre-update backup restores everything:"
        info "  $(restore_command "$dump")"
    fi
    exit 0
}

# ─── Emergency rollback during a failed roll-forward ────────────────────────
# Reached only when an update has already gone wrong. Restores the :rollback
# snapshot, recreates services, and always exits non-zero.
# What a person needs to restore the database by hand after a failed update: no secrets, only
# the tags, the dump and the command. Kept until the next successful update removes it.
UPDATE_STATE_FILE="backups/update-state"
restore_command() {  # restore_command [dump path]; the dump of this update by default
    echo "docker compose -f $(pwd)/$COMPOSE_FILE exec -T db pg_restore -U meridian -d meridian --clean --if-exists < ${1:-$(pwd)/$PRE_UPDATE_DUMP}"
}

# The schema across an update, kept beside the update state: the alembic revision before and after, the tags and the
# pre-update dump. It outlives a successful update (update-state does not) because --rollback reads it.
SCHEMA_STATE_FILE="backups/schema-state"
schema_rev() {  # the live alembic revision, read from the database itself so any image can answer; empty if unknown
    dc exec -T db psql -U meridian -d meridian -Atc "SELECT version_num FROM alembic_version" 2>/dev/null \
        | head -1 | tr -d '[:space:]' || true
}
schema_get() { sed -n "s/^${1}=//p" "$SCHEMA_STATE_FILE" 2>/dev/null | tail -1 || true; }
write_schema_state() {  # write_schema_state <revision after, empty while unknown>
    mkdir -p backups
    {
        echo "from_tag=${CURRENT_TAG:-}"
        echo "to_tag=${TARGET_TAG:-}"
        echo "schema_before=${PRE_REV:-}"
        echo "schema_after=${1:-}"
        echo "dump=$(pwd)/${PRE_UPDATE_DUMP}"
    } > "$SCHEMA_STATE_FILE"
}
# print_db_rollback <revision before> <revision now> <dump> <tag to run the downgrade on>: the commands, in order.
print_db_rollback() {  # ... [swapped]: with a fifth argument the images are already swapped, never say to swap again
    warn "The database is not rolled back by swapping images. The schema moved from revision ${1:-unknown} to ${2:-unknown}."
    warn "To put the database back, in this order:"
    warn "  1. docker compose -f $(pwd)/$COMPOSE_FILE stop worker beat"
    warn "  2. Downgrade the schema with an image that ships revision ${2:-the newer one} (the new one, not the old):"
    warn "       MERIDIAN_VERSION=${4:-<release the update installed>} docker compose -f $(pwd)/$COMPOSE_FILE run --rm --no-deps -T migrate bash -c \"cd /app && alembic downgrade ${1:-<revision before>}\""
    warn "     or, if the update's backup is the better start (the migration also moved data):"
    warn "       $(restore_command "$3")"
    if [[ -n "${5:-}" ]]; then
        warn "  3. docker compose -f $(pwd)/$COMPOSE_FILE start worker beat"
    else
        warn "  3. Swap the images back (sudo bash scripts/update.sh --rollback --images-only) and start: docker compose -f $(pwd)/$COMPOSE_FILE start api worker beat"
    fi
}
write_update_state() {
    mkdir -p backups
    {
        echo "when=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
        echo "from_tag=${CURRENT_TAG:-}"
        echo "to_tag=${TARGET_TAG:-}"
        echo "backup=$(pwd)/${PRE_UPDATE_DUMP}"
        echo "failed_step=$1"
        echo "restore_cmd=$(restore_command)"
    } > "$UPDATE_STATE_FILE"
}

auto_rollback() {
    warn "$1 Auto-rolling back to previous images (${CURRENT_TAG})..."
    if [[ -n "${PRE_UPDATE_DUMP:-}" ]]; then write_update_state "$1"; write_schema_state "$(schema_rev)" || warn "could not record schema state"; fi
    restore_release "$CURRENT_TAG"
    set_env MERIDIAN_PREVIOUS_VERSION "$PREVIOUS_BEFORE"
    restart_app
    if ! verify_health; then
        write_status "failed" "Rollback also failed /health after: $1"
        error "Rollback also failed /health. Manual intervention required. Logs: docker compose logs api"
    fi
    write_status "rolled_back" "Update rolled back to previous images after: $1"
    if [[ -n "${PRE_UPDATE_DUMP:-}" ]]; then
        warn "The database was not rolled back. If the migration got part way, or the old release misbehaves"
        warn "on the newer schema, restore the pre-update backup by hand:"
        warn "  1. docker compose -f $(pwd)/$COMPOSE_FILE stop api worker beat"
        warn "  2. $(restore_command)"
        warn "  3. docker compose -f $(pwd)/$COMPOSE_FILE start api worker beat"
        warn "Tags, backup file, failed step and the command are recorded in $(pwd)/$UPDATE_STATE_FILE"
        # the images are swapped already; the block is only for a schema that really moved
        if [[ -n "${PRE_REV:-}" && "$(schema_get schema_after)" != "$PRE_REV" ]]; then
            print_db_rollback "${PRE_REV:-}" "$(schema_get schema_after)" "$(pwd)/${PRE_UPDATE_DUMP}" "${TARGET_TAG:-}" swapped
        fi
        rm -f "$SCHEMA_STATE_FILE"  # the update did not stand: a later --rollback must not act on this record
    fi
    error "Update rolled back. Running on previous images. Check 'docker compose logs api' for why the new version failed."
}

# Wait for the freshly-recreated api container to accept `exec` (up to ~30s),
# so the migration step below doesn't trip a false rollback on a slow start.
wait_for_api_container() {
    local tries=0
    while [[ $tries -lt 15 ]]; do
        if dc exec -T api true >/dev/null 2>&1; then return 0; fi
        sleep 2
        tries=$((tries + 1))
    done
    return 1
}

if [[ "$ACTION" == "rollback" ]]; then
    rollback
fi

info "Updating Meridian..."

write_status "pulling" "Resolving the release and pulling its images..."
# An update recreates the worker, which kills whatever it is running. That is fine for an idle
# deployment and disastrous for a 15-hour analysis: it happened three times - twice to a
# material_master baseline that had already finished its extraction, once while DDIC conformance
# was mid-flight - and each time the run was lost with its version left at 'running'. The
# checkpoint saves the extraction, but hours of work still go.
#
# Refuse to deploy over a live run unless somebody explicitly insists.
assert_no_active_run() {
    if [[ "${FORCE:-false}" == "true" || "${MERIDIAN_UPDATE_FORCE:-0}" == "1" ]]; then
        warn "--force: updating without checking the worker; any task it is running will be killed"
        return 0
    fi
    # The worker's own task list is authoritative: a run can only make progress on a worker, so
    # no active task means no run is progressing, whatever the database says. A run killed by a
    # deploy or the OOM killer leaves its version at 'running' forever, and refusing on that row
    # alone would block every future update (it did, immediately: the first update after this
    # guard was added was refused by a version from a run that had died an hour earlier).
    #
    # ANY active task refuses (extraction, sync, cleaning, analysis, migration, comparison,
    # reconciliation, write-back...): recreating the worker kills it. Only forced_update_check is
    # ignored, since it is the task that asked the updater sidecar to run this script.
    # No answer fails closed: a worker too busy (or too broken) to reply may still be mid-run.
    # Uses only the celery CLI, so it works against the old image that is still running.
    local out names
    if ! out="$(dc exec -T worker celery -A workers.celery_app inspect active --json --timeout 10 2>/dev/null)" \
        || [[ "$out" != *"{"* ]]; then
        error "Refusing to update: the worker did not answer 'celery inspect active', so a run may be in progress.
        Check the worker (docker compose logs worker), or re-run with --force to update anyway."
    fi
    names="$(grep -oE '"name": *"[^"]+"' <<<"$out" | sed -E 's/.*"([^"]+)"$/\1/' \
        | grep -vx forced_update_check | sort -u | paste -sd, - || true)"
    if [[ -n "$names" ]]; then
        error "Refusing to update: the worker is executing ${names}.
        Recreating it would kill that work. Wait for it to finish, or re-run with --force to override."
    fi
    # Queued tasks refuse too: they are somebody's work and would start on the new code mid-update.
    # Count every queue the worker consumes, not only the default one. WORKER_QUEUES is reused by
    # drain_worker below.
    local q n queued=0
    WORKER_QUEUES="$(dc exec -T worker celery -A workers.celery_app inspect active_queues --json --timeout 10 2>/dev/null \
        | python3 -c 'import json, sys
s = sys.stdin.read()
d = json.loads(s[s.find("{"):]) if "{" in s else {}
print(" ".join(sorted({q["name"] for qs in d.values() for q in qs or [] if isinstance(q, dict) and q.get("name")})))' \
        2>/dev/null || true)"
    WORKER_QUEUES="${WORKER_QUEUES:-celery}"
    for q in $WORKER_QUEUES; do
        n="$(dc exec -T redis redis-cli LLEN "$q" 2>/dev/null || echo 0)"
        n="${n//[^0-9]/}"
        queued=$((queued + ${n:-0}))
    done
    if [[ "$queued" -gt 0 ]]; then
        error "Refusing to update: $queued task(s) are queued for the worker (queues: ${WORKER_QUEUES}).
        They would start mid-update on the new code. Wait for the queue to drain, or re-run with --force to override."
    fi
    local stale
    stale="$(dc exec -T db psql -U meridian -d meridian -t -A -c \
        "SELECT count(*) FROM analysis_versions WHERE status IN ('running','pending','queued')" 2>/dev/null || echo 0)"
    stale="${stale//[^0-9]/}"
    if [[ -n "$stale" && "$stale" -gt 0 ]]; then
        warn "$stale analysis row(s) still say running, but no task is executing them."
        warn "That is a stale status from a run that died; the update will proceed."
    fi
    info "The worker is idle — safe to update."
}

# The check above runs minutes before the restart (pulls, file sync, RFC build), and a task that
# starts in that window would be killed. So stop taking new work first: cancel the worker's
# consumers and stop beat, then check again. Anything that started meanwhile refuses the update and
# the worker goes back to consuming (also on any later error, through the EXIT trap). The migration
# step below stops the worker and beat for good.
WORKER_QUEUES="${WORKER_QUEUES:-celery}"
DRAINED=0
undrain() {
    [[ "$DRAINED" == "1" ]] || return 0
    DRAINED=0
    local q
    for q in $WORKER_QUEUES; do
        dc exec -T worker celery -A workers.celery_app control add_consumer "$q" >/dev/null 2>&1 || true
    done
    dc start beat >/dev/null 2>&1 || true
    warn "The worker is consuming again and beat is running; the update did not go ahead."
}
drain_worker() {
    if [[ "${FORCE:-false}" == "true" || "${MERIDIAN_UPDATE_FORCE:-0}" == "1" ]]; then return 0; fi
    info "Pausing the worker's queues (${WORKER_QUEUES}) and beat for the final busy check..."
    local q out names
    DRAINED=1
    trap undrain EXIT
    for q in $WORKER_QUEUES; do
        dc exec -T worker celery -A workers.celery_app control cancel_consumer "$q" >/dev/null 2>&1 || true
    done
    dc stop beat >/dev/null 2>&1 || true
    if ! out="$(dc exec -T worker celery -A workers.celery_app inspect active --json --timeout 10 2>/dev/null)" \
        || [[ "$out" != *"{"* ]]; then
        undrain
        error "Refusing to update: the worker did not answer the final 'celery inspect active'. Re-run, or use --force."
    fi
    names="$(grep -oE '"name": *"[^"]+"' <<<"$out" | sed -E 's/.*"([^"]+)"$/\1/' \
        | grep -vx forced_update_check | sort -u | paste -sd, - || true)"
    if [[ -n "$names" ]]; then
        undrain
        error "Refusing to update: ${names} started on the worker after the first check.
        Wait for it to finish and re-run, or re-run with --force to override."
    fi
    info "The worker is paused and idle."
}

assert_no_active_run

resolve_target
if [[ -z "${MERIDIAN_UPDATE_REEXEC:-}" ]]; then
    snapshot_rollback_tags
fi
pull_images
sync_deployment_files
reapply_https_nginx
# The release compose file no longer pins public resolvers; keep MERIDIAN_DNS_1/2 from .env in force.
if [[ -f scripts/dns-overlay.sh ]]; then
    bash scripts/dns-overlay.sh "$(dirname "$COMPOSE_FILE")" >/dev/null \
        || warn "Could not write the container DNS overlay from MERIDIAN_DNS_1/2"
fi
pull_dependencies
rebuild_rfc_overlay

drain_worker

write_status "backing_up" "Backing up the database..."
backup_database
PRE_REV="$(schema_rev)"
write_schema_state ""
# pinned before the storage copy: it runs the new release's api image (api.services.storage_migration)
pin_release
migrate_object_storage

# Migrate once, before anything new starts, so new code never runs on the old schema. The worker
# and beat are stopped so nothing writes through the old code meanwhile. `dc run` starts a one-off
# container from the api image pinned above, so the new release's migrations are the ones that run
# (`dc exec` would run them in the old container and skip them). The new api's entrypoint runs
# `alembic upgrade head` again on start; at head that is a no-op.
info "Stopping the worker and beat for the migration..."
dc stop worker beat 2>/dev/null || true
DRAINED=0
info "Running database migrations on the new image..."
write_status "migrating" "Running database migrations..."
if ! dc run --rm --no-deps -T migrate bash -c "cd /app && alembic upgrade head"; then
    auto_rollback "Migration failed on the new image."
fi

info "Restarting services on the new images..."
write_status "restarting" "Restarting services on the new images..."
restart_app
start_engine
if ! wait_for_api_container; then
    auto_rollback "New api container never became reachable."
fi

if [[ "$VERIFY" == "true" ]]; then
    write_status "verifying" "Verifying /health..."
    if ! verify_health; then
        auto_rollback "/health never turned green after 300s."
    fi
fi

VERSION=$(dc exec -T api curl -sf http://localhost:8000/health 2>/dev/null | python3 -c "
import sys, json
try:
    d = json.load(sys.stdin)
    print(d.get('version', 'unknown'))
except Exception:
    print('unknown')
" 2>/dev/null || echo "unknown")

echo ""
rm -f "$UPDATE_STATE_FILE"
write_schema_state "$(schema_rev)" || warn "could not record schema state"
write_status "done" "Update complete. Running version: $VERSION (release ${TARGET_TAG})"
info "Update complete. Running version: $VERSION (release ${TARGET_TAG}, pinned in ${ENV_FILE})"
info "To revert: sudo bash scripts/update.sh --rollback  (schema ${PRE_REV:-unknown} -> $(schema_get schema_after); add --with-db to downgrade it too)"

if [[ "$INCLUDE_UPDATER" == "true" ]]; then
    # Deliberately last, and only reached after verify_health has already
    # passed above — i.e. the new stack is known-healthy — before we touch
    # the updater sidecar's own image. Never add `updater` to the IMAGES
    # array or any --force-recreate list above this line: recreating it
    # mid-script would kill the very process running this update.
    if [[ -z "$UPDATER_OVERLAY" ]]; then
        warn "--include-updater requested but ${UPDATER_OVERLAY:-docker/docker-compose.updater.yml} was not found — skipping."
    else
        info "Pulling and recreating the updater sidecar (--include-updater)..."
        docker compose -f "$COMPOSE_FILE" -f "$UPDATER_OVERLAY" pull updater \
            && docker compose -f "$COMPOSE_FILE" -f "$UPDATER_OVERLAY" up -d --force-recreate updater
    fi
fi
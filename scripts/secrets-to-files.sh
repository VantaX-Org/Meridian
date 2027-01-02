#!/usr/bin/env bash
# Moves the keys and connection URLs out of an install's .env into one file each under <compose dir>/secrets/,
# read by the containers through docker-compose.secrets.yml (NAME_FILE, api/secret_files.py).
#   sudo bash scripts/secrets-to-files.sh <compose dir>      e.g. /opt/meridian/docker
# Then recreate the stack: sudo bash scripts/update.sh (it adds the overlay whenever secrets/ exists).
# Idempotent: a value already moved is left alone. Each file is owner root, group 10001 (the containers'
# non-root user), mode 0440; the folder is 0750. Back up secrets/ with .env: without it the stored SAP
# credentials and session secrets cannot be opened.
set -euo pipefail

dir="${1:?usage: secrets-to-files.sh <compose dir>}"
env_file="$dir/.env"
[[ -f "$env_file" ]] || { echo "secrets-to-files: $env_file not found" >&2; exit 1; }
[[ "$(id -u)" == "0" ]] || { echo "secrets-to-files: run as root (the files are owned by root)" >&2; exit 1; }

names=(CREDENTIAL_MASTER_KEY MERIDIAN_DATA_KEY DATABASE_URL DATABASE_URL_SYNC DATABASE_URL_MIGRATE
       MERIDIAN_APP_PASSWORD REDIS_URL)
mkdir -p "$dir/secrets"
chown root:10001 "$dir/secrets"
chmod 0750 "$dir/secrets"

val() { sed -n "s/^$1=//p" "$env_file" | tail -1 | sed -e 's/^["'\'']//' -e 's/["'\'']$//'; }
for name in "${names[@]}"; do
    file="$dir/secrets/$(tr '[:upper:]' '[:lower:]' <<<"$name")"
    value="$(val "$name")"
    if [[ -z "$value" ]]; then
        [[ -s "$file" ]] || echo "secrets-to-files: $name is not in .env and has no file yet; skipped"
        continue
    fi
    (umask 077 && printf '%s\n' "$value" > "$file.tmp")
    chown root:10001 "$file.tmp"
    chmod 0440 "$file.tmp"
    mv -f "$file.tmp" "$file"
    # the install's top-level .env too: meridian-deploy.sh copies it over the compose directory's .env
    for f in "$env_file" "$dir/../.env"; do
        [[ -f "$f" ]] || continue
        tmp="${f}.tmp.$$"
        grep -v "^${name}=" "$f" > "$tmp" || true
        cat "$tmp" > "$f"
        rm -f "$tmp"
    done
    echo "secrets-to-files: $name moved to $file"
done

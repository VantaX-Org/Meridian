#!/usr/bin/env bash
# Adds the secrets this release needs to an install's .env and never changes a value already set.
#   bash scripts/ensure-secrets.sh <path to .env>
# meridian-deploy.sh runs it on every install and update.sh at the start of every update, before any compose
# command reads the new compose file (that file refuses to start Redis without REDIS_PASSWORD).
#   MERIDIAN_DATA_KEY       seals the stored session secrets, SSO client secret and LLM key (api/services/crypto.py)
#   CREDENTIAL_MASTER_KEY   seals SAP credentials; generated only when absent (no credential can be sealed yet)
#   REDIS_PASSWORD          Redis requires it; a REDIS_URL still on the bundled Redis without a password gets it
# A key supplied as a file (NAME_FILE, or secrets/<name> beside the .env: secrets-to-files.sh) counts as set. Each generated value is logged by name only.
set -euo pipefail

env_file="${1:?usage: ensure-secrets.sh <path to .env>}"
[[ -f "$env_file" ]] || { echo "ensure-secrets: $env_file not found" >&2; exit 1; }

val() { sed -n "s/^$1=//p" "$env_file" | tail -1 | sed -e 's/^["'\'']//' -e 's/["'\'']$//'; }
secret_file() { echo "$(dirname "$env_file")/secrets/$(tr '[:upper:]' '[:lower:]' <<<"$1")"; }
has() { [[ -n "$(val "$1")" || -n "$(val "${1}_FILE")" || -s "$(secret_file "$1")" ]]; }
put() {  # put <key> <value>: replace the key's line or add it, keeping every other line, the owner and the mode
    local tmp="${env_file}.tmp.$$"
    grep -v "^$1=" "$env_file" > "$tmp" || true
    printf '%s=%s\n' "$1" "$2" >> "$tmp"
    cat "$tmp" > "$env_file"
    rm -f "$tmp"
}
rand() { openssl rand -hex "$1"; }

if ! has MERIDIAN_DATA_KEY; then
    put MERIDIAN_DATA_KEY "$(rand 32)"
    echo "ensure-secrets: generated MERIDIAN_DATA_KEY. Keep a copy with your backups: it opens the stored session and SSO secrets."
fi
if ! has CREDENTIAL_MASTER_KEY; then
    put CREDENTIAL_MASTER_KEY "$(rand 32)"
    echo "ensure-secrets: generated CREDENTIAL_MASTER_KEY. Keep a copy with your backups: it opens the stored SAP credentials."
fi
if [[ -z "$(val REDIS_PASSWORD)" ]]; then
    put REDIS_PASSWORD "$(rand 24)"
    echo "ensure-secrets: generated REDIS_PASSWORD."
fi

# Every client reaches the bundled Redis through REDIS_URL, so it must carry the password. Only the bundled
# Redis without credentials is rewritten; an external Redis or a URL with credentials is left as it is.
pw="$(val REDIS_PASSWORD)"
url="$(val REDIS_URL)"
if [[ -n "$(val REDIS_URL_FILE)" || -s "$(secret_file REDIS_URL)" ]]; then
    echo "ensure-secrets: REDIS_URL comes from REDIS_URL_FILE; make sure it reads redis://:<REDIS_PASSWORD>@redis:6379/0"
elif [[ -z "$url" ]]; then
    put REDIS_URL "redis://:${pw}@redis:6379/0"
    echo "ensure-secrets: REDIS_URL set to the bundled Redis with its password."
elif [[ "$url" =~ ^redis://redis(:6379)?(/[0-9]+)?$ ]]; then
    db="${BASH_REMATCH[2]:-/0}"
    put REDIS_URL "redis://:${pw}@redis:6379${db}"
    echo "ensure-secrets: REDIS_URL now carries the Redis password."
fi

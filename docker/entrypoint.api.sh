#!/bin/bash
# The api image's entrypoint.
#   entrypoint.sh migrate   run the database migrations and exit (the compose `migrate` service, the Helm
#                           init container and update.sh use this; it is the only place that needs
#                           DATABASE_URL_MIGRATE, the owner role's URL)
#   entrypoint.sh           serve the API. Migrations run first only when this container was given
#                           DATABASE_URL_MIGRATE (or DATABASE_URL_MIGRATE_FILE): an older compose file or a
#                           hand-made deployment keeps working, while the shipped compose file gives the api
#                           no owner URL at all.
# Secrets may arrive as NAME_FILE (Docker or Kubernetes secrets); api/secret_files.py reads them inside Python.
set -e

migrate() {
    echo "Waiting for the database..."
    until pg_isready -h "${DB_HOST:-db}" -U meridian -q; do
        echo "Database is unavailable - sleeping"
        sleep 2
    done
    echo "Running database migrations..."
    if ! alembic upgrade head; then
        # After a rollback the database is at a newer revision than this image ships, and alembic cannot
        # locate it. Serve on the newer schema. Any other failure (a real migration error) stays fatal.
        python - <<'PY' || exit 1
import os, sys
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from api.secret_files import load_secret_files
load_secret_files()
url = os.getenv("DATABASE_URL_MIGRATE") or os.getenv("DATABASE_URL_SYNC") or os.getenv("DATABASE_URL", "")
with create_engine(url.replace("postgresql+asyncpg://", "postgresql://")).connect() as c:
    rev = c.execute(text("select version_num from alembic_version")).scalar()
known = {r.revision for r in ScriptDirectory.from_config(Config("alembic.ini")).walk_revisions()}
if rev is None or rev in known:  # an empty table is a failed first install, not a rollback
    sys.exit(1)
print(f"Database revision {rev} is newer than this image; skipping migrations (rollback).")
PY
    fi
    echo "Migrations complete."
}

if [[ "${1:-}" == "migrate" ]]; then
    migrate
    exit 0
fi

if [[ -n "${DATABASE_URL_MIGRATE:-}${DATABASE_URL_MIGRATE_FILE:-}" ]]; then
    migrate
else
    echo "No DATABASE_URL_MIGRATE here: migrations are run by the migrate service."
fi

echo "Starting API server..."
# Several processes: a slow request or blocking work (an export, a large page) holds one, not the whole API.
exec uvicorn api.main:app --host 0.0.0.0 --port 8000 --workers "${API_WORKERS:-3}"

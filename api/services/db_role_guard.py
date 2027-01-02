"""Refuse to start when the database role would switch row-level security off.

Postgres skips every RLS policy, FORCE included, for a superuser or a role with BYPASSRLS. The API and the
workers must connect as ``meridian_app`` (NOSUPERUSER NOBYPASSRLS, migration 040); connected as the owner
(``meridian``) or ``postgres`` they would serve every tenant's rows to every tenant without a single error.

``check_urls`` runs at API startup (api/main.py lifespan: the async DATABASE_URL and DATABASE_URL_SYNC) and at
worker and beat startup (workers/celery_app.py, ``worker_init`` / ``beat_init``), each time on a throwaway NullPool
engine. Outside MERIDIAN_ENV=development/test such a role stops the process with a message naming the
fix. ``MERIDIAN_ALLOW_RLS_BYPASS_ROLE=1`` lets it start anyway for a documented emergency, logged as an error at
every start.
"""
from __future__ import annotations

import logging
import os
from typing import Any

from sqlalchemy import text

logger = logging.getLogger("meridian.db_role_guard")

OVERRIDE_ENV = "MERIDIAN_ALLOW_RLS_BYPASS_ROLE"
SAFE_ENVS = frozenset({"development", "test"})
ROLE_SQL = "SELECT current_user, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"


class UnsafeDatabaseRole(RuntimeError):
    pass


def check_role(conn: Any, env: str, process: str) -> bool:
    """True when the role keeps RLS on. Raises UnsafeDatabaseRole when it does not, unless ``env`` is a
    development/test env (warning) or the override is set (error log). ``conn`` is a SQLAlchemy connection."""
    row = conn.execute(text(ROLE_SQL)).one()
    role, superuser, bypass = str(row[0]), bool(row[1]), bool(row[2])
    if not (superuser or bypass):
        return True
    what = "a superuser" if superuser else "a BYPASSRLS role"
    msg = (f"{process}: the database role '{role}' is {what}, so row-level security is OFF and tenants are not "
           f"isolated. Connect as meridian_app (DATABASE_URL / DATABASE_URL_SYNC in .env; migration 040 creates it).")
    if env in SAFE_ENVS:
        logger.warning(f"{msg} Allowed because MERIDIAN_ENV={env}.")
        return False
    if os.getenv(OVERRIDE_ENV, "").strip().lower() in ("1", "true", "yes"):
        logger.error(f"{msg} STARTING ANYWAY because {OVERRIDE_ENV} is set: emergency use only, remove it now.")
        return False
    raise UnsafeDatabaseRole(f"{msg} Refusing to start. (Emergency override: {OVERRIDE_ENV}=1.)")


def sync_url(url: str) -> str:
    return url.replace("postgresql+asyncpg://", "postgresql://", 1)


def check_urls(urls: list[str], env: str, process: str) -> bool:
    """``check_role`` for every distinct database URL the process uses (the async DATABASE_URL and the sync
    DATABASE_URL_SYNC), each on a throwaway NullPool engine that is disposed at once. Never touches a shared
    engine: in the Celery main process a pooled connection would be inherited by every forked child."""
    from sqlalchemy import create_engine
    from sqlalchemy.pool import NullPool

    from db.tls import sync_connect_args

    ok = True
    for url in dict.fromkeys(sync_url(u) for u in urls if u):
        eng = create_engine(url, poolclass=NullPool, connect_args=sync_connect_args())
        try:
            with eng.connect() as conn:
                ok = check_role(conn, env, process) and ok
        finally:
            eng.dispose()
    return ok


def env_urls() -> list[str]:
    """The URLs the workers connect with (workers/db.py reads DATABASE_URL_SYNC, else DATABASE_URL)."""
    return [os.getenv("DATABASE_URL", ""), os.getenv("DATABASE_URL_SYNC", "")]

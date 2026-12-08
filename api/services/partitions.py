"""Opt-in LIST partitioning of finding_records by version_id, so purging a run drops one partition.

finding_records holds up to 100,000 failing keys per rule per run; a purge used to delete millions of its rows in one
transaction. Once partitioned, each analysis version gets its own partition and purge drops it.

Rollout is opt-in and online: ``python -m api.services.partitions`` (as the table owner, the migration role) builds
``finding_records_p`` beside the live table, keeps it in step with a trigger, copies the old rows in keyset batches
(one commit each), then swaps the names under a short ACCESS EXCLUSIVE lock. The old table stays as
``finding_records_old`` until an operator drops it. Until the script runs, nothing changes: ``is_partitioned`` is
false, ``ensure_partition`` and ``drop_partition`` do nothing, and purge deletes in batches as before.

The app role does not own the table, so partition create and drop go through two SECURITY DEFINER functions. The drop
function refuses a partition holding any row of another tenant."""
from __future__ import annotations

import argparse
import logging
import os
from typing import Optional

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

COLUMNS = "tenant_id, version_id, check_id, module, grain, record_key, field_values, context"

FUNCTIONS_SQL = r"""
CREATE OR REPLACE FUNCTION meridian_finding_partition(v uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public SET lock_timeout = '5s' AS $$
DECLARE name text := 'finding_records_v_' || replace(v::text, '-', '');
BEGIN
  IF to_regclass(name) IS NOT NULL THEN RETURN; END IF;
  EXECUTE format('CREATE TABLE %I (LIKE finding_records INCLUDING DEFAULTS)', name);
  EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', name);
  EXECUTE format('ALTER TABLE finding_records ATTACH PARTITION %I FOR VALUES IN (%L)', name, v);
END $$;

CREATE OR REPLACE FUNCTION meridian_drop_finding_partition(v uuid) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public SET lock_timeout = '5s' AS $$
DECLARE name text := 'finding_records_v_' || replace(v::text, '-', ''); n bigint; other bigint;
BEGIN
  IF to_regclass(name) IS NULL THEN RETURN NULL; END IF;
  EXECUTE format('SELECT count(*) FILTER (WHERE tenant_id <> current_setting(''app.tenant_id'')::uuid), count(*) '
                 'FROM %I', name) INTO other, n;
  IF other > 0 THEN RAISE EXCEPTION 'partition % holds rows of another tenant', name; END IF;
  EXECUTE format('DROP TABLE %I', name);
  RETURN n;
END $$;
REVOKE ALL ON FUNCTION meridian_finding_partition(uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION meridian_drop_finding_partition(uuid) FROM PUBLIC;
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'meridian_app') THEN
    GRANT EXECUTE ON FUNCTION meridian_finding_partition(uuid) TO meridian_app;
    GRANT EXECUTE ON FUNCTION meridian_drop_finding_partition(uuid) TO meridian_app;
  END IF;
END $$;
"""

IS_PARTITIONED_SQL = "SELECT relkind = 'p' FROM pg_class WHERE oid = to_regclass('finding_records')"


def is_partitioned(session: Session) -> bool:
    return bool(session.execute(text(IS_PARTITIONED_SQL)).scalar())


def ensure_partition(session: Session, version_id: str) -> None:
    """Give the version its own partition. On failure (lock timeout) rows land in the default partition."""
    if not is_partitioned(session):
        return
    try:
        with session.begin_nested():
            session.execute(text("SELECT meridian_finding_partition(CAST(:v AS uuid))"), {"v": str(version_id)})
    except Exception:
        logger.warning("finding_records partition for %s not created; default partition used", version_id,
                       exc_info=True)


def drop_partition(session: Session, version_id: str) -> Optional[int]:
    """Drop the version's partition; returns rows removed, or None when there is none to drop (caller deletes)."""
    if not is_partitioned(session):
        return None
    try:
        with session.begin_nested():
            return session.execute(text("SELECT meridian_drop_finding_partition(CAST(:v AS uuid))"),
                                   {"v": str(version_id)}).scalar()
    except Exception:
        logger.warning("finding_records partition for %s not dropped; deleting rows", version_id, exc_info=True)
        return None


def _build(conn) -> None:
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS finding_records_p (
            tenant_id uuid NOT NULL REFERENCES tenants(id),
            version_id uuid NOT NULL REFERENCES analysis_versions(id) ON DELETE CASCADE,
            check_id text NOT NULL, module text NOT NULL, grain text, record_key text NOT NULL,
            field_values jsonb, context jsonb,
            CONSTRAINT pk_finding_records_p PRIMARY KEY (version_id, check_id, record_key)
        ) PARTITION BY LIST (version_id);
        CREATE INDEX IF NOT EXISTS ix_finding_records_p_tenant_record ON finding_records_p (tenant_id, record_key);
        CREATE TABLE IF NOT EXISTS finding_records_default PARTITION OF finding_records_p DEFAULT;
        ALTER TABLE finding_records_p ENABLE ROW LEVEL SECURITY;
        ALTER TABLE finding_records_p FORCE ROW LEVEL SECURITY;
        DROP POLICY IF EXISTS finding_records_p_rls ON finding_records_p;
        CREATE POLICY finding_records_p_rls ON finding_records_p
            USING (tenant_id = current_setting('app.tenant_id')::uuid);
        ALTER TABLE finding_records_default ENABLE ROW LEVEL SECURITY;
    """))
    # one partition per version before the trigger starts filling the default partition
    # (a rerun skips versions whose rows already sit in the default partition; they stay there)
    for (vid,) in conn.execute(text("SELECT id FROM analysis_versions av WHERE NOT EXISTS "
                                    "(SELECT 1 FROM finding_records_default d WHERE d.version_id = av.id)")).all():
        name = "finding_records_v_" + str(vid).replace("-", "")
        conn.execute(text(f"CREATE TABLE IF NOT EXISTS {name} PARTITION OF finding_records_p FOR VALUES IN ('{vid}')"))
        conn.execute(text(f"ALTER TABLE {name} ENABLE ROW LEVEL SECURITY"))
    conn.execute(text(f"""
        CREATE OR REPLACE FUNCTION meridian_finding_records_sync() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP IN ('UPDATE', 'DELETE') THEN
            DELETE FROM finding_records_p
             WHERE version_id = OLD.version_id AND check_id = OLD.check_id AND record_key = OLD.record_key;
          END IF;
          IF TG_OP IN ('INSERT', 'UPDATE') THEN
            INSERT INTO finding_records_p ({COLUMNS}) VALUES (NEW.tenant_id, NEW.version_id, NEW.check_id,
              NEW.module, NEW.grain, NEW.record_key, NEW.field_values, NEW.context)
            ON CONFLICT (version_id, check_id, record_key) DO UPDATE SET field_values = EXCLUDED.field_values,
              context = EXCLUDED.context, module = EXCLUDED.module, grain = EXCLUDED.grain;
          END IF;
          RETURN NULL;
        END $$;
        DROP TRIGGER IF EXISTS finding_records_sync ON finding_records;
        CREATE TRIGGER finding_records_sync AFTER INSERT OR UPDATE OR DELETE ON finding_records
            FOR EACH ROW EXECUTE FUNCTION meridian_finding_records_sync();
    """))


def migrate(engine: Engine, batch: int = 50_000, force: bool = False) -> int:
    """Partition finding_records online. Run as the table owner. Returns rows copied. Safe to rerun after a crash."""
    with engine.begin() as conn:
        if conn.execute(text(IS_PARTITIONED_SQL)).scalar():
            logger.info("finding_records already partitioned")
            return 0
        if not force and conn.execute(text(
                "SELECT 1 FROM analysis_versions WHERE status IN ('queued', 'running') LIMIT 1")).first():
            raise RuntimeError("an analysis run is active; wait for it or pass --force")
        _build(conn)
    cursor: tuple = ("00000000-0000-0000-0000-000000000000", "", "")
    copied = 0
    while True:
        with engine.begin() as conn:
            # SHARE blocks writers for one batch, so a row deleted mid-copy is never copied back in after its trigger
            conn.execute(text("SET LOCAL lock_timeout = '30s'"))
            conn.execute(text("LOCK TABLE finding_records IN SHARE MODE"))
            last = conn.execute(text(f"""
                WITH b AS (SELECT {COLUMNS} FROM finding_records
                           WHERE (version_id, check_id, record_key) > (CAST(:v AS uuid), :c, :k)
                           ORDER BY version_id, check_id, record_key LIMIT :n),
                     ins AS (INSERT INTO finding_records_p ({COLUMNS}) SELECT * FROM b
                             ON CONFLICT (version_id, check_id, record_key) DO NOTHING)
                SELECT (SELECT count(*) FROM b), version_id::text, check_id, record_key FROM b
                ORDER BY version_id DESC, check_id DESC, record_key DESC LIMIT 1"""),
                {"v": cursor[0], "c": cursor[1], "k": cursor[2], "n": batch}).first()
        if last is None:
            break
        copied += int(last[0])
        cursor = (last[1], last[2], last[3])
        logger.info("finding_records copy: %d rows so far, at %s", copied, cursor[0])
    with engine.begin() as conn:
        conn.execute(text("SET LOCAL lock_timeout = '30s'"))
        conn.execute(text("LOCK TABLE finding_records IN ACCESS EXCLUSIVE MODE"))
        old, new = conn.execute(text("SELECT (SELECT count(*) FROM finding_records), "
                                     "(SELECT count(*) FROM finding_records_p)")).one()
        if old != new:
            raise RuntimeError(f"row counts differ (old {old}, new {new}); rerun to resume")
        conn.execute(text("""
            DROP TRIGGER finding_records_sync ON finding_records;
            DROP FUNCTION meridian_finding_records_sync();
            ALTER TABLE finding_records RENAME CONSTRAINT pk_finding_records TO pk_finding_records_old;
            ALTER INDEX ix_finding_records_tenant_record RENAME TO ix_finding_records_old_tenant_record;
            ALTER POLICY finding_records_rls ON finding_records RENAME TO finding_records_old_rls;
            ALTER TABLE finding_records RENAME TO finding_records_old;
            ALTER TABLE finding_records_p RENAME TO finding_records;
            ALTER TABLE finding_records RENAME CONSTRAINT pk_finding_records_p TO pk_finding_records;
            ALTER INDEX ix_finding_records_p_tenant_record RENAME TO ix_finding_records_tenant_record;
            ALTER POLICY finding_records_p_rls ON finding_records RENAME TO finding_records_rls;
        """))
        conn.execute(text(FUNCTIONS_SQL))
    logger.info("finding_records partitioned: %d rows; drop finding_records_old once verified", copied)
    return copied


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--batch", type=int, default=50_000)
    p.add_argument("--force", action="store_true", help="run while an analysis is active")
    a = p.parse_args()
    from api.config import settings
    url = os.environ.get("MIGRATION_DATABASE_URL") or settings.database_url_sync
    migrate(create_engine(url.replace("postgresql+asyncpg://", "postgresql://")), a.batch, a.force)

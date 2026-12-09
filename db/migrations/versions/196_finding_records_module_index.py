"""finding_records (version_id, module, record_key) index for the per-record screens

Revision ID: 196
Revises: 195
Create Date: 2026-12-09

NXT Meridian. finding_records holds one row per failing record per rule, so it is the largest table the
API reads (a 154 M row MARC pull fails many records on many rules). Its primary key is
(version_id, check_id, record_key) and the only other index is (tenant_id, record_key). Queries that filter on
version_id + module (+ record_key) but not check_id cannot use the primary key past version_id, and the
tenant index does not carry version or module, so they scan the whole version:

  * api/routes/record_links.py:170   tenant, version, module = :m AND record_key = :k
  * api/routes/work.py:1572          version, module = :m AND record_key = :k
  * api/routes/materials.py:212      tenant, version, module = :mod
  * api/routes/record_history.py:238 tenant, version, module = :m (count)

Not measured: no Postgres was available where this was written, so there is no EXPLAIN here. The
justification is the predicate shape against the existing indexes. Run EXPLAIN (ANALYZE, BUFFERS) on those
four queries before and after on a database with a real run. Cost: one more btree on the biggest table, built
CONCURRENTLY so writers are not blocked, and one more index to maintain per insert.
"""
import logging
from collections.abc import Sequence

from alembic import op

from db.migration_lock import drop_invalid_index

revision: str = "196"
down_revision: str | None = "195"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NAME = "ix_finding_records_version_module_record"


def upgrade() -> None:
    with op.get_context().autocommit_block():
        try:
            drop_invalid_index(_NAME)
            op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {_NAME} "
                       "ON finding_records (version_id, module, record_key)")
        except Exception as e:  # noqa: BLE001 - screens still work, by scan, without it
            logging.getLogger("alembic.runtime.migration").warning(
                "index %s not built (%s); per-record screens scan the version until it is", _NAME, type(e).__name__)


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {_NAME}")

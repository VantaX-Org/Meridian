"""record_hashes per system and scope: the delta row hashes of one system's extraction no longer replace another's

Revision ID: 234
Revises: 233
Create Date: 2026-12-29

record_hashes was keyed by tenant, module and record key only, and a delta extraction deleted every hash of its module
and table it did not write. Two systems running the same object overwrote each other's hashes, and a scoped delta (one
company code) deleted the hashes outside its scope, so the next unscoped delta reported them all as inserted.

The key gains, after the record key, ``system_id`` (the extraction's system, as text) and ``scope_key`` (api/services/delta_extraction.scope_key:
'' unscoped, else a hash of the scope). Existing rows are backfilled from the analysis_versions row that last wrote them
(``version_id``): its metadata's system_id and scope. A row whose version is gone or names no system keeps '' for both;
no delta reads it, and the next delta of its system and scope compares as a first run and rebuilds the hashes.
The downgrade keeps one row per old key (the same one every time, not necessarily the newest) before restoring it.
"""
import hashlib
import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "234"
down_revision: str | None = "233"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _scope_key(scope: object) -> str:
    """A copy of delta_extraction.scope_key, frozen here so the backfill never moves with the service code."""
    if not scope:
        return ""
    return hashlib.sha256(json.dumps(scope, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()[:32]


def _rls() -> None:
    op.execute("ALTER TABLE record_hashes ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE record_hashes FORCE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS record_hashes_rls ON record_hashes")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON record_hashes")
    op.execute("""
        CREATE POLICY tenant_isolation ON record_hashes
        USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
        WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid)""")


def _unforced(tables: tuple[str, ...]):
    """The forced tables among ``tables``, with FORCE lifted so the (owner) migration sees every tenant's rows. A role
    that bypasses RLS (superuser or BYPASSRLS) sees them anyway: nothing is altered, so no table is locked for it."""
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user")).scalar():
        return []
    forced = [t for t in tables if bind.execute(sa.text(
        "SELECT relforcerowsecurity FROM pg_class WHERE oid = CAST(:t AS regclass)"), {"t": t}).scalar()]
    for t in forced:
        op.execute(f"ALTER TABLE {t} NO FORCE ROW LEVEL SECURITY")
    return forced


def upgrade() -> None:
    op.add_column("record_hashes", sa.Column("system_id", sa.Text(), nullable=False, server_default=""))
    op.add_column("record_hashes", sa.Column("scope_key", sa.Text(), nullable=False, server_default=""))
    bind = op.get_bind()
    forced = _unforced(("record_hashes", "analysis_versions"))
    writers = bind.execute(sa.text("""
        SELECT v.tenant_id::text, v.id::text, v.metadata->>'system_id', v.metadata->'scope'
          FROM analysis_versions v
         WHERE v.metadata->>'system_id' IS NOT NULL
           AND EXISTS (SELECT 1 FROM record_hashes h WHERE h.tenant_id = v.tenant_id AND h.version_id = v.id)""")).fetchall()
    for tenant, version, system, scope in writers:
        if isinstance(scope, str):
            scope = json.loads(scope)
        bind.execute(sa.text("UPDATE record_hashes SET system_id = :s, scope_key = :sc "
                             "WHERE tenant_id = CAST(:t AS uuid) AND version_id = CAST(:v AS uuid)"),
                     {"s": system, "sc": _scope_key(scope), "t": tenant, "v": version})
    for t in forced:
        op.execute(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE record_hashes DROP CONSTRAINT record_hashes_pkey")
    # system and scope last: a lookup by tenant, module and record key (not_found, record_links) keeps the key's prefix,
    # and the delta's reads and deletes by tenant and module do too
    op.create_primary_key("record_hashes_pkey", "record_hashes",
                          ["tenant_id", "module", "record_key", "system_id", "scope_key"])
    _rls()


def downgrade() -> None:
    forced = _unforced(("record_hashes",))
    op.execute("""
        DELETE FROM record_hashes h USING record_hashes o
         WHERE o.tenant_id = h.tenant_id AND o.module = h.module AND o.record_key = h.record_key
           AND (o.system_id, o.scope_key, o.version_id::text) > (h.system_id, h.scope_key, h.version_id::text)""")
    for t in forced:
        op.execute(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE record_hashes DROP CONSTRAINT record_hashes_pkey")
    op.create_primary_key("record_hashes_pkey", "record_hashes", ["tenant_id", "module", "record_key"])
    op.drop_column("record_hashes", "scope_key")
    op.drop_column("record_hashes", "system_id")
    _rls()

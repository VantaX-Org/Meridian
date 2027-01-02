"""SAP Ariba and SAP Concur loads (slice P4): per-record load status per run, and the Concur user route claims

Revision ID: 257
Revises: 256
Create Date: 2027-01-01

cloud_load_records keeps each record of a migration run's load into an Ariba or Concur destination (sap/ariba_load.py,
sap/concur_load.py): the object (a documented import or API layout), the record's key, the operation, the status
(accepted, created, updated, failed, pending, in_doubt), the HTTP code and message, the key the destination holds it
under and, for a Concur user, the provision request id to poll. No field value.

concur_user_routes keeps which route provisions each user of a Concur destination, the User Provisioning Service v4
or the 305/350 employee file: SAP states the two must not be mixed for the same users (docs/load/gaps.md R13). A user is
``emp:<employee ID>`` or ``login:<login>``; the first route that sends or writes a file for a user claims it and the
other is refused for that user.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "257"
down_revision: str | None = "256"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_POLICY = ("CREATE POLICY tenant_isolation ON {t} USING (tenant_id = current_setting('app.tenant_id', true)::uuid) "
           "WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid)")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS cloud_load_records (
            id bigserial PRIMARY KEY,
            tenant_id uuid NOT NULL REFERENCES tenants(id),
            run_id uuid NOT NULL REFERENCES migration_runs(id) ON DELETE CASCADE,
            object text NOT NULL,
            record_key text NOT NULL,
            operation text,
            status text NOT NULL,
            http_code int,
            message text,
            target_key text,
            provision_id text,
            updated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (run_id, object, record_key)
        )""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_cloud_load_records_run ON cloud_load_records (tenant_id, run_id, status)")
    op.execute("""
        CREATE TABLE IF NOT EXISTS concur_user_routes (
            tenant_id uuid NOT NULL REFERENCES tenants(id),
            system_id uuid NOT NULL REFERENCES sap_systems(id) ON DELETE CASCADE,
            user_key text NOT NULL,
            route text NOT NULL CHECK (route IN ('ups', 'flat_file')),
            run_id uuid,
            claimed_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, system_id, user_key)
        )""")
    op.execute("ALTER TABLE cloud_load_records ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE concur_user_routes ENABLE ROW LEVEL SECURITY")
    for t in ("cloud_load_records", "concur_user_routes"):
        op.execute(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY")
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {t}")
        op.execute(_POLICY.format(t=t))


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS concur_user_routes")
    op.execute("DROP TABLE IF EXISTS cloud_load_records")

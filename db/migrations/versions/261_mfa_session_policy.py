"""Session lifetimes per tenant, two-step sign-in (TOTP) for password accounts

Revision ID: 261
Revises: 260
Create Date: 2027-01-02

tenants
* session_idle_minutes (30, between 5 and 30): a session ends this long after the last activity the page reported.
* session_absolute_hours (12, between 1 and 12): a session ends this long after the sign-in, however active.
* mfa_required (false): every password account must use two-step sign-in, not only administrators.

users
* mfa_secret: the TOTP shared secret, sealed like the other stored secrets (api/services/crypto.py).
* mfa_pending_secret: the secret of an enrolment shown but not yet confirmed with a code.
* mfa_enabled_at: when enrolment was confirmed; NULL means not enrolled.
* mfa_last_step: the RFC 6238 time step of the last code accepted, so a code is never accepted twice.
* mfa_recovery_hashes: the Argon2id hashes of the unused recovery codes.

No new table, so no new row-level security policy: both tables keep the policies they have.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "261"
down_revision: str | None = "260"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("tenants", sa.Column("session_idle_minutes", sa.Integer(), nullable=False, server_default="30"))
    op.add_column("tenants", sa.Column("session_absolute_hours", sa.Integer(), nullable=False, server_default="12"))
    op.add_column("tenants", sa.Column("mfa_required", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_check_constraint("ck_tenants_session_idle_minutes", "tenants", "session_idle_minutes BETWEEN 5 AND 30")
    op.create_check_constraint("ck_tenants_session_absolute_hours", "tenants",
                               "session_absolute_hours BETWEEN 1 AND 12")
    op.add_column("users", sa.Column("mfa_secret", sa.Text(), nullable=True))
    op.add_column("users", sa.Column("mfa_pending_secret", sa.Text(), nullable=True))
    op.add_column("users", sa.Column("mfa_enabled_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("mfa_last_step", sa.BigInteger(), nullable=True))
    op.add_column("users", sa.Column("mfa_recovery_hashes", sa.ARRAY(sa.Text()), nullable=True))


def downgrade() -> None:
    for col in ("mfa_recovery_hashes", "mfa_last_step", "mfa_enabled_at", "mfa_pending_secret", "mfa_secret"):
        op.drop_column("users", col)
    op.drop_constraint("ck_tenants_session_absolute_hours", "tenants", type_="check")
    op.drop_constraint("ck_tenants_session_idle_minutes", "tenants", type_="check")
    for col in ("mfa_required", "session_absolute_hours", "session_idle_minutes"):
        op.drop_column("tenants", col)

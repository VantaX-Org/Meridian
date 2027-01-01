"""system_catalogue_cache.target_values: the destination's live picklist values and FO and MDF codes, per system

Revision ID: 241
Revises: 240
Create Date: 2027-01-01

The values sap/sf_target.target_values reads from a SuccessFactors destination (active picklist values with their
labels per locale, FO and MDF codes with their effective dates), kept with the $metadata they were read against
(api/services/sf_catalogue_cache.target_values). Codes and labels of the tenant's configuration, never employee
data. The row is already under RLS (migration 240). JSON as text, as in 240.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "241"
down_revision: str | None = "240"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE system_catalogue_cache ADD COLUMN IF NOT EXISTS target_values text")
    op.execute("ALTER TABLE system_catalogue_cache ADD COLUMN IF NOT EXISTS target_values_at timestamptz")


def downgrade() -> None:
    op.execute("ALTER TABLE system_catalogue_cache DROP COLUMN IF EXISTS target_values_at")
    op.execute("ALTER TABLE system_catalogue_cache DROP COLUMN IF EXISTS target_values")

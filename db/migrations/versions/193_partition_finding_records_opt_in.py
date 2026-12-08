"""partition finding_records by version (opt-in)

Revision ID: 193
Revises: 192
Create Date: 2026-12-08

Changes nothing unless MERIDIAN_PARTITION_FINDING_RECORDS=1 is set when it runs. With the flag, it runs the online
rebuild in api/services/partitions.py: a LIST-partitioned copy of finding_records (one partition per analysis
version), kept in step by a trigger, filled in keyset batches with one commit each, then swapped in under a short
lock. The old table stays as finding_records_old. The same rebuild can run later with
``python -m api.services.partitions`` in a quiet window, which is the intended path on a large database.

Downgrade does nothing: to go back, rename finding_records_old to finding_records (see the module docstring).
"""
import os
from collections.abc import Sequence

from alembic import op
from sqlalchemy import create_engine

revision: str = "193"
down_revision: str | None = "192"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if os.environ.get("MERIDIAN_PARTITION_FINDING_RECORDS") != "1":
        return
    from api.services import partitions

    # its own engine: the rebuild commits per batch, outside the migration transaction
    partitions.migrate(create_engine(op.get_bind().engine.url))


def downgrade() -> None:
    pass

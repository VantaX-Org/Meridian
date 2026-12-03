"""data request staging

Revision ID: 191
Revises: 189
Create Date: 2026-12-03

data_requests.steward_id is the steward for the request's data type, resolved on create with the
steward assignment rules (api/services/cleansing_mode.py STEWARD_OF). A steward sees only the requests
routed to them or created by them.

data_request_items.staged_record holds the record as it was re-checked on submit (the failing record's
context plus the supplied value), and change_request_id the change request the value went into.

190 is reserved for the threshold work on another branch: whichever of the two merges second sets its
down_revision to the other, so the chain keeps one head.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "191"
down_revision: Union[str, None] = "189"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("data_requests", sa.Column("steward_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_index("ix_data_requests_steward", "data_requests", ["tenant_id", "steward_id"])
    op.add_column("data_request_items", sa.Column("staged_record", postgresql.JSONB(), nullable=True))
    op.add_column("data_request_items", sa.Column("change_request_id", postgresql.UUID(as_uuid=True), nullable=True))


def downgrade() -> None:
    op.drop_column("data_request_items", "change_request_id")
    op.drop_column("data_request_items", "staged_record")
    op.drop_index("ix_data_requests_steward", table_name="data_requests")
    op.drop_column("data_requests", "steward_id")

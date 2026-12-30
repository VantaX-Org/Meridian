"""sap_systems.private_key_encrypted: the SuccessFactors OAuth client's X.509 private key for the SAML bearer grant

Revision ID: 237
Revises: 236
Create Date: 2026-12-30

SuccessFactors issues OAuth tokens only for the SAML 2.0 bearer grant, whose assertion is signed with the private key
of the X.509 certificate registered for the OAuth client. The key is stored encrypted the same way as the client
secret (api/services/credential_store.py). The API user id the assertion names is the system's username column.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "237"
down_revision: str | None = "236"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("sap_systems", sa.Column("private_key_encrypted", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("sap_systems", "private_key_encrypted")

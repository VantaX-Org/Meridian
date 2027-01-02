"""Seal tenants.jwt_secret with the deployment data key

Revision ID: 260
Revises: 257
Create Date: 2027-01-02

Each tenant's session signing secret sat in tenants.jwt_secret in plain text, so a database read or a backup was
enough to forge a session for any user. Upgrade seals every plain value with MERIDIAN_DATA_KEY as
``mdk1:<Fernet token>``, the form api/services/crypto.py reads (open_jwt_secret). The plain secret itself does not
change, so sessions, invite links and the HMACs keyed on it stay valid.

Without MERIDIAN_DATA_KEY in the migration environment (MERIDIAN_DATA_KEY_FILE counts: db/migrations/env.py loads
it) nothing changes here; the API seals the values at its next start once the key is set (crypto.reseal_all).
Downgrade opens every sealed value back to plain text, so an image from before this revision can still sign in; it
stops with an error when a sealed value cannot be opened (the key is missing or wrong), rather than leave a value
an older image would misread.

Revisions 258 and 259 are reserved by other branches; this one follows 257 on this branch.

The key derivation is copied from api/services/crypto.py (_derive_fernet_key, _data_fernets) so this file never
drifts with a later change there; tests/test_jwt_secret_sealing.py proves both derive the same key.
"""
import base64
import hashlib
import os
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from cryptography.fernet import Fernet, InvalidToken, MultiFernet

revision: str = "260"
down_revision: str | None = "257"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PREFIX = "mdk1:"


def _fernets() -> list[Fernet]:
    cur = os.getenv("MERIDIAN_DATA_KEY", "").strip()
    prev = os.getenv("MERIDIAN_DATA_KEY_PREVIOUS", "").strip()
    if not cur:
        return []
    return [Fernet(base64.urlsafe_b64encode(hashlib.sha256(("meridian-data-key:" + v).encode()).digest()))
            for v in (cur, prev) if v]


def upgrade() -> None:
    keys = _fernets()
    if not keys:
        print("260: MERIDIAN_DATA_KEY is not set here; the API seals tenants.jwt_secret at its next start once it is.")
        return
    conn = op.get_bind()
    rows = conn.execute(sa.text(
        "SELECT id::text, jwt_secret FROM tenants WHERE jwt_secret IS NOT NULL AND jwt_secret <> '' "
        "AND jwt_secret NOT LIKE 'mdk1:%'")).fetchall()
    for tid, plain in rows:
        conn.execute(sa.text("UPDATE tenants SET jwt_secret = :s WHERE id = CAST(:t AS uuid)"),
                     {"s": PREFIX + keys[0].encrypt(plain.encode()).decode(), "t": tid})
    print(f"260: sealed {len(rows)} tenant session signing secret(s)")


def downgrade() -> None:
    conn = op.get_bind()
    rows = conn.execute(sa.text("SELECT id::text, jwt_secret FROM tenants WHERE jwt_secret LIKE 'mdk1:%'")).fetchall()
    if not rows:
        return
    keys = _fernets()
    if not keys:
        raise RuntimeError("260 downgrade: tenants.jwt_secret is sealed and MERIDIAN_DATA_KEY is not set; set it and "
                           "run the downgrade again")
    for tid, stored in rows:
        try:
            plain = MultiFernet(keys).decrypt(stored[len(PREFIX):].encode()).decode()
        except InvalidToken:
            raise RuntimeError(f"260 downgrade: the session signing secret of tenant {tid} does not open with "
                               "MERIDIAN_DATA_KEY or MERIDIAN_DATA_KEY_PREVIOUS") from None
        conn.execute(sa.text("UPDATE tenants SET jwt_secret = :s WHERE id = CAST(:t AS uuid)"), {"s": plain, "t": tid})

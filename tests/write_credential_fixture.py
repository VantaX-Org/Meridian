"""Give a test system its SAP write credential (system_write_credentials, api/services/write_credential.py): every live
write logs on with it through the live-write gate, and a system without one is refused."""
from __future__ import annotations

from typing import Any, Optional

from sqlalchemy import text

WRITE_USER = "MERIDIAN_WRITE"


def add_write_credential(conn: Any, tenant_id: str, system_id: str, username: str = WRITE_USER,
                         secrets: Optional[dict[str, str]] = None, staging_user: Optional[str] = None) -> None:
    """Seal and store a write credential for ``system_id`` on ``conn`` (a connection in a transaction). A tenant with
    no session signing secret gets one, as every real tenant has, so the value opens without MERIDIAN_DATA_KEY too."""
    from api.services import write_credential as wc
    from api.services.crypto import tenant_jwt_secret_sync

    conn.execute(text("UPDATE tenants SET jwt_secret = 'test-signing-secret' WHERE id = CAST(:t AS uuid) "
                      "AND jwt_secret IS NULL"), {"t": tenant_id})
    conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tenant_id})
    sealed = wc.seal(secrets if secrets is not None else {"password": "write-secret"},
                     tenant_jwt_secret_sync(conn, tenant_id))
    conn.execute(text("INSERT INTO system_write_credentials (tenant_id, system_id, username, staging_user, "
                      "secret_sealed) VALUES (CAST(:t AS uuid), CAST(:s AS uuid), :u, :su, :sec) "
                      "ON CONFLICT (system_id) DO UPDATE SET username = :u, staging_user = :su, secret_sealed = :sec"),
                 {"t": tenant_id, "s": system_id, "u": username, "su": staging_user, "sec": sealed})

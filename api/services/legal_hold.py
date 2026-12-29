"""Legal hold: while one is active nothing it covers may be purged.

A tenant hold covers every purge for the tenant; a version hold covers that version. ``purge_version`` (and so the
nightly version expiry and the tenant purge) checks ``active_hold`` first, before ``force`` is looked at, so no flag
bypasses a hold. The nightly report and audit purges and the tenant purge check ``any_active_hold``: reports and
audit rows are not kept per hold, so any active hold stops them.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from sqlalchemy import text

_COLS = "id, scope, version_id, reason"


@dataclass
class Hold:
    id: str
    scope: str
    version_id: Optional[str]
    reason: str

    @property
    def blocked_reason(self) -> str:
        return f"legal hold: {self.reason}"


def _one(session: Any, where: str, p: dict) -> Optional[Hold]:
    rows = session.execute(text(
        f"SELECT {_COLS} FROM legal_holds WHERE tenant_id = :t AND released_at IS NULL AND {where} "
        "ORDER BY (scope = 'tenant') DESC, placed_at LIMIT 1"), p).fetchall()
    row = rows[0] if rows else None
    return Hold(str(row[0]), row[1], str(row[2]) if row[2] else None, row[3]) if row else None


def active_hold(session: Any, tenant_id: str, version_id: Optional[str] = None) -> Optional[Hold]:
    """The hold that blocks a purge of this version (or of the tenant when ``version_id`` is None), else None."""
    p = {"t": str(tenant_id), "v": str(version_id) if version_id else None}
    return _one(session, "(scope = 'tenant' OR (CAST(:v AS uuid) IS NOT NULL AND version_id = CAST(:v AS uuid)))", p)


def any_active_hold(session: Any, tenant_id: str) -> Optional[Hold]:
    """Any active hold of the tenant, tenant-wide or on one version."""
    return _one(session, "true", {"t": str(tenant_id)})


LOCK_SQL = "SELECT pg_advisory_xact_lock(hashtextextended('legal_hold:' || CAST(:t AS text), 0))"


def lock_tenant(session: Any, tenant_id: str) -> None:
    """Serialise placing a hold with the purges of the same tenant. Transaction-scoped: held until the caller
    commits or rolls back, so a purge that checked "no hold" finishes its deletes before a hold can be placed, and a
    hold placed first is seen by the check. Call before ``active_hold``/``any_active_hold`` in a purge."""
    session.execute(text(LOCK_SQL), {"t": str(tenant_id)})


class LegalHoldError(Exception):
    """A purge was refused because of a hold; ``str()`` is the blocked reason."""

"""The SuccessFactors catalogue and pre-flight of one system, cached per tenant and system (system_catalogue_cache,
migration 240, RLS). Schema and counts only, never data.

Invalidation:

- **$metadata.** Every run asks SF with the stored ETag (``If-None-Match``); a 304 is a hit and the stored document
  is used without the download. With no ETag the document is downloaded and its SHA-256 compared: an unchanged hash
  is a hit. A changed document replaces the row and clears the pre-flight taken against the old one.
- **Pre-flight.** Reused while the document hash is the one it was taken against and it is younger than
  ``MERIDIAN_SF_PREFLIGHT_MAX_AGE_HOURS`` (default 24: counts and permissions change without a schema change).
- **Target values** (the destination's picklist values and FO and MDF codes, sap/sf_target.py, migration 241).
  Stored with the document hash they were read against, reused for that document within
  ``MERIDIAN_SF_TARGET_VALUES_MAX_AGE_HOURS`` (default 24).
- **Manual refresh.** ``clear`` drops the row (DELETE /systems/{id}/catalogue-cache); the pre-flight run on its own
  (POST /systems/{id}/sf-preflight) always probes afresh.

The parsed catalogue itself stays in sap.successfactors.catalogue's in-process cache, keyed by the document:
a pure function of the document, so a shared worker cannot carry one tenant's answer to another.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Callable

from sqlalchemy import text

logger = logging.getLogger("meridian.sf_catalogue_cache")
_KEY = "tenant_id = :t AND system_id = :s"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(v) -> datetime | None:
    if v is None:
        return None
    if isinstance(v, str):
        v = datetime.fromisoformat(v)
    return v if v.tzinfo else v.replace(tzinfo=timezone.utc)


def digest(doc: str) -> str:
    return hashlib.sha256(doc.encode("utf-8")).hexdigest()


def metadata(session, tenant_id, system_id, connector) -> tuple[str, str, bool]:
    """(document, its SHA-256, hit) of the system's whole-service $metadata, via the cache."""
    p = {"t": str(tenant_id), "s": str(system_id)}
    row = session.execute(text(f"SELECT metadata_hash, etag, edmx FROM system_catalogue_cache WHERE {_KEY}"), p).first()
    etag = row[1] if row else None
    doc = connector.metadata(etag=etag) if etag else connector.metadata()
    if doc is None and row:  # 304: SF says the stored document is current
        session.execute(text(f"UPDATE system_catalogue_cache SET checked_at = :n WHERE {_KEY}"), {**p, "n": _now()})
        session.commit()
        logger.info("SF catalogue cache hit (ETag) for system %s", system_id)
        return row[2], row[0], True
    doc = doc or ""
    h, new_etag = digest(doc), getattr(connector, "metadata_etag", None)
    if row and row[0] == h:
        session.execute(text(f"UPDATE system_catalogue_cache SET checked_at = :n, etag = :e WHERE {_KEY}"),
                        {**p, "n": _now(), "e": new_etag})
        session.commit()
        logger.info("SF catalogue cache hit (hash) for system %s", system_id)
        return row[2], h, True
    if doc:
        n = _now()
        session.execute(text(
            "INSERT INTO system_catalogue_cache (tenant_id, system_id, metadata_hash, etag, edmx, fetched_at, "
            "checked_at, preflight, preflight_at) VALUES (:t, :s, :h, :e, :d, :n, :n, NULL, NULL) "
            "ON CONFLICT (tenant_id, system_id) DO UPDATE SET metadata_hash = excluded.metadata_hash, "
            "etag = excluded.etag, edmx = excluded.edmx, fetched_at = excluded.fetched_at, "
            "checked_at = excluded.checked_at, preflight = NULL, preflight_at = NULL"),
            {**p, "h": h, "e": new_etag, "d": doc, "n": n})
        session.commit()
        logger.info("SF catalogue cache %s for system %s", "refreshed" if row else "filled", system_id)
    return doc, h, False


def preflight(session, tenant_id, system_id, metadata_hash: str, run: Callable[[], list[dict]],
              force: bool = False) -> tuple[list[dict], bool]:
    """(pre-flight results, hit): the stored one when taken against ``metadata_hash`` within the max age, else
    ``run()`` stored against it."""
    p = {"t": str(tenant_id), "s": str(system_id)}
    row = session.execute(text(f"SELECT metadata_hash, preflight, preflight_at FROM system_catalogue_cache "
                               f"WHERE {_KEY}"), p).first()
    max_age = timedelta(hours=float(os.getenv("MERIDIAN_SF_PREFLIGHT_MAX_AGE_HOURS", "24")))
    if (not force and row and row[0] == metadata_hash and row[1] and (at := _aware(row[2])) is not None
            and _now() - at < max_age):
        logger.info("SF pre-flight cache hit for system %s", system_id)
        return json.loads(row[1]), True
    results = run()
    if row and row[0] == metadata_hash and results:
        session.execute(text(f"UPDATE system_catalogue_cache SET preflight = :r, preflight_at = :n WHERE {_KEY}"),
                        {**p, "r": json.dumps(results), "n": _now()})
        session.commit()
    return results, False


def target_values(session, tenant_id, system_id, metadata_hash: str, run: Callable[[], dict],
                  force: bool = False) -> tuple[dict, bool]:
    """(the destination's live values, hit): sap.sf_target.target_values stored with the document hash it was read
    against (migration 241), reused while that is the system's current document and younger than
    ``MERIDIAN_SF_TARGET_VALUES_MAX_AGE_HOURS`` (default 24: a value is added or set inactive with no schema
    change); else ``run()``, stored."""
    p = {"t": str(tenant_id), "s": str(system_id)}
    row = session.execute(text(f"SELECT metadata_hash, target_values, target_values_at FROM system_catalogue_cache "
                               f"WHERE {_KEY}"), p).first()
    max_age = timedelta(hours=float(os.getenv("MERIDIAN_SF_TARGET_VALUES_MAX_AGE_HOURS", "24")))
    if (not force and row and row[0] == metadata_hash and row[1] and (at := _aware(row[2])) is not None
            and _now() - at < max_age):
        stored = json.loads(row[1])
        if stored.get("metadata_hash") == metadata_hash:
            logger.info("SF target values cache hit for system %s", system_id)
            return stored["values"], True
    values = run()
    if row and row[0] == metadata_hash:
        session.execute(text(f"UPDATE system_catalogue_cache SET target_values = :v, target_values_at = :n "
                             f"WHERE {_KEY}"),
                        {**p, "v": json.dumps({"metadata_hash": metadata_hash, "values": values}), "n": _now()})
        session.commit()
    return values, False


def status(row) -> dict | None:
    """What the system screen shows of the cache row (metadata_hash, etag, fetched_at, checked_at, preflight_at)."""
    if not row:
        return None
    return {"metadata_hash": row[0], "etag": bool(row[1]), "fetched_at": row[2], "checked_at": row[3],
            "preflight_at": row[4]}


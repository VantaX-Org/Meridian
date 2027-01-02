"""The service documents of an S/4HANA Cloud destination (s4_service_documents, migration 252, RLS): one row per
released OData service, with its communication scenario, its path and its $metadata. sap/s4_catalogue.merge joins
them into the load catalogue. ``refresh`` reads each registered service's $metadata from the destination (a GET);
nothing else here calls the destination."""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text

SELECT_SQL = text("SELECT service, scenario, service_path, edmx, metadata_hash, fetched_at FROM s4_service_documents "
                  "WHERE tenant_id = :t AND system_id = :s ORDER BY service")
UPSERT_SQL = text(
    "INSERT INTO s4_service_documents (tenant_id, system_id, service, scenario, service_path, edmx, metadata_hash, "
    "fetched_at) VALUES (:t, :s, :service, :scenario, :path, :edmx, :h, :at) ON CONFLICT (system_id, service) DO "
    "UPDATE SET scenario = excluded.scenario, service_path = excluded.service_path, "
    "edmx = COALESCE(excluded.edmx, s4_service_documents.edmx), "
    "metadata_hash = COALESCE(excluded.metadata_hash, s4_service_documents.metadata_hash), "
    "fetched_at = COALESCE(excluded.fetched_at, s4_service_documents.fetched_at)")
DELETE_SQL = text("DELETE FROM s4_service_documents WHERE tenant_id = :t AND system_id = :s AND service = :service")


def digest(doc: str) -> str:
    return hashlib.sha256(doc.encode("utf-8")).hexdigest()


def documents(rows: Any) -> list[dict]:
    """[{service, scenario, service_path, edmx, metadata_hash, fetched_at}] from SELECT_SQL rows."""
    return [{"service": r[0], "scenario": r[1], "service_path": r[2], "edmx": r[3], "metadata_hash": r[4],
             "fetched_at": r[5]} for r in rows]


def catalogue_hash(docs: list[dict]) -> str:
    """What target rules were generated from: every stored document's hash, by service."""
    return "odata:" + digest("|".join(f"{d['service']}:{d['metadata_hash']}" for d in sorted(
        docs, key=lambda d: d["service"]) if d.get("edmx")))


def upsert_params(tenant_id: Any, system_id: Any, service: str, scenario: str | None, path: str | None,
                  edmx: str | None) -> dict:
    """UPSERT_SQL parameters; a document left out keeps the stored one."""
    return {"t": str(tenant_id), "s": str(system_id), "service": service, "scenario": scenario, "path": path,
            "edmx": edmx, "h": digest(edmx) if edmx else None, "at": datetime.now(timezone.utc) if edmx else None}


def refresh(session: Any, tenant_id: Any, system_id: Any, connector: Any) -> dict[str, str]:
    """Read the $metadata of every registered service that has a path, store it, and say per service: unchanged,
    updated or the error. One service failing does not stop the others."""
    from sap.s4_catalogue import catalogue
    p = {"t": str(tenant_id), "s": str(system_id)}
    out: dict[str, str] = {}
    for d in documents(session.execute(SELECT_SQL, p).fetchall()):
        if not d["service_path"]:
            out[d["service"]] = "no service path"
            continue
        try:
            doc = connector.service_metadata(d["service_path"])
        except Exception as e:  # noqa: BLE001 - the connector masks secrets in its errors
            out[d["service"]] = f"failed: {e}"
            continue
        if not catalogue(doc)["sets"]:
            out[d["service"]] = "failed: the answer is no $metadata with entity sets"
        elif digest(doc) == d["metadata_hash"]:
            out[d["service"]] = "unchanged"
        else:
            session.execute(UPSERT_SQL, upsert_params(tenant_id, system_id, d["service"], d["scenario"],
                                                      d["service_path"], doc))
            out[d["service"]] = "updated"
    session.commit()
    return out


# ── value lists (slice P2.3, migration 254) ──────────────────────────────────

VALUES_SQL = text("SELECT service, metadata_hash, target_values FROM s4_service_documents "
                  "WHERE tenant_id = :t AND system_id = :s ORDER BY service")
STORE_VALUES_SQL = text("UPDATE s4_service_documents SET target_values = :v, target_values_at = :at "
                        "WHERE tenant_id = :t AND system_id = :s AND service = :service")


def read_values(session: Any, tenant_id: Any, system_id: Any, connector: Any) -> dict[str, dict]:
    """Read the value lists the stored value_list target rules need, per service (GET only), and keep each service's
    with the document hash it was read against. Says per service how many lists were read and which failed."""
    import json

    from api.services import sf_target_rules_store as store
    from sap.s4_catalogue import merge
    from sap.s4_load import read_value_lists, service_paths, value_list_refs
    p = {"t": str(tenant_id), "s": str(system_id)}
    docs = [d for d in documents(session.execute(SELECT_SQL, p).fetchall()) if d["edmx"]]
    cat, paths = merge(docs), service_paths(docs)
    hashes = {d["service"]: d["metadata_hash"] for d in docs}
    out: dict[str, dict] = {}
    for service, refs in value_list_refs(store.load(session, tenant_id, system_id)["rules"]).items():
        if service not in hashes:
            continue
        got = read_value_lists(connector, cat, paths, refs, service)
        session.execute(STORE_VALUES_SQL, {**p, "service": service, "at": datetime.now(timezone.utc),
                                           "v": json.dumps({"metadata_hash": hashes[service], "values": got})})
        out[service] = {"read": len(got["codes"]), "errors": got["errors"]}
    session.commit()
    return out

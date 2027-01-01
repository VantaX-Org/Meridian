"""A load destination's generated target rules, stored per system and set or table (sf_target_rules, migration 243,
RLS): a SuccessFactors destination's from the catalogue cache (sap/sf_target_rules.py, api/services/sf_catalogue_cache
.py), an ABAP destination's from its DDIC (sap/ddic_target_rules.py; metadata_hash is then ``ddic:<snapshot id>`` or
``ddic:bundle``). No call to the destination is made here."""
from __future__ import annotations

import json

from sqlalchemy import text

CACHE_SQL = text("SELECT edmx, metadata_hash, target_values FROM system_catalogue_cache "
                 "WHERE tenant_id = :t AND system_id = :s")
DELETE_SQL = text("DELETE FROM sf_target_rules WHERE tenant_id = :t AND system_id = :s")
INSERT_SQL = text("INSERT INTO sf_target_rules (tenant_id, system_id, set_name, rules, metadata_hash, params, gaps) "
                  "VALUES (:t, :s, :n, CAST(:r AS jsonb), :h, CAST(:p AS jsonb), CAST(:g AS jsonb))")
SELECT_SQL = text("SELECT set_name, rules, metadata_hash, params, gaps, generated_at FROM sf_target_rules "
                  "WHERE tenant_id = :t AND system_id = :s ORDER BY set_name")


def values_of(cached: str | None, metadata_hash: str | None) -> dict | None:
    """The live values stored in the cache row, when they were read against this document."""
    stored = json.loads(cached) if cached else None
    return stored["values"] if stored and stored.get("metadata_hash") == metadata_hash else None


def rows(generated: dict, metadata_hash: str | None, params: dict) -> list[dict]:
    """INSERT_SQL parameters (without t and s), one per set; the gaps ride on every row."""
    by_set: dict[str, list[dict]] = {}
    for r in generated["rules"]:
        by_set.setdefault(r["set"], []).append(r)
    g, p = json.dumps(generated["gaps"]), json.dumps(params)
    return [{"n": n, "r": json.dumps(rs), "h": metadata_hash, "p": p, "g": g} for n, rs in sorted(by_set.items())]


def read(result_rows) -> dict:
    """{rules, gaps, params, metadata_hash, generated_at} from SELECT_SQL rows."""
    rules = [r for row in result_rows for r in (row[1] if isinstance(row[1], list) else json.loads(row[1]))]
    first = result_rows[0] if result_rows else None
    js = (lambda v: v if not isinstance(v, str) else json.loads(v))
    return {"rules": rules, "gaps": js(first[4]) if first else [], "params": js(first[3]) if first else {},
            "metadata_hash": first[2] if first else None, "generated_at": first[5] if first else None}


def load(session, tenant_id, system_id) -> dict:
    """A system's stored target rules, synchronously (for the move's dry run)."""
    return read(session.execute(SELECT_SQL, {"t": str(tenant_id), "s": str(system_id)}).fetchall())

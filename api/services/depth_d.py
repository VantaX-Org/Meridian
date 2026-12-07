"""Depth for the Direction D screens: failing rows by country per rule, and where the clean cycle stands.

Both read what is already stored: ``finding_records.context`` (checks/record_context.py decides the country, never
guessed) and the run, import and load-file history. Nothing is written.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any, Optional

from sqlalchemy import text

from api.services.version_status import finished_sql

# One row per distinct (rule, context): contexts repeat across records of a company or country, so the group count
# stays small. COUNTRY_CAP bounds the groups read, not the rows counted.
BY_COUNTRY_SQL = """
    SELECT fr.check_id, fr.context, COUNT(*) AS n
      FROM finding_records fr
     WHERE fr.tenant_id = CAST(:t AS uuid) AND fr.version_id = CAST(:v AS uuid)
       AND (CAST(:m AS text) IS NULL OR fr.module = CAST(:m AS text))
     GROUP BY fr.check_id, fr.context
     LIMIT :cap"""
COUNTRY_CAP = 50_000
UNKNOWN = "?"


def fold_countries(rows: list[tuple[str, Any, int]], top: int = 6) -> dict[str, dict[str, Any]]:
    """rule -> {total, unknown, countries: [{country, rows}] largest first, at most ``top``}. A record with no
    resolvable country counts under ``unknown``: nothing is defaulted."""
    from checks.record_context import resolve

    acc: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for check_id, ctx, n in rows:
        acc[check_id][str(resolve(ctx)["country"] or UNKNOWN).upper()] += int(n)
    out: dict[str, dict[str, Any]] = {}
    for cid, by in acc.items():
        known = sorted(((c, n) for c, n in by.items() if c != UNKNOWN), key=lambda x: (-x[1], x[0]))
        out[cid] = {"total": sum(by.values()), "unknown": by.get(UNKNOWN, 0),
                    "countries": [{"country": c, "rows": n} for c, n in known[:top]]}
    return out


async def by_country(db: Any, tenant_id: Any, version_id: str, module: Optional[str]) -> dict[str, Any]:
    rows = (await db.execute(text(BY_COUNTRY_SQL), {"t": str(tenant_id), "v": version_id, "m": module,
                                                    "cap": COUNTRY_CAP})).all()
    return {"version_id": version_id, "rules": fold_countries([(r[0], r[1], r[2]) for r in rows]),
            "truncated": len(rows) >= COUNTRY_CAP}


# Facts the six cycle steps stand on. Import = the last fix sheet imported (a mutation, so audit_log has it);
# Export is not recorded anywhere, so it counts as done once an import followed it.
CYCLE_SQL = f"""
    SELECT
      (SELECT run_at FROM analysis_versions WHERE tenant_id = CAST(:t AS uuid) AND {finished_sql()}
          AND metadata->>'purpose' IS DISTINCT FROM 'process_discovery'
          AND metadata->>'archived' IS DISTINCT FROM 'true' ORDER BY run_at DESC LIMIT 1) AS pulled_at,
      (SELECT MAX(created_at) FROM audit_log WHERE tenant_id = CAST(:t AS uuid) AND method = 'POST'
          AND path LIKE '/api/v1/work/import%%') AS imported_at,
      (SELECT COUNT(*) FROM remediation_items it JOIN remediation_batches b ON b.id = it.batch_id
          WHERE it.tenant_id = CAST(:t AS uuid) AND b.status = 'draft' AND NOT it.accepted) AS to_fix,
      (SELECT COUNT(*) FROM remediation_items it JOIN remediation_batches b ON b.id = it.batch_id
          WHERE it.tenant_id = CAST(:t AS uuid) AND b.status = 'draft' AND it.accepted) AS fixed,
      (SELECT MAX(f.exported_at) FROM migration_export_files f JOIN migration_runs r ON r.id = f.run_id
          WHERE r.tenant_id = CAST(:t AS uuid)) AS loaded_at,
      (SELECT MAX(run_at) FROM analysis_versions WHERE tenant_id = CAST(:t AS uuid) AND {finished_sql()}
          AND metadata->>'purpose' IS DISTINCT FROM 'process_discovery') AS scored_at""".replace("%%", "%")

STEPS = ("pull", "export", "fix", "import", "rescore", "load")


def cycle_steps(f: dict[str, Any]) -> dict[str, Any]:
    """Six steps with done / current / waiting from the facts. ``current`` is the first step not done."""
    imported, pulled, loaded, scored = f.get("imported_at"), f.get("pulled_at"), f.get("loaded_at"), f.get("scored_at")
    to_fix, fixed = int(f.get("to_fix") or 0), int(f.get("fixed") or 0)
    done = {
        "pull": pulled is not None,
        "export": imported is not None,
        "fix": (fixed > 0 and to_fix == 0) or imported is not None,
        "import": imported is not None,
        "rescore": imported is not None and scored is not None and scored > imported,
        "load": loaded is not None and (imported is None or loaded >= imported),
    }
    at = {"pull": pulled, "export": None, "fix": None, "import": imported,
          "rescore": scored if done["rescore"] else None, "load": loaded}
    cur = next((s for s in STEPS if not done[s]), None)
    steps = [{"step": s, "state": "done" if done[s] else ("current" if s == cur else "waiting"),
              "at": a.isoformat() if (a := at[s]) is not None else None} for s in STEPS]
    return {"steps": steps, "current": cur, "to_fix": to_fix, "fixed": fixed}


async def cycle(db: Any, tenant_id: Any) -> dict[str, Any]:
    row = (await db.execute(text(CYCLE_SQL), {"t": str(tenant_id)})).mappings().first()
    return cycle_steps(dict(row) if row else {})

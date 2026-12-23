"""Rule result identity: which rule, which revision of it, on which snapshot (docs/phase2/W2-semantic-spec.md
section 5). Migration 210.

The logic hash (``checks.runner.logic_hash``) is the identity of a rule's logic. ``rule_revisions`` gives each hash a
readable per-tenant, per-rule number that goes up when the hash changes. Findings carry the hash, the revision and
the sealed manifest id of their run.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import text

_SELECT = ("SELECT check_id, rule_hash, revision, module, source, tenant_version, app_version, "
           "first_version_id::text AS first_version_id, first_seen_at, last_seen_at FROM rule_revisions ")


def _source(check_id: str, active: dict[str, int]) -> tuple[str, int | None]:
    """(source, tenant_version) of a rule id: a tenant version when one is active, else where the rule came from."""
    from checks import lifecycle
    from checks.runner import generated_rule_ids
    if check_id in active:
        return ("tenant_version" if check_id in lifecycle.shipped_rules() else "authored"), active[check_id]
    if check_id not in lifecycle.shipped_rules():
        return "authored", None
    return ("generated" if check_id in generated_rule_ids() else "shipped"), None


def _active_versions(session) -> dict[str, int]:
    try:
        with session.begin_nested():
            return {r[0]: r[1] for r in session.execute(text(
                "SELECT rule_id, version FROM rule_versions WHERE state = 'active'"))}
    except Exception:  # noqa: BLE001 - table absent before migration 057
        return {}


def register(session, tenant_id: str, version_id: str, rules: list[tuple[dict, str]]) -> dict[tuple[str, str], int]:
    """(rule, rule_hash) pairs of this run -> {(check_id, rule_hash): revision}. Idempotent: a known pair keeps its
    number, a new hash of a known rule takes the next one, and the numbers are given under one advisory lock so two
    runs never take the same."""
    pairs = {(r["id"], h): r for r, h in rules if r.get("id") and h}
    if not pairs:
        return {}
    from api.services.version import APP_VERSION
    active = _active_versions(session)
    ids, hashes, mods, srcs, tvs = [], [], [], [], []
    for (cid, h), r in sorted(pairs.items()):
        src, tv = _source(cid, active)
        ids.append(cid)
        hashes.append(h)
        mods.append(r.get("module") or "unknown")
        srcs.append(src)
        tvs.append(tv)
    p = {"t": str(tenant_id), "v": str(version_id), "ids": ids, "h": hashes, "m": mods, "s": srcs, "tv": tvs,
         "av": APP_VERSION}
    session.execute(text("SELECT pg_advisory_xact_lock(hashtext('rule_revisions:' || :t))"), p)
    x = ("unnest(CAST(:ids AS text[]), CAST(:h AS text[]), CAST(:m AS text[]), CAST(:s AS text[]), "
         "CAST(:tv AS int[])) AS x(check_id, rule_hash, module, source, tv)")
    session.execute(text(f"""
        INSERT INTO rule_revisions (tenant_id, check_id, rule_hash, revision, module, source, tenant_version,
                                    app_version, first_version_id)
        SELECT CAST(:t AS uuid), n.check_id, n.rule_hash,
               COALESCE((SELECT max(r.revision) FROM rule_revisions r
                          WHERE r.tenant_id = CAST(:t AS uuid) AND r.check_id = n.check_id), 0) + n.rn,
               n.module, n.source, n.tv, :av, CAST(:v AS uuid)
          FROM (SELECT x.*, row_number() OVER (PARTITION BY x.check_id ORDER BY x.rule_hash) AS rn
                  FROM {x}
                 WHERE NOT EXISTS (SELECT 1 FROM rule_revisions r WHERE r.tenant_id = CAST(:t AS uuid)
                                    AND r.check_id = x.check_id AND r.rule_hash = x.rule_hash)) n"""), p)
    session.execute(text(f"""
        UPDATE rule_revisions r SET last_seen_at = now()
          FROM {x} WHERE r.tenant_id = CAST(:t AS uuid) AND r.check_id = x.check_id AND r.rule_hash = x.rule_hash"""),
        p)
    return {(c, h): int(rev) for c, h, rev in session.execute(text(f"""
        SELECT r.check_id, r.rule_hash, r.revision FROM rule_revisions r, {x}
         WHERE r.tenant_id = CAST(:t AS uuid) AND r.check_id = x.check_id AND r.rule_hash = x.rule_hash"""), p)}


def snapshot_id(session, tenant_id: str, version_id: str) -> str | None:
    """The sealed manifest of the version, or None when its data was not sealed."""
    row = session.execute(text("SELECT id::text FROM snapshot_manifests WHERE tenant_id = CAST(:t AS uuid) "
                               "AND version_id = CAST(:v AS uuid)"), {"t": str(tenant_id), "v": str(version_id)}
                          ).fetchone()
    return row[0] if row else None


def current(session, tenant_id: str, check_ids: list[str] | None = None) -> dict[str, dict]:
    """check_id -> the revision the rule ran with last (newest last_seen_at, then highest number)."""
    rows = session.execute(text(
        "SELECT DISTINCT ON (check_id) check_id, rule_hash, revision, module, source, tenant_version, app_version, "
        "first_version_id::text AS first_version_id, first_seen_at, last_seen_at FROM rule_revisions "
        "WHERE tenant_id = CAST(:t AS uuid) AND (CAST(:ids AS text[]) IS NULL OR check_id = ANY(CAST(:ids AS text[]))) "
        "ORDER BY check_id, last_seen_at DESC, revision DESC"), {"t": str(tenant_id), "ids": check_ids})
    return {r.check_id: dict(r._mapping) for r in rows}


def history(session, tenant_id: str, check_id: str) -> list[dict]:
    rows = session.execute(text(_SELECT + "WHERE tenant_id = CAST(:t AS uuid) AND check_id = :c ORDER BY revision"),
                           {"t": str(tenant_id), "c": check_id})
    return [dict(r._mapping) for r in rows]


def backfill(session, tenant_id: str, batch: int = 50_000) -> dict:
    """One step of the back-fill (the nightly task calls it until ``done``): findings.rule_hash from
    details->>'rule_hash', snapshot_id from the manifest, the revision rows of the hashes found (numbered in the
    order the findings were created), then findings.rule_revision. Each statement touches at most ``batch`` rows;
    a second run changes nothing."""
    p = {"t": str(tenant_id), "b": int(batch)}
    out: dict[str, Any] = {}
    out["rule_hash"] = session.execute(text("""
        UPDATE findings f SET rule_hash = f.details->>'rule_hash'
         WHERE f.id IN (SELECT id FROM findings WHERE tenant_id = CAST(:t AS uuid) AND rule_hash IS NULL
                           AND details->>'rule_hash' IS NOT NULL LIMIT :b)"""), p).rowcount or 0
    out["snapshot_id"] = session.execute(text("""
        UPDATE findings f SET snapshot_id = m.id FROM snapshot_manifests m
         WHERE f.id IN (SELECT f2.id FROM findings f2 JOIN snapshot_manifests m2 ON m2.version_id = f2.version_id
                         WHERE f2.tenant_id = CAST(:t AS uuid) AND f2.snapshot_id IS NULL LIMIT :b)
           AND m.version_id = f.version_id AND m.tenant_id = f.tenant_id"""), p).rowcount or 0
    from checks import lifecycle
    from checks.runner import generated_rule_ids
    from api.services.version import APP_VERSION
    session.execute(text("SELECT pg_advisory_xact_lock(hashtext('rule_revisions:' || :t))"), p)
    new = session.execute(text("""
        SELECT DISTINCT ON (f.check_id, f.rule_hash) f.check_id, f.rule_hash, f.module, f.version_id::text AS vid,
               f.created_at
          FROM findings f
         WHERE f.tenant_id = CAST(:t AS uuid) AND f.rule_hash IS NOT NULL
           AND NOT EXISTS (SELECT 1 FROM rule_revisions r WHERE r.tenant_id = f.tenant_id
                            AND r.check_id = f.check_id AND r.rule_hash = f.rule_hash)
         ORDER BY f.check_id, f.rule_hash, f.created_at LIMIT :b"""), p).fetchall()
    out["revisions"] = len(new)
    if new:
        shipped, generated = lifecycle.shipped_rules(), generated_rule_ids()
        by_rule: dict[str, list] = {}
        for r in sorted(new, key=lambda r: (r.check_id, r.created_at, r.rule_hash)):
            by_rule.setdefault(r.check_id, []).append(r)
        rows = []
        for cid, group in by_rule.items():
            base = session.execute(text("SELECT COALESCE(max(revision), 0) FROM rule_revisions "
                                        "WHERE tenant_id = CAST(:t AS uuid) AND check_id = :c"),
                                   {"t": p["t"], "c": cid}).scalar()
            for i, r in enumerate(group, 1):
                src = "authored" if cid not in shipped else "generated" if cid in generated else "shipped"
                rows.append({"t": p["t"], "c": cid, "h": r.rule_hash, "n": base + i, "m": r.module, "s": src,
                             "av": APP_VERSION, "v": r.vid, "at": r.created_at})
        session.execute(text("""
            INSERT INTO rule_revisions (tenant_id, check_id, rule_hash, revision, module, source, app_version,
                                        first_version_id, first_seen_at, last_seen_at)
            VALUES (CAST(:t AS uuid), :c, :h, :n, :m, :s, :av, CAST(:v AS uuid), :at, :at)
            ON CONFLICT DO NOTHING"""), rows)
    out["rule_revision"] = session.execute(text("""
        UPDATE findings f SET rule_revision = r.revision FROM rule_revisions r
         WHERE f.id IN (SELECT id FROM findings WHERE tenant_id = CAST(:t AS uuid) AND rule_revision IS NULL
                           AND rule_hash IS NOT NULL LIMIT :b)
           AND r.tenant_id = f.tenant_id AND r.check_id = f.check_id AND r.rule_hash = f.rule_hash"""), p).rowcount or 0
    out["done"] = not any(out[k] >= batch for k in ("rule_hash", "snapshot_id", "revisions", "rule_revision"))
    return out

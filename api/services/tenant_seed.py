"""Per-tenant catalogues kept in step with the release: the rule catalogue (from the
shipped YAML rules) and the standard upload fields.

Migrations 023/024 seeded both only for a tenant that already existed when they
ran — on a fresh install the tenant is created afterwards, so the Rules and Field
mappings pages stayed empty, and rules added by later releases never appeared.
Run at API start for every tenant: adds what is missing, never changes a row a
customer has edited (rule on/off, field mapping).
"""

from __future__ import annotations

import importlib.util
import json
import logging
from functools import lru_cache
from pathlib import Path

from sqlalchemy import text

logger = logging.getLogger("meridian.tenant_seed")

_ROOT = Path(__file__).resolve().parents[2]


@lru_cache(maxsize=1)
def raw_rules() -> tuple[tuple[str, str, str, dict], ...]:
    """Every shipped YAML rule as (category, yaml file, module, full rule dict)."""
    from checks.rule_files import rule_files
    return _rules_of(rule_files())  # each file parsed once per process, shared with checks.lifecycle


def _rules_of(paths: list[Path]) -> tuple[tuple[str, str, str, dict], ...]:
    from checks.rule_files import parsed

    out = []
    for path in paths:
        category = path.parent.name
        doc = parsed(path)
        module = doc.get("module") or path.stem
        for r in doc.get("rules") or []:
            if isinstance(r, dict) and r.get("id"):
                out.append((category, f"{category}/{path.name}", module, r))
    return tuple(out)


def raw_rules_for(rule_id: str) -> tuple[tuple[str, str, str, dict], ...]:
    """The entries of ``raw_rules()`` for one rule id, parsing only the files that can hold it."""
    if raw_rules.cache_info().currsize:
        return tuple(e for e in raw_rules() if str(e[3]["id"]) == rule_id)
    from checks.rule_files import doc_module, files_with, rules_in_file
    return tuple((path.parent.name, f"{path.parent.name}/{path.name}", doc_module(path) or path.stem, r)
                 for path in files_with(rule_id) for r in rules_in_file(path, rule_id))


@lru_cache(maxsize=1)
def rule_catalogue() -> tuple[dict, ...]:
    return tuple({
        "rid": str(r["id"]), "module": module, "category": category,
        "name": f"{r['id']}: {r.get('message', r['id'])}"[:255],
        "description": str(r.get("why_it_matters") or r.get("message") or "")[:1000],
        "severity": r.get("severity", "medium"),
        "enabled": bool(r.get("enabled", True)),
        "conditions": json.dumps([{"field": r.get("field"), "check_class": r.get("check_class"),
                                   "dimension": r.get("dimension"), "pattern": r.get("pattern"),
                                   "domain_values": r.get("domain_values")}]),
        "source_yaml": source_yaml,
    } for category, source_yaml, module, r in raw_rules())


@lru_cache(maxsize=1)
def standard_fields() -> tuple[tuple[str, str, str, str], ...]:
    path = next((_ROOT / "db" / "migrations" / "versions").glob("024_*.py"))
    spec = importlib.util.spec_from_file_location("_m024_field_mappings", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return tuple(mod._STANDARD_FIELDS)


@lru_cache(maxsize=1)
def _m213():
    path = next((_ROOT / "db" / "migrations" / "versions").glob("213_*.py"))
    spec = importlib.util.spec_from_file_location("_m213_normalisation", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def seed_terms(conn, tenant_id: str) -> int:
    """The built-in material description abbreviations and unit words as active seed rows, from the lists of
    migration 213. Only for a tenant with no seed row at all: a word a customer retired stays retired."""
    conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tenant_id})
    if conn.execute(text("SELECT 1 FROM normalisation_terms WHERE tenant_id = CAST(:t AS uuid) AND origin = 'seed' "
                         "LIMIT 1"), {"t": tenant_id}).fetchone():
        return 0
    _m213().seed_tenant(conn, tenant_id)
    return len(_m213()._ABBREVIATIONS) + len(_m213()._UNITS)


def seed_tenant(conn, tenant_id: str) -> dict[str, int]:
    """Add the release's missing rules, standard fields and built-in words for one tenant (one transaction)."""
    conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tenant_id})
    have = {(rid, m) for rid, m in conn.execute(text(
        "SELECT split_part(name, ':', 1), module FROM rules WHERE tenant_id = :t"), {"t": tenant_id})}
    rules = [{**r, "tid": tenant_id} for r in rule_catalogue() if (r["rid"], r["module"]) not in have]
    if rules:
        conn.execute(text("""
            INSERT INTO rules (tenant_id, name, description, module, category, severity, enabled,
                               conditions, source_yaml, source)
            VALUES (:tid, :name, :description, :module, :category, :severity, :enabled,
                    CAST(:conditions AS jsonb), :source_yaml, 'yaml')
            ON CONFLICT (tenant_id, name, module) DO NOTHING
        """), rules)
    fields = conn.execute(text("""
        INSERT INTO field_mappings (tenant_id, module, standard_field, standard_label,
                                    customer_field, customer_label, data_type, is_mapped)
        SELECT :tid, m, f, l, f, l, d, false
          FROM unnest(CAST(:m AS text[]), CAST(:f AS text[]), CAST(:l AS text[]), CAST(:d AS text[])) AS x(m, f, l, d)
        ON CONFLICT (tenant_id, module, standard_field) DO NOTHING
    """), {"tid": tenant_id, **{k: [row[i] for row in standard_fields()] for i, k in enumerate("mfld")}}).rowcount
    return {"rules": len(rules), "field_mappings": fields, "terms": seed_terms(conn, tenant_id)}


def seed_all(engine) -> dict[str, dict[str, int]]:
    with engine.connect() as c:
        tenants = [str(t) for (t,) in c.execute(text("SELECT id FROM tenants"))]
    out = {}
    for tid in tenants:
        with engine.begin() as conn:
            out[tid] = seed_tenant(conn, tid)
    return out

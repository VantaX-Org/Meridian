"""Organisational layers of a rule: global, region, country (docs/phase2/W5-scale-aletheia-spec.md section 8).

A rule's effective definition for a record is the global definition, changed by the record's region entry if any, changed
by its country entry if any; the most specific layer wins. Which layer a record belongs to is decided by an
organisational field of the rule's own table: ``BUKRS`` (country from T001.LAND1), ``WERKS`` (country from T001W.LAND1), ``LAND1`` itself, or (wave 6) ``BWKEY``,
``VKORG``, ``EKORG`` (company code from T001K, TVKO, T024E, then T001.LAND1). ``checks.overrides.load_overrides`` turns each layer into explicit lists of those values, so the replay
bundle holds exactly what ran; ``variants`` makes one scoped copy of the rule per layer entry and ``merge`` puts the
results back into one, under the rule's own id.

Pure apart from ``load_for_overrides``, which reads the layer tables and the configuration snapshots.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from checks.base import CheckResult

ORG_FIELDS = ("BUKRS", "WERKS", "LAND1", "BWKEY", "VKORG", "EKORG")
# organisational field -> (its table, its key, the column that leads to a company code); the company code leads to T001.LAND1.
# A blank or unknown company code leaves the value unassigned: it stays in the global layer (W6 spec 6.1).
_VIA_COMPANY = {"BWKEY": ("T001K", "BWKEY"), "VKORG": ("TVKO", "VKORG"), "EKORG": ("T024E", "EKORG")}
LAYER_TABLES = ("T001", "T001W", "T001K", "TVKO", "T024E")
UNRESOLVED_KEY = "__layers_unresolved__"
_KIND_RANK = {"region": 0, "country": 1}


def org_field(columns: list[str], table: str) -> str | None:
    """``TABLE.FIELD`` of the table's organisational field (the order of ``ORG_FIELDS``) among ``columns`` (bare field
    names, or ``TABLE.FIELD`` of any table), or None: such a rule can only be set globally."""
    have = {c.rpartition(".")[2] for c in columns if "." not in c or c.partition(".")[0] == table}
    return next((f"{table}.{f}" for f in ORG_FIELDS if f in have), None)


def _scoped(applies: dict | None, field: str, values: list[str] | None, exclude: list[str] | None) -> dict | None:
    """``applies_when`` with ``field`` limited to ``values`` or kept off ``exclude``; None when the rule's own condition
    on that field uses operators and cannot be combined (the rule is then left unlayered)."""
    out = dict(applies or {})
    cur = out.get(field)
    if isinstance(cur, dict):
        return None
    if values is not None:
        out[field] = [v for v in values if cur is None or v in {str(c).strip() for c in cur}]
    elif cur is None:
        out[field] = {"not_in": sorted(exclude or [])}
    else:
        out[field] = [v for v in cur if str(v).strip() not in set(exclude or [])]
    return out


def variants(rule: dict, entries: list[dict], org_values: dict[str, list[str]]) -> list[dict]:
    """The rule as scoped copies, base first: the base rule over every value no entry covers, then one copy per entry,
    regions before countries (each sorted by layer code). A country's values leave its region's copy, so the record's most
    specific entry decides. Each copy keeps the rule's id and carries ``_layer`` (layer, kind, action, severity); a
    ``disable`` entry's copy also carries ``_layer.action == 'disable'``: the caller runs it to count the records that
    leave the population and drops its result. ``org_values`` maps a layer code to its values for an entry that lacks its
    own ``values``. A rule whose own scope on the organisational field uses operators is returned alone, unlayered."""
    rule = {k: v for k, v in rule.items() if k != "_layers"}  # a variant is never layered again
    live = [e for e in entries if e.get("field")]
    if not live:
        return [rule]
    field = live[0]["field"]
    if any(e["field"] != field for e in live):
        live = [e for e in live if e["field"] == field]  # one organisational field per rule
    ordered = sorted(live, key=lambda e: (_KIND_RANK.get(str(e.get("kind")), 0), str(e.get("layer"))))
    own = {id(e): [str(v).strip() for v in (e.get("values") or [] if e.get("values") is not None
                                            else org_values.get(str(e.get("layer")), []))] for e in ordered}
    countries = {v for e in ordered if e.get("kind") == "country" for v in own[id(e)]}
    covered = sorted({v for vs in own.values() for v in vs})
    base_applies = _scoped(rule.get("applies_when"), field, None, covered)
    if base_applies is None:
        return [rule]
    out = [{**rule, "applies_when": base_applies, "_layer": {"layer": "global", "kind": "global", "action": "base"}}]
    assigned = next((e["assigned"] for e in ordered if e.get("assigned") is not None), None)
    if assigned is not None:  # a probe over the values no country owns: counted in details.layer_unassigned, never reported
        probe = _scoped(rule.get("applies_when"), field, None, assigned)
        if probe is not None:
            out.append({**rule, "applies_when": probe, "_layer": {"layer": "unassigned", "kind": "global", "action": "unassigned"}})
    for e in ordered:
        vals = [v for v in own[id(e)] if e.get("kind") == "country" or v not in countries]
        applies = _scoped(rule.get("applies_when"), field, vals, None)
        action = e.get("action")
        copy = {**rule, "applies_when": applies,
                "_layer": {"layer": e.get("layer"), "kind": e.get("kind"), "action": action,
                           "severity": e.get("severity") if action == "severity" else None}}
        if action == "body" and isinstance(e.get("body"), dict):
            copy = {**copy, **{k: v for k, v in e["body"].items() if k not in ("id", "applies_when")},
                    "id": rule["id"], "applies_when": _merge_when(applies, e["body"].get("applies_when"))}
        if action == "severity" and e.get("severity"):
            copy["severity"] = e["severity"]
        out.append(copy)
    return out


def run_layered(rule: dict, run_one) -> tuple[dict, "CheckResult | None"]:  # noqa: F821
    """``checks.runner.run_rule`` for a rule that carries ``_layers``. ``run_one(variant) -> (rule, result | None)`` runs
    one scoped copy; the results come back as one result under the rule's id, and the rule returned is the rule as given
    (``_layers`` included, so ``logic_hash`` covers the layers). A rule no variant could be built for runs as it is."""
    base = {k: v for k, v in rule.items() if k != "_layers"}
    vs = variants(base, rule["_layers"], {})
    if len(vs) == 1 and "_layer" not in vs[0]:
        return run_one(base)
    results, first = [], None
    for v in vs:
        r_rule, res = run_one(v)
        first = first or r_rule
        if res is not None:
            res.details["_layer"] = v["_layer"]
            results.append(res)
    seen = {k: v for k, v in (first or base).items() if k not in ("_layer", "applies_when")}
    seen = {**seen, **({"applies_when": base["applies_when"]} if base.get("applies_when") else {}), "_layers": rule["_layers"]}
    return seen, (merge(base, results) if results else None)


def _merge_when(layer_scope: dict | None, body_when: dict | None) -> dict | None:
    """A body entry's own ``applies_when`` is added to the layer scope, the layer's condition on the field winning."""
    return {**(body_when or {}), **(layer_scope or {})}


def _cat(lists: list[list | None], sizes: list[int]) -> list | None:
    if all(x is None for x in lists):
        return None
    out: list = []
    for x, n in zip(lists, sizes):
        out.extend(x if x is not None else [None] * n)
    return out


def merge(rule: dict, results: list["CheckResult"]) -> "CheckResult":  # noqa: F821
    """One result under the rule's own id from the results of its variants (``details['_layer']`` marks which variant
    each came from). Counts are the sums; failing keys, values, context and input digests are concatenated in variant
    order, so they stay parallel. A ``disable`` variant's population is counted in ``details['layer_excluded']`` and is
    in no total. ``details['layers']`` lists each layer's own total and affected count. The severity is the base
    rule's; a layer's severity is in its ``layers`` entry. An error in any variant is returned as it is."""
    import pandas as pd

    from checks.base import MAX_FAILING_KEYS, pass_rate_of

    for r in results:
        if r.error:
            return r
    act = lambda r: (r.details.get("_layer") or {}).get("action")  # noqa: E731
    unassigned = [r for r in results if act(r) == "unassigned"]
    results = [r for r in results if act(r) != "unassigned"]
    live = [r for r in results if (r.details.get("_layer") or {}).get("action") != "disable"]
    gone = [r for r in results if (r.details.get("_layer") or {}).get("action") == "disable"]
    if not live:
        return results[0]
    base = next((r for r in live if (r.details.get("_layer") or {}).get("action") == "base"), live[0])
    out = base.model_copy(deep=True)
    total = sum(int(r.total_count) for r in live)
    affected = sum(int(r.affected_count) for r in live)
    keys_n = [len(r.failing_record_keys or []) for r in live]
    out.total_count, out.affected_count = total, affected
    out.passed, out.pass_rate = affected == 0, pass_rate_of(total, affected)
    keys = _cat([r.failing_record_keys for r in live], keys_n) or []
    out.failing_record_keys = keys[:MAX_FAILING_KEYS]
    for attr in ("failing_record_values", "failing_record_context", "record_fixes"):
        cat = _cat([getattr(r, attr) for r in live], keys_n)
        setattr(out, attr, None if cat is None else cat[:MAX_FAILING_KEYS])
    digests = _cat([r._input_digests for r in live], keys_n)
    out._input_digests = None if digests is None else digests[:MAX_FAILING_KEYS]
    out._input_fields = next((r._input_fields for r in live if r._input_fields), None)
    alls = [r._all_failing_keys for r in live if r._all_failing_keys is not None]
    out._all_failing_keys = pd.concat(alls, ignore_index=True) if alls else None
    fixes: dict[str, Any] = {}
    for r in live:
        fixes.update(r.value_fix_map or {})
    out.value_fix_map = fixes or None
    out.details = {k: v for k, v in base.details.items() if k != "_layer"}
    out.details["layers"] = [{"layer": (r.details.get("_layer") or {}).get("layer", "global"), "total": int(r.total_count),
                              "affected": int(r.affected_count),
                              **({"severity": r.details["_layer"]["severity"]} if (r.details.get("_layer") or {}).get("severity") else {})}
                             for r in live]
    if unassigned:
        out.details["layer_unassigned"] = int(unassigned[0].total_count)
    if gone:
        out.details["layer_excluded"] = {(r.details.get("_layer") or {}).get("layer", "?"): int(r.total_count) for r in gone}
    if affected > len(out.failing_record_keys):
        out.details["failing_keys_truncated"] = True
    out.severity = base.severity
    return out


# ── the stored layers, as overrides ──────────────────────────────────────────────────────────────────────────────

def frame_tables(frames) -> dict[str, list[dict]]:
    """Rows of the layer tables (``LAYER_TABLES``) of the run's own extract (small configuration tables), keyed by table, for
    ``load_for_overrides``. A table that is not a plain frame, or not extracted, is left out."""
    import pandas as pd

    out: dict[str, list[dict]] = {}
    for t in LAYER_TABLES:
        df = (getattr(frames, "frames", None) or {}).get(t)
        if isinstance(df, pd.DataFrame) and len(df):
            out[t] = df.rename(columns=lambda c, t=t: c[len(t) + 1:] if c.startswith(t + ".") else c).to_dict("records")
    return out


class Unresolved(list):
    """Layer codes that could not be resolved; ``needs`` maps each to the wave 6 tables to sync (empty for the older fields)."""

    needs: dict[str, list[str]]


def load_for_overrides(session, tables: dict[str, list[dict]] | None = None) -> tuple[dict[str, list[dict]], list[str]]:
    """``({rule id: [layer entry]}, unresolved layer codes)`` for ``checks.overrides.load_overrides``: each layer entry
    carries explicit organisational values, resolved from T001 and T001W of the configuration snapshots (``tables``, rows
    of the run's own extract, are the second source). A layer whose values cannot be resolved is named, not applied;
    the returned list carries ``needs``."""
    needs: dict[str, list[str]] = {}
    from sqlalchemy import text

    layers = {str(r["id"]): dict(r) for r in session.execute(text(
        "SELECT id, kind, code, countries FROM rule_layers WHERE tenant_id = CAST(current_setting('app.tenant_id', true) AS uuid)")).mappings().all()}
    if not layers:
        return {}, []
    entries = session.execute(text(
        "SELECT layer_id, rule_id, action, severity, body FROM rule_layer_entries WHERE tenant_id = CAST(current_setting('app.tenant_id', true) AS uuid) "
        "ORDER BY rule_id, layer_id")).mappings().all()
    if not entries:
        return {}, []
    cfg = _config_rows(session, tables)
    unresolved: set[str] = set()
    out: dict[str, list[dict]] = {}
    for e in entries:
        layer = layers.get(str(e["layer_id"]))
        if layer is None:
            continue
        field = _entry_field(session, e["rule_id"])
        if field is None:
            continue  # the rule's table has no organisational field: an old entry for a rule that moved
        values = resolve_values(field, layer["kind"], layer["code"], list(layer["countries"] or []), cfg)
        if values is None:
            unresolved.add(layer["code"])
            if m := missing_tables(field, cfg):
                needs[layer["code"]] = sorted(set(needs.get(layer["code"], [])) | set(m))
            continue
        entry = {"layer": layer["code"], "kind": layer["kind"], "field": field, "values": values, "action": e["action"],
                 "severity": e["severity"], "body": e["body"]}
        if field.rpartition(".")[2] in _VIA_COMPANY:  # every value some country owns, so the rest can be counted
            entry["assigned"] = sorted(_land_of(field.rpartition(".")[2], cfg) or {})
        out.setdefault(e["rule_id"], []).append(entry)
    codes = Unresolved(sorted(unresolved))
    codes.needs = needs
    return out, codes


def _land_of(field: str, cfg: dict[str, list[dict]]) -> dict[str, str] | None:
    """Value of an organisational field -> its country, for the three wave 6 fields (through their table, then T001);
    None when a table on the path is not known. A blank or unknown company code leaves the value out: it is unassigned."""
    table, key = _VIA_COMPANY[field]
    rows, companies = cfg.get(table), cfg.get("T001")
    if not rows or not companies:
        return None
    land = {str(c.get("BUKRS")).strip(): str(c.get("LAND1") or "").strip() for c in companies if c.get("BUKRS")}
    return {str(r[key]).strip(): land[b] for r in rows if r.get(key)
            if (b := str(r.get("BUKRS") or "").strip()) and land.get(b)}


def missing_tables(field: str, cfg: dict[str, list[dict]]) -> list[str]:
    """The tables a layer on ``field`` still needs (only the wave 6 fields name them; the older ones keep their message)."""
    f = field.rpartition(".")[2]
    return [t for t in (_VIA_COMPANY[f][0], "T001") if not cfg.get(t)] if f in _VIA_COMPANY else []


def resolve_values(field: str, kind: str, code: str, countries: list[str], cfg: dict[str, list[dict]]) -> list[str] | None:
    """The values of a layer on an organisational field, or None when a table that maps them to a country is not known."""
    lands = sorted(set(countries) if kind == "region" else {code})
    f = field.rpartition(".")[2]
    if f == "LAND1":
        return lands
    if f in _VIA_COMPANY:
        by = _land_of(f, cfg)
        return None if by is None else sorted(v for v, c in by.items() if c in lands)
    table, key = ("T001", "BUKRS") if f == "BUKRS" else ("T001W", "WERKS")
    rows = cfg.get(table)
    if not rows:
        return None
    return sorted({str(r.get(key)).strip() for r in rows if r.get(key) and str(r.get("LAND1") or "").strip() in lands})


def _config_rows(session, tables: dict[str, list[dict]] | None) -> dict[str, list[dict]]:
    from sqlalchemy import text

    cfg: dict[str, list[dict]] = {}
    try:
        for name, data in session.execute(text(
                "SELECT config_table, config_data FROM config_snapshots WHERE config_table IN ('T001', 'T001W', 'T001K', 'TVKO', 'T024E') "
                "AND tenant_id = CAST(current_setting('app.tenant_id', true) AS uuid) "
                "ORDER BY source = 'live' DESC, synced_at DESC")).fetchall():
            if isinstance(data, list) and data and name not in cfg:  # the live snapshot first
                cfg[name] = [r for r in data if isinstance(r, dict)]
    except Exception:  # noqa: BLE001 - no snapshots table in a unit test database
        session.rollback()
    for name, rows in (tables or {}).items():
        cfg.setdefault(name, rows)
    return cfg


def rule_org_field(rule: dict, dictionary) -> str | None:
    """The organisational field of the table the rule is about, or None: such a rule can only be set globally."""
    from checks.runner import rule_columns

    cols = rule_columns(rule) if rule.get("check_class") else []
    table = (rule.get("field") or (cols[0] if cols else "")).partition(".")[0]
    t = dictionary.table(table) if table and dictionary is not None else None
    return org_field(list(t.fields), table) if t else None


def _entry_field(session, rule_id: str) -> str | None:
    from checks.lifecycle import load_active_versions, shipped_rule
    from sap.ddic import get_dictionary

    hit = shipped_rule(rule_id)
    rule = hit[0] if hit else {**(load_active_versions(session).get(rule_id) or {}), "id": rule_id}
    return rule_org_field(rule, get_dictionary("s4hana"))

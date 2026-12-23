"""Layers read from Postgres, resolved to explicit lists and run (docs/phase2/W5-scale-aletheia-spec.md section 8.3).

Real: rule_layers, rule_layer_entries, config_snapshots (T001), the saved overrides. The check engine runs the variants
directly (checks.layers.variants and merge), so the test holds whatever state lane A's checks/overrides.py is in; the patch
that wires them into run_rule is tested in tests/checks/test_layers.py."""
from __future__ import annotations

import json
import os
import uuid

import pandas as pd
import pytest
from sqlalchemy import text

from tests import test_replay_support as sup

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")

T001 = [{"BUKRS": "1000", "LAND1": "ZA"}, {"BUKRS": "2000", "LAND1": "DE"}, {"BUKRS": "3000", "LAND1": "US"}]


@pytest.fixture
def eng():
    return sup.owner_engine()


@pytest.fixture
def tid(eng):
    return sup.tenant(eng)


def layerable() -> tuple[str, dict]:
    """A shipped, enabled rule whose table has an organisational field."""
    from checks import layers as L
    from checks.lifecycle import shipped_rules
    from sap.ddic import get_dictionary

    d = get_dictionary("s4hana")
    for rid, (r, _p) in shipped_rules().items():
        if r.get("enabled", True) and r.get("field") and (L.rule_org_field(r, d) or "").endswith("BUKRS"):
            return rid, r
    pytest.skip("no shipped rule on a BUKRS table")


def setup(eng, tid, *, with_t001=True):
    rid, rule = layerable()
    with eng.begin() as c:
        sup.as_tenant(c, tid)
        emea = c.execute(text("INSERT INTO rule_layers (tenant_id, kind, code, name, countries) VALUES (:t, 'region', 'EMEA', "
                              "'EMEA', ARRAY['ZA','DE']) RETURNING id::text"), {"t": tid}).scalar()
        za = c.execute(text("INSERT INTO rule_layers (tenant_id, kind, code, name) VALUES (:t, 'country', 'ZA', 'South Africa') "
                            "RETURNING id::text"), {"t": tid}).scalar()
        c.execute(text("INSERT INTO rule_layer_entries (tenant_id, layer_id, rule_id, action, severity) VALUES "
                       "(:t, :l, :r, 'severity', 'critical')"), {"t": tid, "l": emea, "r": rid})
        c.execute(text("INSERT INTO rule_layer_entries (tenant_id, layer_id, rule_id, action) VALUES (:t, :l, :r, 'disable')"),
                  {"t": tid, "l": za, "r": rid})
        if with_t001:
            sid = str(uuid.uuid4())
            c.execute(text("INSERT INTO sap_systems (id, tenant_id, name) VALUES (:s, :t, 'PRD')"), {"s": sid, "t": tid})
            c.execute(text("INSERT INTO config_snapshots (tenant_id, system_id, module, config_table, config_data, source) "
                           "VALUES (:t, :s, 'finance', 'T001', CAST(:d AS jsonb), 'live')"),
                      {"t": tid, "s": sid, "d": json.dumps(T001)})
    return rid, rule


def test_layers_resolve_to_explicit_company_codes_from_the_live_snapshot(eng, tid):
    from checks import layers as L

    rid, _ = setup(eng, tid)
    with sup.session(eng, tid) as s:
        by_rule, unresolved = L.load_for_overrides(s)
    assert unresolved == []
    got = {e["layer"]: e for e in by_rule[rid]}
    assert got["EMEA"]["values"] == ["1000", "2000"] and got["EMEA"]["action"] == "severity" and got["EMEA"]["severity"] == "critical"
    assert got["ZA"]["values"] == ["1000"] and got["ZA"]["action"] == "disable" and got["ZA"]["field"].endswith("BUKRS")


def test_a_layer_without_t001_is_named_not_guessed(eng, tid):
    from checks import layers as L

    rid, _ = setup(eng, tid, with_t001=False)
    with sup.session(eng, tid) as s:
        by_rule, unresolved = L.load_for_overrides(s)
        assert by_rule.get(rid) is None and set(unresolved) == {"EMEA", "ZA"}
        # the run's own extracted T001 is the second source
        by_rule2, unresolved2 = L.load_for_overrides(s, {"T001": T001})
    assert unresolved2 == [] and {e["layer"] for e in by_rule2[rid]} == {"EMEA", "ZA"}


def test_the_stored_layers_make_the_same_variants_and_totals(eng, tid):
    from checks import layers as L
    from checks.frames import TableFrames
    from checks.runner import run_rule
    from sap.ddic import get_dictionary

    rid, rule = setup(eng, tid)
    table, fld = rule["field"].split(".")
    with sup.session(eng, tid) as s:
        org = L.load_for_overrides(s)[0][rid]
    df = pd.DataFrame({f"{table}.BUKRS": ["1000", "1000", "2000", "3000"], rule["field"]: ["", "x", "", ""]})
    frames = TableFrames({table: df}, get_dictionary("s4hana"), module=rule.get("module"))
    _, plain = run_rule(rule, frames, {})
    vs = L.variants(rule, org, {})
    results = []
    for v in vs:
        _r, res = run_rule(v, frames, {})
        if res is not None:
            res.details["_layer"] = v["_layer"]
            results.append(res)
    merged = L.merge(rule, results)
    assert merged.check_id == rid
    # ZA (company code 1000) leaves the population: its two records are counted as excluded, not judged
    assert merged.details["layer_excluded"] == {"ZA": 2}
    assert merged.total_count == plain.total_count - 2


def test_entries_follow_their_layer_when_it_is_deleted(eng, tid):
    rid, _ = setup(eng, tid)
    with eng.begin() as c:
        sup.as_tenant(c, tid)
        c.execute(text("DELETE FROM rule_layers WHERE code = 'EMEA'"))
        assert c.execute(text("SELECT count(*) FROM rule_layer_entries WHERE tenant_id = :t"), {"t": tid}).scalar() == 1  # ZA's stays, EMEA's went

"""The finding contract of the SAP move slices (sap/dictionaries/migration/move_checks.yaml,
api/services/migration/move_checks.py, move_issues.py) and the data-declared registry and hooks (slice S7).

- every check id a slice can emit has a registry entry with every field filled and valid;
- the slices' own failing fixtures (tests/test_*_move.py), run through the one contract: every finding carries the
  contract, every (check, table) it emits is declared, its pass rate has a denominator that covers it, and the
  findings are the ones the slices gave before the contract (same ids, tables, levels, messages, counts, keys);
- the Cockpit object registry and the consistency and post-canonical hooks are read from YAML;
- move findings reach findings, finding_records and record_issues through the rule path (fake session).
"""
from __future__ import annotations

import fnmatch
import inspect
import re
from types import SimpleNamespace

import pandas as pd
import pytest

from api.services.migration import documents_move as dm
from api.services.migration import finance_move as fm
from api.services.migration import mapping_packs as mp
from api.services.migration import material_move as mm
from api.services.migration import move_checks as mc
from api.services.migration import move_issues as mi
from api.services.migration import move_join as mj
from api.services.migration import operations_move as om

MODELS = {"business_partner", "material", "finance", "documents", "operations"}


def _emittable() -> dict[str, set[str]]:
    """Every check id each slice can emit, read from where the checks live."""
    mat = set(re.findall(r'_finding\("([a-z_]+)"', inspect.getsource(mm)))
    refs = mp.canonical("documents").get("references") or {}
    docs = {r["id"] for r in mp.canonical("documents")["consistency"]} | \
        set(re.findall(r'"(DOC-[A-Z]+-[A-Z-]+)"', inspect.getsource(dm.consistency))) | \
        {f"DOC-REF-{k.split('.')[0]}-{k.split('.')[1]}".upper().replace("_", "-") for k in refs}
    return {"business_partner": {r["id"] for r in mp.canonical("business_partner")["consistency"]},
            "material": mat, "finance": set(fm.CHECKS), "documents": docs, "operations": set(om.CHECKS)}


# ── the registry ────────────────────────────────────────────────────────────


def test_every_model_with_a_consistency_hook_has_a_registry():
    hooked = {m for m in MODELS if (mp.canonical(m).get("hooks") or {}).get("consistency")}
    assert hooked == MODELS == set(mc.models())


@pytest.mark.parametrize("model", sorted(MODELS))
def test_every_emittable_check_has_a_complete_entry(model):
    for cid in sorted(_emittable()[model]):
        e = mc.entry(model, cid)
        blank = [f for f in mc.FIELDS if not str(e.get(f) or "").strip()]
        assert not blank, f"{model}.{cid} leaves {blank} blank"
        assert e["severity"] in mc.SEVERITIES and e["dimension"] in mc.DIMENSIONS
        assert e["rule_authority"] in mc.AUTHORITIES
        assert "[" not in e["source"], f"{model}.{cid}: an unexpanded citation in {e['source']}"
        if e["rule_authority"] == "s4hana_migration":
            assert "Migration Objects" in e["source"] and re.search(r"p\.\d", e["source"]), cid


@pytest.mark.parametrize("model", sorted(MODELS))
def test_no_registry_entry_describes_a_check_that_cannot_run(model):
    ids = _emittable()[model]
    for key in mc.model(model)["checks"]:
        assert any(fnmatch.fnmatchcase(i, key) for i in ids) if "*" in key else key in ids, f"{model}.{key}"


def test_a_per_key_error_is_critical_or_high_and_a_warning_medium_or_low():
    warn = {("material", "batch_flag_differs"), ("finance", "acquisition_differs_from_leading_area"),
            ("finance", "balance_from_items")}  # the checks the slices raise as level "warning"
    for model in ("material", "finance", "operations"):
        for cid in mc.model(model)["checks"]:
            sev = mc.entry(model, cid)["severity"]
            assert sev in (("medium", "low") if (model, cid) in warn else ("critical", "high")), cid
    for model in ("business_partner", "documents"):  # rule-shaped: every failure is an error
        assert all(mc.entry(model, c)["severity"] in ("critical", "high") for c in mc.model(model)["checks"])


def test_modules_are_meridian_objects():
    from api.services.migration.load_plan import OWNED_TABLES

    known = set(OWNED_TABLES) | {"accounts_receivable"}
    for m in MODELS:
        spec = mc.model(m)
        assert {spec["module"], *(spec.get("modules") or {}).values()} <= known, m
        assert set(spec.get("modules") or {}) <= set(mp.canonical(m)["tables"]), m


def test_an_unknown_check_is_refused():
    with pytest.raises(mc.RegistryError):
        mc.entry("material", "not_a_check")


# ── the slices' fixtures through the one contract ───────────────────────────


def _legacy(got: list[dict]) -> dict[tuple, tuple]:
    """move_join.findings before the contract (d33a7b0bb), keys uncapped: {(id, table, level): (message, failed,
    keys)}."""
    rows: dict[tuple, list] = {}
    for f in got:
        if "check" in f:
            r = rows.setdefault((f["check"], f["table"], f["level"]), [f["message"], 0, []])
            r[1] += 1
            r[2].append("|".join(map(str, f["key"])))
        elif not f.get("not_run") and f["failed"]:
            rows[(f["id"], f["table"], "error")] = [f["message"], f["failed"], list(f["keys"])]
    return {k: tuple(v) for k, v in rows.items()}


FIXTURES = {
    "material": ("tests.test_material_move", mm, ["test_consistency_finds_the_cross_view_breaks"]),
    "finance": ("tests.test_finance_move", fm, ["test_consistency_finds_the_cutover_breaks",
                                                "test_clearing_accounts_are_left_out_of_the_balance_check"]),
    "operations": ("tests.test_operations_move", om, ["test_consistency_finds_the_cutover_breaks",
                                                      "test_the_destination_s_rows_satisfy_the_references",
                                                      "test_bom_explosion_cycle"]),
    "documents": ("tests.test_documents_move", dm, ["test_consistency_passes_on_clean_data_and_names_what_breaks",
                                                    "test_round_trip_ecc_to_s4_and_back_reconciles"]),
    "business_partner": ("tests.test_master_data_move", mp,
                         ["test_consistency_rules_pass_on_clean_data_and_catch_a_one_sided_link",
                          "test_round_trip_ecc_to_s4_rows_and_back"]),
}


@pytest.mark.parametrize("model", sorted(FIXTURES))
def test_the_slices_fixtures_keep_their_findings_in_the_contract(model, monkeypatch):
    import importlib

    name, mod, tests = FIXTURES[model]
    suite = importlib.import_module(name)
    calls: list[tuple] = []
    orig = mod.consistency

    def spy(c, *a, **k):
        got = orig(c, *a, **k)
        args = inspect.signature(orig).bind(c, *a, **k).arguments
        calls.append((c, got, args.get("params") or {}, args.get("config") or {}))
        return got

    monkeypatch.setattr(mod, "consistency", spy)
    for t in tests:
        getattr(suite, t)()
    assert calls, f"{model}: the fixtures called no consistency"
    seen_failing = 0
    for c, got, params, config in calls:
        if mod is dm:  # documents also runs the partner rules through mapping_packs: keep the documents results
            got = [g for g in got if str(g.get("id", "")).startswith("DOC-")]
        if mod is mp and c.name != "business_partner":
            continue
        out = mc.shape(model, c, got, params, config)
        legacy = _legacy(got)
        assert {(f["id"], f["table"], f["level"]): (f["message"], f["failed"], tuple(f["keys"]))
                for f in out["findings"]} == {k: (v[0], v[1], tuple(v[2])) for k, v in legacy.items()}
        declared = {(cid, t) for cid, e in mc.model(model)["checks"].items() for t in e.get("tables") or []}
        for f in out["findings"]:
            seen_failing += 1
            assert all(str(f[x]).strip() for x in (*mc.FIELDS, "module")), f
            # the registry's message, filled from message_vars, is what the slice wrote: the interface's
            # catalogue translates that text by message_id (scripts/export_move_text.py)
            assert f["message"] == mc.message(model, f["id"], f["message_vars"]), f
            assert f["message_id"] == f"check.{model}.{mc.registry_key(model, f['id'])}" and f["cite"], f
            assert 0 < f["failed"] <= f["checked"] and 0 <= f["pass_rate"] < 100
            if declared:
                assert (f["id"], f["table"]) in declared, f"{model}: {f['id']} on {f['table']} is not declared"
        assert out["checks"] and out["rows_checked"] >= sum(f["failed"] for f in out["findings"])
        assert out["errors"] == sum(f["failed"] for f in out["findings"] if f["level"] == "error")
    assert seen_failing, f"{model}: the fixtures produced no finding"


def test_keys_are_never_cut():
    c = mp.Canonical("material")
    for t in c.model:
        c.frame(t)
    mats = [f"M{i:03d}" for i in range(25)]
    c.append("material_plant", pd.DataFrame({"material": mats, "plant": ["P1"] * 25}, dtype=object),
             pd.DataFrame({"material": ["s"] * 25, "plant": ["s"] * 25}, dtype=object))
    got = mj.findings(mp.shipped()["sap_material"], c)
    f = next(x for x in got["findings"] if x["id"] == "view_without_material")
    assert len(f["keys"]) == f["failed"] == 25 and f["checked"] == 25 and f["pass_rate"] == 0.0


def test_a_check_that_needs_what_is_not_given_is_reported_not_run():
    c = mp.Canonical("finance")
    got = mj.findings(mp.shipped()["sap_finance"], c)
    assert {"id": "asset_balance_in_gl", "table": "gl_balance",
            "reason": "needs the destination's T095 rows or the destination's T095B rows"} in got["not_run"]
    got = mj.findings(mp.shipped()["sap_finance"], c, {"T095": [{"KTANSW": "1000"}]})
    assert not any(n["id"] == "asset_balance_in_gl" for n in got["not_run"])


# ── the registry and hooks are data (slice S7) ──────────────────────────────


def test_objects_come_from_the_target_maps():
    for t in mj.TARGETS:
        tmap = mp._target_file(t)
        assert mj.SLICE[t] == tmap["slice"]
        assert set(mj.OBJECTS[t]) == set(tmap["objects"])
        for k, o in tmap["objects"].items():
            assert o["source"].startswith("[MO]"), f"{t}.{k} cites no source"
    assert mj.EXTERNAL["bp:customer"] == ("sap_master_data", "customer")
    assert dm.OBJECTS is mp._target_file("sap_documents")["objects"]


def test_to_canonical_has_no_model_branch_and_runs_the_declared_hook():
    src = inspect.getsource(mp)
    assert 'c.name == "documents"' not in src
    assert mp.canonical("documents")["hooks"]["post_canonical"] == {"call": "documents_move:open_documents",
                                                                     "report": "open"}
    assert mp.hook("documents_move:open_documents") is dm.open_documents


@pytest.mark.parametrize("ref", ["os:system", "..x:y", "documents_move:", "a.b:c"])
def test_a_hook_outside_the_migration_package_is_refused(ref):
    with pytest.raises((mp.PackError, AttributeError, ModuleNotFoundError)):
        mp.hook(ref)


def test_every_consistency_hook_takes_canonical_params_config():
    for m in MODELS:
        fn = mp.hook(mp.canonical(m)["hooks"]["consistency"])
        assert list(inspect.signature(fn).parameters)[:3] == ["c", "params", "config"], m


# ── record issues by the rule path ──────────────────────────────────────────


class _Session:
    def __init__(self):
        self.sql: list[tuple[str, dict]] = []

    def execute(self, sql, params=None):
        q = str(sql)
        self.sql.append((q, params or {}))
        return SimpleNamespace(rowcount=1, fetchall=lambda: [(True,), (False,)], scalar=lambda: None)


def test_move_findings_are_written_as_findings_records_and_issues(monkeypatch):
    import api.services.record_issues as ri

    stored: list = []
    monkeypatch.setattr(ri, "store_records", lambda s, t, v, results: stored.extend(results) or 3)
    c = mp.Canonical("material")
    for t in c.model:
        c.frame(t)
    c.append("material_plant", pd.DataFrame({"material": ["M1", "M2"], "plant": ["P1", "P1"]}, dtype=object),
             pd.DataFrame({"material": ["s", "s"], "plant": ["s", "s"]}, dtype=object))
    cons = mj.findings(mp.shipped()["sap_material"], c)
    s = _Session()
    out = mi.write(s, "t", "00000000-0000-0000-0000-000000000001", "sys-1", "material", "sap_material", "run-1", cons)
    cid = "move:material:view_without_material:material_plant"
    ins = [p for q, p in s.sql if q.lstrip().startswith("INSERT INTO findings")]
    assert [p["check_id"] for p in ins] == [cid]
    assert ins[0]["severity"] == "high" and ins[0]["module"] == "material_master" and ins[0]["total"] == 2
    rec = {r.check_id: r for r in stored}
    assert rec[cid].failing_record_keys == ["M1", "M2"] and rec[cid].grain == "material_plant"
    # passing checks that ran are stored empty, so their open issues resolve
    assert rec["move:material:header_incomplete:material"].failing_record_keys == []
    assert any("record_issues" in q and "ON CONFLICT (tenant_id, scope, check_id, record_key)" in q for q, _ in s.sql)
    assert any("'auto_resolved'" in q for q, _ in s.sql) and any("'reopened'" in q for q, _ in s.sql)
    assert out["status"] == "written" and out["created"] == 1 and out["failing_records"] == 3


def test_a_run_without_its_source_analysis_keeps_the_findings_on_the_dry_run():
    assert mi.store("t", SimpleNamespace(id="r"), "material", "sap_material", {"findings": []}) == {
        "status": "skipped", "reason": "no_source_run"}
    assert mi.store("t", SimpleNamespace(id="r", source_version_id="v"), "material", "p", None)["status"] == "skipped"

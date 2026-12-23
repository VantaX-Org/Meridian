"""Phase 2 wave 5 spine (docs/phase2/W5-scale-aletheia-spec.md section 17.1): settings defaults, migration chain and
row security, models for every new table, stub signatures, task names, beat entry and router registration.
No database needed; tests/test_migration_226_230_pg.py covers the real thing."""
from __future__ import annotations

import importlib
import inspect
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
VERSIONS = ROOT / "db/migrations/versions"
NEW_TABLES = {
    "226_rule_gate": ("rule_gate_reviews", "rule_gate_samples"),
    "227_rule_intent": ("rule_intent_checks", "rule_tests"),
    "228_attr_extraction": ("attr_extraction_runs", "attr_extractions", "attr_lexicon", "attr_sources"),
    "229_record_contracts": ("contract_record_runs", "contract_record_violations"),
    "230_rule_layers_packs": ("rule_layers", "rule_layer_entries", "rule_pack_exports", "rule_pack_imports",
                              "pack_signing_keys", "pack_trusted_keys"),
}


def test_settings_defaults(monkeypatch):
    from api.config import Settings

    for k in [k for k in __import__("os").environ if k.startswith("MERIDIAN_")]:
        monkeypatch.delenv(k)
    s = Settings(_env_file=None)
    assert (s.rule_gate, s.rule_gate_sample, s.rule_gate_min_low, s.rule_gate_min_precision) == ("enforce", 30, 0.80, 0.90)
    assert (s.rule_gate_min_evidence, s.rule_gate_provisional_days, s.rule_intent, s.rule_intent_tests) == (10, 90, True, 5)
    assert s.attr_extract is False and s.attr_model == "off"  # Aletheia extraction is OFF by default
    assert s.onprem_hosts == "ollama,aletheia,localhost,127.0.0.1"
    assert (s.attr_auto_confidence, s.attr_model_max_texts, s.attr_class_types) == (0.90, 20_000, "001")
    assert (s.record_contracts, s.contract_max_violations, s.delta_columnar) == (True, 50_000, True)
    assert (s.delta_columnar_max_rows, s.rule_layers, s.pack_allow_unsigned, s.duckdb_slots) == (200_000_000, False, False, 1)


@pytest.mark.parametrize("name,bad", [("MERIDIAN_RULE_GATE", "sometimes"), ("MERIDIAN_ATTR_MODEL", "openai")])
def test_bad_modes_are_refused(monkeypatch, name, bad):
    from api.config import Settings

    monkeypatch.setenv(name, bad)
    with pytest.raises(ValueError):
        Settings(_env_file=None)


def test_every_setting_is_in_env_example():
    env = (ROOT / ".env.example").read_text()
    names = re.findall(r'validation_alias="(MERIDIAN_[A-Z_]+)"', (ROOT / "api/config.py").read_text())
    w5 = [n for n in names if n.startswith(("MERIDIAN_RULE_GATE", "MERIDIAN_RULE_INTENT", "MERIDIAN_ATTR_", "MERIDIAN_ONPREM",
                                            "MERIDIAN_RECORD_CONTRACTS", "MERIDIAN_CONTRACT_MAX", "MERIDIAN_DELTA_COLUMNAR",
                                            "MERIDIAN_RULE_LAYERS", "MERIDIAN_PACK_ALLOW", "MERIDIAN_DUCKDB_SLOTS"))]
    assert len(w5) == 23 and [n for n in w5 if n not in env] == []


def test_migration_chain_and_forced_rls():
    chain = ["225"]
    for stem, tables in NEW_TABLES.items():
        src = (VERSIONS / f"{stem}.py").read_text()
        rev, down = re.search(r'^revision: str = "(\d+)"', src, re.M).group(1), re.search(r'^down_revision: .* = "(\d+)"', src, re.M).group(1)
        assert down == chain[-1] and rev == stem[:3]
        chain.append(rev)
        assert set(re.findall(r"CREATE TABLE (\w+)", src)) == set(tables)
        assert re.search(r"TABLES = \(", src) and all(f'"{t}"' in src for t in tables)
        assert "FORCE ROW LEVEL SECURITY" in src and "current_setting('app.tenant_id')::uuid" in src
        assert src.count("tenant_id uuid") + src.count("tenant_id uuid PRIMARY KEY") >= len(tables)


def test_every_table_has_a_model_with_a_tenant():
    from db.schema import Base

    for tables in NEW_TABLES.values():
        for t in tables:
            assert t in Base.metadata.tables and "tenant_id" in Base.metadata.tables[t].c, t
    assert "record_contract" in Base.metadata.tables["contracts"].c and "method" in Base.metadata.tables["extraction_changes"].c


STUBS = {
    "api.services.rule_gate": {
        "mode": "()", "candidate_hash": "(body)", "wilson_low": "(correct, judged)",
        "decide": "(correct, wrong, unsure, hits, census, th)", "thresholds": "(session, tenant_id)",
        "open_review": "(session, tenant_id, cand, actor=None, intent_id=None)",
        "fill_sample": "(session, tenant_id, review_id, sample, version_id)",
        "answer": "(session, tenant_id, review_id, answers, actor)", "top_up": "(session, tenant_id, review_id, actor)",
        "close": "(session, tenant_id, review_id, actor)", "require": "(session, tenant_id, cand)",
        "bind_rule": "(session, tenant_id, review_id, rule_id)", "revoke": "(session, tenant_id, rule_id, reason)",
        "passing_rules": "(session)", "grandfather": "(session, tenant_id)", "evidence": "(session, tenant_id, rule_id)",
        "list_reviews": "(session, tenant_id, *, status=None, module=None, source=None, limit=50, after=None)",
        "erase_subject": "(session, tenant_id, record_keys)"},
    "api.services.rule_tests": {
        "open_check": "(session, tenant_id, draft_id, description, actor)",
        "fill": "(session, tenant_id, intent_id, paraphrase, tests, version_id)",
        "answer": "(session, tenant_id, intent_id, answers, actor)",
        "approve": "(session, tenant_id, intent_id, actor, read_rule_text=False)", "get": "(session, tenant_id, intent_id)",
        "for_draft": "(session, tenant_id, draft_id, rule_hash)", "replay": "(session, tenant_id, rule_id, body)",
        "bind_rule": "(session, tenant_id, intent_id, rule_id)", "erase_subject": "(session, tenant_id, record_keys)"},
    "api.services.attr_extraction": {
        "sources": "(module)", "targets": "(con, session, tenant_id, version_id, module)", "parse": "(text, target, units)",
        "mine_lexicon": "(con, session, tenant_id, version_id, module)", "run": "(session, tenant_id, run_id)",
        "page": "(session, tenant_id, run_id, *, status='open', target=None, outcome=None, limit=50, after=None)",
        "for_object": "(session, tenant_id, module, object_key)",
        "decide": "(session, tenant_id, ids, action, corrected, actor)",
        "accept_bulk": "(session, tenant_id, run_id, target, method, actor)", "calibration": "(session, tenant_id, module)",
        "erase_subject": "(session, tenant_id, record_keys)"},
    "api.services.aletheia_extract": {"target": "()", "allowed": "(base_url)", "status": "()", "spans": "(texts, targets)"},
    "api.services.record_contracts": {
        "validate": "(record_contract, dictionary)", "compile_clauses": "(contract, dictionary, overrides)",
        "changed_rows": "(con, session, tenant_id, version_id, table, columns, batch_rows=200000)",
        "schema_drift": "(session, tenant_id, version_id, tables)", "stream_terms": "(session, tenant_id, version_id, contract)",
        "evaluate": "(session, tenant_id, version_id)", "backfill": "(session, tenant_id, contract_id, version_id)",
        "list_violations": "(session, tenant_id, contract_id, *, status='open', clause=None, limit=50, after=None)",
        "summary": "(session, tenant_id, contract_id)", "resolve": "(session, tenant_id, ids, action, note, actor)"},
    "api.services.rule_pack": {
        "canonical": "(doc)", "guard": "(doc, dictionary)",
        "build": "(session, tenant_id, *, pack_id, pack_version, name, description, layers, include)",
        "sign": "(session, tenant_id, doc)", "verify": "(session, tenant_id, doc)", "current": "(session, tenant_id, layers)",
        "diff": "(session, tenant_id, doc)", "import_pack": "(session, tenant_id, doc, actor, *, sections=None)",
        "overrides": "(session, tenant_id, *, rule_id=None)", "rule_layers": "(session, tenant_id, rule_id)"},
    "checks.layers": {"org_field": "(columns, table)", "variants": "(rule, entries, org_values)", "merge": "(rule, results)"},
}


def _sig(fn) -> str:
    """Parameter names and defaults only (annotations are not part of the contract)."""
    out, star = [], False
    for p in inspect.signature(fn).parameters.values():
        if p.kind is p.KEYWORD_ONLY and not star:
            out.append("*")
            star = True
        out.append(p.name if p.default is p.empty else f"{p.name}={p.default!r}")
    return "(" + ", ".join(out) + ")"


@pytest.mark.parametrize("module", sorted(STUBS))
def test_stub_signatures(module):
    m = importlib.import_module(module)
    for name, want in STUBS[module].items():
        assert _sig(getattr(m, name)) == want.replace('"', "'"), f"{module}.{name}"


def test_stubs_raise_until_a_lane_fills_them():
    from api.services import rule_gate

    with pytest.raises(NotImplementedError):
        rule_gate.passing_rules(None)
    assert rule_gate.mode() == "enforce" and rule_gate.PASSING == ("passed", "provisional", "grandfathered")
    c = rule_gate.Candidate("learned", "p1", "material_master", None, {})
    assert rule_gate.GateRequired({"id": "r"}).review == {"id": "r"} and c.source in rule_gate.SOURCES


def test_extraction_client_answers_no_target_until_lane_b():
    from api.services import aletheia_extract

    assert aletheia_extract.target() is None  # nothing can reach a model before the allowlist exists


def test_tasks_are_registered_disabled_and_scheduled():
    from workers.celery_app import celery_app
    from workers.scheduler import celery_app as _  # noqa: F401  (registers beat)

    names = {"workers.tasks.rule_gate.draw_sample": 2100, "workers.tasks.rule_gate.build_intent": 2100,
             "workers.tasks.rule_gate.reassess": 3900, "workers.tasks.attributes.run_extraction": 15000,
             "workers.tasks.record_contracts.evaluate": 2100, "workers.tasks.record_contracts.backfill": 7500}
    for n, hard in names.items():
        t = celery_app.tasks[n]
        assert t.time_limit == hard and t.soft_time_limit < hard
    assert celery_app.tasks["workers.tasks.rule_gate.reassess"].run() == {"status": "disabled"}
    assert celery_app.conf.beat_schedule["rule-gate-reassess-0220"]["task"] == "workers.tasks.rule_gate.reassess"


def test_routers_are_registered_and_empty():
    import api.main  # noqa: F401 — the routers are included without error
    from api.routes import attributes, rule_gate, rule_packs

    for m in (rule_gate, attributes):  # rule_packs is filled by lane C
        assert m.router.routes == []
    assert rule_packs.router.routes


def test_erasure_hook_skips_stubs_and_purge_names_the_new_tables():
    from api.services import purge, subject_requests

    from unittest.mock import MagicMock

    # every stub raises NotImplementedError and is skipped; a built lane runs against the mock session (rowcount 0)
    subject_requests._erase_w5(MagicMock(**{"execute.return_value.rowcount": 0}), "t", ["k"])
    tables = {t for t, _ in purge.DELETE_ORDER}
    assert {"rule_gate_samples", "rule_tests", "attr_extractions", "attr_extraction_runs", "contract_record_runs"} <= tables
    order = [t for t, _ in purge.DELETE_ORDER]
    assert order.index("attr_extractions") < order.index("attr_extraction_runs")

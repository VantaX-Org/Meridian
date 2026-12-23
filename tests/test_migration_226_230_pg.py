"""Migrations 226 to 230 against real Postgres (Phase 2 wave 5 spine; the specification numbers them 240 to 244):
forced RLS and tenant isolation on every new table, every UNIQUE and CHECK of sections 4.2, 5.4, 6.7, 7.4 and 8.2,
the two added columns, the widened remediation source check, and the downgrade and upgrade round trip."""
from __future__ import annotations

import os
import subprocess
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")

ROOT = Path(__file__).resolve().parents[1]
NEW_TABLES = (
    "rule_gate_reviews", "rule_gate_samples", "rule_intent_checks", "rule_tests", "attr_extraction_runs",
    "attr_extractions", "attr_lexicon", "attr_sources", "contract_record_runs", "contract_record_violations",
    "rule_layers", "rule_layer_entries", "rule_pack_exports", "rule_pack_imports", "pack_signing_keys",
    "pack_trusted_keys")


def _alembic(url: str, *args: str) -> None:
    r = subprocess.run(["alembic", *args], cwd=ROOT, capture_output=True, text=True,
                       env={**os.environ, "DATABASE_URL_MIGRATE": url, "PYTHONPATH": str(ROOT)})
    assert r.returncode == 0, r.stderr


@pytest.fixture(scope="module")
def eng():
    url = os.environ["MERIDIAN_TEST_DB_URL"]
    _alembic(url, "upgrade", "head")
    e = create_engine(url)
    yield e
    e.dispose()


def _as(c, tid: str) -> None:
    c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tid})


def _tenant(eng) -> str:
    t = str(uuid.uuid4())
    with eng.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:t, :t)"), {"t": t})
    return t


def _contract(c, t: str) -> str:
    return c.execute(text("INSERT INTO contracts (tenant_id, name, producer, consumer) VALUES (:t, 'c', 'p', 'q') "
                          "RETURNING id::text"), {"t": t}).scalar()


def _review(c, t: str, ref: str = "p1", h: str = "h1", source: str = "learned") -> str:
    return c.execute(text("INSERT INTO rule_gate_reviews (tenant_id, source, source_ref, module, rule_hash, rule_body) "
                          "VALUES (:t, :s, :r, 'material_master', :h, '{}'::jsonb) RETURNING id::text"),
                     {"t": t, "s": source, "r": ref, "h": h}).scalar()


def _intent(c, t: str, h: str = "h1") -> str:
    return c.execute(text("INSERT INTO rule_intent_checks (tenant_id, draft_id, module, rule_hash) "
                          "VALUES (:t, gen_random_uuid(), 'material_master', :h) RETURNING id::text"),
                     {"t": t, "h": h}).scalar()


def _run(c, t: str) -> str:
    return c.execute(text("INSERT INTO attr_extraction_runs (tenant_id, version_id, module) "
                          "VALUES (:t, gen_random_uuid(), 'material_master') RETURNING id::text"), {"t": t}).scalar()


def _layer(c, t: str, code: str = "EMEA") -> str:
    return c.execute(text("INSERT INTO rule_layers (tenant_id, kind, code, name) VALUES (:t, 'region', :c, 'x') "
                          "RETURNING id::text"), {"t": t, "c": code}).scalar()


def _seed(c, t: str) -> None:
    """One row in each new table, so a second tenant can be shown to read none of them."""
    k = {"t": t}
    rv = _review(c, t)
    c.execute(text("INSERT INTO rule_gate_samples (tenant_id, review_id, ordinal, key_hash) "
                   "VALUES (:t, :r, 1, '\\x01')"), {"t": t, "r": rv})
    it = _intent(c, t)
    c.execute(text("INSERT INTO rule_tests (tenant_id, intent_id, kind, key_hash) VALUES (:t, :i, 'real_fail', '\\x01')"),
              {"t": t, "i": it})
    run = _run(c, t)
    c.execute(text("INSERT INTO attr_extractions (tenant_id, run_id, module, key_hash, target_kind, target, method, outcome) "
                   "VALUES (:t, :r, 'material_master', '\\x01', 'field', 'MARA.NORMT', 'pattern', 'review')"),
              {"t": t, "r": run})
    c.execute(text("INSERT INTO attr_lexicon (tenant_id, module, target, token, value, confidence) "
                   "VALUES (:t, 'material_master', 'X', 'SS316', '1.4401', 0.96)"), k)
    c.execute(text("INSERT INTO attr_sources (tenant_id, module, file_id) VALUES (:t, 'material_master', gen_random_uuid())"), k)
    ct = _contract(c, t)
    c.execute(text("INSERT INTO contract_record_runs (tenant_id, contract_id, version_id) VALUES (:t, :c, gen_random_uuid())"),
              {"t": t, "c": ct})
    c.execute(text("INSERT INTO contract_record_violations (tenant_id, contract_id, clause_id, module, table_name, key_hash) "
                   "VALUES (:t, :c, 'c1', 'material_master', 'MARA', '\\x01')"), {"t": t, "c": ct})
    ly = _layer(c, t)
    c.execute(text("INSERT INTO rule_layer_entries (tenant_id, layer_id, rule_id, action) VALUES (:t, :l, 'MM013', 'disable')"),
              {"t": t, "l": ly})
    c.execute(text("INSERT INTO rule_pack_exports (tenant_id, pack_id, pack_version, sha256) VALUES (:t, 'p', '1', 's')"), k)
    c.execute(text("INSERT INTO rule_pack_imports (tenant_id, pack_id, pack_version, sha256) VALUES (:t, 'p', '1', 's')"), k)
    c.execute(text("INSERT INTO pack_signing_keys (tenant_id, key_id, public_key, private_key_enc) VALUES (:t, 'k', 'p', 'e')"), k)
    c.execute(text("INSERT INTO pack_trusted_keys (tenant_id, key_id, public_key, label) VALUES (:t, 'k', 'p', 'peer')"), k)


def test_tables_have_forced_rls(eng):
    a, b = _tenant(eng), _tenant(eng)
    with eng.begin() as c:
        _as(c, a)
        _seed(c, a)
        flags = c.execute(text("SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
                               "WHERE relname = ANY(:n) AND relnamespace = 'public'::regnamespace"),
                          {"n": list(NEW_TABLES)}).fetchall()
    assert {r[0] for r in flags} == set(NEW_TABLES)
    assert all(r[1] and r[2] for r in flags), [r for r in flags if not (r[1] and r[2])]
    with eng.connect() as c:
        c.execute(text("SET ROLE meridian_app"))
        try:
            for who, expect in ((b, 0), (a, 1)):
                c.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": who})
                for table in NEW_TABLES:
                    assert c.execute(text(f"SELECT count(*) FROM {table}")).scalar() == expect, (table, who == a)
        finally:
            c.execute(text("RESET ROLE"))
            c.rollback()


def _refused(c, sql: str, params: dict) -> None:
    with pytest.raises(IntegrityError):
        with c.begin_nested():
            c.execute(text(sql), params)


def test_unique_and_check_constraints(eng):
    t = _tenant(eng)
    with eng.begin() as c:
        _as(c, t)
        p = {"t": t}
        ins = "INSERT INTO rule_gate_reviews (tenant_id, source, source_ref, module, rule_hash, rule_body{x}) VALUES (:t, {v}, 'r', 'm', 'h', '{{}}'::jsonb{y})"
        # 4.2: source and status checks, candidate uniqueness, one verdict set, one key per review
        _refused(c, ins.format(x="", v="'bogus'", y=""), p)
        _refused(c, ins.format(x=", status", v="'learned'", y=", 'bogus'"), p)
        rv = _review(c, t, "r1", "h1")
        _refused(c, ins.format(x="", v="'learned'", y="").replace("'r'", "'r1'").replace("'h'", "'h1'"), p)
        _review(c, t, "r1", "h2")  # a changed body is a new candidate
        s = "INSERT INTO rule_gate_samples (tenant_id, review_id, ordinal, key_hash{x}) VALUES (:t, :r, 1, '\\x01'{y})"
        _refused(c, s.format(x=", verdict", y=", 'maybe'"), {**p, "r": rv})
        _refused(c, s.format(x=", origin", y=", 'other'"), {**p, "r": rv})
        c.execute(text(s.format(x="", y="")), {**p, "r": rv})
        _refused(c, s.format(x="", y=""), {**p, "r": rv})
        # 5.4
        it = _intent(c, t, "a")
        _refused(c, "INSERT INTO rule_intent_checks (tenant_id, draft_id, module, rule_hash, status) "
                    "VALUES (:t, gen_random_uuid(), 'm', 'h', 'done')", p)
        tst = "INSERT INTO rule_tests (tenant_id, intent_id, kind, key_hash{x}) VALUES (:t, :i, {k}, '\\x01'{y})"
        _refused(c, tst.format(x="", k="'made_up'", y=""), {**p, "i": it})
        _refused(c, tst.format(x=", expected", k="'real_fail'", y=", 'maybe'"), {**p, "i": it})
        c.execute(text(tst.format(x="", k="'real_fail'", y="")), {**p, "i": it})
        _refused(c, tst.format(x="", k="'real_fail'", y=""), {**p, "i": it})
        c.execute(text(tst.format(x="", k="'real_pass'", y="")), {**p, "i": it})  # same record, another kind
        # 6.7: one active run per version and module; enums
        run = _run(c, t)
        v = c.execute(text("SELECT version_id FROM attr_extraction_runs WHERE id = :r"), {"r": run}).scalar()
        _refused(c, "INSERT INTO attr_extraction_runs (tenant_id, version_id, module) VALUES (:t, :v, 'material_master')",
                 {**p, "v": v})
        c.execute(text("UPDATE attr_extraction_runs SET status = 'done' WHERE id = :r"), {"r": run})
        c.execute(text("INSERT INTO attr_extraction_runs (tenant_id, version_id, module) VALUES (:t, :v, 'material_master')"),
                  {**p, "v": v})
        _refused(c, "UPDATE attr_extraction_runs SET status = 'weird' WHERE id = :r", {"r": run})
        ax = ("INSERT INTO attr_extractions (tenant_id, run_id, module, key_hash, target_kind, target, method, outcome{x}) "
              "VALUES (:t, :r, 'm', '\\x01', {k}, 'X', 'pattern', {o}{y})")
        _refused(c, ax.format(x="", k="'table'", o="'review'", y=""), {**p, "r": run})
        _refused(c, ax.format(x="", k="'field'", o="'sure'", y=""), {**p, "r": run})
        _refused(c, ax.format(x=", status", k="'field'", o="'review'", y=", 'gone'"), {**p, "r": run})
        lx = "INSERT INTO attr_lexicon (tenant_id, module, target, token, value, confidence{x}) VALUES (:t, 'm', 'X', 'tok', 'v', 0.9{y})"
        c.execute(text(lx.format(x="", y="")), p)
        _refused(c, lx.format(x="", y=""), p)
        _refused(c, lx.format(x=", source", y=", 'robot'").replace("'tok'", "'tok2'"), p)
        _refused(c, "INSERT INTO attr_sources (tenant_id, module, kind, file_id) VALUES (:t, 'm', 'sap', gen_random_uuid())", p)
        # 7.4
        ct = _contract(c, t)
        vid = str(uuid.uuid4())
        cr = "INSERT INTO contract_record_runs (tenant_id, contract_id, version_id{x}) VALUES (:t, :c, :v{y})"
        _refused(c, cr.format(x=", status", y=", 'maybe'"), {**p, "c": ct, "v": vid})
        c.execute(text(cr.format(x="", y="")), {**p, "c": ct, "v": vid})
        _refused(c, cr.format(x="", y=""), {**p, "c": ct, "v": vid})
        cv = "INSERT INTO contract_record_violations (tenant_id, contract_id, clause_id, module, table_name, key_hash{x}) VALUES (:t, :c, 'c1', 'm', 'MARA', '\\x01'{y})"
        _refused(c, cv.format(x=", status", y=", 'lost'"), {**p, "c": ct})
        c.execute(text(cv.format(x="", y="")), {**p, "c": ct})
        _refused(c, cv.format(x="", y=""), {**p, "c": ct})
        # 8.2
        ly = _layer(c, t, "EMEA")
        _refused(c, "INSERT INTO rule_layers (tenant_id, kind, code, name) VALUES (:t, 'region', 'EMEA', 'dup')", p)
        _refused(c, "INSERT INTO rule_layers (tenant_id, kind, code, name) VALUES (:t, 'global', 'G', 'g')", p)
        le = "INSERT INTO rule_layer_entries (tenant_id, layer_id, rule_id, action) VALUES (:t, :l, 'MM013', {a})"
        _refused(c, le.format(a="'rewrite'"), {**p, "l": ly})
        c.execute(text(le.format(a="'severity'")), {**p, "l": ly})
        _refused(c, le.format(a="'disable'"), {**p, "l": ly})
        ex = "INSERT INTO rule_pack_imports (tenant_id, pack_id, pack_version, sha256{x}) VALUES (:t, 'p', '1', 's'{y})"
        _refused(c, ex.format(x=", signer", y=", 'self'"), p)
        c.execute(text(ex.format(x="", y="")), p)
        _refused(c, ex.format(x="", y=""), p)
        c.execute(text("INSERT INTO pack_signing_keys (tenant_id, key_id, public_key, private_key_enc) VALUES (:t, 'k', 'p', 'e')"), p)
        _refused(c, "INSERT INTO pack_signing_keys (tenant_id, key_id, public_key, private_key_enc) VALUES (:t, 'k2', 'p', 'e')", p)
        tk = "INSERT INTO pack_trusted_keys (tenant_id, key_id, public_key, label) VALUES (:t, 'k', 'p', 'peer')"
        c.execute(text(tk), p)
        _refused(c, tk, p)


def test_cascades_and_added_columns(eng):
    t = _tenant(eng)
    with eng.begin() as c:
        _as(c, t)
        rv, it, ly = _review(c, t), _intent(c, t), _layer(c, t)
        c.execute(text("INSERT INTO rule_gate_samples (tenant_id, review_id, ordinal, key_hash) VALUES (:t, :r, 1, '\\x01')"),
                  {"t": t, "r": rv})
        c.execute(text("INSERT INTO rule_tests (tenant_id, intent_id, kind, key_hash) VALUES (:t, :i, 'real_fail', '\\x01')"),
                  {"t": t, "i": it})
        c.execute(text("INSERT INTO rule_layer_entries (tenant_id, layer_id, rule_id, action) VALUES (:t, :l, 'R', 'disable')"),
                  {"t": t, "l": ly})
        for tbl, key, val in (("rule_gate_reviews", "id", rv), ("rule_intent_checks", "id", it), ("rule_layers", "id", ly)):
            c.execute(text(f"DELETE FROM {tbl} WHERE {key} = :v"), {"v": val})
        for tbl in ("rule_gate_samples", "rule_tests", "rule_layer_entries"):
            assert c.execute(text(f"SELECT count(*) FROM {tbl} WHERE tenant_id = :t"), {"t": t}).scalar() == 0, tbl  # the owner bypasses RLS
        ct = _contract(c, t)
        c.execute(text("UPDATE contracts SET record_contract = '{\"module\": \"material_master\"}'::jsonb WHERE id = :c"), {"c": ct})
        assert c.execute(text("SELECT record_contract->>'module' FROM contracts WHERE id = :c"), {"c": ct}).scalar() == "material_master"
        assert c.execute(text("SELECT data_type FROM information_schema.columns WHERE table_name = 'extraction_changes' "
                              "AND column_name = 'method'")).scalar() == "text"
        assert "attribute_extraction" in c.execute(text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'ck_remediation_items_source'")).scalar()


def test_zz_downgrade_and_upgrade_round_trip(eng):
    url = os.environ["MERIDIAN_TEST_DB_URL"]
    for rev in ("229", "228", "227", "226", "225"):
        _alembic(url, "downgrade", rev)
    with eng.connect() as c:
        left = {r[0] for r in c.execute(text("SELECT relname FROM pg_class WHERE relname = ANY(:n) "
                                             "AND relnamespace = 'public'::regnamespace"),
                                        {"n": list(NEW_TABLES)}).fetchall()}
        assert not left, left
        assert not c.execute(text("SELECT 1 FROM information_schema.columns WHERE (table_name, column_name) IN "
                                  "(('contracts', 'record_contract'), ('extraction_changes', 'method'))")).first()
        assert "attribute_extraction" not in c.execute(text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'ck_remediation_items_source'")).scalar()
    _alembic(url, "upgrade", "head")

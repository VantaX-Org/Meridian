"""scripts/verify_phase2_on_snapshot.py against a sealed version shaped as production holds it (``TABLE.FIELD``
columns, a CABN without ATEIN and ATSON): every reader passes or is skipped with a reason, and nothing is written.
Needs MERIDIAN_TEST_DB_URL."""
import importlib.util
import sys
import uuid
from pathlib import Path

from sqlalchemy import text

from api.config import settings
from api.services import readiness_forecast, storage
from tests import attr_support
from tests import workflow_seed as seed
from tests.cutover_pg_support import PG, session
from tests.snapshot_support import seal_all, sealed

pytestmark = PG


def _script():
    spec = importlib.util.spec_from_file_location(
        "verify_phase2_on_snapshot", Path(__file__).resolve().parents[1] / "scripts" / "verify_phase2_on_snapshot.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_every_reader_passes_on_a_qualified_snapshot_and_nothing_is_written(monkeypatch, tmp_path, capsys):
    eng = seed.engine()
    tid, vid = seed.seed_tenant(eng)["tid"], str(uuid.uuid4())
    keys = sealed(monkeypatch, tmp_path, attr_support.tables(cabn_flags=False), tenant=tid, version=vid, catalogue=False)
    with session(eng, tid) as s:
        seal_all(s, tmp_path, tid, vid, keys)
        s.commit()
    files = {p: p.stat().st_mtime_ns for p in (tmp_path / "store").rglob("*.parquet")}
    for obj, name in ((storage, "upload_file"), (storage, "delete_file"), (readiness_forecast, "_run_and_records")):
        if hasattr(obj, name):
            monkeypatch.setattr(obj, name, getattr(obj, name))  # the script replaces these: put them back afterwards
    monkeypatch.setattr(settings, "attr_model", "off")
    monkeypatch.setattr("workers.db.get_sync_engine", lambda: eng)
    monkeypatch.setattr(sys, "argv", ["verify", "--tenant", tid, "--version", vid])
    mod = _script()
    with eng.connect() as c:
        before = c.execute(text("SELECT xact_commit FROM pg_stat_database WHERE datname = current_database()")).scalar()
        rows_before = c.execute(text("SELECT count(*) FROM attr_lexicon WHERE tenant_id = CAST(:t AS uuid)"), {"t": tid}).scalar()
    code = mod.main()
    out = capsys.readouterr().out
    by = {name: (status, detail) for name, status, detail in mod.RESULTS}
    assert code == 0 and not [n for n, (st, _) in by.items() if st == "FAIL"], out
    passed = {n for n, (st, _) in by.items() if st == "PASS"}
    assert {"attr_extraction: targets, texts and gaps (deterministic stages)", "normalisation: MAKT descriptions by language",
            "readiness_forecast: organisational units", "record_contracts: full_rows, changed_rows, schema_drift",
            "delta_extraction: columnar comparison side query", "key_forecast: key and group columns"} <= passed, out
    for n in ("rule_precision: standing decisions, review queue and open issues (the measure reads)",
              "rule_pack: layers, overrides and one rule's layer view"):
        assert by[n][0] == "PASS", out
    assert by["ledger_carry: what carry-forward would classify for this version (read part)"][0] in ("PASS", "SKIP"), out
    assert "400 texts" in by["attr_extraction: targets, texts and gaps (deterministic stages)"][1]
    assert "Nothing was written." in out and before is not None
    assert {p: p.stat().st_mtime_ns for p in (tmp_path / "store").rglob("*.parquet")} == files  # no object touched
    with eng.connect() as c:
        assert c.execute(text("SELECT count(*) FROM attr_lexicon WHERE tenant_id = CAST(:t AS uuid)"), {"t": tid}).scalar() == rows_before


def test_a_write_through_the_script_s_session_is_refused(monkeypatch):
    from workers.db import tenant_session

    eng = seed.engine()
    tid = seed.seed_tenant(eng)["tid"]
    s = tenant_session(eng, tid)
    _script().read_only(s)
    try:
        s.execute(text("DELETE FROM attr_lexicon WHERE tenant_id = CAST(:t AS uuid)"), {"t": tid})
        raise AssertionError("a write passed")
    except Exception as e:  # noqa: BLE001
        assert "read-only" in str(e)
    finally:
        s.rollback()
        s.close()

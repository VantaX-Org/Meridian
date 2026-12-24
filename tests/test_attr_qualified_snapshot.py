"""Attribute extraction over sealed tables as production holds them: Parquet objects whose columns are named
``TABLE.FIELD`` (``MAKT.SPRAS``), language key the internal ``E``, and a CABN without ATEIN and ATSON. The real
``columnar.table_view`` reads the objects; the model is off, so every value comes from the deterministic stages."""
import io
import uuid

import duckdb
import pyarrow.parquet as pq
import pytest
from sqlalchemy import text

from api.config import settings
from api.services import attr_extraction as svc
from api.services import columnar
from tests import attr_support
from tests.cutover_pg_support import PG
from tests.snapshot_support import sealed

MOD = "material_master"


@pytest.fixture
def store(monkeypatch, tmp_path):
    sealed(monkeypatch, tmp_path, attr_support.tables(cabn_flags=False))
    monkeypatch.setattr(settings, "attr_model", "off")


def test_a_plain_field_name_is_not_a_stored_column(store):
    """The fault this file guards: stored columns are qualified, so SQL in SAP field names needs ``bare=True``."""
    with columnar.connect() as con:
        raw = columnar.table_view(con, None, "t", "v", "MAKT", view="raw")
        assert [d[0] for d in con.execute(f"SELECT * FROM {raw} LIMIT 0").description] == ["MAKT.MATNR", "MAKT.SPRAS", "MAKT.MAKTX"]
        with pytest.raises(duckdb.BinderException):
            con.execute(f"SELECT SPRAS FROM {raw}")
        view = columnar.table_view(con, None, "t", "v", "MAKT", view="plain", bare=True)
        assert con.execute(f"SELECT DISTINCT SPRAS FROM {view}").fetchall() == [("E",)]


def test_the_deterministic_stages_run_on_qualified_tables(store, monkeypatch):
    monkeypatch.setattr(svc, "_languages", lambda s, t: ["E"])
    monkeypatch.setattr(svc, "_class_types", lambda s=None, t=None: ["001"])
    with columnar.connect() as con:
        tgts = svc.targets(con, None, "t", "v", MOD)
        colour = next(t for t in tgts if t["kind"] == "characteristic")
        # CABN holds no ATEIN here: read as single-value, the cautious side
        assert colour["name"] == "COLOUR" and colour["single"] and sorted(colour["values"]) == ["BLUE", "RED"]
        svc._pairs(con, tgts)
        assert con.execute("SELECT count(*) FROM attr_texts").fetchone() == (400,)
        assert con.execute("SELECT count(*) FROM attr_pairs WHERE target = '0000000100' AND existing IS NULL").fetchone() == (100,)
        idx, u = svc._index(tgts), svc.units()
        parsed = svc._parse_all(svc._distinct(con), idx, {}, u)
        got = {(obj, t["id"]): m for obj, t, m in svc._merged(con, parsed, idx, u, settings.attr_auto_confidence, {})}
    assert got[("M0400", "0000000100")]["value"] == "RED" and got[("M0400", "0000000100")]["outcome"] in ("proposed", "review")
    assert got[("M0001", "0000000100")]["outcome"] == "conflict"  # stores BLUE, the text says RED
    assert got[("M0400", "MARA.BRGEW")]["value_num"] == 2.5


@PG
def test_a_whole_run_writes_the_artefact_from_qualified_tables(store, monkeypatch):
    from tests import workflow_seed as seed
    from tests.cutover_pg_support import session

    eng = seed.engine()
    tid, rid = seed.seed_tenant(eng)["tid"], str(uuid.uuid4())
    with seed.tenant_conn(eng, tid) as c:
        c.execute(text("INSERT INTO attr_extraction_runs (id, tenant_id, version_id, module, status) "
                       "VALUES (:r, :t, :v, :m, 'queued')"), {"r": rid, "t": tid, "v": str(uuid.uuid4()), "m": MOD})
    put = {}
    monkeypatch.setattr("api.services.storage.upload_file", lambda bucket, key, data, *a, **k: put.update({key: data}))
    with session(eng, tid) as s:
        out = svc.run(s, tid, rid)
        assert out["status"] == "done" and out["counts"]["texts"] == 400 and out["counts"]["gaps"] >= 100
        assert out["counts"]["conflict"] >= 1 and out["counts"]["model_sent"] == 0
        rows = pq.read_table(io.BytesIO(put[out["object_key"]])).to_pylist()
        colour = [r for r in rows if r["target"] == "0000000100"]
        assert len(colour) == 101 and {r["value"] for r in colour} == {"RED"} and {r["language"] for r in colour} == {"E"}
        assert s.execute(text("SELECT status FROM attr_extraction_runs WHERE id = CAST(:r AS uuid)"), {"r": rid}).scalar() == "done"


def test_a_version_without_mara_still_builds_texts(monkeypatch, tmp_path):
    """Production version 174c7c7b held no MARA: the MARA field sources drop out, MAKT texts remain."""
    t = attr_support.tables(cabn_flags=False)
    t.pop("MARA")
    sealed(monkeypatch, tmp_path, t)
    monkeypatch.setattr(settings, "attr_model", "off")
    monkeypatch.setattr(svc, "_languages", lambda s, t: ["E"])
    monkeypatch.setattr(svc, "_class_types", lambda s=None, t=None: ["001"])
    with columnar.connect() as con:
        svc._pairs(con, svc.targets(con, None, "t", "v", MOD))
        assert con.execute("SELECT count(*) FROM attr_texts WHERE source LIKE 'MARA.%'").fetchone() == (0,)
        assert con.execute("SELECT count(*) FROM attr_texts WHERE source = 'MAKT.MAKTX'").fetchone()[0] > 0

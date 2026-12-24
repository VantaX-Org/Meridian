"""Erasure removes the subject's rows from the stored run artefact (W6 spec 7.1). Needs MERIDIAN_TEST_DB_URL; the object
store is replaced by a dict."""
import hashlib
import io
import uuid

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from sqlalchemy import text

from api.services import attr_extraction as svc
from api.services import storage
from tests import workflow_seed as seed
from tests.cutover_pg_support import PG, session

pytestmark = PG
MOD = "material_master"


def _artefact(keys: list[str]) -> bytes:
    rows = [{"object_key": k, "target_kind": "characteristic", "target": "T1", "target_name": "COLOUR", "value": "RED",
             "value_num": None, "unit": None, "source": "MAKT.MAKTX", "language": "E", "span_start": 0, "span_end": 3,
             "span_text": "red", "method": "allowed_value", "confidence": 0.9, "outcome": "proposed", "existing_value": None}
            for k in keys]
    buf = io.BytesIO()
    pq.write_table(pa.Table.from_pylist(rows, schema=svc._artefact_schema()), buf)
    return buf.getvalue()


def _setup(eng, tid, store, monkeypatch, keys):
    rid = str(uuid.uuid4())
    key = f"attrs/{tid}/{rid}/proposals.parquet"
    data = _artefact(keys)
    store[key] = data
    with seed.tenant_conn(eng, tid) as c:
        c.execute(text("INSERT INTO attr_extraction_runs (id, tenant_id, version_id, module, status, object_key, sha256, counts) "
                       "VALUES (:r, :t, :v, :m, 'done', :k, :s, '{}')"),
                  {"r": rid, "t": tid, "v": str(uuid.uuid4()), "m": MOD, "k": key, "s": hashlib.sha256(data).hexdigest()})
    monkeypatch.setattr(storage, "download_file", lambda b, k: store[k])
    monkeypatch.setattr(storage, "upload_file", lambda b, k, d, *a, **kw: store.__setitem__(k, d))
    return rid, key


def _keys(store, key):
    return pq.read_table(io.BytesIO(store[key]))["object_key"].to_pylist()


def test_erasure_rewrites_the_artefact_and_a_second_erasure_is_a_no_op(monkeypatch):
    eng = seed.engine()
    w = seed.seed_tenant(eng)
    store: dict = {}
    rid, key = _setup(eng, w["tid"], store, monkeypatch, ["M1", "M2", "M3", "M1"])
    old = store[key]
    with session(eng, w["tid"]) as s:
        svc.erase_subject(s, w["tid"], ["MATNR=M1"])  # the record key form of an erasure request
        s.commit()
        assert _keys(store, key) == ["M2", "M3"]  # the other rows are intact
        sha, counts = s.execute(text("SELECT sha256, counts FROM attr_extraction_runs WHERE id = CAST(:r AS uuid)"), {"r": rid}).one()
        assert sha == hashlib.sha256(store[key]).hexdigest() != hashlib.sha256(old).hexdigest()
        assert counts["proposed"] == 2 and counts["by_method"] == {"allowed_value": 2}
        again = store[key]
        svc.erase_subject(s, w["tid"], ["MATNR=M1", "M1"])
        assert store[key] is again  # nothing to remove: not rewritten
        assert s.execute(text("SELECT sha256 FROM attr_extraction_runs WHERE id = CAST(:r AS uuid)"), {"r": rid}).scalar() == sha
        # another tenant's artefact is never read
        other = seed.seed_tenant(eng)
        _, okey = _setup(eng, other["tid"], store, monkeypatch, ["M1"])
        svc.erase_subject(s, w["tid"], ["M1"])
        assert _keys(store, okey) == ["M1"]
        s.rollback()


def test_a_storage_failure_fails_the_erasure(monkeypatch):
    eng = seed.engine()
    w = seed.seed_tenant(eng)
    store: dict = {}
    _setup(eng, w["tid"], store, monkeypatch, ["M1"])

    def boom(*a, **k):
        raise OSError("object store down")

    monkeypatch.setattr(storage, "upload_file", boom)
    with session(eng, w["tid"]) as s:
        with pytest.raises(OSError):
            svc.erase_subject(s, w["tid"], ["M1"])
        s.rollback()

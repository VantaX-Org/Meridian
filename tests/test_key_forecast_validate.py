"""materialise, validate and agree of the key forecast (docs/phase2/W2-semantic-spec.md section 16), without Postgres.

The result files live on a local filesystem (MERIDIAN_SNAPSHOT_FS) and the few queries the three functions run on the
session are answered by a fake, so the DuckDB the mapping is built and checked with is the real one."""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from api.config import settings
from api.services import columnar, key_forecast as kf

S = str(uuid.UUID(int=1))
RUN = str(uuid.UUID(int=2))
PREFIX = "staging/t/_keymaps/run/"
KEY = "KNA1.KUNNR"


class _Rows(list):
    def fetchall(self):
        return list(self)

    def first(self):
        return self[0] if self else None


class _Session:
    def __init__(self, overrides):
        self.overrides = overrides  # (source_key, action, target_key) of the confirmed ones
        self.writes: list[tuple[str, dict]] = []

    def execute(self, stmt, params=None):
        sql = " ".join(str(stmt).split())
        if "FROM key_mapping_overrides" in sql:
            if "SELECT object," in sql:
                return _Rows((("customer", S, k, tk, None) for k, a, tk in self.overrides if a == "map_to_existing"))
            if "action, target_key FROM" in sql:
                return _Rows(((S, k, a, tk) for k, a, tk in self.overrides))
            return _Rows(((S, k) for k, _a, _t in self.overrides))
        self.writes.append((sql, params or {}))
        return _Rows()


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MERIDIAN_SNAPSHOT_FS", f"local:{tmp_path / 'fs'}")
    monkeypatch.setattr(settings, "duckdb_temp_dir", str(tmp_path / "duck"))
    monkeypatch.setattr(kf, "_audit", lambda *a, **k: None)
    run = SimpleNamespace(id=RUN, result_prefix=PREFIX, inputs={"target": {"version_id": "v"}}, ranges=[])
    scen = SimpleNamespace(id=str(uuid.UUID(int=3)), objects=["customer"], name="plant merge", status="forecast",
                           target_system_id=str(uuid.UUID(int=4)))
    monkeypatch.setattr(kf, "_get_row", lambda *a, **k: scen)
    monkeypatch.setattr(kf, "_newest_done_run", lambda *a, **k: run)
    monkeypatch.setattr(kf, "get_scenario", lambda *a, **k: {"status": "agreed"})
    monkeypatch.setattr(columnar, "table_view", lambda *a, **k: (_ for _ in ()).throw(LookupError("no target table")))

    def put(rows, rules):
        """rows: (key, class, group, needs_decision); rules: {group: (strategy, offset)} confirmed for the source."""
        t = pa.table({KEY: [r[0] for r in rows], "source_system_id": [S] * len(rows), "class": [r[1] for r in rows],
                      "group_value": [r[2] for r in rows], "needs_decision": [r[3] for r in rows]})
        path = tmp_path / "fs" / settings.minio_bucket_uploads / PREFIX / "customer.parquet"
        path.parent.mkdir(parents=True, exist_ok=True)
        pq.write_table(t, path)
        monkeypatch.setattr(kf, "_effective_rules", lambda *a, **k: {S: {g: {"strategy": s, "params": {"offset": o}}
                                                                          for g, (s, o) in rules.items()}})

    return SimpleNamespace(put=put, run=run, scen=scen, tmp=tmp_path)


def codes(v):
    return {x["code"] for x in v["violations"]}


def check(env, rows, rules, overrides=()):
    env.put(rows, rules)
    return kf.validate(_Session(list(overrides)), "t", env.scen.id)


def test_materialise_applies_rules_and_overrides_in_order(env, tmp_path):
    env.put([("0000000001", "free", "G1", False), ("0000000002", "different_object", "G1", False),
             ("0000000003", "same_object", "G1", False), ("0000000004", "different_object", "G1", True)],
            {"G1": ("offset", 10)})
    out = kf.materialise(_Session([("0000000004", "new_number", "0000000500")]), "t", env.scen.id)
    assert out["objects"] == {"customer": 4}
    t = pq.read_table(tmp_path / "fs" / settings.minio_bucket_uploads / PREFIX / "mapping.customer.parquet").to_pylist()
    got = {r[KEY]: (r["target_key"], r["basis"]) for r in t}
    assert got == {"0000000001": ("0000000011", "rule:offset"), "0000000002": ("0000000012", "rule:offset"),
                   "0000000003": ("0000000003", "same_object"), "0000000004": ("0000000500", "override:new_number")}


def test_validate_catches_each_violation(env, monkeypatch):
    ok = ("0000000001", "free", "G1", False)
    assert check(env, [ok], {"G1": ("offset", 10)})["ok"] is True
    # two sources, one target: a rule and an override land on the same number
    v = check(env, [ok, ("0000000002", "different_object", "G1", True)], {"G1": ("offset", 10)},
              [("0000000002", "new_number", "0000000011")])
    assert "two_sources_one_target" in codes(v)
    # a number too long for the field: the rule would overflow it
    assert "key_too_long" in codes(check(env, [ok], {"G1": ("offset", 9_999_999_999)}))
    # inside an internal interval the target counter has not reached yet
    env.run.ranges = [{"object": "customer", "EXTERNIND": "", "issued_to": 5, "TONUMBER": "0000000999"}]
    assert "target_in_internal_ahead" in codes(check(env, [ok], {"G1": ("offset", 10)}))
    env.run.ranges = []
    # a record a person must decide, with nothing confirmed for it
    v = check(env, [ok, ("0000000007", "different_object", "G1", True)], {"G1": ("offset", 10)})
    assert "decision_missing" in codes(v)
    # a group no confirmed rule covers
    v = check(env, [ok, ("0000000008", "different_object", "G2", False)], {"G1": ("offset", 10)})
    assert "group_without_rule" in codes(v)
    # a new number the target already holds
    env.put([ok], {"G1": ("offset", 10)})
    monkeypatch.setattr(columnar, "table_view", lambda con, session, tid, vid, table, view=None, **k:
                        (con.register(view, pa.table({KEY: ["0000000011"]})), view)[1])
    assert "target_exists" in codes(kf.validate(_Session([]), "t", env.scen.id))


def test_agree_refuses_until_valid_then_publishes_exceptions(env):
    rows = [("0000000001", "free", "G1", False), ("0000000002", "different_object", "G1", False),
            ("0000000009", "different_object", "G2", True)]
    env.put(rows, {"G1": ("offset", 10)})
    s = _Session([("0000000002", "map_to_existing", "0000000777")])
    with pytest.raises(kf.KeyForecastError) as e:
        kf.agree(s, "t", env.scen.id, SimpleNamespace(user_id=None, email="a@example.test"))
    assert e.value.status == 409 and {x["code"] for x in e.value.data} >= {"decision_missing", "group_without_rule"}
    assert not any("transfer_value_mappings" in q for q, _ in s.writes)
    # a person decides the open record; the mapping is now complete
    s.overrides.append(("0000000009", "keep", None))
    assert kf.agree(s, "t", env.scen.id, SimpleNamespace(user_id=None, email="a@example.test"))["status"] == "agreed"
    pub = [p for q, p in s.writes if "INSERT INTO transfer_value_mappings" in q]
    assert [(p["sv"], p["tv"], p["f"]) for p in pub] == [("0000000002", "0000000777", KEY)]
    assert any("UPDATE key_merge_scenarios SET status = 'agreed'" in q for q, _ in s.writes)


def test_run_is_deterministic(tmp_path):
    """The digest of a run is over file names and bytes in name order: same files, same digest; a changed byte, another."""
    files = []
    for n in ("a", "b"):
        d = tmp_path / n
        d.mkdir()
        for name, data in (("customer.parquet", b"1"), ("segments.KNB1.parquet", b"2")):
            (d / name).write_bytes(data)
        files.append([str(d / "customer.parquet"), str(d / "segments.KNB1.parquet")])
    assert kf._digest(files[0]) == kf._digest(list(reversed(files[1])))
    (tmp_path / "b" / "customer.parquet").write_bytes(b"3")
    assert kf._digest(files[0]) != kf._digest(files[1])


def test_mapping_download_streams_csv_and_parquet_and_guards_formulas(env, tmp_path):
    t = pa.table({KEY: ["0000000001", "=cmd"], "source_system_id": [S, S], "target_key": ["0000000011", None],
                  "basis": ["rule:offset", "none"]})
    path = tmp_path / "fs" / settings.minio_bucket_uploads / PREFIX / "mapping.customer.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(t, path)
    rows = b"".join(kf._stream_file(f"{PREFIX}mapping.customer.parquet", "csv", KEY)).decode().splitlines()
    assert rows[0] == f"{KEY},source_system_id,target_key,basis"
    assert rows[1] == f"0000000001,{S},0000000011,rule:offset"
    assert rows[2].startswith("'=cmd,")  # a spreadsheet would run it as a formula
    raw = b"".join(kf._stream_file(f"{PREFIX}mapping.customer.parquet", "parquet", KEY))
    assert raw == path.read_bytes()


def test_mapping_download_is_scoped_to_the_object(monkeypatch):
    """The route asks for the object's domain before it streams anything: a steward without customer access gets 403."""
    import asyncio

    from fastapi import HTTPException

    from api.routes import key_forecasts as r

    def deny(request, domain):
        assert domain == "sd_customer_master"
        raise HTTPException(status_code=403, detail="no access")

    monkeypatch.setattr(r, "require_object", deny)
    with pytest.raises(HTTPException) as e:
        asyncio.run(r.download_mapping(SimpleNamespace(), "x", object="customer", format="csv", db=None, tenant=None))
    assert e.value.status_code == 403
    with pytest.raises(HTTPException) as e:
        asyncio.run(r.download_mapping(SimpleNamespace(), "x", object="bogus", format="csv", db=None, tenant=None))
    assert e.value.status_code == 400

"""The large tenant proof of docs/phase2/W5-scale-aletheia-spec.md section 13.2 on the generated tenant of
scripts/perf/make_tenant.py. Opt-in: ``PERF_PROFILE=S pytest -m perf_scale tests/perf -s``.

Every stage here needs DuckDB only. The Postgres statements of the ledger (carry-forward classification, verify of
5,000,000 rows) are not measured here: they need the seeded database and run with the Wave 1 Postgres perf job
(see .github/workflows/perf-scale.yml); the join they rest on is `carry_forward_join`."""
from __future__ import annotations

import os

import pyarrow.dataset as ds
import pyarrow.parquet as pq
import pytest

from api.services import columnar
from tests.perf.conftest import PROFILE, WORKER_MB

pytestmark = pytest.mark.perf_scale


@pytest.fixture
def con(tenant, duck, monkeypatch):
    monkeypatch.setenv("MERIDIAN_SNAPSHOT_FS", f"local:{tenant['dir']}")
    with columnar.connect(threads=2, slot=True) as c:
        yield c


def view(con, tenant, name, path):
    con.register(name, ds.dataset(str(tenant["root"] / path), format="parquet"))
    return name


def test_extract_to_columnar_row_groups(tenant, con, measure, tmp_path):
    """The extraction writer's output: row groups of at most 1,000,000 rows (spec 13.3), and one copy through the engine."""
    v = view(con, tenant, "marc", "v1/MARC.parquet")
    groups = pq.ParquetFile(tenant["root"] / "v1/MARC.parquet").metadata
    assert max(groups.row_group(i).num_rows for i in range(groups.num_row_groups)) <= 1_000_000
    n = tenant["manifest"]["marc"]
    with measure("extract_to_columnar", rows=n):
        assert columnar.copy_to(con, f"SELECT * FROM {v}", None, str(tmp_path / "MARC.parquet"), "parquet") == n


def test_delta_one_percent(tenant, con, measure):
    a, b = view(con, tenant, "a", "v1/MARC.parquet"), view(con, tenant, "b", "v2/MARC.parquet")
    n, exp = tenant["manifest"]["marc"], tenant["manifest"]["delta"]
    with measure("delta", rows=n, extra_mb=columnar.memory_limit_mb() + 512):
        got = con.execute(f"""SELECT count(*) FILTER (WHERE a.MATNR IS NULL), count(*) FILTER (WHERE b.MATNR IS NULL),
            count(*) FILTER (WHERE a.MATNR IS NOT NULL AND b.MATNR IS NOT NULL AND
                             hash(a.DISMM, a.EKGRP) <> hash(b.DISMM, b.EKGRP))
            FROM {a} a FULL OUTER JOIN {b} b ON a.MATNR = b.MATNR AND a.WERKS = b.WERKS""").fetchone()
    assert got == (exp["insert"], exp["delete"], exp["update"])


def _changed_matnr(con, a, b):
    return (f"SELECT DISTINCT coalesce(a.MATNR, b.MATNR) AS k FROM {a} a FULL OUTER JOIN {b} b ON a.MATNR = b.MATNR "
            "AND a.WERKS = b.WERKS WHERE a.MATNR IS NULL OR b.MATNR IS NULL OR a.DISMM <> b.DISMM")


def test_source_edit_guard_decisions_against_changed_keys(tenant, con, measure):
    a, b, d = (view(con, tenant, "a", "v1/MARC.parquet"), view(con, tenant, "b", "v2/MARC.parquet"),
               view(con, tenant, "d", "decisions.parquet"))
    with measure("source_edit_guard", rows=tenant["manifest"]["decisions"]):
        hit = con.execute(f"SELECT count(*) FROM {d} d SEMI JOIN ({_changed_matnr(con, a, b)}) c ON d.record_key = c.k").fetchone()[0]
    assert 0 <= hit <= tenant["manifest"]["decisions"]


def test_carry_forward_join(tenant, con, measure):
    """Standing decisions against the run's finding records: classified carried / reopened by input hash."""
    d, l = view(con, tenant, "d", "decisions.parquet"), view(con, tenant, "l", "ledger.parquet")
    with measure("carry_forward_join", rows=tenant["manifest"]["decisions"]):
        rows = con.execute(f"""SELECT CASE WHEN d.input_hash = printf('%016x', hash(l.ledger_seq)) THEN 'carried' ELSE 'reopened' END, count(*)
            FROM {d} d JOIN {l} l ON l.record_key = d.record_key GROUP BY 1""").fetchall()
    assert rows and sum(n for _, n in rows) >= tenant["manifest"]["decisions"]


def test_attribute_distinct_texts(tenant, con, measure):
    ausp = view(con, tenant, "ausp", "v1/AUSP.parquet")
    with measure("attr_distinct", rows=tenant["manifest"]["ausp"]):
        n = con.execute(f"SELECT count(*) FROM (SELECT ATWRT FROM {ausp} GROUP BY ATWRT)").fetchone()[0]
    assert 0 < n <= 2000  # 500 values x 4 units


def test_check_run_exact_counts(tenant, measure):
    from checks.frames import TableFrames
    from checks.types.domain_value_check import DomainValueCheck
    from checks.types.null_check import NullCheck

    df = pq.read_table(tenant["root"] / "v1/MARA.parquet").to_pandas().astype("string")
    df.columns = [f"MARA.{c}" for c in df.columns]
    frames = TableFrames({"MARA": df}, module="material_master")
    with measure("check_run", rows=len(df)):
        res = {}
        for cls, rule in ((NullCheck, {"id": "N1", "field": "MARA.MATKL"}),
                          (DomainValueCheck, {"id": "D1", "field": "MARA.MTART",
                                              "allowed_values": ["ROH", "HALB", "FERT", "HAWA"]})):
            frame, grain, keys = frames.frame_for(cls(rule).columns())
            res[rule["id"]] = cls(rule).run(frame, key_cols=keys, grain=grain)
    assert res["N1"].affected_count == 0 and res["D1"].affected_count == tenant["manifest"]["mara_bad_mtart"]


def test_key_forecast(tenant, duck, measure, tmp_path):
    from api.services import key_forecast as kf
    from api.services.golden_keys import KEY_OBJECTS
    from tests.test_key_forecast_perf import _side

    ko = KEY_OBJECTS["customer"]
    n = tenant["manifest"]["mara"]
    rows = [{"OBJECT": "DEBITOR", "NRRANGENR": f"{i:02d}", "EXTERNIND": "X" if i % 2 else "",
             "FROMNUMBER": f"{i * 5_000_000:010d}", "TONUMBER": f"{i * 5_000_000 + 4_999_999:010d}",
             "NRLEVEL": f"{i * 5_000_000 + 1000:020d}"} for i in range(1, 201)]
    cfg = kf.range_config(ko, {"NRIV": rows, "T077D": [{"KTOKD": "0001", "NUMKR": "02"}]}, "DEBITOR")
    with columnar.connect(slot=True) as con:
        src = _side(con, "s", "s1", [str(i) for i in range(1, n + 1)], "S")
        tgt = _side(con, "t", "t1", [str(i) for i in range(n // 2, n + n // 2)], "T")
        with measure("key_forecast", rows=n, extra_mb=columnar.API_MEMORY_MB + 256):
            c = kf.classify_source(con, ko, tgt, src, tag="p", width=10, cfg=cfg)
            out = kf.apply_rules_sql(con, c, ko, {"0001": {"strategy": "offset", "params": {"offset": 10_000_000}}}, "p")
            assert kf.write_collisions(con, ko, [(out, "s1")], str(tmp_path / "customer.parquet")) == n


def test_blast_totals(tenant, con, measure):
    from datetime import date

    from api.services import blast

    e = next(x for x in blast.catalogue("ecc6") if x["id"] == "ap_open_item")
    v = view(con, tenant, "bsik", "v1/BSIK.parquet")
    sql, amt = blast.totals_sql(e, {"BSIK": v}, amount=True, window_end=date(2026, 12, 31))
    with measure("blast_totals", rows=tenant["manifest"]["sizes"]["BSIK"]):
        docs = con.execute(f"SELECT sum(docs) FROM ({sql})").fetchone()[0]
        con.execute(f"SELECT count(*) FROM ({amt})").fetchone()
    assert docs == tenant["manifest"]["sizes"]["BSIK"]  # every generated document key is distinct


def test_evidence_totals(tenant, con, measure):
    from api.services import evidence_totals as T
    from sap.ddic import get_dictionary

    d = get_dictionary("s4hana")
    v = view(con, tenant, "bsik", "v1/BSIK.parquet")
    org, _ = T.org_unit_column("BSIK")
    fields = [r[0] for r in con.execute(f"DESCRIBE {v}").fetchall()]
    with measure("evidence_totals", rows=tenant["manifest"]["sizes"]["BSIK"]):
        h = T.row_hash_total(con, v, fields, org)
        k = T.key_hash_total(con, v, "BSIK", d, org)
        T.value_totals(con, v, "BSIK", d, org)
    assert sum(n for n, _ in h.values()) == tenant["manifest"]["sizes"]["BSIK"] and k

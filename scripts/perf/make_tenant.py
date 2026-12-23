"""Synthetic SAP-shaped large tenant for the scale proof (docs/phase2/W5-scale-aletheia-spec.md section 13.1).

No customer data: every value is a function of a row number and DuckDB's ``hash`` (no random state, so two runs
write identical content). Tables and fields are those of sap/dictionaries (checked by tests/perf/test_make_tenant.py).
Layout, rooted at ``--out`` (use it as ``MERIDIAN_SNAPSHOT_FS=local:<out>``):

    <bucket>/staging/perf/v1/<TABLE>.parquet         baseline
    <bucket>/staging/perf/v2/MARC.parquet            the same MARC after a 1% daily change (20% I, 75% U, 5% D)
    <bucket>/staging/perf/decisions.parquet          standing decisions (record_key, input_hash)
    <bucket>/staging/perf/ledger.parquet             ledger rows (record_key, decision)
    <bucket>/staging/perf/manifest.json              sizes and the exact expected counts

Row groups are 500,000 rows. Usage: python scripts/perf/make_tenant.py --profile S --out /tmp/tenant
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time

ROW_GROUP = 500_000
BUCKET = "uploads"  # settings.minio_bucket_uploads; the tests pass the real name through --bucket

# Spec 13.1. XS is a smoke tier of one hundredth of S for local runs and the generator tests.
PROFILES = {
    "XS": dict(company_codes=3, plants=8, countries=2, mara=2_500, marc=20_000, makt=4_000, ausp=30_000, kssk=3_000,
               cc_rows=25_000, decisions=1_000, ledger=2_500),
    "S": dict(company_codes=15, plants=60, countries=4, mara=250_000, marc=2_000_000, makt=400_000, ausp=3_000_000,
              kssk=300_000, cc_rows=2_500_000, decisions=100_000, ledger=250_000),
    "M": dict(company_codes=75, plants=300, countries=12, mara=1_250_000, marc=10_000_000, makt=2_000_000,
              ausp=15_000_000, kssk=1_500_000, cc_rows=12_500_000, decisions=500_000, ledger=1_250_000),
    "L": dict(company_codes=300, plants=1_200, countries=40, mara=5_000_000, marc=40_000_000, makt=8_000_000,
              ausp=60_000_000, kssk=6_000_000, cc_rows=50_000_000, decisions=2_000_000, ledger=5_000_000),
}
DELTA_PER_10000 = 100            # 1% of rows change
DELTA_MIX = (5, 75, 20)          # percent deletes, updates, inserts, of the changed rows


def _w(con, sql: str, path: str) -> int:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    return int(con.execute(f"COPY ({sql}) TO '{path}' (FORMAT PARQUET, ROW_GROUP_SIZE {ROW_GROUP})").fetchone()[0])


def make(profile: str, out: str, bucket: str = BUCKET, threads: int = 4, memory_mb: int = 4096,
         tables: tuple[str, ...] | None = None) -> dict:
    import duckdb

    p = PROFILES[profile]
    root = os.path.join(out, bucket, "staging", "perf")
    os.makedirs(out, exist_ok=True)
    con = duckdb.connect(":memory:")
    con.execute(f"SET threads = {threads}; SET memory_limit = '{memory_mb}MB'; SET preserve_insertion_order = true")
    con.execute(f"SET temp_directory = '{tempfile.mkdtemp(prefix='mk-', dir=out)}'")
    t0 = time.perf_counter()
    nplant, ncc = p["plants"], p["company_codes"]
    want = lambda t: tables is None or t in tables  # noqa: E731
    sql = {
        "MARA": f"""SELECT printf('%018d', i) AS MATNR,
            CASE WHEN hash(i, 1) % 50 = 0 THEN 'XXXX' ELSE ['ROH','HALB','FERT','HAWA'][1 + CAST(hash(i, 2) % 4 AS INTEGER)] END AS MTART,
            printf('%09d', 1 + hash(i, 3) % 300) AS MATKL, ['EA','KG','M','L','ST'][1 + CAST(hash(i, 4) % 5 AS INTEGER)] AS MEINS,
            strftime(DATE '2015-01-01' + CAST(hash(i, 5) % 4000 AS INTEGER), '%Y%m%d') AS ERSDA
            FROM range({p['mara']}) t(i)""",
        "MARC": f"""SELECT printf('%018d', i // {p['marc'] // p['mara']}) AS MATNR,
            printf('%04d', (i % {p['marc'] // p['mara']}) * 7 + (i // {p['marc'] // p['mara']}) % 7) AS WERKS,
            ['PD','VB','ND','VM'][1 + CAST(hash(i, 6) % 4 AS INTEGER)] AS DISMM, printf('%03d', hash(i, 7) % {max(nplant, 1)}) AS EKGRP
            FROM range({p['marc']}) t(i)""",
        "MAKT": f"""SELECT printf('%018d', i) AS MATNR, ['E','D','F','S'][1 + CAST(i % 4 AS INTEGER)] AS SPRAS,
            'Item description ' || (hash(i, 8) % {max(p['makt'] // 4, 1)}) AS MAKTX FROM range({p['makt']}) t(i)""",
        "AUSP": f"""SELECT printf('%018d', i % {p['mara']}) AS OBJEK, printf('%010d', i // {p['mara']}) AS ATINN,
            '001' AS ATZHL, '0' AS MAFID, '001' AS KLART, '0000' AS ADZHL,
            CAST(1 + hash(i, 9) % 500 AS VARCHAR) || ' ' || ['MM','KG','V','A'][1 + CAST(hash(i, 10) % 4 AS INTEGER)] AS ATWRT
            FROM range({p['ausp']}) t(i)""",
        "KSSK": f"""SELECT printf('%018d', i) AS OBJEK, '0' AS MAFID, '001' AS KLART,
            printf('%010d', hash(i, 11) % 900) AS CLINT, '0000' AS ADZHL FROM range({p['kssk']}) t(i)""",
        "LFB1": f"""SELECT printf('%010d', i // {ncc}) AS LIFNR, printf('%04d', 1000 + i % {ncc}) AS BUKRS,
            CASE WHEN hash(i, 12) % 33 = 0 THEN '' ELSE '160000' END AS AKONT FROM range({p['cc_rows'] // 2}) t(i)""",
        "BSIK": f"""SELECT printf('%010d', i % {max(p['cc_rows'] // (2 * ncc), 1)}) AS LIFNR,
            printf('%04d', 1000 + i % {ncc}) AS BUKRS, printf('%010d', i) AS BELNR, '2026' AS GJAHR, '000' || i % 7 AS BUZEI,
            ' ' AS UMSKS, ' ' AS UMSKZ, '00000000' AS AUGDT, '' AS AUGBL, '' AS ZUONR,
            strftime(DATE '2026-01-01' + CAST(hash(i, 13) % 300 AS INTEGER), '%Y%m%d') AS BUDAT,
            strftime(DATE '2026-01-01' + CAST(hash(i, 13) % 300 AS INTEGER), '%Y%m%d') AS ZFBDT,
            CAST(hash(i, 14) % 1000000 / 100.0 AS DECIMAL(13, 2)) AS WRBTR, ['ZAR','EUR','USD'][1 + CAST(hash(i, 15) % 3 AS INTEGER)] AS WAERS,
            ['S','H'][1 + CAST(hash(i, 16) % 2 AS INTEGER)] AS SHKZG, CASE WHEN hash(i, 17) % 20 = 0 THEN 'A' ELSE '' END AS ZLSPR,
            '30' AS ZBD1T, '0' AS ZBD2T, '0' AS ZBD3T FROM range({max(p['cc_rows'] // 5, 1)}) t(i)""",
    }
    sizes = {}
    for t, q in sql.items():
        if want(t):
            sizes[t] = _w(con, q, f"{root}/v1/{t}.parquet")
    n = p["marc"]
    # the daily change of MARC: r = hash % 10000 below DELTA_PER_10000 changes the row; r % 20 picks delete, update
    chg = f"hash(i, 20) % 10000 < {DELTA_PER_10000}"
    kind = "hash(i, 20) % 20"
    n_ins = n * DELTA_PER_10000 // 10000 * DELTA_MIX[2] // 100
    # delete = kind 0 (5%); update = kinds 1..15 (75%) whose DISMM becomes 'ND' (a change only where it was not 'ND');
    # inserts are new keys, 20% of the changed count
    ppm = p["marc"] // p["mara"]
    dism = "['PD','VB','ND','VM'][1 + CAST(hash(i, 6) % 4 AS INTEGER)]"
    upd_c = f"{chg} AND {kind} BETWEEN 1 AND 15 AND {dism} <> 'ND'"
    marc_v2 = f"""SELECT printf('%018d', i // {ppm}) AS MATNR, printf('%04d', (i % {ppm}) * 7 + (i // {ppm}) % 7) AS WERKS,
        CASE WHEN {upd_c} THEN 'ND' ELSE {dism} END AS DISMM, printf('%03d', hash(i, 7) % {max(nplant, 1)}) AS EKGRP
        FROM range({n}) t(i) WHERE NOT ({chg} AND {kind} = 0)
        UNION ALL SELECT printf('%018d', {p['mara']} + i) AS MATNR, '0001' AS WERKS, 'PD' AS DISMM, '000' AS EKGRP
        FROM range({n_ins}) t(i)"""
    dele, upd = (int(x) for x in con.execute(f"""SELECT count(*) FILTER (WHERE {chg} AND {kind} = 0),
        count(*) FILTER (WHERE {upd_c}) FROM range({n}) t(i)""").fetchone())
    if want("MARC"):
        _w(con, marc_v2, f"{root}/v2/MARC.parquet")
    nd = p["decisions"]
    _w(con, f"""SELECT printf('%018d', (i * 7) % {p['mara']}) AS record_key,
        printf('%016x', hash(i, 30)) AS input_hash FROM range({nd}) t(i)""", f"{root}/decisions.parquet")
    _w(con, f"""SELECT i AS ledger_seq, printf('%018d', i % {p['mara']}) AS record_key,
        ['accept','reject','reopen'][1 + CAST(hash(i, 31) % 3 AS INTEGER)] AS decision FROM range({p['ledger']}) t(i)""",
       f"{root}/ledger.parquet")
    mtart_bad = int(con.execute(f"SELECT count(*) FROM range({p['mara']}) t(i) WHERE hash(i, 1) % 50 = 0").fetchone()[0])
    manifest = {"profile": profile, **p, "sizes": sizes, "delta": {"insert": n_ins, "update": upd, "delete": dele,
                "changed_rows_at_most": int(n * DELTA_PER_10000 // 10000)},
                "mara_bad_mtart": mtart_bad, "seconds": round(time.perf_counter() - t0, 1)}
    with open(f"{root}/manifest.json", "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=1, sort_keys=True)
    con.close()
    return manifest


def fingerprint(out: str, bucket: str = BUCKET) -> str:
    """Order-insensitive content checksum of every generated table (two runs must agree)."""
    import duckdb

    con = duckdb.connect()
    root = os.path.join(out, bucket, "staging", "perf")
    parts = []
    for dp, _, fs in sorted(os.walk(root)):
        for f in sorted(fs):
            if f.endswith(".parquet"):
                path = os.path.join(dp, f)
                parts.append(f"{os.path.relpath(path, root)}:" + str(con.execute(
                    f"SELECT count(*), sum(hash(t)::HUGEINT) FROM read_parquet('{path}') t").fetchone()))
    return "\n".join(parts)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", choices=sorted(PROFILES), default="S")
    ap.add_argument("--out", required=True)
    ap.add_argument("--bucket", default=BUCKET)
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--memory-mb", type=int, default=4096)
    a = ap.parse_args()
    print(json.dumps(make(a.profile, a.out, a.bucket, a.threads, a.memory_mb), sort_keys=True), file=sys.stdout)

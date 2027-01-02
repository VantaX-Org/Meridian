# Scale evidence (NXT Meridian)

Every number here was measured by `scripts/bench_scale.py` (or the profiling runs named in each section) on one machine. Nothing is extrapolated.

## Hardware and software

Apple M5 Pro, 15 cores, 24 GB RAM, Python 3.11.14, pandas 3.0.1, pyarrow 23.0.1. No Postgres and no duckdb were installed. The generated `report.md` prints RAM as 0 GB and an empty CPU name because `sysctl` is blocked in the sandbox the runs were made in; the figures above are from the host.

## Caveats

- All data is synthetic and uniform. Real value distributions (skew, duplicate density, failing-record rates) will change absolute numbers.
- Each stage ran once, in its own subprocess, with a 16 GiB RSS watchdog. There is no repeat or variance data, except the match fix timing, which is best of three.
- A pytest run overlapped the start of the 50M checks run by accident. It was stopped, but the 50M check timings may be slightly perturbed.
- The Postgres index in migration 196 is unmeasured: no database was available, so there is no EXPLAIN.
- An earlier 100k match smoke (238.9 s) used customer names with heavy collisions and is discarded. The match numbers below use the corrected generator.
- Checks run 24 material_master rules (the slow set in `scripts/bench_mm_checks.py`) on MARA/MARC/MARD/MBEW/MLGN, not all rules. N is the total row count across the five tables.

## Check engine

| Rows | Rows/s | Wall | Peak RSS | Rule eval time |
|---|---|---|---|---|
| 1M | 155,962 | 11.31 s | 658 MB | 6.41 s |
| 10M | 175,016 | 63.99 s | 1.92 GB | 57.14 s |
| 50M | 136,619 | 378.39 s | 5.15 GB | 365.98 s |

The 50M input is 288.9 MB of parquet. Slowest rules at 50M: MM441 67.2 s, MM746 24.8 s, MM308 22.7 s, MM514 17.7 s, MM511 15.3 s.

Anomaly, not fixed: MM441 took 3.41 s inside the 10M run and 67.23 s inside the 50M run. Run alone with cProfile, it took 0.83 s at 10M and 32.05 s at 50M, a 39x rise for 5x the rows. The 50M profile is dominated by `pyarrow.compute.take`, `pandas _factorize_keys` and `to_numpy` in a cross-table join, but I did not isolate the cause (memory bandwidth or cache effects versus the join strategy). No safe change was found.

Profile at 1M is flat: no single function dominates. The visible costs are first-use column decode and typing, pyarrow take/factorize, and per-failing-row Python in `checks/record_context.py` (`snapshot`) and `checks/fix_generator.py`. No check-engine code was changed.

## DQS scoring

Cost depends on the rule count, not the row count. 5,000 rules scored with `score_module`, plus CleanRecords over failing keys.

| Rows | Rules/s | Keys/s | Peak RSS |
|---|---|---|---|
| 1M | 131,612 | 332,829 (50k keys) | 140 MB |
| 10M | 114,713 | 368,979 (500k keys) | 305 MB |
| 50M | 228,965 | 560,730 (2.5M keys) | 950 MB (wall 6.65 s) |

## Match engine

Customer master (KNA1), `sd_customer_master` profile. Scoring is capped at `MAX_CANDIDATES` = 200,000 pairs.

| Rows | Wall | Candidate pairs | Candidate time | Scored pairs | Score time | Peak RSS |
|---|---|---|---|---|---|---|
| 100k | 32.49 s | 81,281 | 14.35 s (6,966 rows/s) | 81,281 | 13.2 s (6,158 pairs/s) | 0.47 GB |
| 1M | 215.96 s | 3,384,478 | 166.6 s (6,002 rows/s) | 200,000 | 26.18 s (7,638 pairs/s) | 2.43 GB |

Candidate generation is about 6,000 to 7,000 rows/s and roughly linear to 1M; at 1M it is the dominant cost. 10M and 50M were not run for match: at the measured rate that is about 25 and 140 minutes of candidate generation for 10M and 50M, which is an extrapolation and not a measurement. The neighbour pass produced 99.9% of candidate pairs at both sizes.

## Fixes made

Both fixes are in the match path (`profile_candidates` on 20k realistic customers, unprofiled, best of three, identical 5,285 candidate pairs before and after):

| Change | Before | After |
|---|---|---|
| Precomputed legal-suffix tables in `sap/deterministic/normalize.py` (`strip_legal_suffix` no longer rebuilds 69 suffixes x 5 separators per call) and per-column value cache in `workers/tasks/run_match.py` `_normalised` | 5.26 s | 2.61 s (2.0x) |

Under cProfile the same run went from 16.48 s to 7.16 s. `tests/test_scale_perf_fixes.py` checks the new `strip_legal_suffix` against the original algorithm on 3,000 random strings, and the `_normalised` blank handling.

## Memory ceiling review

Code paths that hold a whole table in memory (checked by reading each site):

| Site | What loads | Bounded by |
|---|---|---|
| `workers/dataset.py:104` | `pd.read_parquet` of each bundle table when `lazy=False` | table size; lazy mode (`ParquetTable`) avoids it |
| `workers/dataset.py:138` | flat frame, column-projected | needed columns x rows |
| `workers/dataset.py:76` | one batch via `iter_batches` | `CHUNK_ROWS`; already streaming, but the compressed object is read fully first (noted in the docstring) |
| `workers/tasks/run_sync.py:40` | whole anchor table for sync quality | table size; `compute_sync_quality` uses all columns, so not changed |
| `workers/tasks/run_extraction.py:144` | whole baseline table, then `fillna("").astype(str)` (several copies) | table size x about 3 |
| `api/services/material_360.py:611` | whole tables per request (existing ponytail note at :618) | table size; a MATNR filter is the fix |
| `api/services/migration/snapshot.py:78` | whole snapshot tables as object dtype | table size |
| `api/services/subject_requests.py:427`, `clean_agreement.py:60`, `sf_roundtrip.py:374` | whole table | table size |
| `workers/tasks/run_match.py` `profile_candidates`, `match_frame` | full DataFrame in pandas | 2.43 GB peak at 1M customers (measured) |

Already bounded: `checks/frames.py:201-221` (column-wise decode under a byte budget), `api/services/lineage.py:465` and `api/services/fix_sheet.py:489-496` (column or row-group projection). No ceiling fix was made in this change: each remaining site needs its callers' column needs checked first, and none was measured to fail at the sizes tested.

## Postgres indexes and RLS

Migration `db/migrations/versions/196_finding_records_module_index.py` adds `ix_finding_records_version_module_record` on `finding_records (version_id, module, record_key)`, created CONCURRENTLY, and `db/schema.py` declares it. The primary key is `(version_id, check_id, record_key)`, so queries filtering `version_id + module (+ record_key)` without `check_id` cannot use the key past `version_id`. The migration docstring lists the four query sites. RLS policies filter on `tenant_id = current_setting('app.tenant_id')::uuid`; the new index leads with `version_id` (a version belongs to one tenant), so the tenant predicate is applied as a filter on the narrowed rows. Not measured. Run `EXPLAIN (ANALYZE, BUFFERS)` on the four queries before and after on a database holding a real run.

## Reproduce

    python scripts/bench_scale.py --sizes 1000000 10000000 50000000 --stages checks dqs --out bench_out
    python scripts/bench_scale.py --sizes 100000 1000000 --stages match --out bench_out

Output: `results.json` and `report.md` in `--out`.

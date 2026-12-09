# Soak smoke results

Script: `scripts/soak_smoke.py` (stdlib threads; `/health/live`, `/health/ready`, `/metrics`). Run it against a local or staging API only, never production.

## How these numbers were taken

- Date 2026-12-09, Apple M5 Pro laptop, one uvicorn process, 16 client threads on the same machine, `/health/live` + `/health/ready` + `/metrics` mounted in a minimal FastAPI app (not the full `api.main` app, which did not finish starting here because there is no local Postgres or Redis).
- Run A: the five readiness probes stubbed to "up", 30 seconds. This measures routing, serialisation and the `/metrics` render, not the dependencies.
- Run B: real probes with no Postgres, Redis or workers available, 15 seconds. Every probe fails, so `/health/ready` returns 503 (counted as errors by the script).

## Run A (probes stubbed up, 30 s)

| path | requests | errors | rps | p50 ms | p95 ms | p99 ms |
|---|---|---|---|---|---|---|
| /health/live | 1442 | 0% | 48 | 7.1 | 36.6 | 77.1 |
| /health/ready | 1447 | 0% | 48 | 18.8 | 68.0 | 134.5 |
| /metrics | 1452 | 0% | 48 | 288.2 | 498.1 | 640.3 |

Process RSS went from 52 MB to 73 MB over about 4300 requests. This is one short run, so it shows warm-up growth, not a leak or the absence of one.

## Run B (real probes, nothing to connect to, 15 s)

| path | requests | errors | rps | p50 ms | p95 ms | p99 ms |
|---|---|---|---|---|---|---|
| /health/live | 285 | 0% | 19 | 13.8 | 130.3 | 314.6 |
| /health/ready | 290 | 100% (503) | 19 | 244.5 | 791.2 | 987.8 |
| /metrics | 289 | 0% | 19 | 471.4 | 852.8 | 1019.9 |

`/health/live` stayed 200 and `/metrics` kept answering while every dependency was down. `/health/ready` answered 503 with the failed components named, in under a second at p99.

## Findings

- `/metrics` is the slowest path by far (p50 288 ms in Run A). Prometheus scrapes every 15 s, so this is fine for one scraper, but do not poll it from a load balancer. Why it is slow was not investigated here.
- Throughput is low because the three paths are sharing one process with 16 threads on a laptop that also runs the client. Treat the rps as a floor for this setup, not a capacity figure.
- Not measured: authenticated API endpoints, a real Postgres/Redis/worker stack, and runs longer than 30 seconds. `scripts/loadtest_v2.py` covers seeded v2 read endpoints and needs a seeded database.

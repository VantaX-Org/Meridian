# Troubleshooting for support

This page lists the problems support is most likely to meet, how to recognise each one, and what to do. It adds to [docs/troubleshooting.md](../troubleshooting.md), which covers start-up, migration, upload and language-model errors. Open defects are in [known-issues.md](known-issues.md) and the project RAID log in [docs/project/raid-log.md](../project/raid-log.md).

Before any step that restarts a service, read the restart rules in [runbooks.md](runbooks.md#13-deploy-api-and-frontend-only-and-restart-rules-during-an-extraction).

## Read the extraction log

The worker logs each step of an extraction. Follow it with:

```bash
docker compose -f docker/docker-compose.customer.yml logs -f worker | grep -E "extract |Extraction |RFC |page size|connection dropped"
```

| Log line | Meaning |
|---|---|
| `RFC logon ok: <host> (client <n>, user <user>)` | The worker signed on to SAP |
| `extract <system>: reading <TABLE> (<n> fields)` | A table read started |
| `extract <system>: <TABLE> empty in default window, widening` | No rows in the default date window; the worker reads a wider window |
| `<TABLE>: SAP out of memory, page size now <n>` | SAP ran short of memory; the worker reads smaller pages. Not an error |
| `<TABLE>: RFC connection dropped at row <n>, reopening (<x>/<y>)` | The connection dropped; the worker reconnects and resumes. Repeated drops up to the limit fail the table |
| `extract <system>: <TABLE> <rows> rows, complete=<True/False>` | The table finished. `complete=False` means the table is partial (see below) |
| `Extraction <version>: <n> tables, analysis enqueued` (or `on request`) | All tables are stored |
| `Extraction <version>: <n> tables profiled, <m> anomalies` | Profiling finished |
| `RFC sessions closed: <ok> ok, <failed> failed (of <n>)` | The worker closed its SAP sessions. A failure here can leave a session open in SAP (SM04) |

Progress is also visible on the Runs screen (`/runs`), which reads `jobs/active/progress`.

## Symptoms and actions

### An extraction ends with `complete=False` (partial run)

Seen, for example, on the warehouse table LAGP.

- **Cause.** The worker marks a table incomplete when it was cut at `MERIDIAN_EXTRACT_MAX_ROWS` (default 5,000,000), when duplicate keys show that paging drifted while the table changed during the read, when the row count does not match the source count, or when a slice was cut.
- **Effect.** The module is marked partial. The rules ran on part of the data, so the score is not complete. The version records `extraction_complete` and `truncated_tables`.
- **Action.** Check which tables are in `truncated_tables` on the run screen. Re-run the extraction at a quiet time in SAP (runbook 10). If the row cap is the cause, raise it with vendor engineering. Do not report a partial score as final.
- **Root cause for LAGP** is to confirm.

### The worker stops during a SuccessFactors extraction (memory)

- **Cause.** A large SuccessFactors extraction can reach the worker memory limit, 8 GiB by default (`mem_limit: ${MERIDIAN_WORKER_MEM_LIMIT:-8g}` in the compose file). Docker then kills the worker and the job stops.
- **Recognise.** `docker inspect` shows `OOMKilled: true` for the worker, or `docker stats` shows the worker at its limit.
- **Action.** Raise the limit on the running container without a restart, then re-run the extraction:
  ```bash
  docker update --memory 12g --memory-swap 12g <worker container>
  ```
  The value 12g is an example; choose a value the host can hold. To keep the value after an update, set `MERIDIAN_WORKER_MEM_LIMIT` in `.env` (root-only file). The host administrator makes that change.

### SAP GUI hangs when a user reproduces a count in SE16N

- **Cause.** The reconciliation pack (`api/services/reconcile.py`) gives the SE16 or SE16N selection that reproduces a rule's count by hand. An SE16N read of more than about 30,000 rows can hang SAP GUI, and it cannot be cancelled from the GUI.
- **Action.** Tell the user to use the "number of entries" option or a narrower selection, or to run the read in the background. If the session hangs, the Basis team ends it in SM04 or SM50.

### The api answers 401 for a call that should work

- **Cause.** A 401 does not always mean the session expired. On the customer deployment a path that does not exist in the deployed api version can also answer 401, because the request does not reach a route that accepts it.
- **Action.** Check that the route exists in the deployed version: open `/openapi.json` on the host, or compare the api image tag (`MERIDIAN_VERSION`) with the release that added the route. Then check the session.

### A user cannot see an object

- **Cause.** Since pull request #826, stewards and analysts see only the objects assigned to them. A user with no assignment sees "No objects are assigned to you."
- **Action.** Check Administration, Users (role grants by system and object) and People, Assignments (`/people/assignments`). Also check that the module is in the licence (Administration, Licence).

### The whole app goes to "Licence error"

The api answered `licence_invalid`, `licence_unverified` or `licence_server_cutoff`. The reasons `licence_unverified` and `licence_server_cutoff` mean the licence server could not be reached. An offline grace of 14 days applies, during which responses carry the header `X-Licence-Warning: offline_grace`. Follow runbook 6 in [runbooks.md](runbooks.md#6-check-or-renew-the-meridian-licence).

### Aletheia shows no answer or "unlicensed"

- Check that the `aletheia` container runs: it is in the compose profile `aletheia`, so a plain `up -d` does not start it; `update.sh` starts it by name.
- Without `ALETHEIA_LICENSE_KEY` it runs unlicensed and Meridian says so. Follow runbook 7.
- If answers lack data for an object, check that the object is not listed in `ALETHEIA_RECORD_SEND_OFF` and that an extraction has run since 5 December 2026.

### A run is stuck in "running"

See "Analysis stuck in running" in [docs/troubleshooting.md](../troubleshooting.md) and runbook 10. Do not restart the worker while another extraction is running.

## Engineering problems (L3)

These affect vendor engineering, not the customer deployment.

| Problem | Cause | Handling |
|---|---|---|
| Merge conflicts in `frontend/lib/v2/i18n/{en,de,ja}.ts` and `frontend/DESIGN.md` | Parallel pull requests add keys and sections at the same place | Resolve additively: keep both sides, then remove duplicate keys. Run `node scripts/i18n-extract.mjs` in `frontend/` and `npm run typecheck`; both must pass |
| `gh pr merge --auto` merges at once | The main branch has no required checks, so "auto" has nothing to wait for | Do not use `--auto`. Wait for CI to pass, then merge by hand |
| OpenAPI fixture out of date | A backend route changed | Regenerate the snapshot; see [development-guide.md](development-guide.md#openapi-snapshot) |

# Migration Cockpit staging load: the three paths

Author: NXT Jidoku

Meridian moves a migration run's cleaned records into the staging tables of an SAP S/4HANA Migration Cockpit object.
SAP documents two ways to fill staging tables: the Cockpit's own XML or CSV template files, and, when the staging
tables live in a remote SAP HANA schema, SQL into that schema with an ETL tool or directly on the SAP HANA database.
With a local schema only the template files fill them. SAP documents no function module or API that inserts into a
staging table. The source is SAP KBA 3588725, "FAQ staging tables"
(https://userapps.support.sap.com/sap/support/knowledge/en/3588725), as the certification research of 2 January 2027
read it in full. This change did not read the KBA again.

Meridian therefore offers three paths. The load screen shows the three, says which are available for the run's target
and why the others are not, and marks which are certifiable. `GET /api/v1/migration/runs/{id}/staging/paths` returns
the same.

| Path | Default | Meridian writes to SAP | Certifiable | What it needs |
|---|---|---|---|---|
| `cockpit_file`: the Cockpit's own template file | yes | no | yes (SAP's own upload) | the project's Cockpit template |
| `hana_sql`: SQL into the remote SAP HANA staging schema | no | yes | yes (KBA 3588725) | a staging schema user, SAP's HANA client installed by the customer, live writes on |
| `function_module`: a function module the customer writes | no | yes | no | `MERIDIAN_STAGING_LOAD_FUNCTION`, interface policy `any`, live writes on |

Every path has the same four-eyes rule. A second user approves exactly what goes to SAP: the bytes of a filled
workbook, or the sha256 of the run's cleaned rows as the dry run computed them (`rows_sha256`). The approval is bound
to the target system as it was when approved, including its staging schema. A target edited later voids it.

## Path 1: the Cockpit's own template file (default)

1. On the load screen, drop the project's Cockpit template (downloaded from the Migration Cockpit, or from the
   Migrate Your Data app in S/4HANA Cloud Public Edition) and download the collection workbook. Meridian prefills it
   from the run's cleaned records.
2. Fill the workbook and drop it back. Meridian checks it against the target's staging tables when it can reach
   them, or against the template's Field List when it cannot. It connects to nothing in the second case. The check
   keeps the workbook's sha256 on the run.
3. A second user approves that workbook.
4. Download the Cockpit file. Meridian writes the approved rows into the project's own template, in its own format
   (XML Spreadsheet 2003 stays XML), and returns the file's sha256 in the header `X-Meridian-File-Sha256`. The audit
   log records the workbook's and the file's sha256, so the file uploaded in the Cockpit can be traced to the
   approval. A workbook that was not approved, was approved by the downloader, or differs from the one approved is
   refused (`live_write_gate.check_handoff`).
5. Upload the file in the Migration Cockpit. Validate, Map Values, Simulate and Execute stay the customer's steps.

This path needs no live-write switch, no RFC connection and no database connection.

## Path 2: SQL into the remote SAP HANA staging schema

### The staging schema

On premise the Migration Cockpit can use staging tables in a remote SAP HANA schema reached through a database
connection. In S/4HANA Cloud Public Edition the remote schema is an SAP HANA Cloud instance on SAP BTP, which the
Cockpit reaches through a communication arrangement for scenario **SAP_COM_0678 (Migration Cockpit Integration)**.
Other databases are not supported. This is as KBA 3588725 states it in the certification research. **Unverified:**
the steps to create that communication arrangement were not read from an SAP source for this change. Set it up as
SAP's documentation for the Migrate Your Data app and scope item 2Q2 describe, with the customer's SAP basis team.

Create a database user on that schema for Meridian, with SELECT on `/1LT/DS_MAPPING` and the staging tables, SELECT on
the system views `SYS.TABLE_COLUMNS` and `SYS.CONSTRAINTS`, and INSERT on the staging tables. Then set the schema on
the target system (the change asks the person to confirm it is them again, a step-up, because it sets the credentials
Meridian writes to SAP with, and it voids earlier approvals):

```
PUT /api/v1/systems/{system_id}/staging-database
{"host": "<host>", "port": 443, "user": "<user>", "password": "<password>", "schema": "<schema>",
 "encrypt": true, "validate_certificate": true}
```

SAP HANA Cloud listens on port 443 with TLS always on. An S/4HANA Cloud target refuses a connection without TLS and a
validated certificate. The password is stored encrypted per tenant and never returned.
`GET /api/v1/systems/{id}/staging-database` shows the rest, and `DELETE` removes it. The load screen has the same
form for users who may manage systems.

### SAP's HANA client (optional extra, installed by the customer)

The path uses SAP's HANA client for Python, `hdbcli`. It is published under the SAP Developer License Agreement
(https://tools.hana.ondemand.com/developer-license.txt, version 3.2, read 2 January 2027). Section 2(b) says the
licensee may not "provide or make the APIs, Tools or Software available to any third party". Meridian's published
images therefore never contain it, and it is in no requirements file. The hdbcli page on PyPI adds that an existing SAP
on-premise customer's use is also covered by their software licence with SAP. The customer installs it on their own
host, under their own terms with SAP, with the HANA overlay:

```
docker buildx build --build-arg BASE_IMAGE=ghcr.io/vantax-org/meridian-api:<tag> \
    -t meridian-api:hana-local -f docker/Dockerfile.hana docker
docker buildx build --build-arg BASE_IMAGE=ghcr.io/vantax-org/meridian-worker:<tag> \
    -t meridian-worker:hana-local -f docker/Dockerfile.hana docker
```

Use the `:rfc-local` images of `scripts/build-rfc-overlay.sh` as the base to have both. Point the api, worker and beat
services at the new images in a compose override, and build again after each update. Without the driver the path is
shown as unavailable with this reason, and nothing else changes.

### What Meridian does

- The dry run reads `/1LT/DS_MAPPING` from the schema, keeps the rows of the migration object and reads the columns,
  keys, nullability and defaults of each staging table it names from `SYS.TABLE_COLUMNS` and `SYS.CONSTRAINTS`.
  **Unverified:** those column names are as SAP's SQL reference gives them. They were not checked against a live
  database.
- The dry run validates every row for a direct write, as KBA 3588725 asks. It checks key fields, lengths and NUMC
  values that are not digits. It counts the blanks written as the column's default or the DDIC initial value (NUMC
  zeros, DATS `00000000`, TIMS `000000`) and the NUMC values given leading zeros. A blank in a NOT NULL column whose
  default Meridian cannot read blocks the load. A canonical ISO date goes into an 8-character column as `YYYYMMDD`,
  and a time into a 6-character column as `HHMMSS`, which is how ABAP stores DATS and TIMS.
- The test run inserts every table and rolls back, so SAP HANA checks each row against its own constraints and keeps
  none.
- The load runs the test run again, then inserts every table in one transaction and commits once. Any failure rolls
  back every table of the load. The statements are parameterised `INSERT INTO "<schema>"."<table>" (...) VALUES (?,
  ...)`. Values are bound, never formatted into SQL. Names are quoted identifiers read from the schema's catalogue.
  Only tables `/1LT/DS_MAPPING` names are written.
- Every statement goes through the interface guard (register entry `hana.staging_schema.sql`, kind `sql`, state
  `documented-sql`), so the clean-core policy allows or refuses it and the call ledger counts it.
- The load passes the live-write gate: `MERIDIAN_LIVE_WRITEBACK_ENABLED`, the sandbox, a target that is not
  production, differs from the source and is flagged as a migration target, the approval of these rows on this
  target, the run's lock, and a `SELECT 1 FROM DUMMY` preflight.
- The load runs in the worker, not in the web request. The dry run keeps what it checked (the rows, or the workbook's
  bytes) under the sha256 the second user approves. `POST /api/v1/runs/{run_id}/load/staging/load` with that sha256
  as `records_sha256` and the path queues a job and answers 202; the worker sends exactly the approved content and
  passes the gate again. `GET /api/v1/runs/{run_id}/load/staging/jobs/{job_id}` shows the job and, when it ends, the
  load's report. The older `POST /api/v1/migration/runs/{run_id}/staging/load` and `.../staging/filled/load` queue
  the same job; their test run still answers at once. The same holds for the legacy function module path.

**Unverified:** the hdbcli connection properties `encrypt` and `sslValidateCertificate` and
`Connection.setautocommit(False)` come from SAP's HANA client reference. hdbcli's PyPI page states that autocommit is
on by default. They were not run against SAP HANA in this change. All tests use a fake DB-API connection.

## Path 3: the customer function module (legacy)

The earlier path calls a function module the customer writes (`MERIDIAN_STAGING_LOAD_FUNCTION`; interface in
`api/services/migration/staging_load.py`). It is a customer object, not an SAP-documented way to fill staging tables,
so it is **not certifiable**. It is off unless the setting names a module and a load asks for `path:
"function_module"`. The interface register lists it as `customer.staging_load_function` with state `customer`, and
the clean-core policies `released` and `classic` refuse it before it is called. Each call commits its own batch, so
tables already written stay written when a later table fails.

## Tests

`tests/test_staging_paths.py` covers the three paths offline. It includes the KBA 3588725 defaults, the SQL writer on
a fake SAP HANA connection (one transaction, roll back on failure, only mapped tables), the S/4HANA Cloud and
on-premise discover, validate and load, the rows' sha256 binding, the paths a target is offered, the Cockpit file
hand-off, and a check that the driver is never shipped. `tests/test_live_write_gate_coverage.py` proves every insert
into the staging schema sits inside the gate.

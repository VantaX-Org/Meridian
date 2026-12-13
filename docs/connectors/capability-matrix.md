# Connector capability matrix

What exists, and what it has been tested against. "Unit" means a test with stubs or a local stand-in; "Real" means
run against the actual system. Nothing in the non-SAP rows has been run against a real server, and none of them has
run in production.

All connectors are read only. `SourceConnector.write` refuses while `MERIDIAN_LIVE_WRITEBACK_ENABLED` is off, and
even when it is on no connector in `api/services/connectors/` implements a write.

## Non-SAP sources (`api/services/connectors/`, tests in `tests/test_connectors.py`)

| Connector | Reads | Tested against |
|---|---|---|
| File, local directory | CSV (delimiter sniffed), TSV, Excel (.xlsx/.xls), Parquet, JSON, NDJSON | Real files on disk, Unit. Excel .xls needs `xlrd`, not installed or tested. |
| File, S3-compatible (`s3://bucket/prefix`) | Same formats, via the minio client, GET and LIST only | Unit only, against a stubbed client. Not run against Garage, MinIO or AWS S3. |
| SQL, SQLite | Tables and named SELECT queries | Real SQLite engine, so the SQL, pagination and schema inference actually execute. |
| SQL, PostgreSQL / MySQL / SQL Server / Oracle | Same | Unit only. Pagination SQL for each dialect is asserted as text, never run. Drivers are optional and not in requirements: psycopg2 (installed for the app), pymysql, pyodbc, oracledb. Connection to a missing driver gives a clear error. |

Common to all: schema inference (string, integer, float, boolean, datetime from a sample), paging via `pages()`,
mapping of source columns to a Meridian object definition (`map_to_object`, over `sap/data_dictionary.py`, exact
case-insensitive name or explicit override, reporting unmapped columns and missing mandatory and key fields).
SFTP is not built.

Secrets: `password_enc` / `secret_key_enc` are decrypted with the tenant secret through `api/services/crypto.py`. A plain
value is also accepted (tests, credential-free drops). Error messages carry only the exception type.

SQL safety: one statement; must begin with SELECT or WITH; INSERT, UPDATE, DELETE, MERGE, DROP, ALTER, CREATE,
TRUNCATE, GRANT, REVOKE, EXEC, EXECUTE, INTO (so SELECT INTO), OUTFILE, DUMPFILE refused anywhere outside string
literals and comments. This is a textual allow-list, not a SQL parser: the database account must also be read only.
Known false positive: a column or alias named like a refused keyword, for example `update`.

Not wired yet: nothing in the API, UI or sync profiles calls `open_connector`; there is no route to configure these
connectors, and no migration. They are a library plus tests.

## SAP (`sap/`, already in the product, not changed here)

| Connector | Protocol | Tested against |
|---|---|---|
| `sap/s4hana_onprem.py` | S/4HANA on premise Gateway OData V2 (released CDS-based APIs) | See `tests/`; not re-verified here. |
| `sap/s4hana_cloud.py`, `sap/btp.py`, `sap/successfactors.py`, `sap/concur.py`, `sap/ariba.py` | OData V4 / V2 / REST | See `tests/`; not re-verified here. Real-system coverage claims belong to those connectors' own docs. |
| `sap/rfc.py` | RFC | Out of scope of this change (PR #961). |

A separate SAP OData/CDS reader was not added: `S4OnPremODataConnector` and `S4HanaCloudConnector` already read
released CDS APIs with GET only.

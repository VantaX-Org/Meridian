"""SQL into the remote SAP HANA staging schema of the Migration Cockpit: the ``hana_sql`` staging path.

SAP documents two ways to fill Migration Cockpit staging tables: the Cockpit's own XML or CSV template files, and,
when the staging tables live in a remote SAP HANA schema, SQL into that schema with an ETL tool or "directly on the
SAP HANA database" [KBA 3588725, FAQ staging tables, https://userapps.support.sap.com/sap/support/knowledge/en/3588725,
as cited by the certification research of 2 Jan 2027; with a local schema "you can only use XML template files"]. This
module is the second way; api/services/migration/staging_load.py states the three paths and chooses none itself.

* **Where.** The staging schema the target's Migration Cockpit uses: on premise a remote SAP HANA schema reached
  through a database connection; in S/4HANA Cloud Public Edition an SAP HANA Cloud instance on SAP BTP, which the
  Cockpit reaches through a communication arrangement for scenario SAP_COM_0678 ("Migration Cockpit Integration"),
  other databases not supported (same KBA, as cited; the arrangement's setup steps are not verified here, see
  docs/sap/staging-load.md). The customer grants Meridian a database user on that schema
  (sap_systems.staging_db, set with PUT /api/v1/systems/{id}/staging-database).
* **What.** Only tables /1LT/DS_MAPPING names for the migration object (``staging_tables``), each confirmed in the
  schema's catalogue. Metadata comes from SAP HANA's system views SYS.TABLE_COLUMNS (column, type, length,
  nullability, default) and SYS.CONSTRAINTS (primary key) [SAP HANA SQL Reference Guide, System Views; the column
  names are as that reference gives them and were not checked against a live database in this build].
* **How.** Parameterised ``INSERT INTO "<schema>"."<table>" (...) VALUES (?, ...)``, batched with ``executemany``,
  all tables of a load in one transaction (autocommit off): any failure rolls every table back, and a test run
  inserts and rolls back, so SAP HANA itself checks every row. Values are bound, never formatted into SQL; names are
  quoted identifiers read from the catalogue. Defaults per KBA 3588725 (staging_load.sql_rows).
* **Driver.** SAP's HANA client for Python, ``hdbcli``, is never shipped with Meridian. Its licence, the SAP Developer
  License Agreement (https://tools.hana.ondemand.com/developer-license.txt, version 3.2, read 2 Jan 2027, section
  2(b)), does not let a licensee "provide or make the APIs, Tools or Software available to any third party", so the
  customer installs it into their own images (docker/Dockerfile.hana, the optional HANA overlay) under their own
  terms with SAP. Without it the path is offered with that reason and nothing else changes.
* **Register.** sap/interfaces.yaml, ``hana.staging_schema.sql``; every statement goes through the connector's
  interface guard (sap/interface_register.py), so the clean-core policy and the call ledger see it.
"""
from __future__ import annotations

import importlib.util
from dataclasses import dataclass, field
from typing import Any, Optional

import pandas as pd

from api.services.migration.staging_load import (
    BATCH_SIZE, MAPPING_TABLE, OBJECT_COL, STAGING_PREFIX, TABLE_COL, StagingField, sql_rows, validate,
)
from sap.base import SAPConnectorError

DRIVER = "hdbcli"
INTERFACE = "hana.staging_schema.sql"
OVERLAY = "docker/Dockerfile.hana"
DRIVER_MISSING = ("SAP's HANA client for Python (hdbcli) is not installed on this server. Its licence does not let "
                  "Meridian ship it: the customer installs it with the HANA overlay (docker/Dockerfile.hana, "
                  "docs/sap/staging-load.md). Until then, hand the Cockpit its own template file.")
_COLUMNS_SQL = ("SELECT COLUMN_NAME, DATA_TYPE_NAME, LENGTH, SCALE, IS_NULLABLE, DEFAULT_VALUE FROM SYS.TABLE_COLUMNS "
                "WHERE SCHEMA_NAME = ? AND TABLE_NAME = ? ORDER BY POSITION")
_KEYS_SQL = ("SELECT COLUMN_NAME FROM SYS.CONSTRAINTS WHERE SCHEMA_NAME = ? AND TABLE_NAME = ? "
             "AND IS_PRIMARY_KEY = 'TRUE'")
PORT_CLOUD = 443  # SAP HANA Cloud: "the port number is 443 and encryption is always enabled" (hdbcli on PyPI)


def driver_installed() -> bool:
    return importlib.util.find_spec(DRIVER) is not None


def quote(name: str) -> str:
    """A SAP HANA quoted identifier: staging table names hold slashes (/1LT/DS...)."""
    return '"' + str(name).replace('"', '""') + '"'


@dataclass(frozen=True)
class StagingDatabase:
    """The staging schema a target's Cockpit uses (sap_systems.staging_db, the password kept apart, encrypted)."""

    host: str
    port: int
    user: str
    schema: str
    encrypt: bool = True
    validate_certificate: bool = True

    @classmethod
    def of(cls, stored: Optional[dict]) -> Optional["StagingDatabase"]:
        if not stored or not stored.get("host"):
            return None
        return cls(str(stored["host"]), int(stored.get("port") or PORT_CLOUD), str(stored.get("user") or ""),
                   str(stored.get("schema") or ""), bool(stored.get("encrypt", True)),
                   bool(stored.get("validate_certificate", True)))

    def public(self) -> dict:
        """What the screens and the fingerprint show: every field but the password."""
        return {"host": self.host, "port": self.port, "user": self.user, "schema": self.schema,
                "encrypt": self.encrypt, "validate_certificate": self.validate_certificate}


@dataclass
class HanaStaging:
    """A DB-API 2.0 connection (PEP 249) to the staging schema: metadata reads, ping, and the writer's inserts. Every
    statement passes the interface guard (``guard``) when one is given."""

    conn: Any
    schema: str
    guard: Any = None
    _inserted: list[str] = field(default_factory=list)

    def _exec(self, sql: str, params: Any = (), many: bool = False) -> Any:
        import contextlib

        cm = self.guard.sql(INTERFACE) if self.guard is not None else contextlib.nullcontext()
        with cm:
            cur = self.conn.cursor()
            try:
                if many:
                    cur.executemany(sql, params)
                    return None
                cur.execute(sql, params)
                return cur.fetchall() if cur.description else None
            finally:
                cur.close()

    def ping(self) -> bool:
        """One statement before any write (the gate's auth_preflight)."""
        return bool(self._exec("SELECT 1 FROM DUMMY"))

    def close(self) -> None:
        self.conn.close()

    def fields_of(self, table: str) -> list[StagingField]:
        """The table's columns from SYS.TABLE_COLUMNS, keys from SYS.CONSTRAINTS; [] when the schema has no such table."""
        rows = self._exec(_COLUMNS_SQL, (self.schema, table)) or []
        keys = {r[0] for r in self._exec(_KEYS_SQL, (self.schema, table)) or []}
        return [StagingField(str(n), str(n) in keys, str(t or "").upper(), int(ln or 0), int(sc or 0),
                             str(nl or "").upper() == "TRUE", None if dv is None else str(dv))
                for n, t, ln, sc, nl, dv in rows]

    def staging_tables(self, migration_object: Optional[str] = None) -> dict:
        """staging_load.discover's answer, read from the schema: /1LT/DS_MAPPING's rows (for ``migration_object``) and
        the fields of every staging table they name that the schema holds."""
        mfields = self.fields_of(MAPPING_TABLE)
        if not mfields:
            return {"available": False, "mapping": [], "tables": {}}
        names = [f.name for f in mfields]
        rows = [{n: str(v if v is not None else "").strip() for n, v in zip(names, r)}
                for r in self._exec(f"SELECT {', '.join(quote(n) for n in names)} FROM "
                                    f"{quote(self.schema)}.{quote(MAPPING_TABLE)}") or []]
        if migration_object:
            want = migration_object.strip().upper()
            rows = [r for r in rows if (r[OBJECT_COL].upper() == want if OBJECT_COL in names
                                        else any(v.upper() == want for v in r.values()))]
        tables: dict[str, list[StagingField]] = {}
        for r in rows:
            for v in [r[TABLE_COL]] if TABLE_COL in names else list(r.values()):
                if v.startswith(STAGING_PREFIX) and v != MAPPING_TABLE and v not in tables:
                    tables[v] = self.fields_of(v)
        return {"available": True, "mapping": rows, "tables": {t: f for t, f in tables.items() if f}}

    def insert(self, table: str, cols: list[str], rows: list[tuple], batch_size: int = BATCH_SIZE) -> int:
        """Parameterised INSERTs of ``rows`` into one staging table, in batches; nothing is committed here."""
        sql = (f"INSERT INTO {quote(self.schema)}.{quote(table)} ({', '.join(quote(c) for c in cols)}) "
               f"VALUES ({', '.join('?' for _ in cols)})")
        size = max(1, batch_size)
        for i in range(0, len(rows), size):
            self._exec(sql, rows[i:i + size], many=True)
        self._inserted.append(table)
        return len(rows)

    def commit(self) -> None:
        self.conn.commit()

    def rollback(self) -> None:
        self.conn.rollback()


def connect(db: StagingDatabase, password: str, guard: Any = None) -> HanaStaging:
    """A connection to the staging schema with autocommit off (hdbcli's default is on, per its PyPI page). Raises
    SAPConnectorError without the driver or when SAP HANA refuses; the message never carries the password."""
    if not driver_installed():
        raise SAPConnectorError(DRIVER_MISSING)
    from hdbcli import dbapi  # optional, installed by the customer (docker/Dockerfile.hana)

    try:
        conn = dbapi.connect(address=db.host, port=db.port, user=db.user, password=password,
                             encrypt="true" if db.encrypt else "false",
                             sslValidateCertificate="true" if db.validate_certificate else "false")
        conn.setautocommit(False)
    except Exception as e:  # noqa: BLE001 - the driver's own error class; its text names host and user only
        raise SAPConnectorError(f"SAP HANA staging schema {db.host}:{db.port}: {type(e).__name__}") from None
    return HanaStaging(conn, db.schema, guard)


@dataclass
class HanaSqlWriter:
    """The ``hana_sql`` StagingWriter: INSERTs into the tables /1LT/DS_MAPPING names (``tables``), one transaction for
    the whole load. ``write`` with ``testrun`` inserts and rolls back, so SAP HANA checks every row and keeps none."""

    db: HanaStaging
    tables: frozenset[str]
    batch_size: int = BATCH_SIZE
    transport: str = "sql"

    def write(self, table: str, df: pd.DataFrame, fields: list[StagingField], testrun: bool) -> dict:
        report = validate(df, fields, transport="sql")
        if not report["ok"]:
            return {"table": table, "status": "refused", "reason": "validation", "validation": report}
        if table not in self.tables or not table.startswith(STAGING_PREFIX):
            return {"table": table, "status": "refused", "reason": "not_mapped", "validation": report}
        cols = report["columns"]
        try:
            n = self.db.insert(table, cols, sql_rows(df, cols, fields), self.batch_size)
        except Exception as e:  # noqa: BLE001 - the driver's error: nothing of this load stays
            self.db.rollback()
            return {"table": table, "status": "error", "rows": 0, "reason": "database",
                    "messages": [{"type": "E", "message": _db_message(e)}], "validation": report}
        if testrun:
            self.db.rollback()
            return {"table": table, "status": "checked", "rows": 0, "checked_rows": n, "validation": report}
        return {"table": table, "status": "written", "rows": n, "validation": report}

    def finish(self, ok: bool) -> dict:
        """Commit every table of the load when ``ok``, else roll them all back."""
        if ok:
            try:
                self.db.commit()
                return {"committed": True, "rolled_back": False}
            except Exception as e:  # noqa: BLE001
                self.db.rollback()
                return {"committed": False, "rolled_back": True, "message": _db_message(e)}
        self.db.rollback()
        return {"committed": False, "rolled_back": True}


def _db_message(e: BaseException) -> str:
    """The driver's error, short. hdbcli errors carry (errorcode, errortext); a value may appear in the text, so it is
    cut, as the function module's messages are."""
    args = getattr(e, "args", ()) or ()
    text = " ".join(str(a) for a in args) or type(e).__name__
    return text[:300]

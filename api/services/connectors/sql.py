"""Generic read-only SQL connector (Postgres, MySQL, SQL Server, Oracle) over SQLAlchemy.

Drivers are optional and installed per customer: psycopg2 (postgresql), pymysql (mysql), pyodbc (mssql), oracledb
(oracle). Only a single SELECT (or WITH ... SELECT) statement is accepted; everything else is refused before it
reaches the database. Defence in depth: the database login should itself be a read-only account.
"""

from __future__ import annotations

import re
from typing import Any

import pandas as pd
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import URL

from .base import ConnectorError, SourceConnector, resolve_secret

DRIVERS = {"postgresql": "postgresql+psycopg2", "mysql": "mysql+pymysql", "mssql": "mssql+pyodbc",
           "oracle": "oracle+oracledb", "sqlite": "sqlite"}
_FORBIDDEN = re.compile(r"\b(insert|update|delete|merge|drop|alter|create|truncate|grant|revoke|exec|execute|"
                        r"into|outfile|dumpfile)\b", re.I)  # catches write CTEs and SELECT INTO
_STRIP = re.compile(r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"|--[^\n]*|/\*.*?\*/|#[^\n]*", re.S)


def check_select_only(sql: str) -> str:
    """The statement without a trailing semicolon, or ConnectorError when it is not one plain SELECT."""
    s = sql.strip().rstrip(";").strip()
    bare = _STRIP.sub(" ", s)  # literals and comments cannot hide or fake keywords
    if ";" in bare:
        raise ConnectorError("Only a single statement is allowed.")
    if not re.match(r"(select|with)\b", bare, re.I):
        raise ConnectorError("Only SELECT statements are allowed.")
    m = _FORBIDDEN.search(bare)
    if m:
        raise ConnectorError(f"Keyword not allowed in a read-only query: {m.group(1).upper()}.")
    return s


def paginate(dialect: str, sql: str, limit: int, offset: int) -> str:
    if not limit and not offset:
        return sql
    if dialect in ("postgresql", "mysql", "sqlite"):
        # MySQL needs a LIMIT whenever OFFSET is used
        return f"SELECT * FROM ({sql}) mx_q LIMIT {limit if limit else 2**62} OFFSET {offset}"
    fetch = f" FETCH NEXT {int(limit)} ROWS ONLY" if limit else ""
    order = " ORDER BY (SELECT NULL)" if dialect == "mssql" else ""
    return f"SELECT * FROM ({sql}) mx_q{order} OFFSET {int(offset)} ROWS{fetch}"


class SQLConnector(SourceConnector):
    kind = "sql"

    def __init__(self, cfg: dict[str, Any], jwt_secret: str = "") -> None:
        self.dialect = str(cfg.get("dialect") or "")
        if self.dialect not in DRIVERS:
            raise ConnectorError(f"Unsupported dialect {self.dialect}; use one of {sorted(DRIVERS)}.")
        url = URL.create(DRIVERS[self.dialect], username=cfg.get("username") or None,
                         password=resolve_secret(cfg, "password", jwt_secret) or None, host=cfg.get("host") or None,
                         port=cfg.get("port") or None, database=cfg.get("database") or None,
                         query=cfg.get("query") or {})
        try:
            self._engine = create_engine(url)
        except ModuleNotFoundError as e:
            raise ConnectorError(f"The {self.dialect} driver is not installed ({e.name}).") from e
        self.queries: dict[str, str] = dict(cfg.get("queries") or {})

    def ping(self) -> bool:
        try:
            with self._engine.connect() as c:
                c.execute(text("SELECT 1" + (" FROM DUAL" if self.dialect == "oracle" else "")))
            return True
        except Exception:
            return False

    def list_objects(self) -> list[str]:
        insp = inspect(self._engine)
        return sorted(self.queries) + sorted(insp.get_table_names())

    def _sql(self, name: str) -> str:
        if name in self.queries:
            return check_select_only(self.queries[name])
        if name not in inspect(self._engine).get_table_names():
            raise ConnectorError(f"Unknown table or query {name}.")
        q = self._engine.dialect.identifier_preparer.quote(name)
        return f"SELECT * FROM {q}"

    def read(self, name: str, limit: int = 0, offset: int = 0) -> pd.DataFrame:
        return self.query(self._sql(name), limit, offset)

    def query(self, sql: str, limit: int = 0, offset: int = 0) -> pd.DataFrame:
        stmt = paginate(self.dialect, check_select_only(sql), int(limit), int(offset))
        try:
            with self._engine.connect() as c:
                return pd.read_sql_query(text(stmt), c)
        except Exception as e:
            raise ConnectorError(f"Query failed: {type(e).__name__}") from e  # driver text may echo the DSN

    def close(self) -> None:
        self._engine.dispose()

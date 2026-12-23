"""Columnar engine: DuckDB over snapshot Parquet read through pyarrow's S3 filesystem, no DuckDB extension.

Spine stub (docs/phase2/W1-foundation-spec.md section 5.4): signatures are the contract, bodies belong to lane A.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, ContextManager, Iterator

if TYPE_CHECKING:
    import duckdb
    import pyarrow as pa
    import pyarrow.fs


def memory_limit_mb() -> int:
    raise NotImplementedError("columnar.memory_limit_mb: lane A")


def connect(*, memory_mb: int | None = None, threads: int | None = None) -> ContextManager["duckdb.DuckDBPyConnection"]:
    raise NotImplementedError("columnar.connect: lane A")


def filesystem() -> "pyarrow.fs.FileSystem":
    raise NotImplementedError("columnar.filesystem: lane A")


def table_view(con, session, tenant_id: str, version_id: str, table: str, *, kind: str = "table",
               columns: list[str] | None = None, view: str | None = None) -> str:
    """Registers the table in the connection and returns the view name."""
    raise NotImplementedError("columnar.table_view: lane A")


def register_rows(con, view: str, batches: "pa.RecordBatchReader | pa.Table") -> str:
    raise NotImplementedError("columnar.register_rows: lane A")


def stream(con, sql: str, params: list | None = None, batch_rows: int = 50_000) -> Iterator["pa.RecordBatch"]:
    raise NotImplementedError("columnar.stream: lane A")


def copy_to(con, sql: str, params: list | None, path: str, fmt: str) -> int:
    """'parquet' or 'jsonl'; returns the rows written."""
    raise NotImplementedError("columnar.copy_to: lane A")


def record_across(session, tenant_id: str, versions: list[str], table: str, key: dict[str, str],
                  columns: list[str]) -> list[dict]:
    """One record in each snapshot, sensitive columns masked."""
    raise NotImplementedError("columnar.record_across: lane A")


def delta_page(session, tenant_id: str, version_id: str, table: str, *, op: str | None, limit: int,
               after: str | None) -> list[dict]:
    raise NotImplementedError("columnar.delta_page: lane A")

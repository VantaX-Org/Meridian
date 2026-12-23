"""Parquet storage of shadow load predictions and actual load logs (docs/phase2/W4-programme-spec.md sections 5.4, 5.8).
Lane A builds this module, except ``run_prefix`` which the spine needs for ``delete_run``.

migration-shadow/<tenant>/<run>/predicted.parquet and .../actual/<log_id>.parquet, in the uploads bucket and outside
staging/ (as migration-snapshots/ is). Neither file holds a field value.
"""
from __future__ import annotations

from typing import Any

PREFIX = "migration-shadow"


def run_prefix(tenant_id: Any, run_id: Any) -> str:
    """The prefix holding everything stored for one run, with a trailing slash."""
    return f"{PREFIX}/{tenant_id}/{run_id}/"


def write_predicted(tenant_id: str, run_id: str, rows: "pa.RecordBatchReader") -> tuple[str, str, int]:  # noqa: F821
    raise NotImplementedError("lane A")  # object_key, sha256, rows


def write_actual(tenant_id: str, run_id: str, log_id: str, rows: Any) -> tuple[str, str, int]:
    raise NotImplementedError("lane A")


def predicted_view(con: Any, tenant_id: str, run_id: str) -> str:
    raise NotImplementedError("lane A")


def actual_view(con: Any, tenant_id: str, run_id: str, log_ids: list[str]) -> str:
    raise NotImplementedError("lane A")


def erase_keys(tenant_id: str, run_id: str, record_keys: set[str]) -> int:
    raise NotImplementedError("lane A")


def delete_run(tenant_id: str, run_id: str) -> int:
    raise NotImplementedError("lane A")

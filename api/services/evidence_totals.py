"""Exact totals over the export snapshot for an evidence pack (docs/phase2/W4-programme-spec.md sections 8.3, 8.7).
Lane D builds this module. Pure over DuckDB views and the dictionary."""
from __future__ import annotations

from typing import Any


def row_hash_total(con: Any, view: str, fields: list[str], group: str | None) -> dict[str, tuple[int, str]]:
    raise NotImplementedError("lane D")  # org unit -> (records, hash)


def key_hash_total(con: Any, view: str, table: str, dictionary: Any, group: str | None,
                   keys: "pa.Table | None" = None) -> dict[str, str]:  # noqa: F821
    raise NotImplementedError("lane D")


def value_totals(con: Any, view: str, table: str, dictionary: Any, group: str | None) -> dict[str, list[dict]]:
    raise NotImplementedError("lane D")


def org_unit_column(table: str) -> tuple[str | None, str | None]:
    raise NotImplementedError("lane D")  # field, kind from sap/dictionaries/migration/org_units.yaml

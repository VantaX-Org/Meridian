"""Shadow load predictors (docs/phase2/W4-programme-spec.md section 5.2, 5.3, 5.8). Lane A builds this module.

Pure: frames in, prediction arrays out. The catalogue is sap/dictionaries/migration/load_predictors.yaml (ids are
append-only) plus the rules of s4_load_rules.yaml, which enter by reference.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

import pandas as pd


@dataclass(frozen=True)
class Predictor:
    id: str
    family: str
    severity: str
    from_gap: tuple[str, ...]
    from_rule: str | None
    function: str | None
    reads: tuple[str, ...]
    scope: str
    words: str


@dataclass(frozen=True)
class Prediction:
    """One predicted failure of one record. Never a field value: ``value_digest`` is a keyed hash."""
    module: str
    source_table: str
    record_key: str
    target_table: str
    target_key: str | None
    target_field: str
    predictor: str
    severity: str
    basis: str            # live | baseline | learned
    provisional: bool
    org_unit: str
    value_digest: str | None


@dataclass(frozen=True)
class NotEvaluated:
    predictor: str
    reason: str
    table: str | None


class ShadowSink:
    """Buffers prediction Arrow arrays per 100,000 rows. ``engine.analyze`` and ``load_sim.simulate`` call ``add`` with
    every failing index before the findings cap; with no sink nothing changes."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        raise NotImplementedError("lane A")

    def add(self, table: str, keys: Any, gap_type: str, target: Any, severity: str, provenance: str,
            values: Any) -> None:
        raise NotImplementedError("lane A")


def catalogue() -> dict[str, Predictor]:
    raise NotImplementedError("lane A")  # lru_cache; load_predictors.yaml + s4_load_rules.yaml


def catalogue_sha256() -> str:
    raise NotImplementedError("lane A")


def predictor_for_gap(gap_type: str, detail: str) -> str | None:
    raise NotImplementedError("lane A")  # 'check_table_value' -> 'SL-CT'; 's4_load' + 'S4L-..' -> 'SL-S4L-..'


def number_ranges(load: dict[str, pd.DataFrame], config: dict[str, list[dict]],
                  dictionary: Any) -> tuple[list[Prediction], list[NotEvaluated]]:
    raise NotImplementedError("lane A")


def field_status_group(load: dict[str, pd.DataFrame], config: dict[str, list[dict]],
                       dictionary: Any) -> tuple[list[Prediction], list[NotEvaluated]]:
    raise NotImplementedError("lane A")  # SL-FS-GRP


def posting_period(load: dict[str, pd.DataFrame], config: dict[str, list[dict]],
                   posting_date: date | None) -> tuple[list[Prediction], list[NotEvaluated]]:
    raise NotImplementedError("lane A")


def reference_sets(plan: Any, blocked: dict[str, set[str]], target_keys: dict[str, set[str]],
                   load: dict[str, pd.DataFrame]) -> list[Prediction]:
    raise NotImplementedError("lane A")


def learned(load: dict[str, pd.DataFrame], rules: list[dict], key: bytes) -> list[Prediction]:
    raise NotImplementedError("lane A")

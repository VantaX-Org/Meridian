"""Organisational layers of a rule: global, region, country (docs/phase2/W5-scale-aletheia-spec.md section 8.3).
Pure module. SPINE STUB: signatures only; lane C owns this file and fills it.
"""
from __future__ import annotations

ORG_FIELDS = ("BUKRS", "WERKS", "LAND1")


def org_field(columns: list[str], table: str) -> str | None:
    raise NotImplementedError


def variants(rule: dict, entries: list[dict], org_values: dict[str, list[str]]) -> list[dict]:
    raise NotImplementedError


def merge(rule: dict, results: list["CheckResult"]) -> "CheckResult":  # noqa: F821
    raise NotImplementedError

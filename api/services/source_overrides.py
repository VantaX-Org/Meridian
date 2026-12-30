"""Per-system source overrides for cloud extraction.

The canonical dictionaries describe the *standard* API surface of a system
(``sap/dictionaries/canonical/*.yaml``). A tenant's real surface differs: entity-set names
that are suffixed per tenant (``Goal_<planId>``), vendor spellings that vary
(``workscheduleCode`` vs ``workScheduleCode``), and properties the API user may not read. When
a canonical source does not resolve there, the rule reading it is silently not evaluated.

A correction found on one customer's system belongs to that system, never to the code every
customer runs. So the overrides of a system live in the database, keyed by tenant and system
(table ``system_overrides``, migration 240, RLS), edited and audited in the system screen
(api/routes/system_overrides.py):

- ``sources``: ``{"TABLE.FIELD": "Entity.property"}``;
- ``set_aliases``: ``{"Entity": "TenantEntity"}``, the tenant's name for a canonical entity set;
- ``excluded_sets``: entity sets never requested on this system;
- ``locale``: the label locale of picklist codes (else the tenant's default language is inferred);
- ``page_size``: SF ``customPageSize`` (1-1000; else SF's server page).

Resolution order, most specific first:

  1. this system's override for the table and field (database)
  2. the built-in default below: properties of the system type itself, never of one tenant
  3. the canonical ``source``

then the system's alias for the resolved entity set. The old per-system YAML
(``sap/dictionaries/overrides/<system_type>.yaml``) was keyed by system id alone and is no longer
read: a deployment that still has one is warned to enter it in the system screen.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import text

logger = logging.getLogger("meridian.source_overrides")

ROOT = Path(__file__).resolve().parents[2]
OVERRIDE_DIR = ROOT / "sap" / "dictionaries" / "overrides"

# Corrections that are properties of SuccessFactors itself rather than of one tenant, each
# verified against a live tenant's $metadata. Kept here so a deployment that needs them does
# not have to reproduce the investigation, and so the canonical file stays generic.
BUILTIN: dict[str, dict[str, dict[str, str]]] = {
    "successfactors": {
        "*": {
            # `Goal` is not an entity set in the OData catalogue; goals are served from one set per
            # goal plan (Goal_<planId>), which carries id/name/state/userId/metric/due/start/weight/
            # flag/lastModified/modifier/currentOwner/category. The plan ids belong to the tenant, so
            # this is a family: every goal plan set in the tenant's catalogue is read, rows stacked.
            "GOALPLAN.GOAL_ID": "Goal_*.id",
            "GOALPLAN.USERID": "Goal_*.userId",
            "GOALPLAN.GOAL_NAME": "Goal_*.name",
            "GOALPLAN.GOAL_METRIC": "Goal_*.metric",
            "GOALPLAN.GOAL_STATUS": "Goal_*.state",
            "GOALPLAN.GOAL_WEIGHT": "Goal_*.weight",
            "GOALPLAN.VISIBILITY_FLAG": "Goal_*.flag",
            "GOALPLAN.LAST_MODIFIED": "Goal_*.lastModified",
            "GOALPLAN.MODIFIER": "Goal_*.modifier",
            "GOALPLAN.CURRENT_OWNER": "Goal_*.currentOwner",
            "GOALPLAN.GOAL_CATEGORY": "Goal_*.category",
            "GOALPLAN.TARGET_DATE": "Goal_*.due",
            "GOALPLAN.GOAL_START_DATE": "Goal_*.start",
            # EmpJob spells the work-schedule property in lower case.
            "EMPEMPLOYMENT.WORK_SCHEDULE": "EmpJob.workscheduleCode",
            "EMPJOBHIST.WORK_SCHEDULE": "EmpJob.workscheduleCode",
            # Successor carries the nominee id under its own name, and the emergency flag.
            "SUCCESSIONCANDIDATE.NOMINEE_ID": "Successor.nomineeUserId",
            "SUCCESSIONCANDIDATE.EMERGENCY_SUCCESSOR_FLAG": "Successor.isEmergencyCover",
            # TalentPool's identifier property is `code`.
            "SUCCESSIONCANDIDATE.TALENT_POOL_ID": "TalentPool.code",
            # FormHeader spells it formTemplateId; JobApplication exposes `rating`.
            "PMREVIEWRESULT.FORM_TEMPLATE_ID": "FormHeader.formTemplateId",
            "JOBAPPLICATION.RATING": "JobApplication.rating",
        }
    }
}


@dataclass(frozen=True)
class SystemOverrides:
    """One system's corrections (see the module docstring). Empty is the default for every system."""
    sources: dict[str, str] = field(default_factory=dict)
    set_aliases: dict[str, str] = field(default_factory=dict)
    excluded_sets: frozenset[str] = frozenset()
    locale: str | None = None
    page_size: int | None = None
    updated_by: str | None = None
    updated_at: Any = None

    def as_dict(self) -> dict:
        return {"sources": dict(sorted(self.sources.items())), "set_aliases": dict(sorted(self.set_aliases.items())),
                "excluded_sets": sorted(self.excluded_sets), "locale": self.locale, "page_size": self.page_size}


NONE = SystemOverrides()
COLS = "sources, set_aliases, excluded_sets, locale, page_size, updated_by, updated_at"


def from_row(row) -> SystemOverrides:
    if not row:
        return NONE
    return SystemOverrides(json.loads(row[0] or "{}"), json.loads(row[1] or "{}"), frozenset(json.loads(row[2] or "[]")),
                           row[3], row[4], row[5], row[6])


def load(session, tenant_id, system_id) -> SystemOverrides:
    """The overrides of one tenant's system; empty when it has none or there is no session."""
    if session is None or not system_id or not tenant_id:
        return NONE
    _warn_legacy_files()
    row = session.execute(text(f"SELECT {COLS} FROM system_overrides WHERE tenant_id = :t AND system_id = :s"),
                          {"t": str(tenant_id), "s": str(system_id)}).first()
    return from_row(row)


SAVE_SQL = text(
    "INSERT INTO system_overrides (tenant_id, system_id, sources, set_aliases, excluded_sets, locale, page_size, "
    "updated_by, updated_at) VALUES (:t, :s, :src, :al, :ex, :loc, :ps, :by, :at) "
    "ON CONFLICT (tenant_id, system_id) DO UPDATE SET sources = excluded.sources, set_aliases = excluded.set_aliases, "
    "excluded_sets = excluded.excluded_sets, locale = excluded.locale, page_size = excluded.page_size, "
    "updated_by = excluded.updated_by, updated_at = excluded.updated_at")


def save_params(tenant_id, system_id, ov: SystemOverrides, by: str | None) -> dict:
    d = ov.as_dict()
    return {"t": str(tenant_id), "s": str(system_id), "src": json.dumps(d["sources"]), "al": json.dumps(d["set_aliases"]),
            "ex": json.dumps(d["excluded_sets"]), "loc": ov.locale, "ps": ov.page_size, "by": by,
            "at": datetime.now(timezone.utc)}


_warned = False


def _warn_legacy_files() -> None:
    global _warned
    if not _warned and any(OVERRIDE_DIR.glob("*.yaml")):
        logger.warning(f"{OVERRIDE_DIR}/*.yaml is no longer read: enter its corrections in the system screen "
                       "(Connection, Extract corrections)")
    _warned = True


def override_for(system_type: str, overrides: SystemOverrides | None, table: str, field: str) -> str | None:
    """The overridden ``Entity.property`` source, or None to keep the canonical one."""
    key = f"{table}.{field}"
    if overrides and key in overrides.sources:
        return overrides.sources[key]
    return (BUILTIN.get(system_type, {}).get("*") or {}).get(key)


def alias(overrides: SystemOverrides | None, src: str | None) -> str | None:
    """``Entity.property`` with the system's own name for the entity set."""
    if not src or not overrides or not overrides.set_aliases:
        return src
    ent, dot, rest = src.partition(".")
    return overrides.set_aliases.get(ent, ent) + dot + rest


def resolve_source(system_type: str, overrides: SystemOverrides | None, table: str, field: str,
                   canonical: str | None) -> str | None:
    """The source to use for ``table.field``: this system's override, else the built-in default, else canonical;
    then the system's alias for the entity set."""
    return alias(overrides, override_for(system_type, overrides, table, field) or canonical)

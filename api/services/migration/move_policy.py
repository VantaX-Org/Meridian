"""A move project's policy: the decisions one project takes, stored per tenant and project (move_policies,
migration 248), never in code. A plan copies the resolved policy when it is made (move_plans.policy), so a later
edit never changes a plan already approved, and one project's policy never reaches another project's plan.

The code keeps SAP standard behaviour only (``DEFAULTS``): every country loads, no target value is replaced, no
row is changed by a project decision, and a pilot needs the project to name its active status codes.

Keys:

- ``exclude_countries``: countries (latest EmpJob.countryOfCompany) whose people never load.
- ``active_status``: EmpJob.emplStatus codes a pilot sample counts as active. A pilot needs them.
- ``decisions``: which move defaults apply (D1 user accounts, D2 duplicate addresses, D3 manager flags,
  D5 pay scale check; instance_move.apply_defaults). None by default.
- ``not_in_source`` (D7): entities the source has no set for; their dictionary tables are listed, not loaded.
- ``source_wins_stages`` (D8): SF_MOVE_STAGES labels whose source values replace differing target values. None by
  default: SAP standard is create-only, a value the target holds is never changed.
- ``jpb_labels``: the label property per Job Profile Builder entity that jpb_issues checks per locale. The
  default is the SAP standard JPB label property of each entity.
- ``first_record``: {picklist id: values a person's first record may hold} for the target rules
  (sap/sf_target_rules.py first_record, L2).
- ``move_security`` (L10f): permission groups and role assignments (move_order.SECURITY: DynamicGroup, RBPRole,
  RBPRule and the group definition sets) load only when the project switches this on. Off by default: they are left
  out of the plan, listed, and never archived or sent. On, they load in their own last wave, with a plan warning.
- ``learning_licensed`` (L10g): the customer licenses SAP SuccessFactors Learning. Off, the Learning tables are
  listed as not licensed; on, their rows go to the archive file with the Learning API route stated (no writer yet).
"""
from __future__ import annotations

import copy
import json
from typing import Any, Optional

DECISIONS = ("D1", "D2", "D3", "D5")
DEFAULT_PROJECT = "default"

DEFAULTS: dict[str, Any] = {
    "exclude_countries": [],
    "active_status": [],
    "decisions": [],
    "not_in_source": [],
    "source_wins_stages": [],
    # SAP SuccessFactors Job Profile Builder: FamilyEntity, RoleEntity and JobProfile are listed by name,
    # JobDescTemplate by title (the properties carry one <prop>_<locale> per locale switched on)
    "jpb_labels": {"FamilyEntity": "name", "RoleEntity": "name", "JobProfile": "name", "JobDescTemplate": "title"},
    "first_record": {},
    "move_security": False,
    "learning_licensed": False,
}
FLAGS = ("move_security", "learning_licensed")

SELECT_SQL = "SELECT project, body, updated_by, updated_at FROM move_policies WHERE tenant_id = :t AND project = :p"
LIST_SQL = "SELECT project, body, updated_by, updated_at FROM move_policies WHERE tenant_id = :t ORDER BY project"
UPSERT_SQL = ("INSERT INTO move_policies (tenant_id, project, body, updated_by) VALUES (:t, :p, :b, :u) "
              "ON CONFLICT (tenant_id, project) DO UPDATE SET body = EXCLUDED.body, updated_by = EXCLUDED.updated_by, "
              "updated_at = CURRENT_TIMESTAMP")


def resolve(stored: Optional[dict | str]) -> dict:
    """The policy in force: the stored project values over DEFAULTS. Keys DEFAULTS does not know are dropped."""
    body = json.loads(stored) if isinstance(stored, str) else (stored or {})
    out = copy.deepcopy(DEFAULTS)
    out.update({k: v for k, v in body.items() if k in DEFAULTS and v is not None})
    bad = sorted(set(out["decisions"]) - set(DECISIONS))
    if bad:
        raise ValueError(f"unknown decision(s) {', '.join(bad)}; known: {', '.join(DECISIONS)}")
    for k in FLAGS:
        if not isinstance(out[k], bool):
            raise ValueError(f"{k} is true or false, not {out[k]!r}")
    return out


def of_plan(plan: dict) -> dict:
    """The policy a plan row carries (move_plans.policy, copied when the plan was made), resolved. A plan made
    before policies existed gets DEFAULTS; its own exclude_countries and sample columns still apply."""
    return resolve(plan.get("policy"))

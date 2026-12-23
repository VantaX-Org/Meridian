"""Process Document Writer — enriches L1-L5 process hierarchy with DQ status.

Takes a module's findings, SPRO config baseline, and config impact results,
then produces a fully annotated process document showing field-level readiness.

Colour coding:
  green  — check passed (no affected records, errored, pass_rate >= 95%) or no findings
  amber  — check has warnings (pass_rate 70-95% or severity=medium)
  red    — check failed (pass_rate < 70% or severity=critical/high)

Only a failing finding is classified: stored findings include passing checks, so a
critical rule that passes stays green (same test as ``pdf_reports.failing``).

Overall L3 process readiness is the worst status from its child L4 sub-processes.
L4 readiness is the worst of its L5 activities; an activity is the worst of its fields.
"""

import logging
from typing import Any

from sap.process_definitions import definitions

logger = logging.getLogger("meridian.services.process_writer")

# Thresholds for DQ status classification
_PASS_RATE_GREEN = 95.0  # findings.pass_rate is 0-100 (checks/base.py)
_PASS_RATE_AMBER = 70.0

# Severity levels that force red regardless of pass_rate
_RED_SEVERITIES = {"critical", "high"}

# Status ordering for worst-of aggregation
_STATUS_RANK: dict[str, int] = {
    "green": 0,
    "amber": 1,
    "red": 2,
}


def generate_process_document(
    module: str,
    findings_by_check: dict[str, dict[str, Any]],
    spro_config: dict[str, Any],
    config_impact: list[dict[str, Any]],
    field_actions: dict[str, list[dict[str, Any]]] | None = None,
    l6_evidence: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Generate an enriched process document for a given module.

    Parameters
    ----------
    module
        SAP module key (e.g. ``"accounts_payable"``).
    findings_by_check
        Dict mapping check_id to its finding summary dict.
        Expected keys per entry: ``severity``, ``pass_rate``,
        ``affected_count``, ``total_count``, ``message``.
    spro_config
        SPRO / baseline configuration data keyed by config table name.
        Used to annotate each field with its current config dependency.
    config_impact
        List of config impact result dicts (output of ``config_impact_node``).
        Each entry has ``check_id``, ``target_feature``, ``impact_type``, etc.

    field_actions
        L6: ``{l5_id: [field action rows]}`` of the system's current process evidence run
        (``field_actions.by_l5``). None: no evidence; every activity then carries an empty ``l6``.
    l6_evidence
        ``{run_id, date, from}`` of that run, or None.

    Returns
    -------
    list[dict]
        List of enriched L1 process documents that reference the given module.
        Each document mirrors the L1-L5 hierarchy with added ``dq_status``,
        ``config_dependency``, and ``readiness`` annotations.
    """
    # Index config impact by check_id for fast lookup
    impact_index: dict[str, list[dict[str, Any]]] = {}
    for item in config_impact:
        cid = item.get("check_id", "")
        if cid:
            impact_index.setdefault(cid, []).append(item)

    enriched_processes: list[dict[str, Any]] = []

    for l1 in definitions():
        # Only include processes that reference this module
        if module not in l1.get("modules", []):
            continue

        enriched_l1 = _enrich_l1(l1, findings_by_check, spro_config, impact_index, field_actions)
        enriched_l1["l6_evidence"] = l6_evidence if field_actions is not None else None
        enriched_processes.append(enriched_l1)

    logger.info(
        "Generated %d process documents for module '%s'",
        len(enriched_processes),
        module,
    )
    return enriched_processes


def _enrich_l1(
    l1: dict[str, Any],
    findings_by_check: dict[str, dict[str, Any]],
    spro_config: dict[str, Any],
    impact_index: dict[str, list[dict[str, Any]]],
    field_actions: dict[str, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Enrich an L1 process with DQ status at every level."""
    result = {
        "l1_id": l1["id"],
        "l1_name": l1["name"],
        "l1_description": l1.get("description", ""),
        "system": _module_to_system(l1.get("modules", [])),
        "l2_groups": [],
        "readiness": "green",
    }

    worst_l1 = "green"

    for l2 in l1.get("l2", []):
        enriched_l2 = _enrich_l2(l2, findings_by_check, spro_config, impact_index, field_actions)
        result["l2_groups"].append(enriched_l2)
        worst_l1 = _worst_status(worst_l1, enriched_l2.get("readiness", "green"))

    result["readiness"] = worst_l1
    return result


def _enrich_l2(
    l2: dict[str, Any],
    findings_by_check: dict[str, dict[str, Any]],
    spro_config: dict[str, Any],
    impact_index: dict[str, list[dict[str, Any]]],
    field_actions: dict[str, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Enrich an L2 process area."""
    result = {
        "l2_id": l2["id"],
        "l2_name": l2["name"],
        "l3_processes": [],
        "readiness": "green",
    }

    worst_l2 = "green"

    for l3 in l2.get("l3", []):
        enriched_l3 = _enrich_l3(l3, findings_by_check, spro_config, impact_index, field_actions)
        result["l3_processes"].append(enriched_l3)
        worst_l2 = _worst_status(worst_l2, enriched_l3.get("overall_readiness", "green"))

    result["readiness"] = worst_l2
    return result


def _enrich_l3(
    l3: dict[str, Any],
    findings_by_check: dict[str, dict[str, Any]],
    spro_config: dict[str, Any],
    impact_index: dict[str, list[dict[str, Any]]],
    field_actions: dict[str, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Enrich an L3 process. Readiness = worst status from its L4 sub-processes."""
    result = {
        "l3_id": l3["id"],
        "l3_name": l3["name"],
        "description": l3.get("description", ""),
        "l4_subprocesses": [],
        "overall_readiness": "green",
    }

    worst_l3 = "green"

    for l4 in l3.get("l4", []):
        enriched_l4 = _enrich_l4(l4, findings_by_check, spro_config, impact_index, field_actions)
        result["l4_subprocesses"].append(enriched_l4)
        worst_l3 = _worst_status(worst_l3, enriched_l4.get("step_status", "green"))

    result["overall_readiness"] = worst_l3
    return result


def _enrich_l4(
    l4: dict[str, Any],
    findings_by_check: dict[str, dict[str, Any]],
    spro_config: dict[str, Any],
    impact_index: dict[str, list[dict[str, Any]]],
    field_actions: dict[str, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Enrich an L4 sub-process. Readiness = worst status from its L5 activities."""
    result = {
        "l4_id": l4["id"],
        "l4_name": l4["name"],
        "tcode": l4.get("tcode") or "",
        "description": l4.get("description", ""),
        "config_dependency": l4.get("config_dependency"),
        "activities": [],
        "step_status": "green",
    }

    worst_l4 = "green"

    for act in l4.get("activities", []):
        enriched = _enrich_l5_activity(act, findings_by_check, spro_config, impact_index, field_actions)
        result["activities"].append(enriched)
        worst_l4 = _worst_status(worst_l4, enriched["activity_status"])

    result["step_status"] = worst_l4
    return result


def _enrich_l5_activity(
    act: dict[str, Any],
    findings_by_check: dict[str, dict[str, Any]],
    spro_config: dict[str, Any],
    impact_index: dict[str, list[dict[str, Any]]],
    field_actions: dict[str, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Enrich an L5 activity. Status = worst status of its fields."""
    fields = [_enrich_l5(f, findings_by_check, spro_config, impact_index) for f in act.get("fields", [])]
    worst = "green"
    for f in fields:
        worst = _worst_status(worst, f["dq_status"])
    check_ids = list(dict.fromkeys([*act.get("check_ids", []), *(f["check_id"] for f in fields if f["check_id"])]))
    return {
        "l5_id": act["id"],
        "l5_name": act["name"],
        "tcode": act.get("tcode") or "",
        "description": act.get("description", ""),
        "fields": fields,
        "check_ids": check_ids,
        "activity_status": worst,
        "l6": [] if field_actions is None else _l6(fields, field_actions.get(act["id"], []), findings_by_check, spro_config, impact_index),
    }


def _l6(
    fields: list[dict[str, Any]],
    actions: list[dict[str, Any]],
    findings_by_check: dict[str, dict[str, Any]],
    spro_config: dict[str, Any],
    impact_index: dict[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    """L6 of one activity: a reference field and what change documents saw written to it, merged per field and action.

    ``source`` is ``reference`` (the model names the field, no change document), ``change_document`` (written, not in
    the model) or ``both``. A create is table grain: its field is ``TABLE.KEY``."""
    by_field: dict[str, list[dict[str, Any]]] = {}
    for a in actions:
        by_field.setdefault(f"{a['table']}.{a['field']}".upper(), []).append(a)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for f in fields:
        name = (f["field"] or "").upper()
        seen.add(name)
        hits = by_field.get(name)
        if not hits:
            out.append({"field": f["field"], "source": "reference", "action": None, "events": 0, "records": 0, "users": 0,
                        "roles": [], "first_at": None, "last_at": None, "dq_status": f["dq_status"]})
            continue
        out.extend(_l6_row(f["field"], "both", a, f["dq_status"]) for a in hits)
    for name, hits in by_field.items():
        if name in seen:
            continue
        dq = _enrich_l5({"field": name}, findings_by_check, spro_config, impact_index)["dq_status"]
        out.extend(_l6_row(name, "change_document", a, dq) for a in hits)
    return out


def _l6_row(field: str, source: str, a: dict[str, Any], dq_status: str) -> dict[str, Any]:
    return {"field": field, "source": source, "action": a["action"], "events": a["events"], "records": a["records"],
            "users": a["users"], "roles": a["roles"], "first_at": a["first_at"], "last_at": a["last_at"],
            "dq_status": dq_status}


def activity_statuses(
    document: Any,
    findings_by_check: dict[str, dict[str, Any]],
    spro_config: dict[str, Any],
    config_impact: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """DQ colouring per L5 activity of any ``ProcessModelDocument`` (shipped or tenant-edited).

    Returns ``{l5_id: {dq_status, pass_rate, affected_count, finding_count}}`` with the
    thresholds of ``generate_process_document``: the designer overlay and the readiness
    page share this one colouring. ``pass_rate`` is the lowest among the activity's checks;
    ``affected_count`` sums distinct checks; ``finding_count`` counts checks with a finding.
    """
    impact_index: dict[str, list[dict[str, Any]]] = {}
    for item in config_impact:
        if item.get("check_id"):
            impact_index.setdefault(item["check_id"], []).append(item)
    out: dict[str, dict[str, Any]] = {}
    for l4 in document.all_l4():
        for act in l4.activities:
            enriched = _enrich_l5_activity(act.model_dump(), findings_by_check, spro_config, impact_index)
            seen: set[str] = set()
            rates: list[float] = []
            affected = 0
            for f in enriched["fields"]:
                cid = f["check_id"]
                if cid and cid in findings_by_check and cid not in seen:
                    seen.add(cid)
                    affected += int(f["affected_count"] or 0)
                    if f["pass_rate"] is not None:
                        rates.append(float(f["pass_rate"]))
            out[act.id] = {"dq_status": enriched["activity_status"], "pass_rate": min(rates) if rates else None,
                           "affected_count": affected, "finding_count": len(seen)}
    return out


def _enrich_l5(
    l5: dict[str, Any],
    findings_by_check: dict[str, dict[str, Any]],
    spro_config: dict[str, Any],
    impact_index: dict[str, list[dict[str, Any]]],
    field_actions: dict[str, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Enrich a single L5 field with DQ status and config dependency."""
    check_id = l5.get("check_id") or ""
    config_source = l5.get("config_source") or ""

    result: dict[str, Any] = {
        "field": l5.get("field", ""),
        "check_id": check_id,
        "description": l5.get("description", ""),
        "mandatory": l5.get("mandatory", False),
        "config_source": config_source,
        "dq_status": "green",
        "pass_rate": None,
        "affected_count": 0,
        "finding_message": "",
        "config_dependency": None,
    }

    # --- DQ status from findings ---
    finding = findings_by_check.get(check_id)
    if finding:
        result["dq_status"] = _classify_finding(finding) if _failing(finding) else "green"
        result["pass_rate"] = finding.get("pass_rate")
        result["affected_count"] = finding.get("affected_count", 0)
        result["finding_message"] = finding.get("message", "")

    # --- Config dependency from SPRO baseline ---
    if config_source and spro_config:
        # config_source may be a table name like "T052" or a compound like
        # "T077Y (field status)".  Extract the table name portion.
        table_name = config_source.split("(")[0].strip().split(" / ")[0].strip()
        config_data = spro_config.get(table_name)
        if config_data is not None:
            result["config_dependency"] = {
                "config_table": table_name,
                "description": f"Governed by SPRO table {table_name}",
                "has_config": True,
                "config_record_count": len(config_data) if isinstance(config_data, list) else 1,
            }
        else:
            result["config_dependency"] = {
                "config_table": table_name,
                "description": f"No SPRO baseline found for {table_name}",
                "has_config": False,
                "config_record_count": 0,
            }

    return result


def _module_to_system(modules: list[str]) -> str:
    """Map module list to the primary SAP system type."""
    SF_MODULES = {
        "employee_central", "compensation", "benefits", "payroll_integration",
        "performance_goals", "succession_planning", "recruiting_onboarding",
        "learning_management", "time_attendance",
    }
    EWMS_MODULES = {
        "ewms_stock", "ewms_transfer_orders", "batch_management",
        "mdg_master_data", "grc_compliance", "fleet_management",
        "transport_management", "wm_interface", "cross_system_integration",
    }
    for m in modules:
        if m in SF_MODULES:
            return "SuccessFactors"
        if m in EWMS_MODULES:
            return "eWMS"
    return "ECC"


def _failing(finding: dict[str, Any]) -> bool:
    """The rule failed: records affected and the check did not error (``pdf_reports.failing``)."""
    return not finding.get("error") and int(finding.get("affected_count") or 0) > 0


def _classify_finding(finding: dict[str, Any]) -> str:
    """Classify a finding into green / amber / red based on pass_rate and severity.

    Rules:
      - severity critical or high -> red (regardless of pass_rate)
      - pass_rate < 70% -> red
      - pass_rate 70-95% or severity medium -> amber
      - pass_rate >= 95% and severity low/info -> green
    """
    severity = (finding.get("severity") or "").lower()
    pass_rate = finding.get("pass_rate")

    # Severity override
    if severity in _RED_SEVERITIES:
        return "red"

    # Pass-rate based
    if pass_rate is not None:
        if pass_rate < _PASS_RATE_AMBER:
            return "red"
        if pass_rate < _PASS_RATE_GREEN:
            return "amber"
        return "green"

    # If severity is medium but no pass_rate, treat as amber
    if severity == "medium":
        return "amber"

    return "green"


def _worst_status(current: str, incoming: str) -> str:
    """Return the more severe of two statuses."""
    if _STATUS_RANK.get(incoming, 0) > _STATUS_RANK.get(current, 0):
        return incoming
    return current

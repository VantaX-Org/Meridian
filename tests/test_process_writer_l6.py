"""L6 in the process writer (docs/phase2/W3-process-spec.md section 6.4)."""
from __future__ import annotations

from api.services import process_writer as pw
from sap.process_definitions import definitions


def _act():
    for l1 in definitions():
        for l2 in l1.get("l2", []):
            for l3 in l2.get("l3", []):
                for l4 in l3.get("l4", []):
                    for a in l4.get("activities", []):
                        if len(a.get("fields", [])) >= 2 and a["fields"][0].get("check_id"):
                            return l1, a
    raise AssertionError("no activity with two fields and a check")


def _row(table: str, field: str, action: str, events: int = 5) -> dict:
    return {"tcode": "X", "table": table, "field": field, "action": action, "l5_id": None, "l4_id": None, "events": events,
            "records": 4, "users": 2, "roles": [{"role_class": "BUYERS", "user_type": "A", "events": events}],
            "first_at": "2025-01-01", "last_at": "2025-06-01", "in_dictionary": True}


def test_l5_gets_l6_with_dq_status():
    l1, act = _act()
    first = act["fields"][0]
    tab, fld = first["field"].split(".")
    findings = {first["check_id"]: {"severity": "critical", "pass_rate": 10.0, "affected_count": 9, "total_count": 10}}
    actions = {act["id"]: [_row(tab, fld, "change"), _row("ZZTAB", "ZFIELD", "change")]}
    out = pw._enrich_l5_activity(act, findings, {}, {}, actions)
    by = {(e["field"], e["action"]): e for e in out["l6"]}
    both = by[(first["field"], "change")]
    assert both["source"] == "both" and both["events"] == 5 and both["roles"][0]["role_class"] == "BUYERS"
    assert both["dq_status"] == "red" == out["fields"][0]["dq_status"]
    assert by[("ZZTAB.ZFIELD", "change")]["source"] == "change_document"
    refs = {e["field"] for e in out["l6"] if e["source"] == "reference"}
    assert refs == {f["field"] for f in out["fields"]} - {first["field"]}


def test_no_evidence_gives_empty_l6_and_null_evidence():
    l1, act = _act()
    assert pw._enrich_l5_activity(act, {}, {}, {})["l6"] == []
    docs = pw.generate_process_document(l1["modules"][0], {}, {}, [])
    acts = [a for d in docs for g in d["l2_groups"] for t in g["l3_processes"] for s in t["l4_subprocesses"]
            for a in s["activities"]]
    assert docs and acts and all(d["l6_evidence"] is None for d in docs) and all(a["l6"] == [] for a in acts)
    ev = {"run_id": "r", "date": "2026-01-01", "from": "2025-01-01"}
    docs = pw.generate_process_document(l1["modules"][0], {}, {}, [], {}, ev)
    assert docs[0]["l6_evidence"] == ev

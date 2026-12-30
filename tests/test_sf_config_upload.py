"""SF configuration that no OData set serves, uploaded as files: the column layout check, and each T2 lesson rule
firing on a synthetic upload that went through the same path as a real one (check, then one flat frame split by
table). Every fixture is handwritten; the rule bodies only borrow the shape of an editor view."""
import pandas as pd
import pytest
import yaml

from api.services.sf_config_upload import KINDS, check, kinds
from checks.frames import TableFrames
from checks.runner import run_rule
from sap.ddic import get_dictionary

RULES = {r["id"]: r for f in ("employee_central", "recruiting_onboarding")
         for r in yaml.safe_load(open(f"checks/rules/successfactors/{f}.yaml"))["rules"]}

DERIVE = "If\nJob Information Model.Department.Value\n\tis equal to\t\n\tNull\nThen\nSet\nJob Information Model.Department.Value"
COPY = "If\nJob Information Model.Job Classification.Value\n\tis not equal to\t\n\tNull\nThen\nSet\nJob Title"

FILES = {
    # T2 APR29O shape: position from a role, hours from openings, grade from class; department, division, title blank
    "r2h_mapping": pd.DataFrame({
        "Target element": ["jobInfo"] * 6, "Target field": ["position", "standard-hours", "pay-grade", "department",
                                                           "division", "company"],
        "Source object": ["jobrequisition"] * 4 + [None, "jobrequisition"],
        "Source field": ["jobRole", "numberOpenings", "employeeClass", None, None, "legalEntity_obj"]}),
    "rules": pd.DataFrame({
        "RULE_ID": ["DERIVE_DEPT", "SFCC_TITLE_PROP", "MY_TITLE_PROP", "MY_TITLE_EDITED"],
        "BASE_OBJECT": ["Job Information Model"] * 4,
        "SCENARIO": ["Trigger onSave Rules for HRIS Elements"] * 4,
        "BODY": [DERIVE, COPY, COPY, COPY.replace("is not equal to", "is equal to")]}),
    "rule_conditions": pd.DataFrame({
        "RULE_ID": ["DERIVE_DEPT", "MY_TITLE_EDITED"], "LINE": ["1", "1"],
        "LEFT_OPERAND": ["Job Information Model.Department.Value", "Job Information Model.Job Title"],
        "OPERATOR": ["is equal to"] * 2, "RIGHT_OPERAND": ["Null"] * 2}),
    "event_triggers": pd.DataFrame({
        "HRIS_ELEMENT": ["jobInfo"] * 4, "SEQ": ["1", "2", "3", "4"],
        "BASE_OBJECT": ["Job Information Model", "Job Information Model", "Job Information Model", "Job Information"],
        "EVENT_TYPE": ["onChange", "onSave", "onSave", "onSave"],
        "RULE_ID": ["DERIVE_DEPT", "MY_TITLE_PROP", "MY_TITLE_PROP", "MY_TITLE_EDITED"]}),
    # employeeClass left out: the upload adds it blank, so the rule sees it
    "position_requisition_mapping": pd.DataFrame({"POSITION_FIELD": ["jobTitle", "department"],
                                                  "REQUISITION_FIELD": ["jobReqLocale.jobTitle", "department_obj"]}),
}


def upload() -> TableFrames:
    parts = []
    for kind, df in FILES.items():
        out, info = check(kind, df)
        assert out is not None, (kind, info)
        parts.append(out)
    return TableFrames.from_flat(pd.concat(parts, ignore_index=True), get_dictionary("s4hana"))


@pytest.mark.parametrize("rid,expected", [
    ("REC102", (1, 7)), ("REC103", (1, 7)), ("REC104", (1, 7)),
    ("REC106", (3, 7)),  # department and division blank, job-title added blank; company and the rest pass
    ("REC107", (1, 3)),
    ("EC1339", (1, 2)),
    ("EC1340", (1, 4)),  # the derive-if-empty rule on onChange
    ("EC1341", (1, 4)),  # Job Information against the rule's Job Information Model
    ("EC1342", (2, 4)),  # MY_TITLE_PROP twice on jobInfo onSave
    ("EC1343", (1, 3)),  # the unchanged copy; the edited copy and the SAP rule itself pass
], ids=lambda v: v if isinstance(v, str) else "")
def test_each_lesson_rule_fires_on_the_upload(rid, expected):
    _, res = run_rule(dict(RULES[rid]), upload(), {})
    assert res is not None and not res.error, (rid, res and res.error)
    assert (res.affected_count, res.total_count) == expected


def test_layout_is_the_dictionary_table_and_nothing_else():
    assert {k["table"] for k in kinds()} == {t for t, _, _ in KINDS.values()}
    out, info = check("event_triggers", pd.DataFrame({"HRIS element": ["jobInfo"], "Seq": ["1"], "Rule": ["R1"]}))
    assert out is None and info == {"missing": ["BASE_OBJECT", "EVENT_TYPE", "RULE_ID"], "unknown": ["Rule"]}
    out, info = check("rules", pd.DataFrame({"RULE_ID": [None], "BASE_OBJECT": [""], "SCENARIO": [None],
                                             "BODY": [" "]}))
    assert out is None and info == {"empty": True}


def test_route_refuses_a_wrong_layout_and_stores_nothing_then_queues_one_run(monkeypatch):
    from tests.test_upload_path import _client
    c, stored, created = _client(monkeypatch)
    bad = c.post("/api/v1/upload/sf-config", data={"kinds": ["rules", "event_triggers"]},
                 files=[("files", ("rules.csv", b"RULE_ID,NAME\nR1,x\n", "text/csv")),
                        ("files", ("triggers.csv", FILES["event_triggers"].to_csv(index=False).encode(), "text/csv"))])
    assert bad.status_code == 422 and not stored and not created
    assert bad.json()["detail"]["files"] == [{"kind": "rules", "file": "rules.csv",
                                              "missing": ["BASE_OBJECT", "SCENARIO", "BODY"], "unknown": ["NAME"]}]
    ok = c.post("/api/v1/upload/sf-config", data={"kinds": ["rules", "event_triggers", "r2h_mapping"]},
                files=[("files", (f"{k}.csv", FILES[k].to_csv(index=False).encode(), "text/csv"))
                       for k in ("rules", "event_triggers", "r2h_mapping")])
    assert ok.status_code == 200, ok.text
    meta = created[0]
    assert meta["modules"] == ["employee_central", "recruiting_onboarding"]
    assert meta["sf_config"]["rows_added_unmapped"] == {"rules": 0, "event_triggers": 0, "r2h_mapping": 1}
    assert {"SF_RULE.BODY", "SF_EVENT_TRIGGER.RULE_ID", "R2H_MAPPING.SOURCE_FIELD"} <= set(meta["columns"])
    assert c.get("/api/v1/upload/sf-config/kinds").json()[0]["columns"] == [
        "TARGET_ELEMENT", "TARGET_FIELD", "SOURCE_OBJECT", "SOURCE_FIELD"]


def test_an_sf_extract_names_each_config_table_as_an_upload(monkeypatch):
    import api.services.source_design as sd
    from api.services.connectivity_manager import ConnectivityManager
    from tests.test_sf_org_context import _Fake
    monkeypatch.setattr(sd, "latest_snapshot_id", lambda *_: None)
    monkeypatch.setattr(ConnectivityManager, "_sf_entity_model", staticmethod(lambda _c, ent: f"{ent} absent"))
    cm = object.__new__(ConnectivityManager)
    cm.session = None
    _, coverage = ConnectivityManager._extract_successfactors(
        cm, _Fake({}), ["employee_central", "recruiting_onboarding"], get_dictionary("s4hana"), None)
    got = {c["table"]: c.get("upload_kind") for c in coverage if c["status"] == "upload_required"}
    assert {t: k for k, (t, _, _) in KINDS.items()}.items() <= got.items()

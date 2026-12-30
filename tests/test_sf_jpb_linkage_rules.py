"""Job Profile Builder linkage, locale and Recruit-to-Hire mapping rules (EC1315-EC1338, REC101-REC105, EC016's
fill), the instance-move pre-flight guard for Job Profile Builder loads and the load template columns.

Every fixture is synthetic. Each case is one rule on a small frame, with the number of records it must flag."""
import pandas as pd
import pytest
import yaml

from api.services.migration import instance_move as im
from api.services.migration.workbook import sf_load_templates
from checks import auto_fix
from checks.frames import TableFrames
from checks.runner import run_rule
from sap.ddic import get_dictionary

S4 = get_dictionary("s4hana")
RULES = {r["id"]: r for f in ("employee_central", "recruiting_onboarding")
         for r in yaml.safe_load(open(f"checks/rules/successfactors/{f}.yaml"))["rules"]}


def frame(table: str, **cols) -> pd.DataFrame:
    return pd.DataFrame({f"{table}.{k}": v for k, v in cols.items()})


def fire(rid: str, tables: dict) -> tuple[int, int]:
    _, res = run_rule(dict(RULES[rid]), TableFrames(tables, S4, module="employee_central"), {})
    assert res is not None and not res.error, (rid, res and res.error)
    return res.affected_count, res.total_count


JC = frame("FOJOBCODE", EXTERNAL_CODE=["J1", "J2", "J3"], STATUS=["A", "A", "I"],
           NAME=["Product Support Rep", "Heavy Equipment Mechanic", "Old Job"])
ROLES = frame("ROLEENTITY", EXTERNAL_CODE=["R1", "R2", "R3"], STATUS=["A", "A", "I"],
              NAME_EN_US=["Product Support Representative", "Field Service Technician", "Retired"])
POS = frame("POSITION", CODE=["P1", "P2"], EFFECTIVE_STATUS=["A", "A"], JOB_CODE=["J1", "J2"],
            VACANT=["true", "true"], DEPARTMENT=["D1", "D9"], JOB_TITLE=["Product Support Rep", None])


def mapping(**cols) -> pd.DataFrame:
    n = len(next(iter(cols.values())))
    base = {"EXTERNAL_CODE": [f"M{i}" for i in range(n)], "STATUS": ["A"] * n}
    return frame("JOBCODEMAPPINGENTITY", **(base | cols))


CASES = [
    # 1. job code to role mapping: J2 is active and unmapped, J3 is inactive (out of scope)
    ("EC1315", {"FOJOBCODE": JC, "JOBCODEMAPPINGENTITY": mapping(ROLE=["R1"], JOB_CODE=["J1"])}, (1, 2)),
    # a mapping to the inactive J3 and to a title written where the code belongs
    ("EC1316", {"FOJOBCODE": JC, "JOBCODEMAPPINGENTITY": mapping(ROLE=["R1", "R2", "R2"],
                                                                 JOB_CODE=["J1", "J3", "Senior Admin (J9)"])}, (2, 3)),
    # J1 on two roles: both rows fail; J2 on one role passes
    ("EC1317", {"JOBCODEMAPPINGENTITY": mapping(ROLE=["R1", "R2", "R2"], JOB_CODE=["J1", "J1", "J2"])}, (2, 3)),
    ("EC1318", {"ROLEENTITY": ROLES, "JOBCODEMAPPINGENTITY": mapping(ROLE=["R1", "R3"], JOB_CODE=["J1", "J2"])}, (1, 2)),
    # 4. a position with no PositionEntity; a profile on an unknown one; a PositionEntity on the old job code
    ("EC1334", {"POSITION": POS, "POSITIONENTITY": frame("POSITIONENTITY", EXTERNAL_CODE=["E1"], POSITION=["P1"],
                                                         STATUS=["A"])}, (1, 2)),
    ("EC1335", {"JOBPROFILE": frame("JOBPROFILE", EXTERNAL_CODE=["X1", "X2"], POSITION=["E1", "E7"], STATUS=["A", "A"]),
                "POSITIONENTITY": frame("POSITIONENTITY", EXTERNAL_CODE=["E1"], STATUS=["A"])}, (1, 2)),
    ("EC1336", {"POSITIONENTITY": frame("POSITIONENTITY", EXTERNAL_CODE=["E1", "E2"], POSITION=["P1", "P2"],
                                        JOB_CODE=["J1", "J1"], STATUS=["A", "A"]), "POSITION": POS}, (1, 2)),
    # 6. the job title follows the job code
    ("EC1337", {"POSITION": POS}, (1, 2)),
    # 8. "Heavy Equipment Mechanic" mapped to "Field Service Technician" is flagged, the rep pair is not
    ("EC1338", {"FOJOBCODE": JC, "ROLEENTITY": ROLES,
                "JOBCODEMAPPINGENTITY": mapping(ROLE=["R1", "R2"], JOB_CODE=["J1", "J2"])}, (1, 2)),
    # 7. vacant position on an unknown department cannot open a requisition
    ("REC101", {"POSITION": POS, "FODEPARTMENT": frame("FODEPARTMENT", EXTERNAL_CODE=["D1"], STATUS=["A"])}, (1, 2)),
]
# 2. one name per locale for active profiles; 3. every label in every locale the tenant serves
for n, loc in zip(range(1319, 1322), ("EN_US", "EN_GB", "PT_PT")):
    CASES.append((f"EC{n}", {"JOBPROFILE": frame("JOBPROFILE", EXTERNAL_CODE=["X1", "X2", "X3"], STATUS=["A", "A", "A"],
                                                 **{f"NAME_{loc}": ["Field Service", "Field Service", "Mechanic"]})},
                  (2, 3)))
n = 1322
for table, label in (("FAMILYENTITY", "NAME"), ("ROLEENTITY", "NAME"), ("JOBPROFILE", "NAME"),
                     ("JOBDESCTEMPLATE", "TITLE")):
    for loc in ("EN_US", "EN_GB", "PT_PT"):
        CASES.append((f"EC{n}", {table: frame(table, EXTERNAL_CODE=["A1", "A2", "A3"], STATUS=["A", "A", "I"],
                                              **{f"{label}_{loc}": ["Name", None, None]})}, (1, 2)))
        n += 1


def r2h(target: str, sources: list[str]) -> dict:
    k = len(sources)
    return {"R2H_MAPPING": frame("R2H_MAPPING", TARGET_ELEMENT=[f"jobInfo{i}" for i in range(k)],
                                 TARGET_FIELD=[target] * k, SOURCE_OBJECT=["jobrequisition"] * k, SOURCE_FIELD=sources)}


# 5. Recruit-to-Hire field mapping
CASES += [("REC102", r2h("position", ["jobRole", "std_position_objlist", "positionNumber"]), (1, 3)),
          ("REC103", r2h("standardHours", ["numberOpenings", "standardWeeklyHours"]), (1, 2)),
          ("REC104", r2h("payGrade", ["employeeClass", "payGrade"]), (1, 2)),
          ("REC105", r2h("position", ["std_position_objlist", "positionNumber"]), (1, 2))]


@pytest.mark.parametrize("rid,tables,expected", CASES, ids=[c[0] for c in CASES])
def test_rule_flags_exactly_the_broken_records(rid, tables, expected):
    assert fire(rid, tables) == expected


def test_label_rule_is_not_evaluated_for_a_locale_the_tenant_does_not_serve():
    # no NAME_PT_PT column: the tenant has no Portuguese, so the Portuguese rule says nothing
    frames = TableFrames({"ROLEENTITY": frame("ROLEENTITY", EXTERNAL_CODE=["A1"], STATUS=["A"], NAME_EN_US=["x"])},
                         S4, module="employee_central")
    assert run_rule(dict(RULES["EC1327"]), frames, {})[1] is None


def test_job_title_fill_comes_from_the_job_code_and_only_where_blank():
    for rid, table, code_col in (("EC016", "EMPEMPLOYMENT", "JOB_CODE"), ("EC1337", "POSITION", "JOB_CODE")):
        step = RULES[rid]["auto_fix"]["steps"][0]
        assert step == {"op": "lookup", "table": "FOJOBCODE", "match": {"EXTERNAL_CODE": f"{table}.{code_col}"},
                        "value": "NAME"}
    assert RULES["EC016"]["check_class"] == RULES["EC1337"]["check_class"] == "null_check"  # blank rows only
    assert "auto_fix" not in RULES["EC1338"]  # the similarity check only flags
    assert auto_fix.columns(RULES["EC1337"])


def test_load_template_carries_the_mapping_and_every_locale_column():
    tabs = sf_load_templates(S4, {})
    assert list(tabs["JobCodeMappingEntity Values"].columns)[:3] == ["RoleEntity_externalCode", "externalCode", "jobCode"]
    for sheet, label in (("FamilyEntity", "name"), ("RoleEntity", "name"), ("JobProfile", "name"),
                         ("JobDescTemplate", "title")):
        cols = set(tabs[f"{sheet} Values"].columns)
        assert {f"{label}_defaultValue", f"{label}_en_US", f"{label}_en_GB", f"{label}_pt_PT"} <= cols, sheet
    assert {"position", "jobCode"} <= set(tabs["PositionEntity Values"].columns)


META = {"JobProfile": {"properties": {"name_en_US": {}, "name_en_GB": {}, "status": {}}},
        "RoleEntity": {"properties": {"name_en_US": {}, "name_en_GB": {}}}}


def test_preflight_refuses_labels_empty_in_a_target_locale():
    recs = [("R1", {"externalCode": "R1", "status": "A", "name_en_US": "Role", "name_en_GB": ""}),
            ("R2", {"externalCode": "R2", "status": "I", "name_en_US": "Old"})]
    issues = im.jpb_issues({"entity": "RoleEntity"}, recs, META)
    assert [(i["field"], i["records"]) for i in issues] == [("name_en_GB", ["R1"])]


def test_preflight_refuses_duplicate_profile_names_per_locale():
    recs = [(k, {"status": "A", "name_en_US": "Field Service", "name_en_GB": "Field Service"}) for k in ("X1", "X2")]
    recs.append(("X3", {"status": "A", "name_en_US": "Mechanic", "name_en_GB": "Mechanic"}))
    issues = im.jpb_issues({"entity": "JobProfile"}, recs, META)
    assert {(i["field"], tuple(i["records"])) for i in issues} == {("name_en_US", ("X1", "X2")),
                                                                    ("name_en_GB", ("X1", "X2"))}


def test_preflight_refuses_a_job_code_on_two_roles_and_inactive_or_unknown_codes():
    codes = im.active_codes([("J1", {"externalCode": "J1", "status": "A"}), ("J3", {"externalCode": "J3", "status": "A"}),
                             ("J3", {"externalCode": "J3", "status": "I"})])
    assert codes == {"J1"}  # the latest record of J3 is inactive
    recs = [("M1", {"jobCode": "J1", "RoleEntity_externalCode": "R1", "status": "A"}),
            ("M2", {"jobCode": "J1", "RoleEntity_externalCode": "R2", "status": "A"}),
            ("M3", {"jobCode": "J3", "RoleEntity_externalCode": "R3", "status": "A"})]
    issues = im.jpb_issues({"entity": "JobCodeMappingEntity"}, recs, {}, codes)
    assert [i["records"] for i in issues] == [["M1", "M2"], ["M3"]]
    assert all(i["severity"] == "error" for i in issues)

"""The SuccessFactors move order is data: the load_order stages of targets/successfactors.yaml (slice S7).

instance_move.SF_MOVE_STAGES is built from them at import. Pinned here: the order as it was hard-coded, so moving it
into YAML changed no wave. Checked: every set the SF load path writes is placed, and the order honours every stated
dependency (``after``)."""
from __future__ import annotations

from api.services.migration import instance_move as im
from api.services.migration import mapping_packs as mp
from api.services.migration.load_plan import load_orders
from api.services.migration.move_order import MODULE_SEND
from sap.ddic import get_dictionary

_EC = ("employee_central",)
PINNED = (
    ("Picklists and MDF config", _EC, ("PickListV2", "PickListValueV2")),
    ("Foundation", _EC, (
        "FOCompany", "FOBusinessUnit", "FODivision", "FODepartment", "FOLocationGroup", "FOGeozone", "FOLocation",
        "FOCorporateAddressDEFLT", "FOCostCenter", "FOJobFunction", "FOPayGrade", "FOJobCode", "FOPayRange",
        "FOPayGroup", "FOFrequency", "FOPayComponent", "FOPayComponentGroup",
        "FOEventReason", "FOWfConfig", "FODynamicRole", "FoTranslation", "PayScaleType", "PayScaleArea",
        "PayScaleGroup", "PayScaleLevel", "PayScalePayComponent", "JobClassificationCountry", "JobClassification*",
        "Bank")),
    ("Job architecture", _EC, (
        "FamilyEntity", "RoleEntity", "JobCodeMappingEntity", "CompetencyEntity", "RcmCompetency",
        "JobResponsibilityEntity", "RoleCompetencyMappingEntity", "JobDescTemplate", "JobProfile",
        "JobProfileLocalizedData", "JobDescSection", "JobResponsibilityContent")),
    ("Position", _EC, ("Position",)),
    ("User", _EC, ("User", "UserAccount")),
    ("Attachments", _EC, ("Attachment", "Photo")),
    ("Person", _EC, (
        "PerPerson", "PersonKey", "PerPersonal", "PerGlobalInfo*", "PerAddressDEFLT", "PerPhone", "PerEmail",
        "PerNationalId", "PerPersonRelationship", "PerEmergencyContacts")),
    ("Employment", _EC, ("EmpEmployment", "EmpGlobalAssignment", "EmpWorkPermit")),
    ("Job history (two passes)", _EC, (
        "EmpJob", "EmpJobRelationships", "SecondaryAssignments", "EmpEmploymentTermination", "HireDateChange")),
    ("Compensation, pay and deductions", ("employee_central", "compensation", "benefits", "payroll_integration"), (
        "EmpCompensation", "EmpPayCompRecurring", "EmpPayCompNonRecurring", "PaymentInformationV3",
        "PaymentInformationDetailV3", "PaymentInformationDetailV3*", "RecurringDeduction",
        "RecurringDeductionItem")),
    ("cust_ MDF", _EC, ("cust_*",)),
    ("Time config", ("time_attendance",), (
        "TimeType", "TimeAccountType", "TimeTypeProfile", "HolidayCalendar", "Holiday", "HolidayAssignment",
        "WorkSchedule", "WorkScheduleDayModelAssignment", "AvailableTimeType")),
    ("Time data", ("time_attendance",), (
        "TimeAccount", "TimeAccountDetail", "EmployeeTime", "EmployeeTimeCalendar", "EmployeeTimeSheetEntry",
        "TimeRecording")),
    ("PMGM and development", ("performance_goals", "succession_planning"), (
        "FormTemplate", "FormFolder", "FormHeader", "FormContent", "FormAuditTrail", "CompetencyContent", "Goal_*",
        "SimpleGoal", "TalentRatings", "CalibrationSession",
        "CalibrationSessionSubject", "TrendData_SysOverallPerformance", "TrendData_SysOverallObjective",
        "TrendData_SysOverallPotential", "DevGoal_*", "SimpleDevGoal", "Background_*", "TalentPool",
        "NominationTarget", "Successor")),
    ("Recruiting", ("recruiting_onboarding",), (
        "JobRequisition", "JobRequisitionLocale", "JobRequisitionPosting", "JobRequisitionOperator",
        "JobReqScreeningQuestion", "JobReqFOLocation", "Candidate", "CandidateBackground_*",
        "JobApplication", "JobApplicationQuestionResponse", "JobApplicationSnapshot_*", "JobApplicationComments",
        "JobApplicationInterview", "InterviewIndividualAssessment", "InterviewOverallAssessment",
        "JobApplicationAudit", "JobApplicationStatusAuditTrail", "JobReqFwdCandidates", "JobOffer",
        "JobOfferApprover", "OfferLetter")),
    ("Onboarding", ("recruiting_onboarding",), (
        "ONB2ProcessTask", "ONB2ProcessTrigger", "ONB2ProcessUserTask", "OnboardingInfo", "ONB2EquipmentActivity")),
    ("Onboarding start (module API)", ("recruiting_onboarding",), ("ONB2Process",)),
    ("Workflow history", _EC, (
        "WfRequest", "WfRequestStep", "WfRequestComments", "WfRequestParticipator", "EMEvent", "EMEventAttribute",
        "EMMonitoredProcess", "TodoEntryV2")),
    ("Security: permission groups and role assignments", _EC, ("DynamicGroup", "RBPRole", "RBPRule")),
)

LOAD_ORDER = mp._target_file("successfactors")["load_order"]
FLAT = [n for _, _, sets in im.SF_MOVE_STAGES for n in sets]


def test_stages_from_yaml_are_the_pinned_order():
    assert im.SF_MOVE_STAGES == PINNED
    assert len(FLAT) == len(set(FLAT)), "an entity set is named by two stages"


def _loaded() -> set[str]:
    """Every entity set the SF load path writes: the target map's entities, each SF dictionary table's entity
    (instance_move._sf_steps) and each module route's target (move_order.MODULE_SEND)."""
    out = set(mp._target_file("successfactors")["entities"]) | {t for _, t in MODULE_SEND}
    d = get_dictionary("s4hana")
    for tables in load_orders(d).values():
        for t in tables:
            tb = d.table(t)
            if tb is not None and im._is_sf(tb):
                ent, _ = im.table_entity(tb)
                if ent:
                    out.add(ent)
    return out


def test_every_loaded_set_is_placed():
    unstaged = set(LOAD_ORDER["unstaged"])
    staged = {e for e in _loaded() if e in FLAT or im._match(e, FLAT)}
    assert sorted(_loaded() - staged - unstaged) == [], "add it to a stage (or to unstaged, with where it comes from)"
    assert sorted(e for e in unstaged if e in FLAT or im._match(e, FLAT)) == [], "a staged set listed as unstaged"
    assert sorted(unstaged - _loaded()) == [], "an unstaged set nothing loads"


def test_order_honours_every_dependency():
    pos = {n: i for i, n in enumerate(FLAT)}
    edges = mp.load_order_edges(LOAD_ORDER)
    assert edges, "no dependency is stated"
    for e in edges:
        assert e["before"] in pos, f"{e['after']} depends on {e['before']}, which no stage names"
        assert e["reason"], f"{e['after']} after {e['before']} says no why"
        assert pos[e["before"]] < pos[e["after"]], f"{e['after']} loads before {e['before']}, which it needs"


def test_entity_order_reads_the_stage_dependencies():
    order = mp.entity_order({"target": "successfactors"}, ["EmpJob", "EmpCompensation", "EmpEmployment"])["order"]
    assert order.index("EmpEmployment") < order.index("EmpJob") < order.index("EmpCompensation")

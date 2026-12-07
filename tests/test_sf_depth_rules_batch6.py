"""SuccessFactors depth batch 6: SUC092-SUC101, PERF091-PERF108, LMS092-LMS101, TIME092-TIME107.

Each fixture has one record the rule must flag (row 1) and one it must pass (row 2). The batch ids must be
contiguous, every new domain rule carries labels, and auto_fix appears only on true/false flag domains.
"""
import pandas as pd
import pytest
import yaml

from checks.frames import TableFrames
from checks.runner import run_rule
from sap.ddic import get_dictionary

BATCH = {
    "succession_planning": ("SUC", 92, 101),
    "performance_goals": ("PERF", 91, 108),
    "learning_management": ("LMS", 92, 101),
    "time_attendance": ("TIME", 92, 107),
}
RULES = {m: yaml.safe_load(open(f"checks/rules/successfactors/{m}.yaml"))["rules"] for m in BATCH}
BY_ID = {r["id"]: (m, r) for m, rs in RULES.items() for r in rs}
NEW_IDS = {f"{p}{n:03d}" for p, a, b in BATCH.values() for n in range(a, b + 1)}
S4 = get_dictionary("s4hana")

T = pd.Timestamp.today().normalize()
D = lambda n: (T + pd.Timedelta(days=n)).strftime("%Y-%m-%d")  # noqa: E731
OLD = "2000-01-01"


def frame(table, **cols):
    return pd.DataFrame({f"{table}.{k}": v for k, v in cols.items()})


def affected(rid, tables):
    m, rule = BY_ID[rid]
    _, res = run_rule(dict(rule), TableFrames(tables, S4, module=m), {})
    assert res is not None and not res.error, (rid, res and res.error)
    return res.affected_count


S2 = dict(NOMINEE_ID=["u1", "u2"], POSITION_ID=["P1", "P2"])
F2 = dict(USERID=["u1", "u2"], REVIEW_PERIOD=["2026-01-01"] * 2, FORM_DATA_ID=[11, 12])
G2 = dict(GOAL_ID=["g1", "g2"], USERID=["u1", "u2"])
LA2 = dict(USERID=["u1", "u2"], COURSE_ID=["c1", "c2"])
LC2 = dict(USERID=["u1", "u2"], COURSE_ID=["c1", "c2"], COMPLETION_DATE=["2026-01-01"] * 2)
TS2 = dict(USERID=["u1", "u2"], DATE=["2026-01-05"] * 2)


def sc(**c):
    return {"SUCCESSIONCANDIDATE": frame("SUCCESSIONCANDIDATE", **{**S2, **c})}


def pm(**c):
    return {"PMREVIEWRESULT": frame("PMREVIEWRESULT", **{**F2, **c})}


def gp(**c):
    return {"GOALPLAN": frame("GOALPLAN", **{**G2, **c})}


def la(**c):
    return {"LEARNINGASSIGNMENT": frame("LEARNINGASSIGNMENT", **{**LA2, **c})}


def lc(**c):
    return {"LEARNINGCOMPLETION": frame("LEARNINGCOMPLETION", **{**LC2, **c})}


def ts(**c):
    return {"TIMESHEET": frame("TIMESHEET", **{**TS2, **c})}


FIXTURES = {
    # succession
    "SUC092": sc(IS_CURRENT=["yes", "true"]),
    "SUC093": sc(NOMINATED_DATE=["2026-03-01"] * 2, EFFECTIVE_START_DATE=["2026-02-01", "2026-03-01"]),
    "SUC094": sc(EFFECTIVE_START_DATE=[D(400), D(10)]),
    "SUC095": sc(DEVELOPMENT_PLAN_ID=["plan for growth", "DP-100"]),
    "SUC096": sc(EMERGENCY_SUCCESSOR_FLAG=["Y", "Y"], IMPACT_OF_LOSS=["LOW", "HIGH"]),
    "SUC097": {"SUCCESSIONCANDIDATE": frame("SUCCESSIONCANDIDATE", **S2, SUCCESSOR_TYPE=["EXTERNAL", "EXTERNAL"]),
               "EMPEMPLOYMENT": frame("EMPEMPLOYMENT", USERID=["u1", "u2"], STATUS=["A", "T"])},
    "SUC098": sc(RANKING=[25, 2]),
    "SUC099": sc(NINE_BOX_RATING=["9", "9"], POTENTIAL_RATING=["LOW", "HIGH"], PERFORMANCE_RATING=["5", "5"]),
    "SUC100": sc(NINE_BOX_RATING=["1", "1"], POTENTIAL_RATING=["HIGH", "LOW"], PERFORMANCE_RATING=["1", "1"]),
    "SUC101": sc(CALIBRATION_STATUS=["IN_PROGRESS"] * 2, CALIBRATION_DATE=[OLD, D(-10)]),
    # performance & goals
    "PERF091": pm(FORM_ORIGINATOR=["Jane Smith", "jsmith"]),
    "PERF092": gp(MODIFIER=["Jane Smith", "jsmith"]),
    "PERF093": gp(CURRENT_OWNER=["Jane Smith", "jsmith"]),
    "PERF094": pm(IS_RATED=["yes", "true"]),
    "PERF095": pm(REVIEW_DUE_DATE=["2026-06-30"] * 2, STEP_DUE_DATE=["2026-07-15", "2026-06-15"]),
    "PERF096": pm(FORM_STATUS=["2", "2"], REVIEW_DUE_DATE=["", "2026-06-30"]),
    "PERF097": pm(REVIEW_END_DATE=["", "2026-12-31"]),
    "PERF098": pm(CREATION_DATE=["2026-02-01"] * 2, SIGNOFF_DATE=["2026-01-15", "2026-03-01"]),
    "PERF099": pm(FORM_TITLE=["2026  Annual Review", "2026 Annual Review"]),
    "PERF100": {"GOALPLAN": frame("GOALPLAN", GOAL_ID=["g1", "g2"], USERID=["u1", "u2"], CASCADED_FROM=["g1", "g9"])},
    "PERF101": gp(GOAL_METRIC=["TBD", "Revenue up 10 %"]),
    "PERF102": gp(GOAL_NAME=["n/a", "Grow sales"]),
    "PERF103": gp(GOAL_PLAN_ID=[0, 2026]),
    "PERF104": {"PMREVIEWRESULT": frame("PMREVIEWRESULT", USERID=["u1", "u2"], REVIEW_PERIOD=["2026-01-01"] * 2,
                                        FORM_DATA_ID=[-1, 12])},
    "PERF105": gp(LAST_MODIFIED=[D(30), D(-3)]),
    "PERF106": gp(GOAL_WEIGHT=[0.25, 25.0]),
    "PERF107": pm(REVIEW_END_DATE=["2027-12-31", "2026-12-31"]),
    "PERF108": pm(FORM_STATUS=["2", "3"], SIGNOFF_DATE=["2026-05-01"] * 2),
    # learning
    "LMS092": lc(ITEM_TYPE=["WEBINAR", "ONLINE"]),
    "LMS093": lc(REVISION_DATE=[D(30), "2025-01-01"]),
    "LMS094": la(COURSE_TITLE=["TBD", "Fire safety"]),
    "LMS095": la(ASSIGNMENT_TYPE=["Required by manager", "REQUIRED"]),
    "LMS096": la(ITEM_TYPE=["CLASSROOM", "CURRICULUM"], CURRICULUM_ID=["CUR1", "CUR1"]),
    "LMS097": lc(COURSE_ID=["Fire safety 101", "FS-101"]),
    "LMS098": lc(USERID=["Jane Smith", "jsmith"]),
    "LMS099": lc(SCORE=[80.0, 80.0], PASSING_SCORE=[None, 70.0]),
    "LMS100": la(ITEM_TYPE=["ONLINE", "CLASSROOM"], CLASS_START_DATE=["2026-03-01"] * 2),
    "LMS101": la(DUE_DATE=["2026-06-30"] * 2, EXPIRATION_DATE=["2026-06-01", "2026-12-31"]),
    # time
    "TIME092": ts(UNDETERMINED_END=["yes", "false"]),
    "TIME093": ts(ACCOUNT_CLOSED=["X", "true"]),
    "TIME094": ts(TIME_RECORDING_VARIANT=["HOURS", "DURATION"]),
    "TIME095": ts(WORK_SCHEDULE=["Mon-Fri 8 hours", "ZA_MF_8H"]),
    "TIME096": ts(HOLIDAY_CALENDAR=["South Africa", "ZA_HOL"]),
    "TIME097": ts(TIME_TYPE_PROFILE=["Default profile", "ZA_TTP"]),
    "TIME098": ts(TIME_RECORDING_PROFILE=["Clock in/out", "ZA_TRP"]),
    "TIME099": ts(QUANTITY_IN_DAYS=[1.0, 1.0], ABSENCE_TYPE=[None, "ANNUAL"]),
    "TIME100": ts(ABSENCE_HOURS=[8.0, 8.0], ABSENCE_TYPE=[None, "ANNUAL"]),
    "TIME101": ts(ENTRY_TIME_TYPE=["ANNUAL", "WORK"], ABSENCE_TYPE=["ANNUAL", "ANNUAL"]),
    "TIME102": ts(TIME_RECORDING_VARIANT=["DURATION", "CLOCK_TIME"], ENTRY_START_TIME=["08:00", "08:00"]),
    "TIME103": ts(ABSENCE_ID=["A1", "A2"], ABSENCE_START_DATE=["", "2026-01-05"]),
    "TIME104": ts(ABSENCE_ID=["A1", "A2"], ABSENCE_END_DATE=[None, None], UNDETERMINED_END=["false", "true"]),
    "TIME105": ts(LAST_MODIFIED_DATE=[D(30), D(-3)]),
    "TIME106": ts(TIME_ACCOUNT_ID=["TA1", "TA2"], ACCOUNT_END_DATE=["", "2026-12-31"]),
    "TIME107": ts(TIME_ACCOUNT_ID=["TA1", "TA2"], TIME_ACCOUNT_TYPE=[None, "ANNUAL_LEAVE"]),
}


@pytest.mark.parametrize("rid", sorted(FIXTURES))
def test_fixture_fails_bad_and_passes_good(rid):
    assert affected(rid, FIXTURES[rid]) == 1


def test_every_batch_rule_has_a_fixture():
    assert set(FIXTURES) == NEW_IDS


@pytest.mark.parametrize("module", sorted(BATCH))
def test_batch_ids_present_and_contiguous(module):
    p, a, b = BATCH[module]
    ids = [r["id"] for r in RULES[module]]
    assert len(set(ids)) == len(ids)
    want = [f"{p}{n:03d}" for n in range(a, b + 1)]
    i = ids.index(want[0])
    assert ids[i:i + len(want)] == want


def test_new_domains_labelled_and_auto_fix_only_on_flags():
    for rid in NEW_IDS:
        _, r = BY_ID[rid]
        if r["check_class"] == "domain_value_check":
            assert set(r["allowed_values"]) == set(r["valid_values_with_labels"]), rid
        if "auto_fix" in r:
            assert set(r["allowed_values"]) == {"true", "false"}, rid
            assert r["auto_fix"]["confidence"] == "high", rid

# People data rule coverage

The depth pass adds 120 rules to the people-data packs: the ECC `hcm` pack (PA067 to PA120), the SuccessFactors packs (`employee_central`, `payroll_integration`, `compensation`, `recruiting_onboarding`, `learning_management`, `performance_goals`, `time_attendance`, `benefits`, `succession_planning`) and eight `S4R-HCM-*` rules in `checks/rules/ecc/s4_readiness.yaml` (new area `hcm`, HCM compatibility pack and employee Business Partner). No new check class and no new pack were added. Every rule has the full metadata set. HCM rules resolve in the ECC 6.0 DDIC (`sap/dictionaries/ecc6`), SuccessFactors rules use only canonical `TABLE.FIELD` names from `sap/dictionaries/canonical/successfactors.yaml`, and every rule is proven by `tests/checks/test_rule_proofs.py`.

`tests/test_people_depth_rules.py` holds the integrity checks and hand-written pass/fail fixtures, including conditional-branch proofs. No rule message, template, evidence or fixture contains a personal value; the sensitive fields were added to `checks/profiling.py`.

## Coverage by view

Counts are the new rules only. The matrix lists, for each view, the tables its rules are anchored on (the rule grain table, or the field table when no grain is set) and how many rules each table carries.

| View | Tables (rules) | Rules |
|---|---|---|
| HCM (ECC) | HRP1000 4, HRP1001 6, PA0000 7, PA0001 10, PA0002 7, PA0003 1, PA0006 3, PA0007 5, PA0008 1, PA0009 5, PA0014 1, PA0015 1, PA0105 1, PA0185 2 | 54 |
| S/4 readiness (HCM area) | PA0001 2, PA0002 3, PA0006 2, PA0009 1 | 8 |
| SF employee_central | EMPEMPLOYMENT 8, FOCOMPANY 1, FODEPARTMENT 2, PERADDRESS 1, POSITION 1 | 13 |
| SF compensation | COMPINFO 5 | 5 |
| SF recruiting_onboarding | JOBREQUISITION 1, ONBOARDINGCANDIDATEINFO 2 | 3 |
| SF learning_management | LEARNINGASSIGNMENT 2, LEARNINGCOMPLETION 3 | 5 |
| SF performance_goals | GOALPLAN 2, PMREVIEWRESULT 2 | 4 |
| SF succession_planning | SUCCESSIONCANDIDATE 2 | 2 |
| SF time_attendance | TIMESHEET 4 | 4 |
| SF benefits | BENEFITENROLLMENT 3 | 3 |
| SF payroll_integration | HRPY_RGDIR 2, PA0008 7, PA0014 2, PA0015 1, PAYRESULT 7 | 19 |
| **Total** | | **120** |

### Dimension

| Dimension | Rules |
|---|---|
| consistency | 39 |
| validity | 38 |
| completeness | 29 |
| timeliness | 10 |
| uniqueness | 4 |
| **Total** | **120** |

### Severity

| Severity | Rules |
|---|---|
| medium | 69 |
| high | 37 |
| low | 13 |
| critical | 1 |
| **Total** | **120** |

### Check class

| Check class | Rules |
|---|---|
| cross_field_check | 52 |
| exists_check | 26 |
| null_check | 25 |
| regex_check | 10 |
| uniqueness_check | 4 |
| domain_value_check | 2 |
| interval_check | 1 |
| **Total** | **120** |

## What the rules cover

- Action and reason validity: PA067 to PA078 check action reasons (T530) and reasons for change per infotype, and the STAT1/STAT2/STAT3 status derived from the action (T529A).
- Infotype consistency: PA079 to PA100 cover org assignment, personal data, address, working time and bank hygiene.
- Terminated employees: PA105 to PA110 and EC115 flag leavers with open payroll, position, recurring payment or bank data.
- Org structure (HRP1000/HRP1001): PA111 to PA119 check dangling and duplicate relationships, cost centre and superior per unit.
- Payroll integration: HPY019 to HPY030 and PAY024 to PAY030 reconcile gross, tax, deductions and net pay and the replication keys.
- S/4HANA: `S4R-HCM-*` rules (employee Business Partner fields, e-mail, 10-year leavers) and the `hcm` area tags in `s4_readiness` (EC field-fit rules EC108 to EC114 and PA ids in `related.blocking` or `related.warning`).

## Not expressible or not verified

- Org-structure loop check (hierarchy over HRP1001 with a relationship filter): the engine cannot apply a filter to a hierarchy, so it was dropped.
- Holder percentage (PROZT) sum per position: no group-sum on HRP1001 with a position grain.
- T510 and T512Z are not country-aware in the DDIC bundle, so pay scale versus grade is limited to existence.
- SF fields `ORIGINAL_START_DATE` and `SENIORITY_DATE` and the EVENT_REASON mapping length are not in the canonical yaml, so no rule was written.
- `ONBOARDINGCANDIDATEINFO.TASK_COMPLETION` is string typed; the numeric rule was dropped.
- `FOCOMPANY.STATUS` and `FODEPARTMENT.STATUS` value sets are not known, so no rule was written.
- Code-fit rules for location, position, department and job codes were removed: Employee Central codes are alphanumeric by design and are mapped on replication, so a pattern rule flags every record.

## SuccessFactors depth batch 6

Batch 6 adds 54 rules to succession, performance and goals, learning and time, after a field-by-field sweep of the canonical SuccessFactors dictionary. Every rule has a failing and a passing fixture in `tests/test_sf_depth_rules_batch6.py`. Decided by NXT Jidoku.

| Rule | Severity | Check | What it flags |
|---|---|---|---|
| SUC092 | low | domain_value_check | `SUCCESSIONCANDIDATE.IS_CURRENT`: Current-record flag is not true or false |
| SUC093 | low | cross_field_check | `SUCCESSIONCANDIDATE.EFFECTIVE_START_DATE`: Nomination takes effect before it was made |
| SUC094 | low | cross_field_check | `SUCCESSIONCANDIDATE.EFFECTIVE_START_DATE`: Nomination takes effect more than a year from today |
| SUC095 | low | regex_check | `SUCCESSIONCANDIDATE.DEVELOPMENT_PLAN_ID`: Development plan ID has spaces or characters not allowed in an ID |
| SUC096 | low | cross_field_check | `SUCCESSIONCANDIDATE.IMPACT_OF_LOSS`: Emergency successor named while impact of loss is low |
| SUC097 | medium | cross_field_check | `SUCCESSIONCANDIDATE.SUCCESSOR_TYPE`: External successor is an active employee |
| SUC098 | low | cross_field_check | `SUCCESSIONCANDIDATE.RANKING`: Successor ranking is above 10 |
| SUC099 | medium | cross_field_check | `SUCCESSIONCANDIDATE.NINE_BOX_RATING`: Top nine-box placement with low potential or low performance |
| SUC100 | medium | cross_field_check | `SUCCESSIONCANDIDATE.NINE_BOX_RATING`: Bottom nine-box placement with high potential or top performance |
| SUC101 | low | cross_field_check | `SUCCESSIONCANDIDATE.CALIBRATION_STATUS`: Calibration in progress for more than 180 days |
| PERF091 | medium | regex_check | `PMREVIEWRESULT.FORM_ORIGINATOR`: Form originator is not a valid user ID |
| PERF092 | medium | regex_check | `GOALPLAN.MODIFIER`: Goal last modifier is not a valid user ID |
| PERF093 | medium | regex_check | `GOALPLAN.CURRENT_OWNER`: Goal owner is not a valid user ID |
| PERF094 | low | domain_value_check | `PMREVIEWRESULT.IS_RATED`: Rated flag is not true or false |
| PERF095 | low | cross_field_check | `PMREVIEWRESULT.STEP_DUE_DATE`: Route step due date is after the form due date |
| PERF096 | medium | null_check | `PMREVIEWRESULT.REVIEW_DUE_DATE`: Open review form has no due date |
| PERF097 | medium | null_check | `PMREVIEWRESULT.REVIEW_END_DATE`: Review form has no review period end date |
| PERF098 | medium | cross_field_check | `PMREVIEWRESULT.SIGNOFF_DATE`: Form signed off before it was created |
| PERF099 | low | regex_check | `PMREVIEWRESULT.FORM_TITLE`: Form title has leading, trailing or double spaces |
| PERF100 | medium | cross_field_check | `GOALPLAN.CASCADED_FROM`: Goal is cascaded from itself |
| PERF101 | low | cross_field_check | `GOALPLAN.GOAL_METRIC`: Goal metric is a placeholder (N/A, NONE, TBD, -, TEST ...) |
| PERF102 | medium | cross_field_check | `GOALPLAN.GOAL_NAME`: Goal name is a placeholder (N/A, NONE, TBD, -, TEST ...) |
| PERF103 | medium | cross_field_check | `GOALPLAN.GOAL_PLAN_ID`: Goal plan ID is zero or negative |
| PERF104 | medium | cross_field_check | `PMREVIEWRESULT.FORM_DATA_ID`: Form data ID is zero or negative |
| PERF105 | low | cross_field_check | `GOALPLAN.LAST_MODIFIED`: Goal last changed date is in the future |
| PERF106 | low | cross_field_check | `GOALPLAN.GOAL_WEIGHT`: Goal weight looks like a fraction (between 0 and 1) instead of a percentage |
| PERF107 | low | cross_field_check | `PMREVIEWRESULT.REVIEW_END_DATE`: Review period is longer than one year |
| PERF108 | medium | cross_field_check | `PMREVIEWRESULT.SIGNOFF_DATE`: Form that is not started or in progress has a sign-off date |
| LMS092 | medium | domain_value_check | `LEARNINGCOMPLETION.ITEM_TYPE`: Learning history item type is not a known item type |
| LMS093 | low | cross_field_check | `LEARNINGCOMPLETION.REVISION_DATE`: Learning history revision date is in the future |
| LMS094 | low | cross_field_check | `LEARNINGASSIGNMENT.COURSE_TITLE`: Course title is a placeholder (N/A, NONE, TBD, -, TEST ...) |
| LMS095 | low | regex_check | `LEARNINGASSIGNMENT.ASSIGNMENT_TYPE`: Assignment type has spaces or characters not allowed in a code |
| LMS096 | low | cross_field_check | `LEARNINGASSIGNMENT.CURRICULUM_ID`: Curriculum ID set on an item that is a class or external event |
| LMS097 | medium | regex_check | `LEARNINGCOMPLETION.COURSE_ID`: Learning history item ID has spaces or characters not allowed in an item ID |
| LMS098 | medium | regex_check | `LEARNINGCOMPLETION.USERID`: Learning history user ID is not a valid user ID |
| LMS099 | low | cross_field_check | `LEARNINGCOMPLETION.PASSING_SCORE`: Score recorded with no passing score |
| LMS100 | low | cross_field_check | `LEARNINGASSIGNMENT.CLASS_START_DATE`: Class dates set on an online item |
| LMS101 | low | cross_field_check | `LEARNINGASSIGNMENT.EXPIRATION_DATE`: Assignment expires before it is due |
| TIME092 | low | domain_value_check | `TIMESHEET.UNDETERMINED_END`: Undetermined-end flag is not true or false |
| TIME093 | low | domain_value_check | `TIMESHEET.ACCOUNT_CLOSED`: Time account closed flag is not true or false |
| TIME094 | medium | domain_value_check | `TIMESHEET.TIME_RECORDING_VARIANT`: Time recording variant is not DURATION or CLOCK_TIME |
| TIME095 | medium | regex_check | `TIMESHEET.WORK_SCHEDULE`: Work schedule code has spaces or characters not allowed in an external code |
| TIME096 | medium | regex_check | `TIMESHEET.HOLIDAY_CALENDAR`: Holiday calendar code has spaces or characters not allowed in an external code |
| TIME097 | medium | regex_check | `TIMESHEET.TIME_TYPE_PROFILE`: Time type profile code has spaces or characters not allowed in an external code |
| TIME098 | medium | regex_check | `TIMESHEET.TIME_RECORDING_PROFILE`: Time recording profile code has spaces or characters not allowed in an external code |
| TIME099 | medium | cross_field_check | `TIMESHEET.QUANTITY_IN_DAYS`: Quantity in days set on a row that is not an absence |
| TIME100 | medium | cross_field_check | `TIMESHEET.ABSENCE_HOURS`: Absence hours recorded with no absence type |
| TIME101 | medium | cross_field_check | `TIMESHEET.ENTRY_TIME_TYPE`: Same time type used as attendance time type and absence type |
| TIME102 | low | cross_field_check | `TIMESHEET.ENTRY_START_TIME`: Clock times recorded for an employee who records duration |
| TIME103 | high | null_check | `TIMESHEET.ABSENCE_START_DATE`: Absence has no start date |
| TIME104 | high | cross_field_check | `TIMESHEET.ABSENCE_END_DATE`: Absence has no end date and is not marked undetermined end |
| TIME105 | low | cross_field_check | `TIMESHEET.LAST_MODIFIED_DATE`: Last changed date is in the future |
| TIME106 | medium | null_check | `TIMESHEET.ACCOUNT_END_DATE`: Time account has no end date |
| TIME107 | high | cross_field_check | `TIMESHEET.TIME_ACCOUNT_TYPE`: Time account has no time account type |

### Not written, and why

- Emergency successor who is not ready now: SUC062 already covers it, so the draft rule was dropped as a duplicate.
- Goal weight above 100 and below 0, sign-off before the review period, step due before creation, learning expiry before assignment and calibration in the future: existing rules already cover these.

### Absent fields

These fields are not in `sap/dictionaries/canonical/successfactors.yaml`, so no rule uses them:

- Goal tasks, milestones and `kpiExpectedAchievement`.
- The value set of `FORM_TEMPLATE_TYPE` is not known, so no domain rule was written.
- TalentPool and Nomination fields beyond the pool code.
- Unmapped `learningHistory` fields.
- EmployeeTime `deductionQuantity` and `cancellationWorkflowRequestId`.

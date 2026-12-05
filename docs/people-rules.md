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

## SuccessFactors depth batch 3: Komatsu countries

Batch 3 adds 21 rules for the Komatsu SuccessFactors countries South Africa (ZAF), Botswana (BWA), Mozambique (MOZ) and Namibia (NAM). Each rule is scoped by `applies_when` to its country, so rows from other countries are not in its population. Fixtures with one clean and one bad row are in `tests/test_sf_depth_rules_batch3.py`.

| Area | Rules | What they check |
|---|---|---|
| National ID (statutory) | EC1295 to EC1302 | Botswana Omang: 9 digits, gender digit 1 or 2, gender digit against `PERINFO.GENDER`. Namibia: 11 digits, YYMMDD prefix is a valid date and equals the date of birth. Mozambique BI: 12 digits and a check letter. |
| Wrong-purpose field use | EC1303, EC1307, PAY224 | Work permit number equal to the national ID; a postal code on a Botswana address (Botswana has no postal codes); an IBAN for a ZAF, BWA or NAM bank account (these countries pay by branch code and account number). |
| Cross-entity | EC1304, EC1305, PAY223 | Work permit for the person's own nationality; legal entity currency against its country (ZAR, BWP, MZN, NAD); payment currency against the bank country (NAD or ZAR for Namibia). |
| Bank and address validity | PAY225 to PAY227, EC1306 | Mozambique IBAN `MZ59` and 21 digits; 6-digit branch codes for Namibia and Botswana when no IBAN is given; 4-digit Mozambique postal code. |
| Dependents | BEN112 to BEN114 | Dependent national ID format for Botswana, Namibia and Mozambique (South Africa is BEN111). |

The new address and IBAN rules are in the GDPR `contact` and `employee_bank` classes of `sap/policy_packs.yaml`.

Not written, because the field is not in the SuccessFactors data dictionary: employee tax number (SARS, BURS, NamRA, Mozambique NUIT), social security numbers (UIF, INSS, Namibia SSC), pension fund membership and the phone country code on `PERPHONE`. A retirement-age rule was not written, because an active employee above the statutory age is not a data defect. Namibian postal codes were not checked, because the format is not uniform. An overlap rule on `EMPGLOBALASSIGNMENT` was not written, because the table is keyed by `USERID` alone (each global assignment has its own user), so EC085 on `EMPEMPLOYMENT` already covers overlapping employments per person.

Fix messages name the person or employee but do not repeat national IDs, dates of birth, IBANs, branch codes or postal codes.

## SuccessFactors depth batch 4

Batch 4 adds 7 rules: country-bound work permits and country-bound currencies for the four SuccessFactors countries in scope (ZAF, BWA, MOZ, NAM). ZMB is out of scope and is never flagged. Every field resolves in `sap/dictionaries/canonical/successfactors.yaml`, every rule is proven by `tests/checks/test_rule_proofs.py`, and `tests/test_sf_depth_rules_batch4.py` holds a pass and a fail fixture per rule plus the out-of-scope cases. No fix message carries a name, a national ID, a document number or a person ID.

| Rule | Module | Field | Check |
|---|---|---|---|
| EC1308, EC1309, EC1310, EC1311 | employee_central | EMPEMPLOYMENT.USERID | An active, unpaid-leave, paid-leave or suspended employee of a ZAF, BWA, MOZ or NAM company whose nationality, second nationality and third nationality are all foreign has no EMPWORKPERMIT row for that country. Employees with no nationality on file are left to the nationality completeness rules. |
| COMP263 | compensation | COMPINFO.CURRENCY | The pay component currency is not the legal currency of the company country (ZAR, BWP, MZN, NAD). It runs only when the legal entity has no currency on file, because COMP024 and COMP084 already compare against FOCOMPANY.CURRENCY when it is populated. Global assignees (ASSIGNMENT_CLASS GA) are skipped, because they are paid in their home currency by design. |
| COMP264 | compensation | PAYCOMPNONREC.CURRENCY | The same check for one-time pay components. |
| REC100 | recruiting_onboarding | JOBREQUISITION.CURRENCY | The requisition currency is not the legal currency of the requisition country. Malformed codes are left to REC083. The offer currency is not checked separately, because an existing rule already ties JOBOFFER.CURRENCY to the requisition. |

`sap/policy_packs.yaml` now classes `PAYMENTINFO.ROUTING_NUMBER` as employee bank data in the GDPR pack and lists EC222 to EC225 and PAY115 to PAY126 under that class. PAY226 and PAY227 from batch 3 (PR #835) are listed in the same class.

### Not written, and why

- Performance, succession and learning: GOALPLAN, PMREVIEWRESULT, SUCCESSIONCANDIDATE and the LEARNING* tables carry no country or currency field, so there is no country picklist to bind.
- Time: HOLIDAY_CALENDAR has no country attribute in the dictionary. Comparing TIMESHEET.HOLIDAY_CALENDAR with the employment calendar would flag every historic timesheet after a calendar change, and the employment and job-history calendars are already compared in employee_central.
- Pay scale area and type against country: FOPAYSCALEAREA and FOPAYSCALETYPE have a COUNTRY field, but `sap/joins.yaml` has no edge from COMPINFO to them.
- Person-level global assignment overlap: EMPGLOBALASSIGNMENT is keyed by USERID and has no PERSON_ID, so it cannot be grouped by person. EC085 already covers employment overlap.
- SECOND_NATIONALITY and THIRD_NATIONALITY are canonical but marked `verify: true`. If a tenant extract does not carry them, EC1308 to EC1311 return no rows rather than wrong flags.

### Absent fields

These fields were looked for and are not in the dictionary, so no rule uses them: EMPJOB.HOLIDAY_CALENDAR_CODE, EMPJOB.COUNTRY, EMPGLOBALASSIGNMENT.PERSON_ID, PERINFO.USERID, PERINFO.IS_EXPATRIATE.

## SuccessFactors depth batch 5

Batch 5 adds 2 rules that bind the pay scale area and the pay scale type to the country of the employee's legal entity, for the four SuccessFactors countries in scope (ZAF, BWA, MOZ, NAM). ZMB is out of scope and is never flagged. Both rules read the country held on the pay scale foundation object, so `sap/dictionaries/joins.yaml` gains two edges: EMPEMPLOYMENT.PAY_SCALE_AREA to FOPAYSCALEAREA.CODE and EMPEMPLOYMENT.PAY_SCALE_TYPE to FOPAYSCALETYPE.CODE. EmpJob.payScaleArea and EmpJob.payScaleType hold those codes, and every key field on both sides is in `sap/dictionaries/canonical/successfactors.yaml`. `tests/test_sf_depth_rules_batch5.py` holds a pass and a fail fixture per rule plus the out-of-scope cases.

| Rule | Module | Field | Check |
|---|---|---|---|
| EC1312 | employee_central | EMPEMPLOYMENT.PAY_SCALE_AREA | The pay scale area's country (FOPAYSCALEAREA.COUNTRY) is not the legal entity country of a ZAF, BWA, MOZ or NAM employee. |
| EC1313 | employee_central | EMPEMPLOYMENT.PAY_SCALE_TYPE | The pay scale type's country (FOPAYSCALETYPE.COUNTRY) is not the legal entity country of a ZAF, BWA, MOZ or NAM employee. |

Both rules run only when the employee has the pay scale code and the foundation object carries a country. A code that points at no foundation object row, or a foundation object table that was not extracted, gives no flag, so a missing extract never flags every employee. Global assignees (ASSIGNMENT_CLASS GA) are skipped, as in batch 4. A blank pay scale type or area beside a pay scale group stays with EC186.

### Not written, and why

- Pay scale area and type from two different countries: if they differ, at least one differs from the legal entity country and EC1312 or EC1313 already flags it. A third rule would flag the same employee twice.
- Pay scale country on the job history (EMPJOBHIST) and on COMPINFO: these repeat the current employment's pay scale, so a history rule would flag the same employee again. Existing pay scale rules on those tables (for example EC630 and EC908) already cover them.
- Orphan pay scale codes (code not in FOPAYSCALEAREA or FOPAYSCALETYPE): a referential rule through the new join would flag every employee when the foundation object is not extracted.
- Time zone against country: EMPEMPLOYMENT.TIMEZONE has no country attribute, and the value format in the tenant (IANA ID or offset label) is not confirmed, so a value list would be invented.
- Payroll currencies: PAYRESULT.CURRENCY and PAYMENTINFO.CURRENCY are already compared with FOCOMPANY.CURRENCY (PAY023, PAY050, PAY144). Payment currency follows the bank account, which can be held abroad, so a country-currency fallback would flag legitimate accounts.
- Pay group, job classification and global information against country: FOPAYGROUP has no country field, and FO_JOB_CLASS_LOCAL and PER_GLOBAL_INFO have no join from EMPEMPLOYMENT. FOPAYCOMPONENT.CURRENCY has no join from the employee pay components either.

### Absent fields

These fields were looked for and are not in the dictionary, so no rule uses them: FOPAYGROUP.COUNTRY, FOLOCATION.COUNTRY, an FOPAYSCALEGROUP table, EMPEMPLOYMENT.PAY_SCALE_COUNTRY.

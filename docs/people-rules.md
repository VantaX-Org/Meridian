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

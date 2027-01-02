---
author: NXT Jidoku
date: 2027-01-01
reviewed: 2027-01-02
subject: Gaps in Meridian's clean-and-load side for SuccessFactors, and for other SAP targets
---

# Meridian clean and load: gaps register

Author: NXT Jidoku

This is the source register the load code cites as `docs/load/gaps.md`. Code comments name a gap by its number
("docs/load/gaps.md 14") and an SAP source by its reference tag ("docs/load/gaps.md [R10]"); the references are
listed at the end of this file. `tests/checks/test_claim_hygiene.py` fails if code cites a tag this file does not
define. How the stages and destinations fit together is in [architecture.md](architecture.md).

## How to read this

**The scope.** The load side only: cleaning against the target, mapping, the load itself, templates for data the
source does not hold, reconciliation, and module coverage.

**The evidence.** The audit ran the code offline on the cached `$metadata` of a SuccessFactors test tenant (the
"reference tenant" below) and on its pre-flight output. No call was made to any system. Counts taken from that
tenant's own data are left out of this copy; what remains are code paths and SAP's documentation.

**Labels.** "Verified" means the code path was read, or run offline on the reference tenant's `$metadata`.
"Inferred" means reasoned from the code without running it. SAP behaviour is cited as [R n].

## Status on this branch

The register was written on 2027-01-01 against the SuccessFactors load branch. On `feat/sap-load-complete`
(reviewed 2027-01-02) the gaps below stand as follows. "Addressed" names the code that answers the gap; it does
not mean the path has been run against a live SAP system.

| Gap | Status | Evidence |
| --- | --- | --- |
| 1. Target-side cleaning | Addressed | target rules per destination from its own catalogue and live values: `sap/sf_target_rules.py`, `sap/ddic_target_rules.py`, `sap/s4_target_rules.py`, table `sf_target_rules` |
| 2. purgeType and person splits | Addressed | purgeType per step is data, a person is never split across calls, `strictTransactionIsolate=true` (`api/services/migration/instance_move.py`, the comments at the purgeType block and the upsert call) |
| 3. Upsert pre-flight flags | Addressed | `metadata_issues` gates `/upsert` on `sap:upsertable` alone (`instance_move.py`, docstring of `metadata_issues`) |
| 4. Source types | Addressed | mapping packs `sf_to_sf`, `sap_hcm_infotypes`, `spreadsheet_sf_import`, `generic_hr_csv` (`sap/dictionaries/mapping_packs/`) |
| 5. History from intervals | Addressed | `api/services/migration/history_split.py`, used by `mapping_packs.py` |
| 6. Templates | Addressed | `api/services/migration/sf_templates.py`: SF two-row headers, dropdowns from active values, prefill, rebase on the tenant's template |
| 7. Upload back adds records | Partly addressed | `sf_templates.read_back` and `mapping_packs.merge_uploads`; per-cell provenance not re-verified |
| 8. Validate-only mode | Addressed as far as SAP allows | the dry run runs the destination's target rules; SAP documents no no-commit upsert [R3] |
| 9. Project decisions in code | Addressed | `api/services/migration/move_policy.py` (table `move_policies`, migration 245) |
| 10. EC import files | Partly addressed | `sf_templates.py` writes two-row import headers; an `operation` column only where the set declares one, because SAP documents no MDF layout [R4] |
| 11. Reconcile and rollback | Addressed | `api/services/migration/reconcile.py` and `sap_reconcile.py`: reads with history, before-images, an undo plan with its own approval |
| 12. Module depth | Partly addressed | `sf_module_api.py` and `move_order.py` (NominationService, ExternalTimeData, the onboarding function import); Learning still has no connector write |
| 13. Attachments and photos | Partly addressed | binary properties are "file to attach" template columns (`sf_templates.py`); the size and type checks were not re-verified |
| 14. Read-only properties sent | Addressed | `instance_move.py` drops properties the destination marks not upsertable and names them in `dropped_read_only` |
| 15. Other SAP targets | Superseded | load paths now exist for ECC and S/4HANA on-premise (staging tables and BAPI), S/4HANA Cloud (OData), Ariba, Concur, Fieldglass and EWM (file): see [architecture.md](architecture.md) |

The text of each gap below is kept as written on 2027-01-01, so the status above can be checked against it.

## Gaps, worst first

### 1. Cleaning rules are source-side and hand-written. Nothing generates target rules from the destination catalogue.

- **Verified.** The catalogue is at `sap/successfactors.py:993-1070`. Per property it keeps `type`, `label`, `picklist` and `required` (lines 1029-1031). It does **not** keep:
  - `MaxLength`;
  - the property-level `sap:upsertable`, `sap:creatable` and `sap:updatable` (many properties are `sap:upsertable="false"`, for example `EmpJob.event`);
  - `Precision` and `Scale`;
  - `sap:display-format`;
  - `sap:visible`.
- **Verified.** Generated tables set `length=0` (`sap/sf_tables.py:212`).
- **Verified: the hand-written rules.** The hand-written rules in `checks/rules/successfactors/*.yaml` (2,487 of them on 2027-01-01) are written against Meridian's 65 canonical tables (`sap/dictionaries/canonical/successfactors.yaml`). They fire on the source extract. Their allowed values are fixed lists or check tables, not the target tenant's active picklist values in its locale.
- **Verified: the generic rules.** The generic rules (`sap/sf_tables.py:237-275`) cover key not null, key unique, required, picklist, date range, no overlap and parent exists. They run only on sets the dictionary does not map, and they are built from the **source** tenant's catalogue.
- **Verified: the only target check.** The one check against the target is the instance-move pre-flight (`api/services/migration/instance_move.py:1052-1123`). It checks:
  - that the entity and field exist;
  - that a `required` field is present;
  - that a picklist or `externalCode` reference is in the target or in the plan.

  It runs only for SF to SF.
- **Missing for any target:**
  - maxLength;
  - Edm type and format (decimal precision, date ranges, boolean);
  - picklist values that are active in the target locale;
  - foreign keys to User and Position with the date in force;
  - effective-dating rules against the target:
    - first EmpJob record is a hire event;
    - `event` and `eventReason` pairs valid per `FOEventReason`;
    - `seqNumber` unique per person and date;
    - no gaps in EmpJob.
- **CSF (country-specific fields).** Partial.
  - 30 national-ID checksum validators exist (`checks/types/format_check.py:19-330`), wired through `applies_when` on the country (for example EC517, `employee_central.yaml:9891`).
  - Nothing reads the target's country families (`PerGlobalInfo<CTY>`, `FOJobClassLocal<CTY>`, `FOLegalEntityLocal<CTY>`, `PaymentInformationDetailV3<CTY>`) to require their fields per country.
  - No address format per country is read from the target.
- **Verified: required is over-reported.** `required` counts `Nullable="false"` as required (line 1031). So `EmpJob.seqNumber` (`sap:required="false"`) and `User.assignmentUUID` come out required. Every record without them gets a false pre-flight error.
- **Verified: one project's values in code.** 44 hand rules carry fixed country literals, for example `compensation.yaml:3681`, where currency per country is fixed in the rule. For another tenant these rules give false results.

### 2. An effective-dated load with purgeType=full can delete a person's history (verified code path; SAP semantics [R1])

- **Verified: how the rows are grouped and sent.**
  - `person_batches` groups up to 200 **people** into one batch (`instance_move.py:489-510`).
  - `load` sends each batch to `connector.upsert`, which splits it into calls of 200 **records** (`sap/successfactors.py:58,586`), each with `purgeType=full` (`instance_move.py:247`).
- **The damage.** A person whose rows straddle a call boundary has the later call purge what the earlier call just wrote. SAP documents that a full purge replaces all of that person's records for the entity with the records in the request [R1].
- **Raw (`SFRAW_`) steps** go with no purge type at all (`instance_move.py:300`). SAP documents that for EC, when no purge parameter is sent, the system uses incremental only if the entity supports it, and **otherwise performs a full purge** [R1]. Which semantic a raw step gets is therefore up to the entity, not Meridian.
- **Records in one call fail together.** `upsert` does not send `strictTransactionIsolate`. SAP documents that with the default (false), "one failed record during upsert causes all records to fail" [R2]. One bad record can therefore fail up to 199 others in its 200-record call. Verify this on a test tenant before relying on it either way.
- **Throttling.** The upsert endpoint has a spike arrest of 25 requests per minute [R2]. Meridian sends up to 4 calls at once (`UPSERT_WORKERS`, `instance_move.py:108`), so it depends on its 429 retry (extract slice 4).
- **Fix.**
  - Never split a person across calls.
  - Always send an explicit purge type, chosen per entity and per run as data.
  - Cap the records per call at the person boundary; SAP's limit is 1,000 per upsert [R2].
  - Decide `strictTransactionIsolate` deliberately.

### 3. The upsert pre-flight misreads SuccessFactors' own flags on the core EC entities (verified, run offline on the reference tenant)

- **The cause.** `metadata_issues` requires `upsertable and (creatable or updatable)` (`instance_move.py:1105`). On the reference tenant:
  - EmpJob, EmpEmployment, EmpCompensation, PerPerson, PerPersonal, PerNationalId, PerAddressDEFLT, PerPhone, PerEmail, PerPersonRelationship, the pay component sets and 20 FO sets are `sap:upsertable="true"` with creatable and updatable `false`. SF writes them through `/upsert` only [R5].
- **The effect.**
  - The pre-flight warns that they "go to the archive file" and returns before its required-field and unknown-field checks.
  - The load still upserts them, because `_steps` copies each step (`workers/tasks/run_instance_move.py:135`).
  - So the core of EC is loaded with **no** target-side pre-flight, under a misleading warning.
- **Fix.** Gate on `sap:upsertable` alone for `/upsert`, and keep creatable and updatable for POST and MERGE.

### 4. Only two source types are supported: another SF tenant, and a customer's SF migration workbook

- **Verified: SF to SF.** The instance move (`instance_move.py`) is identity SF-to-SF.
- **Verified: the customer workbook.** `workbook.fill` (`workbook.py:849`) fills a customer's SF migration workbook from the Meridian SF canonical tables. The sheet-to-entity map has 40 sheet names (`workbook.py:45-119`).
- **Verified: SAP HCM.** There is no mapping from SAP HCM infotypes to SF entities:
  - the DDIC holds 15 HR tables (PA0000-PA0185, HRP1000/1001);
  - `learn_sap` only resolves column names against DD03L (`workbook.py:627`);
  - nothing maps, for example, PA0002 to PerPersonal or PA0001 to EmpJob.
- **Missing source types:**
  - non-SAP HR (Workday, Oracle HCM);
  - payroll exports;
  - databases;
  - generic spreadsheets.
- **Missing pieces:**
  - no canonical person, employment, organisation and talent model in between;
  - no notion of a mapping pack as data;
  - value maps exist per run (`value_maps` in `fill`, `post_load._mapping_for`) but are not reusable packs;
  - default and derive rules are code (D1-D5, gap 9).

### 5. History is not split into effective-dated rows from interval sources (verified absent)

- **What exists.**
  - SF to SF keeps SF's own slices (`step_records` sorts by effective date, `instance_move.py:400-402`).
  - `workbook._history_order` orders rows (`workbook.py:817`).
- **What is missing.**
  - Nothing turns interval data (an HCM BEGDA/ENDDA per infotype, or a Workday job history) into EC slices:
    - merging PA0000, PA0001, PA0007 and PA0008 intervals into EmpJob and EmpCompensation records;
    - one record per change date;
    - `seqNumber` for same-day changes;
    - `event` and `eventReason` derived from the action (MASSN/MASSG) through a value map;
    - an end date on the last record left open.
  - Nothing checks that the first record is a hire.

### 6. Templates: blank, in Meridian's layout, from the source dictionary, with no dropdowns and no prefill

- **What exists (verified).**
  - The route `GET /migration/templates/{module}/blank` (`api/routes/migration.py:2229`), with `sf_load_templates` and `_sf_template` (`workbook.py:1190-1304`).
  - For each canonical SF table it writes:
    - a definition sheet (field id, label, type, max length, mandatory, picklist id, and allowed values as a comma list of at most 50);
    - a grid with the property ids in row 1 and the descriptions in row 2.
  - The file is marked "Meridian layout, not SAP standard" (`export.py:192`).
- **What is missing:**
  - the header rows are not SF's import headers (gap 10 on the import format);
  - no Excel data validation or dropdowns: `to_xlsx` (`export.py:204`) adds none, although `api/services/branded_xlsx.py:419-433` already builds list validations;
  - values come from the source dictionary and rules, not the target's live picklists and FO codes;
  - no prefill from the source;
  - no example value or format note per field;
  - no template at all for sets without a curated canonical table. That covers every `cust_` MDF object and most of Recruiting, Onboarding, PM/GM, Time and Benefits;
  - nothing for data-only objects the source never has. Payment info, work permits, dependants and emergency contacts have canonical tables, but get blank grids with no help.

### 7. Upload back edits existing records only. It cannot add a record the source does not have.

- **Verified.** `sf_roundtrip.template_edits` (`sf_roundtrip.py:241-272`) needs key columns. It matches each row to an existing key, and a blank cell is never an edit.
- **Verified.** `apply_edits` lists a key it cannot find as `unmatched` (`sf_roundtrip.py:347-440`). A new person, dependant, work permit or bank account filled in by the business is therefore dropped.
- **Missing.** A merge policy (source first, or the business first, per field) and per-cell provenance ("filled by HR on date").

### 8. The load has no validate-only mode, and the dry run checks nothing at the target

- **Verified.** A dry run marks every record "validated" without sending it (`instance_move.py:1435-1437`).
- **SF's position.** SF OData V2 has no no-commit parameter on `/upsert` [R3]. SAP offers three real ways to validate without committing:
  - Import Employee Data's **Validate Import File Data** step;
  - MDF import validate ("no DB change");
  - `?preview=true` on SF's newer REST APIs only.

  Otherwise, an upsert into a test tenant [R3][R4].
- **What Meridian can honestly offer:**
  - a full target-side rule run (gaps 1 and 3);
  - an optional "validate in a test tenant" load;
  - for EC imports, a generated CSV the customer validates in Admin Center.

### 9. Project decisions for one customer are code (verified)

- **The code in `api/services/migration/instance_move.py`:**
  - `EXCLUDED_COUNTRIES = ("ZMB",)` at line 515;
  - `ACTIVE_STATUS` at 516;
  - `NOT_IN_SOURCE` at 222, D7;
  - D1-D5 move defaults at 751-966, from one project's decision log;
  - `SOURCE_WINS_STAGES` at 1011, D8;
  - `JPB_LABELS` at 1125.
- **The problem.** These are one project's choices. Another customer needs a policy editor, not a code change.
- **The guard test** `tests/test_no_tenant_names_in_code.py` passes, because "ZMB" is a country code and not a tenant name.

### 10. No EC Import CSV writer for Import Employee Data, Foundation or MDF imports

- **What Meridian writes instead.** Load files in Meridian's own layout (`export.to_csv_zip`, `export.py:226`), or the customer's own workbook in its own layout (`workbook_formats.write_source`).
- **Missing.** A writer for SF's import files:
  - Employee Data templates, with the technical ids in row 1 and labels in row 2;
  - Foundation Objects;
  - MDF Import and Export Data, with `externalCode`, the `operation` column and `DELIMIT` [R4].

  `workbook.IMPORT_CONTROL = {"operation"}` (line 123) shows the column is known but never written.
- **Why it matters.** Several customers, and SAP's own guidance for large initial loads, use imports rather than OData [R4].

### 11. Reconciliation compares current rows with sent history, and there is no rollback

- **Verified: the read.** `reconcile_move` reads each target entity with `read_entity_set(entity)`, with no `from_date` (`run_instance_move.py:430-431`). SF then returns only the record in force today (`sap/successfactors.py:403`).
- **Verified: the comparison.** It is compared with every history row sent (`reconcile_entity`, `instance_move.py:1470`). Every historical row is therefore reported "missing".
- **What exists.** A per-record status is stored in `move_record_status` for failed or ok rows.
- **Missing.**
  - A per-record pass or fail report that joins what was sent, the SF message, and whether the re-read found it.
  - A before-image of the target and an undo plan:
    - delete new keys where `sap:deletable` is true;
    - re-upsert the before-image with a full purge for effective-dated EC. EmpJob and EmpCompensation are Query and Upsert only, with no OData DELETE [R8].
  - Imports can DELETE some records (OPERATION column, with a sequence number for Job Information). Addresses, email, national ID and emergency contacts cannot be deleted by import, and the hire record cannot be deleted at all [R8].
  - `key_overwrites` lists target values the source replaces (line 1187), but nothing stores them for undo.

### 12. Module depth is uneven. Some modules have no load path, by SAP design or by omission.

**By SAP design** (the target catalogue says it is not upsertable, verified on the reference tenant):

- FormHeader, FormContent and FormAuditTrail: PM forms and Comp forms;
- Successor and NominationTarget;
- UserAccount;
- EmpTimeAccountBalance;
- BenefitEnrollment;
- JobApplicationOnboardingData;
- JobApplicationSnapshot_*.

Meridian's answer is a history archive file (`SF_HISTORY_IMPORT`, `SF_FILE_LOAD`). That is honest, but SAP documents real routes for some of these objects, which Meridian does not use [R7]:

- **Succession nominations and talent pool members.** The OData V4 `NominationService` (`upsertNomination`, with `isPoolNomination=true` for pools).
- **Onboarding.** The function import `initiateOnboardingForUser`. SAP says an ONB2Process insert does not start the process, yet Meridian stages ONB2Process as a plain upsert (`instance_move.py:76-78`).
- **Time.**
  - TimeAccountDetail upserts are allowed only for manual adjustment bookings, not accruals or entitlements.
  - EmployeeTimeSheet is read only; external time goes in through ExternalTimeData.
- **Learning.** SAP prefers the Learning microservices; completions go through `recordLearningEvents`.
- **Attachments.** An Attachment upsert only inserts: it errors on a record that already exists, so a re-run fails.
- **Candidates.** Candidate allows no DELETE, and no property can be set to null.

**By omission:**

- **Recruiting.** Candidate, JobApplication and Attachment are in the stages, but there is no canonical table for Candidate. There is no rule for candidate email uniqueness, and no attachment upload (the audit's API user was refused Attachment with COE0020).
- **Onboarding.** See above: the plain upsert of ONB2Process does not start a process [R7].
- **Time.** TimeAccount and EmployeeTime are in the stages. TimeAccountDetail has no canonical table. There is no "opening balance" template.
- **Payment info.** PaymentInformationV3 has no canonical table. The country families are loaded raw.
- **Benefits.** 29 sets, no template.
- **RBP.** RBPRole and RBPRule are `sap:upsertable` in the catalogue but were refused (COE0020) for the audit's API user. User-to-group membership is a common migration need; DynamicGroup (upsertable-only) holds the groups. There is no step for either, and no rule.
- **Global assignment and concurrent employment.** EmpGlobalAssignment and SecondaryAssignments are staged as raw steps, with no rules for the link to the home assignment.
- **L10c and L10d update (branch `feat/sf-load-l10cd-time-pay`, 2027-01-01).**
  - Built: canonical tables TIMEACCOUNT, TIMEACCOUNTDETAIL, EMPLOYEETIME, PAYMENTINFO_HEADER, PAYMENTINFO_LOCAL, PAYMENTMETHOD, PAYMENTMETHOD_COUNTRY, BANK, RECURRINGDEDUCTION, ONETIMEDEDUCTION; 45 curated rules (TIME108-130, PAY228-238, COMP265-275) with `sap_reference`; the ExternalTimeData upsert for time sheets (EmployeeTimeSheet*, TimeRecording) when the destination has it; TimeAccountDetail sends MANUAL_ADJUSTMENT only (the rest is held back and counted); EmpTimeAccountBalance read back with GET for the balance reconciliation; IBAN (ISO 13616) and BIC (ISO 9362) target rules; payment country rows go to the member of their own country.
  - **Still a gap: names not in [G].** PaymentInformationV3, PaymentMethodV3 and PaymentMethodAssignmentV3 have no section in the API guide. The names and properties come from a tenant's $metadata only.
  - **Still a gap: the country payment child needs the parent's code.** PaymentInformationDetailV3.externalCode is Edm.Int64, and the guide's country sample shows SF numbering it (p.1198). A country member row needs that number in PaymentInformationDetailV3_externalCode. An SF-to-SF move sends the source numbers; a non-SF source must number the details 1, 2, 3 per worker and date (PAY228 checks it). Whether SF keeps a sent number or renumbers it was not tested (GET only).
  - **Still a gap: the country is not a property.** PaymentInformationDetailV3<country> has no country property. PAYMENTINFO_LOCAL.COUNTRY comes from the set name (marked verify).
  - **Still a gap: ExternalTimeData is not on every tenant.** The reference tenant has neither ExternalTimeData nor EmployeeTimeSheet nor TimeRecording, so there the route stays "archive file". The call is built and tested on a synthetic catalogue only.
  - **Still a gap: TimeAccountDetail has no person key.** A pilot sample cannot narrow bookings by person; they follow their time account by TimeAccount_externalCode only.
  - **Still a gap: time and pay config.** WorkSchedule*, AccrualCalculationBase, TemporaryTimeInformation, TimeAccountPayout, EmployeeTime<country>, CustomPayType and EmployeePayrollRunResults have generated tables (where a tenant has rows), target rules and L6 templates, but no curated rules.
- **Learning.** LMS data is not in the SF OData catalogue (ExternalLearner is the only LMS-tagged write set). Learning needs SAP's separate Learning OData and REST APIs [R7]. Meridian has 95 Learning rules and canonical tables (`LEARNINGASSIGNMENT`, `LEARNINGCOMPLETION`), but no connector write.

### 13. Attachments and photos

- **Verified.** `SF_BLOB_PROPS` names Attachment.fileContent and Photo.photo (`instance_move.py:102`), spooled and re-attached by `with_blobs`.
- **Missing.**
  - No size or type check against the target (Photo is at most 2 MB, only the LIVE_PROFILE and USER_EXPRESSIVE_PHOTO sizes are editable, and the latter must be 980x580 [R6]).
  - The other `Edm.Binary` properties (`EmpJob.attachment` and others) are not wired to Attachment ids.
  - No template column for "file to attach".

### 14. The raw SF-to-SF payload sends read-only and system properties (verified)

- **The cause.** `raw_records` (`instance_move.py:416-433`) sends every extracted property except blanks:
  - the audit fields;
  - `lastModifiedDateTime`;
  - the navigation leftovers;
  - properties that are `sap:upsertable="false"`.

  It does not convert dates (`_odata_date` is used only in `step_records`).
- **The effect.** SF rejects unknown or read-only properties per record [R5]. The pre-flight flags only properties missing from the target, not read-only ones.

### 15. Other SAP targets have thinner load sides (as of 2027-01-01; superseded, see the status table)

From the sub-audit, verified with file:line at the time:

| Target | Load path | Templates | Reconciliation |
| --- | --- | --- | --- |
| ECC / S/4 on-prem | Migration Cockpit staging through the Cockpit's own template file (default) or SQL into the remote SAP HANA staging schema (`staging_hana.py`); the customer function module is legacy, off by default; BAPI create for material and BP only (`sap/bapi_create.py:54-59`) | Cockpit blank | `post_load`, `dest_score` |
| S/4HANA Cloud | No write path; `$metadata` is fetched but never parsed (`sap/s4hana_cloud.py:537`) | | |
| EWM | No load objects | | |
| Ariba | Read only | | |
| Concur | Read only | | |
| BTP | Read only | | |
| Fieldglass | Absent: a comment and a seed string only | | |

## References

SAP documentation, as gathered for this audit. [G] is the SAP SuccessFactors API Reference Guide (OData V2), 2H 2026 PDF: https://help.sap.com/doc/a7c08a422cc14e1eaaffee83610a981d/2611/en-US/SF_HCM_OData_API_DEV.pdf. Page numbers are the guide's own. The help.sap.com HTML pages render by script and could not be fetched as text, so the PDF is the main source.

- **[R1] purgeType.** [G] p.161 and p.663-664; https://help.sap.com/docs/successfactors-platform/sap-successfactors-api-reference-guide-odata-v2/purgetype.
  - `full` deletes every time slice of the entity for the key and creates the ones sent.
  - `incremental` is the default.
  - `record` applies to MDF and User only.
  - For EC, with no parameter the system uses incremental only if the entity supports it, otherwise a full purge.
  - PerPerson supports incremental only. Background entities do not support purgeType (KBA 2670250, https://userapps.support.sap.com/sap/support/knowledge/en/2670250).
  - `suppressUpdateOfIdenticalData` is supported on the core EC entities.
- **[R2] Upsert limits and isolation.** [G] p.151, p.157, p.163 and p.263; https://help.sap.com/docs/successfactors-platform/sap-successfactors-api-reference-guide-odata-v2/access-limits.
  - At most 1,000 records per upsert.
  - A spike arrest of 25 upsert requests per minute.
  - `strictTransactionIsolate` defaults to false, where one failed record fails all of them.
  - `$batch` takes at most 180 requests, and a ChangeSet is all or nothing ([G] p.176-177).
- **[R3] Validation without commit.**
  - OData V2 upsert: no such parameter in [G].
  - The newer SF REST APIs take `?preview=true` ([G] p.68).
  - Import Employee Data, Validate Import File Data: https://help.sap.com/docs/SAP_SUCCESSFACTORS_EMPLOYEE_CENTRAL/6b8f2827f40642f3aa95dc4ac65055dc/c2cfe768f40b4087ae07ba8735a2d8f4.html.
  - MDF validate, "no DB change": KBA 2163074, https://userapps.support.sap.com/sap/support/knowledge/en/2163074.
- **[R4] Import formats.**
  - Two header rows (technical ids, then labels): SAP Learning, https://learning.sap.com/courses/sap-successfactors-employee-central-core-administration/importing-employee-data, and KBA 2529511, https://userapps.support.sap.com/sap/support/knowledge/en/2529511.
  - Full Purge and Incremental Load: https://help.sap.com/docs/successfactors-employee-central/managing-mass-changes-in-employee-central/uploading-import-files-in-full-purge-mode.
  - Incremental skips only rows with errors: KBA 2080829, https://userapps.support.sap.com/sap/support/knowledge/en/2080829.
  - MDF and FO through Import and Export Data: KBA 2163074.
  - **Not found:** a help.sap.com specification of the MDF two-row, `externalCode` and `operation` layout. Slice L6 must therefore rebase on the tenant's own downloaded template.
- **[R5] Upsert response and entity operations.**
  - Each record returns `key`, `status`, `editStatus`, `message`, `index`, `httpCode` and `inlineResults` ([G] p.151).
  - EmpJob and EmpCompensation are Query and Upsert only (EC chapter of [G]).
- **[R6] Attachment and Photo.** [G] p.274 and p.303.
  - An Attachment upsert only inserts, and needs the OData API Attachment Import permission.
  - A Photo is at most 2 MB. LIVE_PROFILE and USER_EXPRESSIVE_PHOTO (980x580) are editable.
- **[R7] Write routes by module (all [G]).**
  - JobRequisition and JobApplication: insert, upsert, merge.
  - Candidate: query and upsert only, no nulls.
  - ONB2Process: use `initiateOnboardingForUser`.
  - FormHeader: query only.
  - `Goal_<id>`: full CRUD.
  - NominationTarget, Successor and TalentPool: GET only in V2. Write through OData V4 `NominationService.svc/v1/upsertNomination` ([G] p.3137).
  - EmployeeTime and TimeAccount: CRUD.
  - TimeAccountDetail: upsert only for MANUAL_ADJUSTMENT.
  - EmployeeTimeSheet: query only (ExternalTimeData for input).
  - BenefitEnrollment: query only.
  - Learning: microservices and `recordLearningEvents` ([G] p.1823; KBA 2931079, https://userapps.support.sap.com/sap/support/knowledge/en/2931079).
  - **Not found:** a full list of Learning write endpoints.
- **[R8] Delete and rollback.**
  - No OData DELETE on EmpJob or EmpCompensation. DELETE is listed on PerNationalId, PerPhone, Position, the FO objects, EmployeeTime, TimeAccount and SecondaryAssignments ([G]).
  - Import OPERATION DELIMIT or DELETE: KBA 2411208, https://userapps.support.sap.com/sap/support/knowledge/en/2411208.
  - A Job Information delete needs a sequence number: KBA 2454055, https://userapps.support.sap.com/sap/support/knowledge/en/2454055.
  - Addresses, email, national ID and emergency contacts cannot be deleted by import: KBA 2949184, https://userapps.support.sap.com/sap/support/knowledge/en/2949184.
- **[R9] S/4HANA Migration Cockpit, on-prem and private cloud.**
  - Staging tables or direct transfer: https://learning.sap.com/courses/exploring-core-sap-cloud-implementation-tasks/introducing-the-sap-s-4hana-migration-cockpit_cf8a8d2a-9c1c-4053-9727-01159c09b702.
  - Staging tables `/1LT/DS<SID><n>` and `/1LT/DS_MAPPING`: https://community.sap.com/topics/s4hana-migration-cockpit/faq, and KBA 2733253, https://userapps.support.sap.com/sap/support/knowledge/en/2733253.
  - Validate, Map Values, Simulate and Execute: https://blogs.sap.com/2019/12/02/sap-s-4-hana-migration-cockpit-migrating-data-using-staging-tables-and-methods-for-populating-the-staging-tables/.
  - CSV and XML templates into staging tables: https://blogs.sap.com/2023/02/06/sap-s-4hana-migration-cockpit-transferring-data-from-csv-template-files-to-staging-tables/.
  - LSMW is on the simplification list (SAP Note 2287723, not read directly).
- **[R10] S/4HANA Cloud Public.**
  - The Migration Cockpit, with a "Prepare and Simulate the Migration" step: https://help.sap.com/docs/SAP_S4HANA_CLOUD/d5699934e7004d048c4801b552f3b013/121b34742a904d10bca907bbf2fd5617.html.
  - API_BUSINESS_PARTNER needs SAP_COM_0008: KBA 2859009, https://userapps.support.sap.com/sap/support/knowledge/en/2859009.
  - **Not found:** a test-run mode on the released APIs.
- **[R11] EWM.**
  - The Migration Cockpit objects (storage bins, bin sortation, fixed bins, warehouse product, stock): https://help.sap.com/doc/e8a7d75960bf4c299eb2a5b2a4d697ee/2021/en-US/Migration%20Guide_EWM_to_EWM_on_S4HANA.pdf.
  - `/SCWM/SBUP` and `/SCWM/SRTUP` uploads: https://help.sap.com/saphelp_SCM700_ehp02/helpdata/en/47/d1d47a2297467886e0962fa13c6312/content.htm.
  - **Not found:** a simulation mode.
- **[R12] Ariba.**
  - SLP data imports and the Supplier Data API with Pagination: https://help.sap.com/doc/3d4a256ce5774f729b3c240187c0624a/2611/en-US/SlpSetup.pdf and https://help.sap.com/docs/ariba-apis/supplier-data-api-with-pagination/use-of-supplier-data-api-with-pagination-vendorcontactsrequests-endpoint.
  - Import order: KBA 3652806, https://userapps.support.sap.com/sap/support/knowledge/en/3652806.
- **[R13] Concur.**
  - User Provisioning Service v4 (SCIM): https://blogs.sap.com/t5/enterprise-resource-planning-blogs-by-sap/migrating-to-user-provisioning-service-v4-api-from-user-v1-and-bulk-v3x/ba-p/13580971.
  - List Item Bulk v4: https://developer.concur.com/tools-support/release-notes/api/2023-05-04.html.
  - Employee import records 305 and 350: community-hosted spec, https://community.concur.com:443/marav43842/attachments/marav43842/Support/157/1/Employee_Import.pdf.
- **[R14] Fieldglass.**
  - BULK and API upload connectors with CSV templates: https://learning.sap.com/courses/exploring-sap-fieldglass-administration/uploading-data_f1b16e33-37cf-4473-a02c-9769deec0109.
  - API connector limits: https://help.sap.com/doc/9b89b291315541a3bbd4fbd513ac7d00/cloud/en-US/e2e92fdcd7014bf3861a47fab21a3bad_1.pdf.
  - **Not found:** an official worker-upload specification.

## L10e (PM/GM, CDP, Succession, talent) status, 2027-01-01

Author: NXT Jidoku. Branch `feat/sf-load-l10e-talent`.

- Built: nominations and talent pool members go through NominationService `upsertNomination` (OData V4, `/odatav4/talent/succession/NominationService.svc/v1/`, [G] p.3136-3138). The reference tenant's V4 $metadata was read by GET and names the action and its seven parameters. Forms, talent ratings, calibration and nominee history go to the archive file with SAP's reason. Goals and development goals upsert, with a preflight.
- Open gaps:
  - `nominationTarget` is assumed to be the MDF position code or the talent pool code. The guide does not say this in words. Verify it on a test tenant before a live run.
  - The Successor status codes are not documented, so every nomination the source returns is sent.
  - On the reference tenant, `Goal_*` userId and type are not upsertable, so an upsert cannot set a goal's owner. SAP creates goals by Insert (p.2739-2740). Meridian does not build that Insert, and it does not remap ids for GoalMilestone objId.
  - The guide puts `isPoolNomination` in the URI. Meridian sends it in the body, as the $metadata gives it.
  - Goal plan ids differ between tenants, so the sets need a mapping pack retarget.
  - The nominationType codes 5 and 6 (MDF position and MDF talent pool) come from an SAP community source, not from [G].
  - The older SUCCESSIONCANDIDATE fields have not been checked against the $metadata.
- Coverage on the reference tenant (GET only): every set in the module is covered, by upsert, by a module API or by the archive file, and the sets with a template are listed per run.

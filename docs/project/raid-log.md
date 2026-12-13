# RAID log

Risks, assumptions, issues and dependencies for the customer deployment. Each item has an owner role and a status. Dates are from git history where the item came from a commit. Last reviewed: 7 December 2026.

Status values: Open, In progress, Waiting, Closed.

## Risks

| ID | Risk | Impact | Mitigation | Owner role | Status |
|---|---|---|---|---|---|
| R-01 | Load-tool validation against the customer's real import templates is not proven. The workbook tests use repository fixtures. | A migration file could pass Meridian and fail in the load tool. | Run section 4 of [go-live-acceptance-test.md](../journeys/go-live-acceptance-test.md) with a real workbook from the new system and the load tool's own validation. | Test lead | Open |
| R-02 | Some SuccessFactors mandatory columns were not matched to a source field. | The export could miss required values. | Closed in v0.0.635. Column names now come from the SuccessFactors dictionary, dependant columns join from the related person, and an added key column follows the sheet's spelling (`person-id-external` on import-style sheets). Checked against the customer's Employee and Foundation workbooks: every Foundation mandatory column is matched. Two Employee mandatory columns stay unmatched on the Pay Component sheet, which mixes recurring and non-recurring rows; they need a person to fill them. | Engineering lead | Closed |
| R-03 | Dependabot was removed on 9 November 2026 (commit 8bd66187d). Action pins, Dockerfile and compose digests now need a manual refresh (roadmap-and-debt D-32). | Known faults in dependencies could stay longer. | Refresh pins on a schedule. GitHub vulnerability alerts stay on, by the product owner's decision on 9 November 2026. | Engineering lead | Open |
| R-04 | The signed-in go-live acceptance run was not done. | Faults that only show with real accounts and data could reach users. | Done by the customer team on 9 November 2026 (see [test-strategy-and-report.md](test-strategy-and-report.md)). | Test lead | Closed |
| R-05 | The engine ran unlicensed until the licence settings were appended. | Engine features were limited. | Settings appended on 9 November 2026; the engine reports a valid licence on the server. | Customer administrator | Closed |
| R-06 | The api and frontend deploy script `/home/Meridian/deploy-fe-api.sh` is on the production host but not in the repository. | Its steps cannot be reviewed or rebuilt if the host is lost. | Add the script to the repository, or document its steps in [runbooks.md](../sustain/runbooks.md#13-deploy-api-and-frontend-only-and-restart-rules-during-an-extraction). | Engineering lead | Open |
| R-07 | Records sent to the Aletheia engine sidecar (DL-26) may not be covered by `scripts/backup.sh`. | Engine state could be lost with the host. | Confirm whether the engine's data needs a backup and add it to [backup-and-dr.md](../sustain/backup-and-dr.md) if so. | Engineering lead | Open |

## Assumptions

| ID | Assumption | Owner role | Status |
|---|---|---|---|
| A-01 | The release version is v0.0.633. This comes from the patch bump in `build-and-deploy.yml` on a push to main. A manual run with minor or major would give another number. | Release manager | To confirm |
| A-02 | The customer licences only material master, SuccessFactors and customer master. | Commercial lead | Closed, confirmed and applied on 9 November 2026 (D-03) |
| A-03 | Meridian reads from SAP with a read-only role. Write-back happens only after approval. | SAP Basis | Open |
| A-04 | This release adds no database migrations. The alembic head stays at 149. | Engineering lead | Closed |

## Issues

| ID | Issue | Owner role | Status |
|---|---|---|---|
| I-01 | Cosmetic: column alignment in the Fix grid is not yet right. | Engineering lead | Closed, fixed in v0.0.634 |
| I-02 | Cosmetic: the "Usual range" text on Monitors wraps. | Engineering lead | Closed, fixed in v0.0.634 |
| I-03 | DD03L learning for ECC and S/4HANA is not built. SuccessFactors workbooks learn columns (commit 8bd66187d). ECC and S/4HANA do not yet learn fields from the data dictionary. | Engineering lead | Closed, built in v0.0.634 (DD03L lookup on workbook upload) |
| I-04 | The engine image pin was undecided. | Product owner | Closed, the product owner chose cortex0 1.8.0 on 9 November 2026 |
| I-06 | The Foundation workbook ships its picklist sheet (`Picklists_Original`) with no rows, so Meridian cannot check picklist values for that workbook. The Employee workbook carries 453 picklist values, and those are checked. | SAP team | In progress. A picklist the workbook's sheet leaves empty is now checked against the active PickListValueV2 values read from the run's system at discovery. Only picklists the SuccessFactors dictionary names are read. Confirm on the next Foundation export; upload a picklist export from the new system for any picklist still unchecked |
| I-07 | Filling the customer's workbooks from the latest SuccessFactors run matched 135 of 544 Employee columns and 31 of 798 Foundation columns, because the run has no data for many columns. 39 Foundation and 3 Employee mandatory columns stay empty. The fill wrote a new workbook instead of the customer's own layout for both files. | Engineering lead | Open, extend the extraction to the missing fields and find why the layout export was not used |
| I-08 | The first clean SuccessFactors run has no NOMINEE_ID or POSITION_ID for succession candidates, because the Successor and NominationTarget entities were not extracted, and no EXTERNAL_CODE for corporate address defaults. Rules on those tables store fewer records than they count (SUC049, SUC050, EC674). | Engineering lead | In progress. The extraction already reads Successor and NominationTarget. On the tenant, Successor is refused (COE0020, no permission) and NominationTarget has no positionCode, so the table was built from User rows alone and every user counted as a candidate. Since this change the table is not extracted when no entity returns its key, and coverage names the cause. Still open: grant the API user the succession permission for Successor, find the entity that carries the position code, and add EXTERNAL_CODE for corporate address defaults (EC674) |
| I-09 | The first clean SuccessFactors run held its checks task for over an hour in the issue lifecycle resolve step for two rules over the failing-record cap, which can never resolve anything. | Engineering lead | Fixed in v0.0.638: the resolve step runs only for rules that listed every failing record |
| I-10 | Fix simulation, the duplicate-payment finder and the dependency check failed with an Arrow error when a lookup on a text column found no match (pandas 3 then guesses a number column). Rule audit of the warehouse and Ariba packs: EWTO120 named a field that does not exist (LTAP.VSQUA), EWTO003 listed reference types that are configured per warehouse in T308, and ARS026 said vendor numbers ignore punctuation. | Engineering lead | Fixed: lookups keep the text type, EWTO120 compares and names LTAP.NISTM, EWTO003 points to T308, ARS026 is best practice with corrected wording |
| I-12 | The material and customer master rule audit could not add rules on history and secondary tables (MBEWH, MARDH, MVER, MPOP, MAPR, KNVH, KNAT, KNVL, ADRCT, BUT051, BUT0CC, ADRP, TB002), because their dictionary entries are not in `sap/dictionaries/ecc6/tables`. Rules are not written against fields that the dictionary does not hold. | Engineering lead | Open, add the dictionary entries, then add the rules |
| I-13 | Auto-fix needs a rule `field`, and duplicate-cluster rules have no per-record rows, so the audit item on auto-fix for duplicate clusters is an engine change, not a rule change. | Engineering lead | Open |
| I-11 | `npm audit` reported 3 high and 7 moderate findings in `frontend` and 1 critical, 2 high and 4 moderate in `cloudflare/portal`, all in build or development tooling. | Engineering lead | Closed on 10 November 2026: patched in range with `npm audit fix`, plus `overrides` for `minimatch` (frontend) and `glob` (portal). Both report 0. `cloudflare/licence-worker` is handled separately (debt row D-18) |
| I-14 | The rule proof suite found that 23 SuccessFactors national ID rules raised an error on birth dates outside the range Python supports, which would stop the checks task on such a record. | Engineering lead | Fixed in v0.0.639: the rules build the date digits from the year, month and day |
| I-05 | The CI result for PR #639 could not be read when this log was written. | Release manager | To confirm |
| I-15 | Extractions of the warehouse table LAGP end with `complete=False` (partial). The root cause is to confirm. See [troubleshooting.md](../sustain/troubleshooting.md#an-extraction-ends-with-completefalse-partial-run). | Engineering lead | Open |
| I-16 | The Aletheia engine image version running on production (I-04 chose 1.8.0) is to confirm against the host. | Customer administrator | Open |

## Dependencies

| ID | Dependency | Waiting on | Owner role | Status |
|---|---|---|---|---|
| D-01 | The engine licence settings had to be appended to `docker/.env` on the server by a person with sudo. Values are never put in the repository. | Customer administrator with sudo | Customer administrator | Closed, done on 9 November 2026 |
| D-02 | The embedded-engine grant had to be signed off by the licensor. | Licensor | Commercial lead | Closed, merged in the licensor's repository on 9 November 2026 (PR #26, commit 055482db) |
| D-03 | Licence narrowing to the three licensed modules. | Customer | Commercial lead | Closed, applied on the licence server on 9 November 2026. The tenant keeps 12 modules: material_master; sd_customer_master and business_partner (in S/4HANA a customer is a business partner); and the ten SuccessFactors modules employee_central, compensation, benefits, payroll_integration, performance_goals, succession_planning, recruiting_onboarding, learning_management and time_attendance. Menu items are unchanged. |
| D-04 | Real import templates from the new system are needed for R-01. | Customer SAP team | Programme lead | Waiting |
| D-05 | Support team acceptance of the hand-over pack in [docs/sustain/README.md](../sustain/README.md). | Support team | Project manager | Open |

# Export and import inventory

This is the inventory that section 9.3 of `enterprise-elevation.md` asks for. It lists every export and import affordance under `frontend/ui/screens`, the client call behind it, the formats it offers and what the user gets back. Every export goes through the kit `ExportMenu`, which states the format, the scope (with a row count where the screen knows it) and shows progress while the file is prepared. Every import goes through the kit `ImportDialog` or `ImportSheet`, which validates the file before anything is written, shows a review step, lists every rejected row with its reason and blocks the write when no row is ready.

Recorded on 2026-12-01 against branch `feat/frontend-20m`.

## Exports

| Screen | Affordance | Client call | Formats | Result |
|---|---|---|---|---|
| `mdm/Match` | Download pack | `downloadConsolidationPack` | xlsx, csv | Consolidation pack for the domain |
| `mdm/catalogue/ProcessesScreen` | Export | `exportSignavio`, `exportBpmn` | Signavio, BPMN 2.0 | All processes, or the selected one |
| `mdm/catalogue/IssuesScreen` | Export | `exportIssues` | csv, xlsx | Issues that match the filters |
| `home/Objects` | Export (list) | `downloadWorkbook` per object | xlsx | One cleaning workbook per object, capped at the shown maximum |
| `home/Objects` | Export (selected object) | `downloadWorkbook` | xlsx | Cleaning workbook for one object |
| `object/ObjectScreen` | Download workbook | `download` from `useObjectData` | xlsx | Cleaning workbook for the object in the run |
| `admin/Reports` | Download | `downloadReportFile` | as built | A built report file |
| `admin/ops/System` | Diagnostics bundle | `downloadDiagnostics` | bundle | Health, versions and recent errors |
| `admin/ops/SubjectRequests` | Subject data | `downloadSubjectExport` | json | Everything held about one person, marked personal data |
| `admin/ops/Audit` | Export | `exportAudit` | csv, xlsx | Audit log for the filters, marked personal data |
| `requests/RequestScreen` | Request file | `exportRequest` | file | The request with its history |
| `load/Pair` | Export differences | compare export | xlsx, csv | Differences between source and target |
| `load/Templates` | Download a blank template | `downloadBlankTemplate` | xlsx | Blank migration template |
| `load/Templates` | Download | `downloadTemplateFile`, `exportTemplate` | kept file, filled xlsx | The uploaded template or the filled one |
| `load/MigrationRun` | Export findings | `exportMigrationFindings` | xlsx | Findings for the migration run |
| `load/MigrationRun` | Export reconciliation | `exportReconciliation` | xlsx | Reconciliation once the run is done |
| `load/MigrationRun` | Download load files | `exportLoadFiles` | xlsx, csv | Load files for the target |
| `load/MigrationRun` | Download dry-run report | `exportDryRunReport` | xlsx, pdf | Dry-run report |
| `load/GoLive` | Download certificate | `downloadCertificate` | pdf | Go-live certificate for one version |
| `load/LoadBoard` | Export reconciliation | reconciliation export | xlsx | Reconciliation for the pair |
| `load/Wave` | Export report | `downloadWaveReport` | xlsx, pdf | Wave report |
| `load/move/MoveLoad` | Download cleansing log | `downloadCleansingLog` | csv | Every cleansed value in the move |
| `load/move/MoveLoad` | Download errors | `downloadErrors` | csv | Records the target rejected |
| `work/CleanBoard` | Download workbook | `download` | xlsx | Cleaning workbook for the head run |
| `work/CleaningQueue` | Export by status | `exportCleaning` | per `EXPORT_FORMATS` | Cleaning items with one status |
| `work/Exceptions` | Export sign-offs | `exportExceptions` | xlsx | Signed-off exceptions |
| `work/fix/FixScreen` | Export workbook | `exportFixSheet` | xlsx | Fix sheet for the current filters |
| `rules/Rules` | Export rules | `exportRulesBulk` | yaml, xlsx | Every rule |
| `rules/RuleBoard` | Add to workbook | `downloadFixSheet` | xlsx | Fix sheet for one rule in one run |
| `runs/sheets` | Open file | `openExtractTargetFile` | xlsx | Filled target file for one module |
| `runs/RunsBoard` | Export run | run export | xlsx | The head run |
| `runs/Run` | Export profile | profile export | xlsx, csv | Run profile |
| `runs/Run` | Download reconciliation | `downloadReconciliation` | xlsx | Top ten reconciliation gaps |
| `runs/Runs` | Export runs | runs export | xlsx, csv | The run list |

## Imports

| Screen | Affordance | Validation | Write | Result |
|---|---|---|---|---|
| `admin/access/Users` | Import users | `previewUserImport` on the file text; seat check blocks the write | `importUsers` | "{ok} people imported, {bad} skipped." |
| `load/Templates` | Upload a template | file type | `uploadTemplate` | Template kept |
| `work/CleanBoard` | Upload the cleaned file | server pre-check of the workbook | cleaned-file upload, then re-score | New score for the run |
| `work/fix/FixScreen` | Import workbook | server pre-check | fix-sheet import | Fixes applied, with counts |
| `rules/Rules` | Import rules | server dry run | rules import | Rules added and changed |
| `runs/sheets` | Upload the cleaned file | server pre-check | cleaned-file upload to the target | Upload recorded on the run |
| `systems/ReferenceTab` | Upload a reference list | file type | `uploadReference` | Reference list loaded |
| `systems/PilotTab` | Upload known issues | file type | known-issues upload | Known issues loaded |

## Exempt, with the reason

| Place | Why it keeps its own control |
|---|---|
| `load/RunExtras` | A file drop that only checks a file and writes nothing. |
| `admin/ops/ThemeEditor` | Uploads a logo image, not data. |
| `work/fix/LoadFileDialog` | Pre-checks a load file and offers its own result download; it is a check, not an import. |
| `admin/Reports` export centre | Queues an asynchronous export; the file appears under Built files, which uses `ExportMenu`. |
| `work/BatchSend` | "Export again" re-sends a batch to the target; it is not a file export. |
| `admin/AdminBoard` | Licence upload, a signed licence file rather than data. |

## Steppers

The six screens named in Batch 4 carry their stepper in the page header, except `load/LoadBoard`. That screen is a section of `load/Load`, whose header stepper slot already holds the Load journey. The per-pair "Load order" stepper stays inside the "Load plan" card, because it lists objects in load order rather than the steps of the journey.

## Backend gaps

- No export endpoint writes an "About this export" sheet, so no test can assert that sheet yet. The frontend tests assert the file name and the saved message.
- No endpoint estimates the size of an export before it is made. `ExportMenu` accepts a `size` and shows it, but no screen passes one.
- Notifications have no type field, so the Mentions and Jobs tabs cannot separate export jobs from other notices.
- Imports do not return a result record with a checksum and counts that run history could show.
- User import has no file endpoint; it takes CSV text, which the frontend reads from the chosen file.

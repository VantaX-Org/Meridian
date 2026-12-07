# System overview for newcomers

This page explains what Meridian is and does, in plain terms, for a support team that has never worked on the project. Read it before [service-overview.md](service-overview.md), which describes the running components.

## What Meridian does

Meridian measures and improves the quality of SAP master data before and after a migration to S/4HANA or SuccessFactors. It runs as one cycle per data object (for example material master or customer master):

1. **Extract.** The worker reads the object's tables from the source system: SAP ECC over RFC, or SuccessFactors over its API. Each extraction is stored as a version.
2. **Score.** The worker runs the object's rules against the extracted data and computes a data quality score (DQS) from 0 to 100.
3. **Clean.** Stewards work through the findings. They fix values in Meridian, or download an Excel workbook, fix it, and upload it again.
4. **Re-score.** Each upload or fix produces a new score, so progress is visible run after run.
5. **Load or migrate.** When an object passes its gate, Meridian produces the load files for the target system (S/4HANA or SuccessFactors) and tracks the load.
6. **Monitor.** After cleansing, scheduled extractions keep scoring the data so that quality does not drift back.

## How the score works

The score is computed in `api/services/scoring.py`.

- **Six dimensions.** Each rule belongs to one dimension. The default weights are: completeness 25%, accuracy 25%, consistency 20%, timeliness 10%, uniqueness 10% and validity 10%. Rules of type "lifecycle" and "freshness" count under timeliness.
- **Severity.** Each rule has a severity: critical, high, medium or low. A failed critical rule weighs more than a failed low rule.
- **Bands.** By default a score of 90 or more is the target, 75 or more is a warning, and below 60 is critical. A tenant administrator can change these in Setup, Scoring (`/setup/scoring`).
- **Readiness.** An object is "go" when its score is at or above the target and no critical rule fails beyond its tolerance. It is "conditional" when the score is at or above the warning level. Otherwise it is "no-go".
- **The 70 and 85 gates.** A critical rule that fails beyond its tolerance caps the score. The tolerance is 0.1% of rows or 25 rows by default. One such rule caps the score at 85. Two or more cap it at 70. The screen shows both the raw score and the capped score. The score ruler on every object screen marks the 70 and 85 lines for this reason.
- **Wave gates.** A migration wave passes only when every object in it is at or above the wave's minimum score, has no critical rule beyond tolerance, and meets its data contracts (`api/services/wave_gate.py`). An object that has no measured score fails the gate.

## Licensed objects

The customer licence holds 12 modules (decision DL-15 in [docs/project/decision-log.md](../project/decision-log.md)):

- Material master
- Customer master, with business partner (in S/4HANA a customer is a business partner)
- Ten SuccessFactors modules. The module ids in the code include `employee_central`, `compensation`, `benefits`, `payroll_integration`, `performance_goals`, `succession_planning`, `recruiting_onboarding`, `learning_management` and `time_attendance` (`api/routes/sync_trigger.py`). The tenth licensed SuccessFactors module id is to confirm against the licence file.

The code base contains many more modules (finance, warehouse, Concur, Ariba and others). They exist in the product but are not licensed to this customer. A user sees only the licensed modules and, within them, only the objects assigned to that user (see "Users and roles").

## Users and roles

Roles are defined in [docs/roles-and-features.md](../roles-and-features.md). In short:

| Role | Code name | What the role does |
|---|---|---|
| Platform administrator | `platform_admin` (legacy `admin`) | Manages users, systems, licence, settings and every object |
| Programme lead | `programme_lead` (legacy `manager`) | Plans waves, follows progress, approves at programme level |
| Data steward | `data_steward` (legacy `steward`) | Works the findings and cleans data for assigned objects. Has a steward, enhancer and capturer hierarchy |
| Data owner | `data_owner` (legacy `approver`) | Approves fixes and decisions for an object |
| SAP Basis | `sap_basis` | Manages SAP connections and extraction health |
| Process analyst | `process_analyst` | Works on process discovery |
| Auditor, viewer | `auditor`, `viewer` | Read-only access |
| Analyst | `analyst` (legacy `ai_reviewer`) | Reviews findings and Aletheia suggestions |

Since 4 December 2026 a steward or analyst sees only the objects assigned to them (pull request #826). SuccessFactors and HCM objects hold personal data and are restricted in the same way. When a user says "I cannot see an object", check the assignment first.

## Aletheia

Aletheia is the vendor's analysis engine. It runs as the `aletheia` sidecar container on the same host. It explains findings, suggests fixes with evidence, and answers questions in the object-scoped chat. Since 5 December 2026 the worker writes object records to a volume the engine reads (see [architecture.md](architecture.md)). No data goes to an external language model.

## Glossary

| Term | Meaning |
|---|---|
| Object | A master-data object, such as material master or an SF module. The unit of scoring, cleaning and loading |
| Module | The code name for an object or area, such as `material_master` |
| Extraction (version) | One read of an object's tables from the source system. Each extraction is stored as a numbered version |
| Run | One scoring of a version against the rules |
| Rule | One data quality check. It has a dimension, a severity and a population (the rows it applies to) |
| Finding | A rule that failed, with its failing rows |
| DQS | Data quality score, 0 to 100 |
| Raw score, composite score | The score before and after the critical cap |
| Gate | A score threshold an object must pass. See "The 70 and 85 gates" and "Wave gates" |
| Wave | A group of objects that migrate together |
| Clean cycle | Pull data, fix in Excel or on screen, upload, get a new score, repeat |
| Steward | The person who cleans an object's data |
| Partial | An extraction where at least one table did not complete (`complete=False`). See [troubleshooting.md](troubleshooting.md) |
| RFC | Remote Function Call, SAP's protocol used to read ECC tables |
| SF | SAP SuccessFactors |
| Tenant | One customer organisation inside Meridian. Data is separated per tenant by row-level security |
| Aletheia | The vendor's analysis engine, running as a sidecar |
| Release | A tagged version `vX.Y.Z` with six container images and release notes in [docs/releases/](../releases/README.md) |

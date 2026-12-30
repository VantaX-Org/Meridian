# Per-system source overrides

A system's corrections no longer live in this folder. They are stored per tenant and system in
the database (`system_overrides`, migration 240) and edited in the system screen (Connection,
Extract corrections), where every change is audited with who changed what. This folder holds no
YAML; a deployment that still has `<system_type>.yaml` here gets a warning that it is not read,
and its entries should be typed into the editor.

A system can set:

| correction | example | effect |
|---|---|---|
| source | `GOALPLAN.GOAL_ID` to `Goal_<planId>.id` | the canonical field is read from this entity and property |
| set alias | `JobRequisition` to the tenant's set name | every source on that set reads the tenant's set |
| excluded set | a set that should never be requested | not counted, not read, reported as `excluded` |
| locale | `de_DE` | picklist labels in this locale (else the tenant's default language) |
| page size | `500` | SF `customPageSize` (1 to 1000) |

Precedence, most specific first:

1. the system's own source override (database);
2. the built-in defaults in `api/services/source_overrides.py`: SuccessFactors spellings that
   hold for every tenant, never one system's;
3. the canonical `source` in `sap/dictionaries/canonical/<system_type>.yaml`;

then the system's alias for the entity set.

## Why not the canonical file

The canonical dictionaries describe the *standard* API surface. A tenant's differs: entity
sets can be suffixed per tenant (`Goal_<planId>`), properties are spelled differently
(`workscheduleCode` vs `workScheduleCode`), and some are not readable by the API user at all.
When a canonical source does not resolve, `_extract_successfactors` records the field as
unavailable and the rule reading it is **silently not evaluated**: it shows up as low
coverage, not as an error. Editing the canonical file for one customer applies that customer's
quirks to every other customer.

## Finding a tenant's differences

The system screen marks each correction "found on this system" against the system's cached
`$metadata`. To list what the canonical map does not resolve on a tenant:

```bash
python -m scripts.successfactors_parity --metadata sf_metadata.xml
```

## What the built-in defaults cover

| canonical field | override | why |
|---|---|---|
| `GOALPLAN.*` (13 fields) | `Goal_*.*` | `Goal` is not an entity set; goals are served from one set per goal plan |
| `EMPEMPLOYMENT.WORK_SCHEDULE`, `EMPJOBHIST.WORK_SCHEDULE` | `EmpJob.workscheduleCode` | the property is spelled in lower case |
| `SUCCESSIONCANDIDATE.NOMINEE_ID` | `Successor.nomineeUserId` | `Successor` has no plain `userId` |
| `SUCCESSIONCANDIDATE.EMERGENCY_SUCCESSOR_FLAG` | `Successor.isEmergencyCover` | the entity's only emergency-cover flag |
| `SUCCESSIONCANDIDATE.TALENT_POOL_ID` | `TalentPool.code` | `TalentPool` exposes `code` as its identifier |
| `PMREVIEWRESULT.FORM_TEMPLATE_ID` | `FormHeader.formTemplateId` | SF's spelling |
| `JOBAPPLICATION.RATING` | `JobApplication.rating` | there is no `averageRating` |

`tests/test_source_overrides.py` asserts every built-in key names a field the canonical
dictionary declares, and that no per-system YAML ships here.

# NXT family contract, version 1

NXT Jidoku (the SAP implementation lifecycle) and NXT Meridian (data quality, cleansing and migration) are separate products. Each one runs on its own. When a project uses both, the family link joins them. The link is off by default in both products: set `NXT_FAMILY_ENABLED=1` (or `true`, `yes`). While it is off, every family route answers 404, as if the link did not exist.

## What flows

1. **Target package, Jidoku to Meridian.** Jidoku reads the target system's `$metadata` (its SchemaTwin) and sends, per object, the target fields with their type, mandatory flag and picklist. Meridian adds each field as an unmapped field mapping for the named module. A mapping that already exists is kept as it is; the link never overwrites a consultant's mapping.
2. **DQ result, Meridian to Jidoku.** For one Meridian module, Meridian returns the latest finished run: its score, whether the object is load ready, and the critical and high findings that block the load. Jidoku writes it on the engagement ledger as a `MERIDIAN_DQ` entry, inside the hash chain, so the load gate and the auditor see the same verdict.

## Shapes

Target package:

```json
{"contract_version": "1", "engagement_id": "E1", "product": "SF",
 "objects": [{"entity": "PerPerson", "module": "employee_central",
              "fields": [{"name": "personIdExternal", "label": null, "type": "string",
                          "required": true, "picklist": null}]}],
 "source": {"from": "NXT Jidoku"}}
```

DQ result:

```json
{"contract_version": "1", "engagement_id": "E1", "object": "employee_central",
 "run_id": "uuid", "run_at": "2026-12-07T10:00:00+00:00", "source_dqs": 82.4,
 "load_ready": false,
 "blocking_issues": [{"check_id": "EC_001", "severity": "critical", "affected_count": 12}]}
```

An object is load ready when its latest finished run has no critical or high finding with affected records. Each side refuses a `contract_version` it does not speak, with HTTP 422.

## Routes

Meridian (needs the normal Meridian sign-in and permissions):

- `POST /api/v1/family/jidoku/target-package`, which needs `manage_field_mappings`. It returns `{"added", "kept"}` and writes the audit entry `family.target_package`.
- `GET /api/v1/family/jidoku/dq-result/{module}?engagement_id=E1`, which needs `view`. It returns 404 when the module has no finished run.

Jidoku:

- `POST /engagements/{eid}/family/target-package` with `{product, metadata, modules, push}`. It builds the package and returns it. With `push: true` and `NXT_FAMILY_MERIDIAN_URL` set, it also posts the package to Meridian.
- `POST /engagements/{eid}/family/meridian-result` takes a DQ result that someone carried over by hand.
- `POST /engagements/{eid}/family/meridian-result/{module}/pull` fetches the DQ result from Meridian itself. It needs `NXT_FAMILY_MERIDIAN_URL`.
- `GET /engagements/{eid}/family/load-ready/{object}` gives the latest verdict. It is `null` when Meridian never reported, which is the standalone case.

## Design requirements and design questions

The two products talk about design as well as data. Both sides only derive. Neither invents a value.

Jidoku sends design requirements: one entry per object, and per field `mandatory`, `allowed_values`, `mappings` and `basis`. Every fact comes from one of three sources: the target `$metadata`, picklist values read from the target system, or a resolved design decision. A field with nothing to require is left out.

```json
{"contract_version": "1", "engagement_id": "E1", "source": {"from": "NXT Jidoku"},
 "objects": [{"entity": "PerPersonal", "module": "employee_central",
   "fields": {"maritalStatus": {"mandatory": false, "allowed_values": ["M", "S", "W"],
     "mappings": {"Mar": "M"},
     "basis": ["picklist ecMaritalStatus values read from the target system",
               "value W added: MQ:employee_central:maritalStatus:W resolved by client.hr (evidence none)"]}}}]}
```

Meridian stores these requirements as a draft data contract named `NXT Jidoku {engagement} {module}`. The producer is NXT Jidoku and the consumer is NXT Meridian. Meridian never activates the contract itself; a person activates it. Meridian then checks the contract against the golden records. A mapped field is read through its source field, and a mapping key counts as allowed.

Every value that breaks the contract becomes a design question. Each object returns the 50 most frequent values per field, with the questions on the most records first. Each question carries a recommendation, the method that produced it, a confidence between 0 and 1, and its basis. The strongest evidence wins:

1. `map:V->T` when V equals an allowed value once case, spaces and punctuation are ignored (confidence 0.95).
2. `map:V->T` when an earlier contract of the same engagement already maps V to T (0.9).
3. `add:V` when the value is on at least 5% of the records (0.6 plus the share, at most 0.95).
4. `map:V->T` when V is a unique prefix or abbreviation of an allowed value, at least two characters long (0.75), or failing that, when an allowed value is close enough (difflib, cutoff 0.6; 0.8 times the ratio).
5. Otherwise, `clean:V` at source (0.6).

An empty mandatory field gets the options `clean:fill at source` and `design:make optional in target`. The recommendation is `design:make optional in target` when the field is empty on at least half the records (0.7), and `clean:fill at source` otherwise (0.8).

```json
{"contract_version": "1", "engagement_id": "E1", "object": "employee_central", "owner": "client",
 "source": {"from": "NXT Meridian"},
 "questions": [{"field": "maritalStatus", "value": "W", "records": 40, "share": 0.08,
   "options": ["add:W", "clean:W"], "recommendation": "add:W",
   "basis": ["'W' is on 40 of 500 records (8%); a real value in use"]}]}
```

Jidoku raises each question as a DESIGN decision point named `MQ:{object}:{field}:{value}`. Raising is idempotent, and Jidoku never resolves a decision point on its own. While any of these decision points is open, `load-ready` returns `false`. Once a decision point is resolved, the next set of design requirements carries the decision: `add` puts the value into `allowed_values`, and `map` puts it into `mappings`.

## Extraction and cleaning through Meridian

Jidoku can ask Meridian to extract and clean the data it needs. Meridian runs its normal extraction, either full or delta, for the modules in the last target package. It returns a job id. When the job completes, Jidoku pulls the DQ result for each module and stores it in its ledger. Cleaned records stay in Meridian. The job only gives a pointer to Meridian's approved cleaning export.

## Design routes

Meridian:

- `POST /api/v1/family/jidoku/design-requirements`, which needs `manage_rules`. It writes or updates the draft contract; an update bumps the contract version. It returns, per object, the contract id, the golden record count and the conflict counts. It writes the audit entry `family.design_requirements`.
- `GET /api/v1/family/jidoku/design-questions/{module}?engagement_id=E1`, which needs `view`.
- `GET /api/v1/family/jidoku/design-decisions/{module}?engagement_id=E1`, which needs `view`. It asks Jidoku. It returns 409 without `NXT_FAMILY_JIDOKU_URL`, and 502 when Jidoku does not answer.
- `POST /api/v1/family/jidoku/extract` with `{engagement_id, system_id, modules, delta}`, which needs `trigger_sync`. It writes the audit entry `family.extract`.
- `GET /api/v1/family/jidoku/job/{job_id}`, which needs `view`. It returns status, stage, percent, error and `cleaned_export`.

Jidoku:

- `POST /engagements/{eid}/family/design-requirements` with `{metadata, modules, picklists, push}`.
- `POST /engagements/{eid}/family/design-questions` takes questions that someone carried over by hand. It returns `{raised, open}`.
- `POST /engagements/{eid}/family/design-questions/{module}/pull` fetches the questions from Meridian.
- `GET /engagements/{eid}/family/design-decisions?object=employee_central` lists every MQ decision point for the object, open and resolved.
- `POST /engagements/{eid}/family/meridian-extract` with `{system_id, modules, delta}`. It returns 422 when there are no modules and no target package.
- `GET /engagements/{eid}/family/meridian-job/{job_id}` reads the job. When the job has completed, it pulls the DQ results once.

Without the other side's URL, the routes that call across return 409.

## Modes

- **Standalone.** The flag is off. Neither product knows about the other.
- **Loose.** The flag is on and no URL is set. A person moves the two JSON documents between the products, for example across an air gap.
- **Tight.** The flag is on and Jidoku has `NXT_FAMILY_MERIDIAN_URL`, plus `NXT_FAMILY_MERIDIAN_TOKEN` when Meridian needs a bearer token. Jidoku pushes and pulls by itself. For Meridian to ask Jidoku about design decisions, Meridian also needs `NXT_FAMILY_JIDOKU_URL`, plus `NXT_FAMILY_JIDOKU_TOKEN` when Jidoku needs a bearer token.

No record data crosses the link. Field metadata and design requirements go one way. Scores, finding counts, design questions with value counts, and job status go the other.

Raise the version only for a breaking change. Both repositories keep an identical copy of this file.

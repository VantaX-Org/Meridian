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

## Modes

- **Standalone.** The flag is off. Neither product knows about the other.
- **Loose.** The flag is on and no URL is set. A person moves the two JSON documents between the products, for example across an air gap.
- **Tight.** The flag is on and Jidoku has `NXT_FAMILY_MERIDIAN_URL`, plus `NXT_FAMILY_MERIDIAN_TOKEN` when Meridian needs a bearer token. Jidoku pushes and pulls by itself.

No record data crosses the link. Only field metadata goes one way, and scores and finding counts go the other.

Raise the version only for a breaking change. Both repositories keep an identical copy of this file.

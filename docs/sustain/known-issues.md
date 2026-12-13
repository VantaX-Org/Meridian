# Known issues

This list helps the support team recognise known defects, limits and debt so they are not logged as new incidents. Each item names the owner role and the proposed handling. Handling is proposed, to agree, until the item is accepted at hand-over (see exit criterion 7 in [README.md](README.md)).

The sources are the [RAID log](../project/raid-log.md), the release notes in [docs/releases/](../releases/README.md), the debt register in [docs/diligence/roadmap-and-debt.md](../diligence/roadmap-and-debt.md) and [docs/PRODUCTION_READINESS.md](../PRODUCTION_READINESS.md). Those documents stay the record. When an item there changes, update this list.

## Open items for the current release

| Item | What the support team will see | Owner role | Proposed handling |
|---|---|---|---|
| Two SuccessFactors mandatory columns stay unmatched on the Pay Component sheet | That sheet mixes recurring and non-recurring pay rows, so two mandatory columns have no single source field. The Migration screen lists them, and also reports any column the source system does not return, using the last run's coverage (RAID R-02). | Meridian administrator with the SAP team | Fill the two columns by hand before the load. Review the reported columns before each migration load. |
| Foundation workbook has an empty picklist sheet | The customer's Foundation workbook ships `Picklists_Original` with no rows. A picklist the sheet leaves empty is now checked against the active values read from the run's system (PickListValueV2), for the picklists the SuccessFactors dictionary names (RAID I-06). | Meridian administrator with the SAP team | For a picklist still reported as unchecked, upload a picklist export from the new system with the workbook. |
| Succession candidates are not extracted | The SuccessFactors run reports SUCCESSIONCANDIDATE as failed with "no entity returned the key field(s)" when the API user may not read the Successor entity. Before this change the table held one row per user (RAID I-08). | Meridian administrator with the SAP team | Grant the API user the succession permission for Successor, then run again. |
| Binary, macro and OpenDocument workbooks come back as .xlsx | A user uploads a `.xls`, `.xlsb`, `.xlsm` or `.ods` workbook and receives a `.xlsx` file. This is by design: no writer for those formats is installed (`api/services/migration/workbook_formats.py`). Macros in an `.xlsm` upload are not in the returned file. | Meridian administrator | Accepted limit. L1 answers from this entry. |
| Load-tool validation is not proven | A migration file can pass Meridian and fail in the target load tool. The workbook tests use repository fixtures (RAID R-01). | Customer test lead | Run section 4 of the acceptance test with a real import template. |

## Debt register items that affect support

Only open or partly fixed items that a support team can meet are listed. Read the full row in [roadmap-and-debt.md](../diligence/roadmap-and-debt.md) before acting.

| ID | Status in the register | Effect on support | Owner role | Proposed handling |
|---|---|---|---|---|
| D-22 | Partly fixed | A rollback restores images, not the database schema. Down-migrations exist and are tested from head to base and back, on an empty database only. Some downgrades delete rows the newer release added, and the downgrade below revision 030 refuses while cloud connections exist (see [runbook 3](runbooks.md#3-update-with-updatesh-and-roll-back)). | Vendor engineering | Always keep the pre-update dump that `update.sh` names. See [change-and-release-management.md](change-and-release-management.md). |
| D-24 | Open | Analysis throughput is measured on a synthetic run only. A large real analysis may take longer than expected. | Vendor engineering | Record the duration of the first real large analysis and send it to vendor engineering. |
| D-27 | Partly fixed | Data-subject requests (Administration, Data subject requests) do not cover every place a personal value can sit. | Vendor engineering, with the customer privacy officer | For a subject request, check the uncovered stores in [data-subject-coverage.md](data-subject-coverage.md) (raw uploads, reports, archives, export packages, workflow events, free text that does not hold the full key, backups and SAP) and handle those by hand. |
| D-28 | Half closed | A frontend test can fail under CPU load. This affects CI only. | Vendor engineering | No support action. |
| D-32 | Partly fixed | Dependabot was removed on 9 November 2026. Action pins, Dockerfile and compose digests need a manual refresh. `docker/docker-compose.updater.yml` uses `meridian-updater:latest`. | Vendor engineering | Refresh pins on a schedule. See [access-and-security-operations.md](access-and-security-operations.md). |
| DR-1 | Open | The demo and end-to-end tests run on frontend fixtures. The tour videos show demo data only. | Vendor engineering | Train on the customer deployment, not only on the videos. |
| DR-2 | Open | Live write-back to on-premise SAP sends nothing: `BAPI_FIELDS` is empty and live write-back is off by default. Corrections reach SAP by export. | Vendor engineering | Accepted limit. L1 answers "why did my fix not reach SAP" from this entry and the administrator training, Module 7. |
| DR-5 | Open | Most commits are by one principal engineer. This is a key-person risk for L3. | Vendor delivery lead | Covered by the contractual items in the register. Not a support action. |
| PC-1 | Open | On-premise extraction depends on `RFC_READ_TABLE`. It needs `S_RFC` on `SDTX` and table-read rights (`S_TABU_NAM` or broad `S_TABU_DIS`), and returns rows in a 512-byte work area. Many Basis teams refuse it in production. | Basis team | Use the role template in [docs/sap/authorisation-role-template.md](../sap/authorisation-role-template.md). Route authorisation errors to the Basis team. |

Items the register marks fixed are not repeated here, including D-01 (Python source in the API image), D-35 (background catalogue rebuild), PC-3 (money-at-risk shown as an estimate) and PC-7 (SheetJS now vendored, so `npm ci` needs no external host). Money amounts stay estimates from the tenant's cost model; L1 should say so if asked.

## Security and readiness gaps

| Item | Source | Owner role | Proposed handling |
|---|---|---|---|
| No full web application firewall (OWASP rule set) in front of nginx. nginx ships default edge rules; see [access-and-security-operations.md](access-and-security-operations.md#edge-protection) | [docs/PRODUCTION_READINESS.md](../PRODUCTION_READINESS.md) | Customer infrastructure or hosting team | Decide whether the customer network provides one: To confirm (owner: customer security team). |
| No SBOM attached to release tags | PRODUCTION_READINESS.md | Vendor engineering | Fixed. `build-and-deploy.yml` now builds a CycloneDX SBOM for each image and attaches it to the GitHub release. |
| `npm audit` findings | PRODUCTION_READINESS.md, debt rows D-17 and D-18 | Vendor engineering | Closed on 10 November 2026 for `frontend`, `cloudflare/portal`, `cloudflare/install-worker` and `cloudflare/llm-proxy`: `npm audit` reports 0 in each. `cloudflare/licence-worker` is handled in its own change (D-18). No customer action. |
| The eight go-live gates in PRODUCTION_READINESS.md were unchecked as of 24 April 2026 | PRODUCTION_READINESS.md | Vendor delivery lead | Current state: To confirm (owner: vendor delivery lead). Use the [cutover and go-live plan](../project/cutover-and-go-live-plan.md) for this deployment. |
| Legacy licence signatures are now off by default (`MERIDIAN_LICENCE_ALLOW_LEGACY_SIGNATURES=false`) | `api/config.py`, debt row DR-3 | Vendor engineering | An installation that still holds a legacy licence is refused with `legacy_signature_rejected`, and the API logs the opt-in step at startup. Set the variable to `true` until Meridian HQ issues an Ed25519-signed licence. |
| 202 frontend-called API routes and 63 others still have no response model, and file or stream exports are not counted | `scripts/route_schema_audit.py`, `tests/test_route_schema_ratchet.py` | Vendor engineering | Type more routes and lower `FRONTEND_UNTYPED_MAX` each time. Models for the contracts, governance and field mapping routes were checked against the handler code only, because their tests need Postgres. |

## Fixed in v0.0.634

- ECC and S/4HANA target workbooks now learn columns from the SAP data dictionary (DD03L). A column held by one table is added to the next extraction. A column held by several tables is listed on the Migration screen with those tables, and the user names the table in the header as TABLE-FIELD. A column held by none is reported as not in the system (RAID I-03). Limit: lookups are cached in the API process, so a field added in SE11 is seen after the next restart or update.
- The Fix grid "Object and run" column lines up, and the Monitors "Usual range" text no longer wraps (RAID I-01, I-02).

## Documentation errors (fixed in v0.0.634)

Release v0.0.634 fixed the faults this section used to list:

- [docs/troubleshooting.md](../troubleshooting.md) now uses the customer compose file, the `ollama` service from its overlay (`OLLAMA_BASE_URL=http://ollama:11434`), the `meridian` database user and name, the `MERIDIAN_LICENCE_*` settings, and the health check through nginx at `http://127.0.0.1/health`.
- `scripts/healthcheck.sh` checks nginx at `http://127.0.0.1/health`. `MERIDIAN_HEALTH_URL` overrides the address.
- Each alert in `docker/monitoring/prometheus/alerts.yml` has a `runbook_url` annotation that points to the alert table in [monitoring-and-alerting.md](monitoring-and-alerting.md).
- `scripts/manage_users.py` uses the deployment's `MERIDIAN_TENANT_ID`, the same setting the API reads. Without it, the single-tenant default applies, as in the API.

## How to add an item

1. Check the RAID log and the debt register first. If the item is there, link to it.
2. Add a row with the symptom as a user or operator sees it, the owner role and the handling.
3. Never add customer names, host names, addresses, personal names or secrets.

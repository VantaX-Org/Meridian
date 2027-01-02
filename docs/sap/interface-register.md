# SAP interface register, clean-core policy and call ledger

Author: NXT Jidoku

This note describes how Meridian knows which SAP interfaces it calls, what SAP says about each one, how a system can
be limited to the interfaces SAP releases, and where each run's SAP calls are recorded.

## The register

`sap/interfaces.yaml` lists every SAP interface the code calls: remote function modules and BAPIs over RFC, and the
HTTP paths of the cloud connectors (SuccessFactors, S/4HANA Cloud and on-premise Gateway, Concur, Ariba, Fieldglass,
BTP). Each entry names the systems that use it, whether it reads, writes or only reads metadata, its state, the files
that call it, and a public source. An entry without a source that could be checked is marked `unverified: true`.

`sap/interface_register.py` loads and checks the register. It refuses to load when an entry has neither a source nor
the unverified mark, when a typed state disagrees with the state computed from SAP's files, or when a CDS view named
as the backing of an OData entry is not released.

`tests/sap/test_interface_register.py` scans the connector layer, the services, the routes and the workers for
quoted function module names, the names passed to every RFC call site and SAP REST paths. The test fails when one of
them is not in the register, so a new unreleased interface cannot be added without an entry.

## SAP's release states

The state of an ABAP object is not typed by hand. It is computed from three files that SAP publishes in the public
repository SAP/abap-atc-cr-cv-s4hc under the Apache License 2.0: `objectReleaseInfo_PCELatest.json` (S/4HANA Cloud
Private Edition and on-premise), `objectReleaseInfoLatest.json` (public cloud) and `objectClassifications_SAP.json`
(classic APIs). The repository contains only the objects Meridian uses, with SAP's values unchanged, in
`sap/dictionaries/sap_release_state/release_state.json`. That file records the commit it was taken from and the
SHA-256 of each source file. SAP's licence text is next to it, and the attribution is in `THIRD_PARTY_NOTICES.md`.

The effective state follows one rule. An object released in the private-cloud file is `released`. Otherwise the
classic API classification applies (`classicAPI` or `noAPI`). Otherwise the private-cloud state applies
(for example `notToBeReleased` for most ECC tables). An object in none of the files is `not-listed`. Successors
come from the private-cloud file, or from the classification file when the first names none.

Refresh the extract with `python3 scripts/refresh_release_state.py` (it downloads the three files at the repository's
current head), or `--from-dir DIR --commit SHA` for files fetched by hand. A test fails when an object the register or
the extraction registry needs is missing from the extract.

## The interface policy (clean-core mode)

Each system has an interface policy. A system without one uses the deployment's `MERIDIAN_INTERFACE_POLICY`, and
without that, `any`.

- `released` allows only released objects, classic APIs, documented REST APIs and documented SQL (`documented-sql`:
  the Migration Cockpit's remote SAP HANA staging schema, KBA 3588725). The generic table readers, ODP over RFC,
  customer function modules (the legacy staging function module among them), `BAPI_MATERIAL_GETINTNUMBER` and
  `BAPI_BUPA_ROLE_ADD` are refused. Tables are then read through SAP's released CDS successors or ODP through OData,
  and S/4HANA creates go through SAP's released APIs (`docs/sap/released-reads.md`).
- `classic` allows every SAP interface in the register except those SAP prohibits for third-party use (ODP over RFC,
  SAP Note 3255746) and customer code.
- `any` allows every interface, including paths not in the register, and still counts each call.

An interface that is not in the register is refused under `released` and `classic`.

Existing systems keep `any`, so nothing changes for a running installation. A new S/4HANA Cloud system gets `released`
when it is registered. The policy is shown and changed on the system's SAP interfaces tab, or with
`PUT /api/v1/systems/{id}` and `interface_policy`.

The check sits in one place for each protocol. Every RFC call of `sap/rfc.py` goes through `RFCConnector._rfc`, and
every HTTP request of a cloud connector passes event hooks that the connector attaches to any client it holds. Every
SQL statement on the Migration Cockpit's staging schema (`api/services/migration/staging_hana.py`, register entry
`hana.staging_schema.sql`, kind `sql`) passes `InterfaceGuard.sql`. A
refused call is never sent. It raises `InterfacePolicyError`, whose message names the interface, its SAP state, the
successor SAP names (or a documented alternative when SAP names none) and, for a table read, the table's own state
and successor.

Two entries take their paths from the deployment instead of the register (`paths_from_env`), because the service is
the customer's own: `s4op.odata.released_views` (`MERIDIAN_RELEASED_VIEW_SERVICE`), which also lets through only
entity sets named after a released CDS view (`released_sets_only`), and `odp.odata` (`MERIDIAN_ODP_ODATA_SERVICES`).
Without the setting, those entries match nothing and the paths are refused as unregistered.

## The call ledger

Every guarded call is counted per interface, HTTP method, system type, technical user and policy, with the calls,
refusals, errors and the first and last call time. An extraction stores its counts in `sap_interface_calls`
(migration 258, row level security on the tenant) under its version, whether the run succeeds or fails. A resumed run
adds to the same rows. `GET /api/v1/systems/{id}/interfaces` returns the register entries for the system's type with
their state and whether the policy allows them, the policy in force, the release data commit and the calls of the
latest runs. The system page shows this on its SAP interfaces tab.

## Authorisation templates

`sap/authorisations.yaml` holds one entry per register interface: the roles it belongs to (read, write, load) and the
grants its technical user needs, each with a public SAP source or `unverified: true`. `sap/authorisations.py` derives
`S_RFC` for every function module (with the function group from SAP's release files) and `S_TABU_NAM` per extraction
module from the extraction plan, and matches SuccessFactors permissions to the entity sets Meridian reads and writes.
`python3 scripts/gen_auth_templates.py` writes [authorisations.md](authorisations.md) and one table per system type
and role under `docs/sap/auth/`; `--check` fails when they are stale. `tests/sap/test_authorisations.py` fails when the
register gains an interface without an authorisation entry.

## Certification evidence pack

`POST /api/v1/evidence/certification-pack` (permission manage_settings) and
`python3 scripts/certification_pack.py build --tenant <id>` build a signed zip for the installed version: this
register with SAP's states, the clean-core policy and how many systems run under each, the call ledger summed over
every run, the authorisation templates, the live-write gate's static proof
(`docs/sap/certification/live-write-gate-coverage.json`, `scripts/certification_pack.py proof`), a summary of the
dependency audits, the SBOMs and licence tables, and the load architecture. It holds counts only: no system name,
host, technical user, run id or record. The manifest is signed with the tenant's Ed25519 evidence key and recorded in
the audit chain as `certification.pack_built`; `python3 scripts/certification_pack.py verify pack.zip --key
published.pem` checks a pack off the box.

## Known limits

- The OAuth token requests of the cloud connectors are sent outside the connector's client and are not counted
  (`guarded: false` in the register).
- An HTTP transport failure that raises before a response is not counted as an error; an error status is.
- SAP's API pages on api.sap.com were not reachable when the register was written. The S/4HANA OData entries cite
  the released CDS views behind them, and the S/4HANA Cloud entry is marked unverified.
- Write-back, create and batch write-back runs are checked by the policy, but only extractions store their ledger.
- No call was made to a live SAP system. The guard is tested on fake RFC connections and mocked HTTP transports.
- SAP Ariba: suppliers are read through the Supplier Data API with Pagination (documented, allowed under `released`).
  Contracts (Contract Workspace Retrieval API) and purchase orders and invoices (Operational Reporting API for
  Procurement) are documented APIs, but their runtime path and response body are not on a public page, so their
  entries are unverified and `released` refuses them. Under `classic` or `any` they run once the operator copies each
  runtime path from the SAP Ariba Developer Portal into `MERIDIAN_ARIBA_RUNTIME_PATHS`, a JSON object with the keys
  `contract_workspace_retrieval` and `operational_reporting_procurement` and path-only values on the base URL's host.
  Spend is not read: no public page names the spend fact of the Analytical Reporting API.
- SAP Concur: users come from Identity v4.1 and travel requests from Request v4, one user at a time; the Users v3.0
  and Request v3.0 APIs are decommissioned and no longer in the code. Expense Reports and Entries v3.0 carry no
  deprecation notice and stay. The configuration loader's Expense Group Configurations v3.0 read is deprecated, and
  its expense type, payment type and policy reads are on no public page; both are refused under `released`.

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

- `released` allows only released objects, classic APIs and documented REST APIs. The generic table readers, ODP over
  RFC, customer function modules, `BAPI_MATERIAL_GETINTNUMBER` and `BAPI_BUPA_ROLE_ADD` are refused. Tables are then
  read through SAP's released CDS successors or ODP through OData, and S/4HANA creates go through SAP's released APIs
  (`docs/sap/released-reads.md`).
- `classic` allows every SAP interface in the register except those SAP prohibits for third-party use (ODP over RFC,
  SAP Note 3255746) and customer code.
- `any` allows every interface, including paths not in the register, and still counts each call.

An interface that is not in the register is refused under `released` and `classic`.

Existing systems keep `any`, so nothing changes for a running installation. A new S/4HANA Cloud system gets `released`
when it is registered. The policy is shown and changed on the system's SAP interfaces tab, or with
`PUT /api/v1/systems/{id}` and `interface_policy`.

The check sits in one place for each protocol. Every RFC call of `sap/rfc.py` goes through `RFCConnector._rfc`, and
every HTTP request of a cloud connector passes event hooks that the connector attaches to any client it holds. A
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

## Known limits

- The OAuth token requests of the cloud connectors are sent outside the connector's client and are not counted
  (`guarded: false` in the register).
- An HTTP transport failure that raises before a response is not counted as an error; an error status is.
- SAP's API pages on api.sap.com were not reachable when the register was written. The S/4HANA OData entries cite
  the released CDS views behind them, and the S/4HANA Cloud entry is marked unverified.
- Write-back, create and batch write-back runs are checked by the policy, but only extractions store their ledger.
- No call was made to a live SAP system. The guard is tested on fake RFC connections and mocked HTTP transports.

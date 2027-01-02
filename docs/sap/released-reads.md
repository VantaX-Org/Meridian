# Released reads, ODP through OData and released creates

Author: NXT Jidoku

This note describes how Meridian reads and creates SAP data through interfaces SAP releases, so that a system set to
the interface policy `released` or `classic` is served without the generic table readers or ODP over RFC. It builds
on the interface register and clean-core policy in `docs/sap/interface-register.md`.

## Released reads on S/4HANA (on-premise and Private Edition)

SAP's private-cloud release file (`objectReleaseInfo_PCELatest.json` in SAP/abap-atc-cr-cv-s4hc, extracted in
`sap/dictionaries/sap_release_state/release_state.json`) names a released CDS view as the successor of many tables,
for example `I_PRODUCT` for `MARA` and `I_SUPPLIER` for `LFA1`. Meridian reads such a table through its successor.

`sap/released_reads.yaml` maps each table to one successor view, the view's key elements and the element that
carries each table field. `sap/released_reads.py` loads it and refuses a mapping whose view is not a released
successor of its table in SAP's file, whose keys are not mapped, or whose element cites a source other than an
api.sap.com page the register already cites.

SAP's release files name objects, not the elements of a CDS view. No element name could be checked against a public
SAP page from the build machine (api.sap.com was not reachable). Every element in the mapping is therefore marked
unverified, and Meridian reads an element only when the target system's own `$metadata` lists it. A table is read
only when every key element is confirmed that way. Setting `MERIDIAN_RELEASED_READS_STATIC_ONLY=1` applies the
strict reading instead: nothing is read until a mapping cites a verified source.

Meridian names no OData service of its own. The customer exposes SAP's released views through a Gateway service
they own (an ABAP Cloud service definition and binding, or SEGW) and sets its path in
`MERIDIAN_RELEASED_VIEW_SERVICE`. Each view is found in that service's `$metadata` by its name, ignoring case. The
register entry `s4op.odata.released_views` lets through only that path, its `$metadata` and entity sets named after
a released CDS view; any other set under the same service is refused under `released`.

Coverage from the current files: Meridian reads 178 tables. SAP names a released CDS successor for 58 of them, and
53 are mapped. The other five (`AFKO`, `AUFK`, `EINE`, `KONV`, `PLKO`) have a successor in SAP's file but no mapping,
because their fields could not be placed on its elements; `CDHDR` and `CDPOS` have a class successor, not a view.
No element is statically verified (0 of 335); all are confirmed at run time.

OData cannot take the ABAP `WHERE` clause of a filtered plan. A filtered table is then read in full, and the coverage
says `filter_not_applied`.

## How each table's path is chosen

`sap/extraction_plan.choose_read_paths` applies the system's policy before its extraction path.

- `released`: the successor view where it is available on the system; otherwise ODP through OData where a provider is
  configured; otherwise the table is not read, with the reason (the generic readers are not released:
  `RFC_READ_TABLE` is noAPI in SAP's classification, and SAP Note 382318 "FAQ: Function module RFC_READ_TABLE" says
  it is not released for customers).
- `classic`: the successor view where it is available; otherwise ODP through OData (extraction path `odp` or `auto`)
  or the table reader. When a table with a released successor is read by the table reader, the coverage says why
  the successor was not used (`successor_unavailable`).
- `any`: the extraction path alone decides, as before.

ECC has no released CDS successors, so under `released` an ECC table is read only through ODP over OData.

## ODP through OData

SAP Note 3255746, "Unpermitted usage of ODP Data Replication APIs", prohibits customers and third-party applications
from using the RFC modules of the ODP Data Replication API. SAP's partner guidance for data-integration offerings
names ODP through OData as the path instead. `sap/odp_odata.py` reads an ODP provider through an OData service the
customer generates for it (SEGW), listed in `MERIDIAN_ODP_ODATA_SERVICES` as `PROVIDER=/service/path#EntitySet`,
comma separated. It sends `Prefer: odata.track-changes`, follows the next links (or `$skip` when a service gives
none) and keeps the delta link the service returns, which a later read follows to fetch only the changes. A next or
delta link to another host is refused. The table-to-provider field mapping is the one ODP over RFC already uses
(`sap/odp_mappings.yaml`).

ODP over RFC (`RODPS_REPL_*`) stays available only under the policy `any`. Under `released` and `classic` the guard
refuses it with the Note 3255746 reason, and path selection never chooses it.

## What the run coverage shows per table

Each table in an extraction's coverage carries its path (`released_odata`, `odp_odata`, `odp`, `table_reader` or
`not_read`), the register entry it went through (`interface`) and that entry's state (`interface_state`), the
table's own state in SAP's files (`table_state`) and the successors SAP names (`table_successor`). A released read
adds the view and entity set, the fields not carried and the elements the system did not confirm. The on-premise
OData path and S/4HANA Cloud add the same interface and table fields.

## Unreleased fallbacks removed

- `api/services/relationship_discovery.discover_relationships_rfc`, an unbounded `RFC_READ_TABLE` reader of the
  link tables that nothing called, is deleted.
- The `BAPI_BUPA_ROLE_ADD` fallback is removed from business partner create. SAP classifies it noAPI and names
  `BAPI_BUPA_ROLE_ADD_2` as the successor; a release without the successor gets the export with the reason.
- The BAPI paths check that a function exists by reading its interface (`RFC_GET_FUNCTION_INTERFACE`, a classic
  API) instead of `RFC_FUNCTION_SEARCH`, which SAP's files do not list. The search remains only for the table reader
  probe and ODP over RFC, both of which are themselves unreleased.

## Creates on S/4HANA through released APIs

SAP marks `BAPI_MATERIAL_SAVEDATA` notToBeReleased in its private-cloud file, with the RAP business object
`I_PRODUCTTP_2` as the successor, and classifies `BAPI_MATERIAL_GETINTNUMBER` noAPI. On an S/4HANA on-premise
target with a Gateway URL, an approved create request therefore goes through SAP's OData APIs instead of the BAPIs
(`sap/bapi_create.create_released`, register entry `s4op.odata_v2.released_create`):

- material: `API_PRODUCT_SRV`, entity set `A_Product`. The API numbers the product, so
  `BAPI_MATERIAL_GETINTNUMBER` is never called. The description goes with the export: no description entity is
  mapped yet, because its names could not be verified.
- business partner, customer and vendor: `API_BUSINESS_PARTNER`, entity sets `A_BusinessPartner`,
  `A_BusinessPartnerAddress` and `A_BusinessPartnerRole`. The customer or supplier number that CVI gives is read back
  with a GET.

Every entity set and property is checked against the target's own `$metadata` first. A property the target does not
list as creatable is not sent and goes with the export, with the reason. SAP documents no test run for these APIs,
so Meridian's simulate step is that check plus the required properties; nothing is sent when either fails. Each record
is one change set in a `$batch` (`sap/s4_load.py`). Under `released` and `classic`, an S/4HANA target without a
Gateway URL is refused with the reason and Meridian exports a load file; under `any` it keeps the BAPIs. ECC keeps
its classic BAPIs.

## Settings

| Setting | Purpose |
|---------|---------|
| `MERIDIAN_RELEASED_VIEW_SERVICE` | Path of the customer's Gateway service that exposes SAP's released CDS views |
| `MERIDIAN_RELEASED_READS_STATIC_ONLY` | `1` reads only elements whose names cite a verified source |
| `MERIDIAN_ODP_ODATA_SERVICES` | `PROVIDER=/service/path#EntitySet,...`: ODP providers exposed through OData |

## Known limits

- No element name of a CDS view is verified against a public SAP page. The elements in `sap/released_reads.yaml`
  follow SAP's naming but are confirmed only by each system's `$metadata` at run time.
- That `API_PRODUCT_SRV` and `API_BUSINESS_PARTNER` are SAP's released remote APIs for these creates is as
  api.sap.com lists them; that site was not reachable from the build machine. The property names are taken from the
  map Meridian already reads the same entities by (`sap/s4hana_cloud.S4HC_TABLE_MAP`); no new name is introduced.
- The delta protocol of SEGW services generated from ODP providers is taken from each service's answers, not from
  SAP's documentation, which was not read.
- Nothing here was run against a live SAP system. Every path is tested on fake RFC connections and mocked HTTP
  transports (`tests/sap/test_released_reads.py`).

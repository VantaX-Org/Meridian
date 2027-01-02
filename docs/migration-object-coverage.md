# Migration object coverage — ECC → S/4HANA

What Meridian covers today, what it does not, and why. Written to answer one question
defensibly: *do we have all the objects a typical ECC→S/4HANA programme needs?*

**Short answer: no.** Coverage is broad across the standard ECC estate, but it is not
the complete SAP migration-object catalogue. Rule depth is now more even than when this page was first
written (October 2026, when `material_master` carried 19% of all rules): the largest pack, `sd_sales_orders`,
carries 7.6% of the 19,486 rules. Counts below are hand-authored plus DDIC-derived rules
per module, recomputed from the tree by `tests/checks/test_claim_hygiene.py`.

## Covered — 28 objects (ECC and warehouse)

Each is a module with its own rule pack in `checks/rules/ecc/`, and every rule is proved
by `tests/checks/test_rule_proofs.py` (a rule that cannot fail, or cannot pass, fails the
build).

| object | rules | object | rules |
|---|---|---|---|
| sd_sales_orders | 1,485 | material_master | 1,455 |
| sd_customer_master | 1,162 | mm_purchasing | 1,127 |
| quality_management | 1,099 | deliveries_billing | 985 |
| hcm | 967 | plant_maintenance | 946 |
| production_planning | 897 | accounts_payable | 803 |
| fi_gl | 674 | project_system | 655 |
| asset_accounting | 546 | ewms_transfer_orders | 546 |
| accounts_receivable | 514 | business_partner | 384 |
| controlling | 348 | banking_tax | 272 |
| s4_readiness | 234 | ewms_stock | 202 |
| internal_orders | 201 | transport_management | 181 |
| interface_health | 146 | wm_interface | 98 |
| fleet_management | 87 | grc_compliance | 85 |
| batch_management | 85 | mdg_master_data | 78 |

The same registry serves **S/4HANA on-premise** (27), **S/4HANA Cloud** (18), **EWM** (5),
**SuccessFactors** (9), **Concur** (3), **Ariba** (4).

## Added for the ECC→S/4 gap

* **`deliveries_billing`** — LIKP, LIPS, VBRK, VBRP. Deliveries and billing documents are a
  standard migration object and had no module at all. It started with 89 rules and now has **985**, across all six dimensions:
  mandatory keys, key format, duplicate document numbers, negative weights/volumes/quantities,
  missing material or plant on items, inverted and future dates, domain values on document
  categories and posting periods, and referential integrity to MARA, KNA1 and TVKO.
* **`internal_orders`** — AUFK, AFKO. CO internal orders and order headers. It started with 89 rules and now has **201**, across
  all six dimensions: order number/type/category/company code/controlling area, duplicate order
  numbers, planned, actual, confirmed and forecast schedules inverted, negative order/scrap
  quantities, missing CO object number, task-list and BOM references, status flags, and
  referential integrity to T001, TKA01, CSKS and MARA.

Both are at parity with their peers on **dimension spread** — the criterion chosen for this
programme: completeness, accuracy, consistency, validity, uniqueness and timeliness all carry
rules, rather than matching the rule count of the largest packs.

## Still missing

| object | why it is not there |
|---|---|
| **Product costing** (KEKO, KEPH, CKIS) | not in the data dictionary — needs table definitions first |
| **COPA / profitability analysis** (CE1–CE4) | the CE* tables are generated per installation and not in the dictionary |
| **RE-FX / real estate** (VICNCN, VIOB*) | not in the dictionary |
| **Treasury / cash management** | only T012/T012K are in the dictionary; FEBKO/FEBEP are not |
| **ECC payroll results** (RGDIR, PAYR) | cluster tables; only T512W/T549A are available |
| **Capacity** (KBKO) | partially available (KAKO, CRHD) |


The warehouse packs are still thinner than the ECC core (`batch_management` 85, `mdg_master_data`
78, `grc_compliance` 85, `fleet_management` 87), so they are covered rather than deep.

## S/4HANA migration criteria

`s4_readiness` carries the target-directed checks a conversion needs, separate from data-quality
rules: it now holds **234 rules** (hand-authored plus DDIC-derived, 2 January 2027).

The 40 added for migration cover the criteria a conversion actually fails on:

* **material master** — MTART / MBRSH / MEINS / MATKL / SPART mandatory, product hierarchy, and
  the 18-character MATNR limit (no automatic renumbering exists in a conversion)
* **valuation and the material ledger** — price control present, moving-average and standard price
  not zero, price unit not zero, ML activation marker, valuation-area currency type
* **new asset accounting** — asset class, account determination key, capitalisation date,
  depreciation key, useful life, duplicate depreciation areas
* **universal journal / cost elements** — chart of accounts, cost element key, cost element
  category, duplicates within a controlling area
* **business partner and CVI** — customer and vendor account groups, BP grouping and category,
  vendor tax number
* **house banks** — bank key and country, duplicate house bank ids
* **warehouse to EWM** — quant material and plant, classification object and characteristic
* **currency, country, units, org data** — company code currency and country, plant country and
  valuation area, company id

Run it alongside an object's own rules: the object rules judge the data, `s4_readiness` judges
whether that data can survive the move to S/4HANA.

`s4hc_master_data` is now also selectable on an **ECC** source system (9 data tables: BUT000, the
CVI links, KNA1, LFA1, MARA, MARC, MBEW), because that is where a move to S/4HANA Cloud is
analysed from.

## How to close a gap

1. Add the table definitions to `sap/data_dictionary.py` (fields, keys, types, check refs).
2. Add a pack at `checks/rules/ecc/<object>.yaml` with `module` and `target_state`.
3. Register the module in `sap/extraction_plan.py::_ECC`.
4. Every rule must be **proven** by the proof harness, and `python -m checks.rule_reconciler`
   must stay CLEAN — both are enforced by the test suite.

The proof gate is what keeps this honest: a rule that cannot fail on a record, or cannot
pass on one, fails the build rather than shipping as decoration.

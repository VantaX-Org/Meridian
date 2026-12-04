# Material master rule coverage

The ECC `material_master` pack (`checks/rules/ecc/material_master.yaml`) holds 417 rules. The depth work adds 246 rules (MM317 to MM563) on top of the 164 original rules and the 7 MLAN rules (MM310 to MM316). No new module and no new rule pack were added. Every rule has the full metadata set, resolves in the ECC 6.0 DDIC (`sap/dictionaries/ecc6`) and is proven by `tests/checks/test_rule_proofs.py` (one failing and one passing record per rule).

`tests/test_mm_depth_rules.py` holds the pack integrity checks and hand-written fixtures. Hierarchy and `@today` behaviour is covered there too.

## Coverage by view

Counts are the new rules only (MM317 to MM563). Views follow the material master maintenance views in MM01 and MM02. The table lists, for each view, the tables its rules are anchored on and how many rules each table carries (view by table by rule count).

| View | Tables (rules) | Rules |
|---|---|---|
| Accounting and costing | CKMLHD 1, MBEW 23 | 24 |
| Basic data and descriptions | MAKT 8, MARA 25, MARC 2, MEAN 6 | 41 |
| Batch management | MCH1 6 | 6 |
| Classification | AUSP 3, CABN 5, CAWN 2, INOB 2, KLAH 6, KSSK 2 | 20 |
| Lifecycle and cross-level | MARA 1, MARC 2, MARD 1, MLGN 1, MLGT 1 | 6 |
| MRP | MARC 25, MDMA 3 | 28 |
| Purchasing and foreign trade | EINA 2, EINE 4, MARA 7, MARC 11 | 24 |
| Quality (MM view level) | MARC 1, QMAT 8 | 9 |
| Sales | MARC 1, MLAN 1, MVKE 17 | 19 |
| Storage and warehouse | MARD 7, MLGN 11, MLGT 5 | 23 |
| Supersession and discontinuation | MARC 16, MBEW 2, STPO 4 | 22 |
| Units of measure | MARM 2, MEAN 1 | 3 |
| Work scheduling and production | MAPL 1, MARC 13, MAST 2, MKAL 5 | 21 |
| **Total** | | **246** |

### By dimension

| Dimension | Rules |
|---|---|
| validity | 101 |
| consistency | 79 |
| completeness | 32 |
| accuracy | 15 |
| lifecycle | 13 |
| uniqueness | 4 |
| freshness | 2 |
| **Total** | **246** |

### By severity

| Severity | Rules |
|---|---|
| medium | 109 |
| low | 79 |
| high | 58 |
| critical | 1 |
| **Total** | **246** |

### By check class

| Check class | Rules |
|---|---|
| cross_field_check | 76 |
| referential_check | 68 |
| exists_check | 51 |
| domain_value_check | 24 |
| null_check | 14 |
| group_sum_check | 6 |
| uniqueness_check | 3 |
| hierarchy_check | 2 |
| format_check | 1 |
| freshness_check | 1 |
| similarity_check | 1 |
| **Total** | **246** |

## What the new rules do

- Domain and referential rules read the DDIC: a `domain_value_check` only exists where the domain has fixed values, a `referential_check` only where the field has a check table.
- Group-sum rules reconcile stock across levels: MBEW to MARD (unrestricted, quality inspection, blocked) and MARD to MCHB (the same three stock types per batch).
- Existence rules cover the dependency chains between views: sales, valuation and warehouse data against `MARA.VPSTA`, MARC to BOM (MAST), routing (MAPL), production version (MKAL) and info record (EINA, EINE), MLGN to MLGT, and MBEW to the material ledger header (CKMLHD).
- Classification is covered from the material side through the class tables KLAH, KSSK, INOB, CABN, CAWN and AUSP (class type, status, validity, characteristic data type and length, allowed values).
- GTIN rules check uniqueness (`MEAN.EAN11`, one main GTIN per material), the check digit, the category (`MEAN.EANTP`) and that the unit exists in MARM.

## Supersession and discontinuation

Twenty-two rules (MM542 to MM563) cover the follow-up material chain and the effective-out date. They read `MARC-KZAUS` (discontinuation indicator), `MARC-AUSDT` (effective-out date), `MARC-NFMAT` (follow-up material) and the BOM item fields `STPO-NFEAG` (discontinuation group leader), `STPO-NFGRP` (follow-up group) and `STPO-KZNFP` (follow-up item flag).

### Rules

| Rules | Class | What they check |
|---|---|---|
| MM542, MM543 | cross_field_check | `NFMAT` or `AUSDT` set without `KZAUS`. |
| MM544, MM545 | exists_check | Follow-up material is not in the same plant, or not in MARA. |
| MM546, MM547 | exists_check | Follow-up material is flagged for deletion at client level or in the plant. |
| MM548, MM549 | exists_check | Follow-up material is blocked by its plant status (`MMSTA`) or has MRP type ND. |
| MM550 | exists_check | Follow-up material is itself discontinued with no successor (dead end). |
| MM551 | hierarchy_check | Follow-up chain forms a loop inside a plant (`scope_field` MARC.WERKS). |
| MM552 | hierarchy_check | Follow-up chain is longer than three links (`max_depth` 3). |
| MM553, MM554, MM555 | exists_check | Successor differs in base unit, material type or valuation class. |
| MM556, MM557 | exists_check | Successor has no valuation row in the same valuation area, or no sales row when the predecessor has a sales view. |
| MM558, MM559 | cross_field_check | Effective-out date has passed (or is over a year old) and the material has no status that stops procurement. |
| MM560 | exists_check | Active BOM component is a discontinued part and the item has no discontinuation group. |
| MM561, MM562 | exists_check | `NFEAG` leader without a follower, or `NFGRP` follower without a leader, in the same BOM. |
| MM563 | null_check | BOM item flagged as follow-up item (`KZNFP`) without `NFGRP`. |

### Subset counts

| View | Tables (rules) | Rules |
|---|---|---|
| Supersession and discontinuation | MARC 16, MBEW 2, STPO 4 | 22 |
| **Total** | | **22** |

| Dimension | Rules |
|---|---|
| consistency | 13 |
| lifecycle | 6 |
| completeness | 3 |
| **Total** | **22** |

| Check class | Rules |
|---|---|
| exists_check | 15 |
| cross_field_check | 4 |
| hierarchy_check | 2 |
| null_check | 1 |
| **Total** | **22** |

| Severity | Rules |
|---|---|
| medium | 10 |
| high | 9 |
| low | 2 |
| critical | 1 |
| **Total** | **22** |

| Table | Rules |
|---|---|
| MARC | 16 |
| STPO | 4 |
| MBEW | 2 |
| **Total** | **22** |

### New generic capability

`hierarchy_check` gained two optional keys, so no new class was needed:

- `scope_field` walks the parent pointer per scope. A follow-up material belongs to a plant, so `MARC.WERKS` is the scope. A pair that points at each other across two plants is not a loop.
- `max_depth` also fails every record whose chain to the top has more than that many links. A loop record still fails, with or without `max_depth`, so MM552 also lists loop members; MM551 is the rule that names the loop.

Node tests live in `tests/test_mm_depth_rules.py` (2-cycle, self loop, 3-cycle, plant scoping, depth limits of three, four and five links). The rule prover (`tests/checks/rule_proofs.py`) covers both keys.

### Not covered, and why

- Interchangeability and parallel-material tables: not confirmed on sapdatasheet, so no DDIC and no rules were added.
- `STPO-KZAUS`: the field is not in the ECC 6.0 DDIC. `STPO-NFMAT` is marked "NOT IN USE" in the DDIC and is not checked.
- "Predecessor had a sales view" is approximated by `MARA.VPSTA` containing V (MM557).
- Near-duplicate pairs where one side is discontinued need a similarity check and a join; the engine has no such combination.

## Batch 3: extension deltas, batch flags and S/4HANA readiness

Eleven rules (MM1498 to MM1508) check that the extensions of one material agree with each other, and that the material is ready for the move to S/4HANA. Tests are in `tests/test_mm_depth_rules_r4.py`. Each rule has a fixture with bad data that it must flag and a fixture with clean data that it must pass.

| Rule | Field | What it checks |
|---|---|---|
| MM1498 | `MBEW.BKLAS` | Valuation class differs between the valuation areas of one material. Split-valuation rows (`MBEW.BWTAR` set) are skipped. |
| MM1499 | `MBEW.VPRSV` | Price control differs between the valuation areas of one material. Split-valuation rows are skipped. |
| MM1500 | `MARC.SERNP` | Serial number profile differs between the plants of one material. |
| MM1501 | `MARC.LADGR` | Loading group differs between the plants of one material. |
| MM1502 | `MVKE.MTPOS` | Item category group differs between the sales areas of one material. |
| MM1503 | `MVKE.KTGRM` | Account assignment group differs between the sales areas of one material. |
| MM1504 | `MVKE.PRODH` | Sales-area product hierarchy differs from `MARA.PRDHA`. Only checked when both are populated. |
| MM1505 | `MVKE.VMSTA` | Sales-area sales status differs from the cross-distribution-chain status `MARA.MSTAV`. Only checked when both are populated. |
| MM1506 | `MARC.XCHAR` | Plant is batch managed (`MARC.XCHPF`), but the internal batch indicator is blank. |
| MM1507 | `MARC.XCHAR` | Internal batch indicator is set, but the plant is not batch managed. |
| MM1508 | `MARD.DISKZ` | Storage location MRP is used, but the material has no MRP area in `MDMA` for the plant. S/4HANA does not support storage location MRP. Materials that already have an MRP area are skipped. |

### How the rules avoid noise

- The delta rules flag every extension of a material only when its values disagree. Blank values are not counted, so a missing value is left to the completeness rules and is not flagged twice.
- MM1504 and MM1505 fire only when both values are populated. A blank sales-area value means the material-level value applies, so it is not flagged.
- MM1508 limits the check to materials that use storage location MRP (`MARD.DISKZ` is 1 or 2), and skips the materials that are already handled.

### Not covered yet (batch 4)

Batch 4 closed most of this list. See the next section.

## Batch 4: missing extensions, warehouse and country deltas

Eight rules (MM1509 to MM1516) are in this batch. Tests are in `tests/test_mm_depth_rules_r5.py`. Each rule has a fixture with bad data that it must flag and a fixture with clean data that it must pass.

| Rule | Field | What it checks |
|---|---|---|
| MM1509 | `MARA.MATNR` | A finished or trading good (`MARA.MTART` FERT or HAWA) has no sales data in `MVKE`. Materials whose maintenance status (`MARA.VPSTA`) already contains V are skipped. Materials flagged for deletion are skipped. |
| MM1510 | `MARC.WERKS` | A plant of a finished or trading good has no storage location in `MARD`. Plants whose maintenance status (`MARC.PSTAT`) already contains L are skipped. Plants flagged for deletion are skipped. |
| MM1511 | `MLGN.LVSME` | Warehouse management unit differs between the warehouse numbers of one material. |
| MM1512 | `MLGN.LHMG1` | Loading equipment quantity differs between the warehouse numbers of one material. |
| MM1513 | `MLGN.LHME1` | Unit of the loading equipment quantity differs between the warehouse numbers of one material. |
| MM1514 | `MBEW.PEINH` | Price unit differs between the valuation areas of one material. Split-valuation rows are skipped. |
| MM1515 | `MARC.STAWN` | Commodity code differs between the plants of one material in the same country (`T001W.LAND1`). |
| MM1516 | `MARC.HERKL` | Country of origin differs between the plants of one material. |

### Engine changes

- `applies_when` has a new `not_contains` condition. A row is in scope when its value contains none of the listed codes. A blank value stays in scope. MM1509 and MM1510 use it so that they do not flag the records that MM330 and MM333 already flag.
- `sap/dictionaries/joins.yaml` has a new edge from `T001W` to `MARC` on `WERKS`. Rules can now group plant data by country.

### Not covered yet (batch 5)

Batch 5 closed the T320 item. See the next section.

## Batch 5: warehouse-managed storage locations, valuation and foreign trade deltas

Twenty rules (MM1517 to MM1536) are in this batch. Tests are in `tests/test_material_depth_rules_batch5.py`. Each rule has a fixture with bad data that it must flag and a fixture with clean data that it must pass.

| Rule | Field | What it checks |
|---|---|---|
| MM1517 | `MARD.MATNR` | The storage location is warehouse managed (`T320` maps the plant and storage location to a warehouse number), but the material has no warehouse view (`MLGN`) for that warehouse. Storage locations flagged for deletion are skipped. Materials whose maintenance status (`MARA.VPSTA`) contains S are skipped, because MM332 already flags them. |
| MM1518 | `MARD.HERKL` | The country of origin on the storage location differs from the country of origin on the plant. Both must be populated. |
| MM1519 | `MARC.VRBMT` | The reference material for consumption does not exist in the reference plant (`MARC.VRBWK`). MM1007 covers the case without a reference plant. |
| MM1520 | `MARC.NCOST` | An in-house produced plant (`MARC.BESKZ` E or X) at standard price (`MBEW.VPRSV` S) is set to "do not cost". The standard price cannot be updated from a cost estimate. |
| MM1521 | `MLGN.BEZME` | The capacity usage (`MLGN.MKAPV`) is set, but the unit of the capacity usage is blank. |
| MM1522 | `MBEW.EKLAS` | Valuation class for sales order stock differs between the valuation areas of one material. |
| MM1523 | `MBEW.QKLAS` | Valuation class for project stock differs between the valuation areas of one material. |
| MM1524 | `MBEW.HRKFT` | Origin group differs between the valuation areas of one material. |
| MM1525 | `MBEW.HKMAT` | Material origin indicator is set in some valuation areas of one material and not in others. |
| MM1526 | `MARC.ITARK` | Military goods indicator is set in some plants of one material and not in others. |
| MM1527 | `MARC.CASNR` | CAS number differs between the plants of one material. |
| MM1528 | `MARC.GPNUM` | Production statistics number differs between the plants of one material in the same country. |
| MM1529 | `MARC.STEUC` | Control code (consumption tax) differs between the plants of one material in the same country. |
| MM1530 | `MARC.MTVER` | Export/import material group differs between the plants of one material in the same country. |
| MM1531 | `MARC.HERKR` | Region of origin differs between the plants of one material with the same country of origin. |
| MM1532 | `MLGN.LHMG2` | Second loading equipment quantity differs between the warehouse numbers of one material. |
| MM1533 | `MLGN.LHME2` | Unit of the second loading equipment quantity differs between the warehouse numbers of one material. |
| MM1534 | `MLGN.LHMG3` | Third loading equipment quantity differs between the warehouse numbers of one material. |
| MM1535 | `MLGN.LHME3` | Unit of the third loading equipment quantity differs between the warehouse numbers of one material. |
| MM1536 | `MLGN.MKAPV` | Capacity usage differs between the warehouse numbers of one material with the same capacity usage unit. |

The valuation deltas (MM1522 to MM1525) skip split-valuation rows (`MBEW.BWTAR` populated). The rules apply to all parts. They do not filter on material group (`MARA.MATKL`).

### Engine and dictionary changes

- `T320` (storage location to warehouse number) is added to the ECC 6.0 dictionary, with the domains `LVS_LGREF` and `LVS_OBEST`. `sap/dictionaries/joins.yaml` has a new edge from `T320` to `MARD` on `WERKS` and `LGORT`.
- `uniqueness_check` has a new option, `across_blank: true`. With it, a blank `unique_across` value counts as a value of its own. Indicator fields hold X or blank, so a material that is flagged in one plant and not in another is the delta. MM1525 and MM1526 use it. Without the option, blank values are still out of scope.

### Not covered yet (batch 6)

- A material whose status contains S, that has a warehouse view for one warehouse but not for a second warehouse-managed storage location. MM1517 skips the material because of its status, and MM332 does not fire because some `MLGN` exists.
- Deltas that can be legitimate per extension and need a business decision first: `MARC.XCHPF` (batch management per plant), `MLGN.LETY1` to `LETY3`, `MARC.KZKRI`, `MARC.AUSME`, `MVKE.VERSG`, and the sales area fields `MVKE.MVGR1` to `MVGR5`, `BONUS` and `PROVG`.
- `MARC.STEUC` against the country of the plant. The control code table by country is not in the extract.
- `MLAN.TAXM2` to `TAXM9`: which tax categories exist differs by country, so a rule needs the country tax configuration.
- `MARM.XFHDW` and `MARM.XBEWW` consistency with batch-specific units of measure.
- `MARD.PRCTL` against `MARC.PRCTR`, and the relations between `MLGT.RDMNG` and `MLGT.NSMNG`.
- Industry add-on fields in `MVKE` (for example `/BEV1/` fields). They have no rules.
- Z-field and wrong-purpose use of fields. Customer Z fields are found at run time by `checks/ztables.py` and `checks/source_config.py`. No static rule can name them.

## Other limits

- Valuation class against material type through T025Z or T134: no single-field reference exists for it.
- `KSSK.OBJEK` to `INOB.CUOBJ`: the object key is padded differently, so the join is not expressible.
- Cross-plant price outliers and type-driven mandatory views need configuration data that is not in the extract.
- `MARA.MFRNR` referential check: the vendor master is outside this pack.
- Leading and trailing spaces in descriptions: the engine strips values before the check, so only inner double spaces are detectable (MM343).
- `MARA.SERLV` domain rule: the DDIC lists only a blank value, so the rule was dropped.

# Customer master and business partner rules (ECC)

This change adds 106 rules for the ECC customer master and business partner. Each rule sits in the pack that owns its table:

- `accounts_receivable.yaml` gets AR210–AR254 (45 rules). These cover central data (KNA1), company code data (KNB1, KNB5), credit (KNKK) and bank details (KNBK).
- `sd_customer_master.yaml` gets SDCM208–SDCM242 (35 rules). These cover the sales area (KNVV), tax classification (KNVI), partner functions (KNVP), contact persons (KNVK) and unloading points (KNVA).
- `business_partner.yaml` gets BP201–BP226 (26 rules). These cover customer/vendor integration (CVI links), BUT000, roles (BUT100), addresses (BUT020) and bank details (BUT0BK).

Checks that existing rules already make are not repeated. For example, the date order checks are BP048 and BP049, and the credit account check is S4R-CRM-KNKLI-KKBER.

Every rule uses only fields from the ECC 6 data dictionary bundle (`sap/dictionaries/ecc6`). The missing tables (KNVA and 15 check tables) and 8 domains were generated with `scripts/build_ddic_bundle.py` and are committed. Every rule passes the generic proof in `tests/checks/test_rule_proofs.py`, which builds one passing record and one failing record from the dictionary. Hand-written pass/fail fixtures are in `tests/test_customer_bp_depth_rules.py`.

Joins added to `sap/dictionaries/joins.yaml`:

- KNA1 to KNVP, KNVI and KNVA.
- BUT000 and KNA1 to CVI_CUST_LINK.
- BUT000 and LFA1 to CVI_VEND_LINK.

These joins let a rule compare a sales area, a partner function or a CVI link with its customer, vendor or business partner.

## Personal data

No message, template or evidence field shows a name, address line, bank account, IBAN, tax number or birth date:

- Templates name only keys: customer, company code, sales area, partner, contact person number and bank details ID.
- The two similarity rules report the account or partner number as their evidence key, never the matched name.
- `BIRTHDT`, `DEATHDT`, `PFACH`, `PSTL2` and `BKONT` are added to `_SENSITIVE_EXACT` in `checks/profiling.py`, so profiling masks them like the other personal fields.
- The test suite checks that no new template refers to a personal field.

## Coverage by view

| Pack | View | Tables (rules) | Rules |
|------|------|----------------|-------|
| AR | General data | KNA1 (7) | 7 |
| AR | One-time accounts | KNA1 (4) | 4 |
| AR | Lifecycle across levels | KNA1 (3), KNB1 (3) | 6 |
| AR | Address and tax data | KNA1 (10) | 10 |
| AR | Company code data | KNB1 (12), KNB5 (1) | 13 |
| AR | Credit management | KNKK (4) | 4 |
| AR | Bank details | KNBK (1) | 1 |
| SDCM | Sales area against central data | KNVV (5) | 5 |
| SDCM | Sales area data | KNVV (10) | 10 |
| SDCM | Tax classification | KNVV (1), KNVI (3) | 4 |
| SDCM | Partner functions | KNVP (6), KNVV (1) | 7 |
| SDCM | Contact persons and unloading points | KNVK (6), KNVA (3) | 9 |
| BP | Customer/vendor integration | CVI_CUST_LINK (5), CVI_VEND_LINK (5) | 10 |
| BP | General data | BUT000 (5) | 5 |
| BP | Lifecycle and staleness | BUT000 (4) | 4 |
| BP | Roles | BUT100 (1) | 1 |
| BP | Addresses | BUT020 (1) | 1 |
| BP | Bank details | BUT0BK (3) | 3 |
| BP | Duplicates | BUT000 (2) | 2 |
| **Total** | | | **106** |

### By dimension

| Dimension | Rules |
|-----------|-------|
| Consistency | 50 |
| Validity | 33 |
| Completeness | 13 |
| Uniqueness | 8 |
| Timeliness | 2 |

### By severity

| Severity | Rules |
|----------|-------|
| Critical | 2 |
| High | 23 |
| Medium | 39 |
| Low | 42 |

### By check class

| Check class | Rules |
|-------------|-------|
| cross_field_check | 33 |
| referential_check | 32 |
| exists_check | 25 |
| null_check | 7 |
| uniqueness_check | 6 |
| similarity_check | 2 |
| regex_check | 1 |

## What the rules cover

- **Central data (KNA1):**
  - Industry, trading partner, customer classification and tax jurisdiction against their check tables.
  - A jurisdiction code is required for US and Canadian customers.
  - The fiscal address account must exist, must be active and must not point to the customer itself.
- **One-time accounts:**
  - The one-time indicator must match the account group (T077D.XCPDS) in both directions.
  - A one-time account must not have a credit limit or master bank details.
- **Lifecycle:**
  - The deletion flag must come with a posting block.
  - The deletion block and the deletion flag must not both be set, centrally or in the company code.
  - A central deletion flag or posting block must also appear in the company code, the sales area and on contact persons.
  - A deleted customer must not keep a credit limit.
- **Address and tax data:**
  - KNA1.ADRNR must exist in ADRC.
  - The KNA1 copies of country, postal code, city and region must agree with ADRC.
  - A PO box needs its own postal code.
  - An Indian GSTIN must have the correct format.
  - Tax numbers 2 and 3 must not be shared within a country.
  - Names must not be near-identical within a city.
- **Company code data (KNB1, KNB5):**
  - The reconciliation account must exist in SKB1 for the company code.
  - The clerk, interest indicator, tolerance group, lockbox, sort key, payment method supplement and statement indicator must exist in their check tables.
  - Customers that are not deleted need a sort key and an accounting clerk.
  - The head office must exist in the company code and must not be a branch itself.
  - The alternative payer must be active.
  - A dunning level needs the date of the last dunning notice.
- **Credit (KNKK):**
  - The credit representative group and the credit group must exist in their check tables.
  - A customer with a credit limit needs a credit representative group.
  - A credit limit is reported as stale when the customer has not paid for more than two years.
- **Bank details (KNBK, BUT0BK):**
  - Spanish, French and Italian accounts need the bank control key.
  - A business partner's bank must exist in BNKA and must not be flagged for deletion.
  - An IBAN must not be shared between bank details.
- **Sales area (KNVV):**
  - Currency, exchange rate type and customer groups 1–5 must exist in their check tables.
  - The sales area payment terms should match the payment terms of at least one company code.
  - The unlimited overdelivery flag and an overdelivery tolerance must not both be set.
  - The credit control area must have a credit master for the customer.
- **Tax classification (KNVI):**
  - Every customer with sales areas needs at least one tax classification row.
  - Each row needs a classification that exists in TSKD.
  - The tax category must be a condition type.
- **Partner functions (KNVP):**
  - Each sales area must have a sold-to partner.
  - Partner functions of type customer must name a customer.
  - Partner customers must not have an order block.
  - A payer must not be blocked for posting.
  - Contact person and vendor partners must exist and be active.
  - The partner function must exist in TPAR.
- **Contact persons and unloading points (KNVK, KNVA):**
  - Orphan rows are reported.
  - Department, function, VIP indicator, language, calendar and goods receiving hours must exist in their check tables.
- **Business partner:**
  - CVI links must point to an existing partner. Each customer or vendor must be linked to only one partner.
  - The partner of a linked customer needs the FLCU00 role; the partner of a linked vendor needs FLVN00.
  - The partner's archiving flag must agree with the deletion flag of the linked account, in both directions.
  - The legal form, industry and legal entity must exist in their check tables.
  - A person must not carry organisation data, and an organisation must not carry person data.
  - A liquidated organisation or a deceased person must be blocked or archived.
  - The archiving flag needs the central block.
  - A partner that has waited for release for more than 30 days is reported.
  - The contact person and employee roles are allowed only on persons.
  - An address assignment must exist in ADRC.
  - Persons must not share the same name and date of birth.
  - Organisation names must not be near-identical within a country and postal code.

## Check classes added for MDG-style validation

- `count_per_parent_check`: at most (`max`) or at least (`min`) N child rows per parent that match `count_when`. BP299 uses it for one standard address (BUT020.XDFADR) per partner. KNVA.DEFAB and KNVP.DEFPA were already covered by `uniqueness_check` with `applies_when` (SDCM748, SDCM731).
- `all_children_check`: a parent must carry its flag when every child row carries one. SDCM849 uses it for a customer whose company codes are all flagged for deletion.
- `char_set_check`: every character of a code string must come from `allowed_chars`, or at least one from `require_any`. No shipped rule uses it yet.

## Checks the engine cannot express yet

- **KNB1 against KNVV:** comparing company code data with sibling sales areas, for example payment terms per sales area against each company code individually. SDCM213 only checks that the terms match some company code.
- **Payment methods (KNB1.ZWELS):** a direct-debit payment method needs bank details or a mandate. The character-list test now exists (`char_set_check`), but the rule also needs a downward join to KNBK and a confirmed code for direct debit, so none was written.
- **Number ranges:** checking a business partner number against the NRIV interval of its grouping (BU_GROUP). No check class compares a value with a range taken from another table, and NRIV is not extracted.
- **Date comparisons in `target_when`:** validity windows on the target row. `target_when` accepts `any_of` (alternative contexts, OR) since `count_per_parent_check`, `all_children_check` and `char_set_check` were added, but it still has no date operators of its own.
- **KNVI per departure country:** finding the departure countries of the delivering plants needs plant and sales area joins that the engine cannot traverse.
- **FLCU01 when sales data exists:** this needs a downward path from BUT000 through CVI_CUST_LINK and KNA1 to KNVV.
- **Validity of BUT100 and BUT0BK:** VALID_FROM and VALID_TO are DEC15 time stamps, which the cross-field date handling does not parse.
- **KNVP.PERNR against HR:** the personnel master is in another module's pack and has no join.
- **BUT000.XBLCK against KNA1.SPERR:** the CVI mapping of the central block depends on customising, so no rule was written.

## Batch 3: extension deltas, config and near-duplicates (SDCM1252-SDCM1282)

Batch 3 adds 31 rules to `checks/rules/ecc/sd_customer_master.yaml`. Field coverage was already 100% (every extracted field is named by at least one rule), so the batch adds depth, not breadth. Every rule has a positive and a negative test in `tests/test_customer_depth_rules_r4.py`.

- **Company code extension deltas (SDCM1252-SDCM1261, KNB1):** a customer extended to several company codes should carry the same reconciliation account, payment terms, payment methods, planning group, sort key, interest indicator, tolerance group, head office, payment history indicator and account statement indicator in each. The rule groups the customer's company codes and flags only the company code that differs from the majority. Records flagged for deletion are skipped. Code fields compare filled values only, because a blank code is a completeness gap that other rules report. Checkbox fields compare blank as a value.
- **Sales area extension deltas (SDCM1262-SDCM1276, KNVV):** within one sales organisation, a customer's distribution channels and divisions should share the currency, payment terms, Incoterms, Incoterms location (compared within the same Incoterm), pricing procedure, account assignment group, shipping conditions, sales district, credit control area, invoice dates calendar, customer group, statistics group, delivery priority, order combination and complete delivery indicators. Different sales organisations are not compared, because they can legitimately differ. Delivering plant, price group and price list were left out, because they often differ by division on purpose.
- **Configuration (SDCM1277-SDCM1278):** the dunning procedure (KNB5.MAHNA) must exist in T047A, and the interest indicator (KNB1.VZSKZ) must exist in T056.
- **Near-duplicates (SDCM1279-SDCM1282):** active customers with near-identical names in the same country and postal code, with the same tax number 1, or with the same telephone number. Also contact persons of the same customer with the same first name and a near-identical last name. Name, tax number and telephone values are never echoed into fix texts.

Already covered elsewhere, so not repeated: the account group to Business Partner grouping mapping (CVIC_CUST_TO_BP1) is checked by the accounts receivable and business partner packs. The Incoterms pair rule (INCO1 with INCO2), deletion and block hygiene between KNA1, KNB1 and KNVV, and the referentials for ZAHLS, ZUAWA, FDGRV, XAUSZ, ZWELS and MANSP already existed.

Fields asked for in the review that do not exist in the dictionary, so no rule was written for them: KNB1.MAHNA (the dunning procedure lives in KNB5.MAHNA), KNVV.INCO2_L and KNVV.INCOV (Incoterms 2010 location fields, not in the extracted ECC tables), and KNA1.CVP_XBLCK. Check tables that are not in the dictionary: TVKOS, TPAKD, TPAER, KNVH, TVLV, KNEX, TFKTAXNUMTYPE, TVKN, TVST, TVSWZ, TBRC, TVGRP, TVKBZ, TVKGR, T151T, TKUPA, T047B, T040A, TVSAK, TVZBT, T691F, TVIP, T687, TVV1 and TVV2.

Gaps left for batch 4 were handled in batch 4 (below), except those listed there.

## Batch 4: sales area company code, repeated partners and wrong-purpose text (SDCM1283-SDCM1289)

Batch 4 adds 7 rules. Tests are in `tests/test_customer_depth_rules_r5.py`.

- **Sales area without company code (SDCM1283):** an `exists_check` from KNVV (customer, sales organisation) to KNB1 joined to TVKO on BUKRS. It replaces the two-hop join batch 3 judged inexpressible. Sales areas and company code records flagged for deletion are skipped.
- **Repeated partner (SDCM1284):** the same partner in the same function and sales area on two KNVP rows that differ only in the PARZA counter. Both rows are flagged.
- **Wrong-purpose text (SDCM1285-SDCM1289):** names 1 to 4 and the search term (KNA1) containing DO NOT USE, OBSOLETE, DUPLICATE, BLOCKED and similar, on customers that are neither blocked (SPERR) nor flagged for deletion (LOEVM). Already handled records are skipped, because the flag is then real.

Already covered, so not repeated: partner existence, blocked partners, payer, bill-to, ship-to and sold-to checks (SDCM051-054, SDCM200-205, SDCM228-233, SDCM741-745), and the PARZA counter format (SDCM1016). Mandatory partner functions per sales area are covered by those rules and by TVTA/TPAER-driven config that is not in the dictionary.

Gaps left for batch 5 were handled in batch 5 (below), except those listed there.

## Batch 5: customer hierarchy, number ranges and CVI contacts (SDCM1302-SDCM1310)

Batch 5 adds 9 rules. Tests are in `tests/test_customer_depth_rules_r6.py`. KNVH was added to the ECC dictionary and to the sd_customer_master extraction. New join edges: KNA1 to KNVH (KUNNR), KNA1 to T077D (KTOKD) and T077D to NRIV (NRRANGENR = NUMKR, filtered to OBJECT DEBITOR).

A hierarchy node is a customer in a sales area, so `hierarchy_check` gained `id_qualifiers` and `parent_qualifiers`. With them the walk keys a node on KUNNR, VKORG, VTWEG and SPART, and its parent on HKUNNR, HVKORG, HVTWEG and HSPART. Without them a customer in two sales areas would look like a loop.

- **Hierarchy loop (SDCM1302):** a node that reaches itself by following its parents within one hierarchy type (HITYP). Only current assignments (DATBI open-ended) of customers not flagged for deletion are walked.
- **Parent node missing (SDCM1303):** the parent customer and sales area do not exist in KNVV. A parent that is missing from KNA1 is also missing from KNVV, so this one rule covers both and the node is not flagged twice.
- **Parent sales area flagged for deletion (SDCM1304):** the parent exists in KNVV but carries LOEVM. Disjoint from SDCM1303.
- **Node sales area flagged for deletion (SDCM1305):** the node's own sales area carries LOEVM while the hierarchy assignment is still current. KNVH has no deletion flag of its own, so this is how a deleted node shows up.
- **Node sales area missing (SDCM1306):** the node's customer and sales area do not exist in KNVV. Disjoint from SDCM1305.
- **Overlapping validity (SDCM1307):** two assignments of the same node in the same hierarchy type whose DATAB to DATBI periods overlap.
- **Validity ends before it starts (SDCM1308):** DATBI earlier than DATAB. These rows are out of scope for SDCM1307, so they are not flagged twice.
- **Customer number outside its number range (SDCM1309):** KNA1.KUNNR lies outside NRIV FROMNUMBER to TONUMBER of the range assigned to the account group in T077D.NUMKR. Supplier ranges (OBJECT KREDITOR) are ignored. The comparison is on the internal, zero-padded number, which is how both fields are stored.
- **Contact without CVI contact link (SDCM1310):** a KNVK contact person of a converted customer has no CVI_CUST_CT_LINK row under that customer's business partner. Customer Vendor Integration then cannot create the contact person relationship.

Gaps left after batch 5:

- **BUT050 against KNVK:** there is no direct key between them. The path is KNVK.PARNR to CVI_CUST_CT_LINK (PARTNER_GUID, PERSON_GUID), then BUT000 by GUID, then BUT050 PARTNER1 and PARTNER2. The engine has no multi-hop GUID join, so no joins.yaml edge was added. SDCM1310 checks the CVI link itself, and the business partner pack (BP237-BP239) checks link integrity.
- **Contacts of customers not yet converted:** SDCM1310 also fires when the customer itself has no CVI_CUST_LINK row. The root cause is reported by the S/4 readiness pack.
- **KNVH field coverage:** KNVH is not yet in `scripts/field_coverage.py`. KNVH.GRPNO, BOKRE, PRFRE and HZUOR are not checked by a rule (KNA1.HZUOR is, by SDCM1005). Handled in batch 6.
- **Number ranges extracted with leading zeros stripped:** SDCM1309 compares stored values as text. An extractor that applies the ALPHA output conversion would break numeric ranges.

Field sweep of KNA1, KNB1, KNVV, KNVP, KNVI, KNB5 and KNBK: every extracted field is already named by at least one rule, and the remaining candidates (ALTKN, KNRZA, KNRZB, FISKN, WERKS, KNRZE) already have rules (SDCM519, SDCM525, SDCM818, SDCM819, SDCM1005, SDCM1117). No new sweep rules were needed.

## Batch 6: customer hierarchy field depth and hierarchy-to-sales-area deltas (SDCM1311-SDCM1316)

Batch 6 adds 6 rules. Tests are in `tests/test_customer_depth_rules_r7.py`. KNVH is now in `scripts/field_coverage.py`, and a join edge from KNVV to KNVH (KUNNR, VKORG, VTWEG, SPART) lets a hierarchy node read its own sales area.

- **Copy routine number (SDCM1311):** KNVH.GRPNO is NUMC3, so only up to three digits are valid.
- **Assignment to hierarchy (SDCM1312):** KNVH.HZUOR is NUMC2, the same check SDCM1005 makes for KNA1.HZUOR.
- **Rebate and pricing flags (SDCM1313, SDCM1314):** KNVH.BOKRE and KNVH.PRFRE are XFELD checkboxes, so only X or empty are valid.
- **Pricing and rebate relevance delta (SDCM1315, SDCM1316):** a current hierarchy node whose PRFRE or BOKRE differs from the same flag on its sales area (KNVV). VDH1N copies the flags when the node is assigned and does not follow later changes in XD02. Only current assignments (DATBI open-ended) of active customers and active sales areas are in scope. Nodes with no sales area are SDCM1306's finding and are not flagged twice.

Sweep of the other customer tables the extractor reads (KNVA, KNVD, KNKK, KNKA, UKMBP_CMS, UKMBP_CMS_SGM, KNAS, ADRC, ADR2, ADR3, ADR6, KNVK, TIBAN, CVI_CUST_LINK): every dictionary field is already named by at least one rule, so the field coverage report shows 100%. Company-code and sales-area extension deltas are covered by SDCM1252-SDCM1276, central-address deltas by SDCM413-SDCM424, and wrong-purpose text by SDCM1285-SDCM1289. No new rules were needed there.

Tables asked for in the review that are not in the ECC dictionary or the extraction, so no rule was written for them: KNVS (customer shipping data), KNZA (alternative payers) and KNEX (export control). The BP/CVI tables BUT000, BUT020, BUT100, BUT0BK and BUT050 belong to the business partner pack.

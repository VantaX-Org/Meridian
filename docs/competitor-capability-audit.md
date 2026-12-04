# Competitor capability audit: rules and intelligence

Date: 2026-12-03. Author: NXT Jidoku. Scope: the rule and intelligence layer of NXT Meridian
(profiling, rule mining, monitoring, matching, validation, scoring, stewardship), compared with
the enterprise data quality products below. UI, connectors and pricing are out of scope.

Product codes: INF = Informatica (IDMC Data Quality / Data Observability), ATA = Ataccama ONE,
SYN = Syniti (Knowledge Platform, ADMM = Advanced Data Migration), MDG = SAP Master Data
Governance, IS = SAP Information Steward, TRI = Precisely Trillium, COL = Collibra Data Quality,
TAL = Qlik Talend Data Quality.

## Method

- A competitor is listed only when its public documentation describes the capability. Sources
  are in the last section. Marketing pages, analyst blogs and community posts were not used as
  proof.
- Meridian status is "have" only with a file:line reference in this repository. "Partial" means
  the capability exists in a narrower form, which the row states. "Missing" means no code.
- "Before" is the status on origin/main 80bcc7649. "Now" is the status on this branch.
- Rank orders the open gaps by their effect on SAP data quality outcomes: 1 = largest effect on
  clean, loadable master data.

## Capability table

| # | Capability | Competitors (documented) | Before | Now | Evidence |
|---|---|---|---|---|---|
| 1 | Column profiling (fill, distinct, top values, lengths) | COL, INF, IS, TAL, TRI, ATA | have | have | checks/profiling.py:124 `profile_series` |
| 2 | Pattern / shape discovery | COL, TAL, INF | have | have | checks/profiling.py:99 `shape_of`, :104 `_shapes`; format mining in checks/house_rules.py:359 |
| 3 | Functional dependency and key discovery | TAL, IS, TRI | partial | have | checks/profiling.py:264 `discover_dependencies`; unique-key mining checks/house_rules.py:272 `unique_rule` (this PR) |
| 4 | Relationship (foreign key) discovery from data | TAL, IS | partial | partial | Declared relations only: checks/types/referential_check.py:6, api/services/stewardship.py:41 `relationships`. No inference of unknown keys |
| 5 | Rule mining from data | ATA, INF, MDG, COL | partial | have | checks/house_rules.py:359 `mine_frame` (dependency, value set, format, range); required and unique kinds checks/house_rules.py:260, :272 (this PR) |
| 6 | Volume anomaly (row count drop or spike) | ATA, INF, COL | have | have | api/services/learned_monitors.py:199 |
| 7 | Freshness | ATA, COL | have | have | checks/types/freshness_check.py:9 |
| 8 | Distribution drift (value mix shift) | none documented as such; COL partial | missing | have | api/services/anomaly_shifts.py:33 `psi`, :94 `shift_rule` (this PR) |
| 9 | Numeric outliers | COL (IQR) | have | have | checks/outliers.py:46 `_modified_z` (robust z-score within peer groups) |
| 10 | Schema change detection | ATA, COL | partial | partial | Missing columns only: workers/tasks/ai_sync_quality.py:106. Added or retyped columns are not reported |
| 11 | Fuzzy and phonetic matching | INF, SYN, TRI, TAL, MDG, COL, ATA | have | have | api/services/match_engine.py:47 `_phonetic_scorer`; api/services/merge_explain.py:176 `SAP_COMPARATORS` |
| 12 | Candidate blocking (keys, windows, phonetic keys) | TRI, TAL, SYN | partial | have | workers/tasks/run_match.py:193 `key_pass`, :211 `phonetic_pass` (this PR), :224 `neighbour_pass` |
| 13 | Match clustering (transitive groups) | TRI, INF, TAL | partial | partial | Pairwise scores and steward merge decisions: workers/tasks/populate_stewardship_queue.py:313. No transitive cluster id on match groups |
| 14 | Survivorship | MDG, TAL, INF | have | have | api/services/survivorship.py:108 `apply_most_recent` and siblings; api/services/golden_record_engine.py:140 `trusted_winner` |
| 15 | Standardisation | INF, TRI, IS | have | have | api/services/standardisers.py:9 `title_case`, :37 `legal_suffix` |
| 16 | Address verification against postal reference data | INF, TRI, ATA | partial | partial | Postcode format per country only: checks/types/country_format_check.py:12. No street or locality reference file |
| 17 | ISO and SAP reference code lists | ATA, TAL | have | have | api/services/reference_data.py:69 `by_id` |
| 18 | Tax number and IBAN checksums | INF (IBAN); VAT checksum not documented for any listed product | partial | have | IBAN checks/types/format_check.py:19 `valid_iban`; EU VAT checksums for 15 member states checks/types/format_check.py:506 `valid_eu_vat` (this PR); rules BKT286 and BKT287 in checks/rules/ecc/banking_tax.yaml |
| 19 | Third-party data enrichment (firmographics, geocodes) | ATA, TRI | missing | missing | None |
| 20 | Cross-field and cross-object rules | MDG (BRFplus), COL (SQL), SYN | have | have | checks/types/cross_field_check.py:100 |
| 21 | Dimension scorecards | MDG, IS, ATA | have | have | api/services/scoring.py:25 `scoring_dimension`, :31 |
| 22 | Thresholds and alerts | MDG, ATA, INF, COL | have | have | api/services/contract_enforcement.py:28 `effective_thresholds`; api/services/drift_alerts.py:100 `process`; api/services/chat_alerts.py:127 `notify` |
| 23 | Score trends over runs | COL, IS, ATA | have | have | api/services/score_delta.py:35; api/services/workbook_report.py:272 `_trend_sheet` |
| 24 | Steward workflow and queues | TAL, MDG, ATA, SYN (ADMM) | have | have | workers/tasks/populate_stewardship_queue.py:313 `populate_queue` |
| 25 | Learning from steward decisions | ATA, INF, COL | have | have | workers/tasks/fix_mining.py:38; api/services/match_calibration.py:24 `calibrate`; checks/self_tune.py:81 `propose` |
| 26 | Lineage | COL, ATA, IS | have | have | api/services/field_lineage.py:35; api/services/run_lineage.py:21 |
| 27 | Data contracts | COL | have | have | api/services/contract_enforcement.py:42 `object_breaches` |
| 28 | Explainability of findings and matches | ATA, COL | have | have | api/services/merge_explain.py:218 `explain_pair`; checks/root_cause.py:110 `classify_root_cause` |
| 29 | Prebuilt SAP rule packs | ATA (SAP accelerator), MDG, IS, SYN | have | have | 87 rule files under checks/rules (for example checks/rules/ecc/banking_tax.yaml) |
| 30 | Migration readiness reporting | SYN, ADMM | have | have | api/services/s4_readiness.py:22 `pack`; api/services/readiness_certificate.py:32 `GateRefused` (readiness gate) |
| 31 | Real-time validation at entry (firewall) | MDG, INF | have | have | api/routes/dq_firewall.py:463 `/validate` |
| 32 | Numeric distribution drift (quantiles) | COL partial | missing | partial | Categorical PSI only (row 8). Stored profiles hold no quantiles, so numeric drift is not measured |

Totals now: 26 have, 5 partial, 1 missing (32 capabilities).
Totals before this branch: 21 have, 8 partial, 3 missing.

## Built in this branch

1. Distribution drift (row 8). `psi` computes the Population Stability Index between the previous
   and current value mix of a field. Bands follow the standard reading: under 0.1 stable, 0.1 to
   0.25 moderate, 0.25 and over significant. Meridian raises a `distribution_shift` anomaly from
   0.25 and marks it high from 0.5. Each anomaly carries the PSI value, the movers and the
   previous count as evidence. The anomaly is informational: `shift_rule` returns no rule for it,
   so a shift alone never creates a failing check. Route:
   api/routes/aletheia_anomaly_rules.py. Migration 188 widens `field_shift_anomalies_kind_check`.
2. Required and unique rule mining (rows 3 and 5). The house rule miner now proposes:
   - `required`: a field that at least 95% (and under 100%) of records fill, from 1000 rows.
   - `unique`: a CHAR field whose filled values are at least 95% distinct, from 1000 filled values.
   Only fields that the SAP dictionary knows are mined. Keys, one-character flags and sensitive
   fields are skipped. Counting is chunk-invariant, so a chunked extract gives the same proposals
   as one frame. Each proposal carries confidence, violation count and sample record keys.
   Migration 188 adds both kinds to `ck_learned_rule_kind`.
3. EU VAT checksums (row 18). The `eu_vat` validator checks the published check-digit
   algorithms for AT, BE, DE, DK, EL (GR), FI, FR, HR, IT, LU, NL, PL, PT, SE and SI. Every
   algorithm was verified against published valid examples. Two new rules use it:
   - BKT286: vendor VAT registration number (LFA1.STCEG), scoped by LFA1.LAND1.
   - BKT287: customer VAT registration number (KNA1.STCEG), scoped by KNA1.LAND1.
   Both are in checks/rules/ecc/banking_tax.yaml and carry a basis, SAP impact, fix map and
   record fix template. Fixtures use published test numbers only.
4. Phonetic blocking (row 12). A new `phonetic` match pass pairs records whose name tokens share
   Metaphone codes inside one country. It finds spelling variants that sort far apart ("Philips"
   and "Fillips"), which the sorted-neighbourhood window misses. It reuses `key_pass`, so
   placeholders and oversized groups are handled the same way. It is on for customers (KNA1.NAME1
   within KNA1.LAND1) and business partners (BUT000.NAME_ORG1 within ADRC.COUNTRY). It uses
   jellyfish, which is already a production dependency.

Tests: tests/test_anomaly_shifts.py, tests/test_anomaly_shift_routes.py,
tests/test_house_rules.py, tests/checks/test_format_eu_vat.py, tests/test_eu_vat_rules.py,
tests/test_match_depth.py. The rule count in tests/checks/test_ecc_remaining_rules.py moves from
268 to 270 for banking_tax.

## Open gaps, ranked by effect on SAP data quality

1. Match clustering (row 13). Pairs are scored and reviewed one by one. Three records that are
   the same vendor become up to three pair decisions instead of one group. Next step: union the
   accepted pairs into groups with a stable cluster id, then feed survivorship per group.
2. Address verification (row 16). Only postcode format is checked. Street, city and postcode
   consistency needs a licensed postal reference file per country. That is an external data
   dependency, so it was not built here.
3. VAT checksums for the remaining member states (row 18). ES, IE, CZ, SK, HU, LT, LV, EE, CY, MT,
   RO and BG get a shape check only. Their algorithms were not added because they could not be
   verified against published examples in this pass. No algorithm was guessed.
4. Relationship discovery (row 4). Referential checks run on known SAP relations. Inference of
   undocumented links (for example Z-table keys) is not built. The SAP dictionary already holds
   check tables, so the value is lower than on non-SAP sources.
5. Schema change (row 10). Missing columns are reported. Added or retyped columns between two
   extracts are not. Low effect: extracts are driven by the dictionary and the workbook columns.
6. Numeric distribution drift (row 32). Needs quantiles stored in the field profile first.
7. Third-party enrichment (row 19). Needs an external data provider and a licence decision.

## Sources

- Ataccama rule suggestions: https://docs.ataccama.com/one/latest/data-quality/rule-suggestions.html
- Informatica Data Observability: docs.informatica.com, Cloud Data Quality, data-observability.html
- SAP MDG rule mining: learning.sap.com, "Introducing rule mining"
- SAP MDG quality scores and dimensions: learning.sap.com, "Master data quality evaluations, scores and dimensions"
- Collibra outliers, duplicates, patterns: productresources.collibra.com, co_outliers.htm, co_dupes.htm, co_patterns.htm
- Precisely Trillium window keys: help.precisely.com, "Constructing Window Keys"
- Qlik Talend match group and functional dependency analysis: help.qlik.com, tmatchgroup-standard-properties and functional-dependency-analysis
- Syniti match overview: https://skthelp.syniti.com/docs/match-overview

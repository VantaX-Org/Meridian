# Meridian Phase 2, Wave 2 (Semantic layer): build specification

Author: NXT Meridian
Date: 2026-12-23
Branch: `feat/phase2-w2` (from the Wave 1 specification commit; Wave 1 is merged before Wave 2 builds, migration head 200)
Status: ready to build. This document is the contract for the build lanes in section 17. It contains no production code.

Wave 2 gives rule results a real identity (which rule, which revision of it, on which snapshot) and builds three features on that identity and on the Wave 1 ledger and columnar engine: rules that measure their own precision and step back when they are wrong too often, a forecast of key and number collisions before organisations or systems are merged, and governed normalisation of units of measure and material descriptions with a word list that grows from steward decisions.

---

## 1. What was verified in the code, and what differs from the brief

Every statement here was read in the worktree. Builders must re-check line numbers. Wave 1 exists in this worktree as a specification only (`docs/phase2/W1-foundation-spec.md`); every Wave 1 name used below is taken from that document and must be re-checked against the merged code.

| Topic | Verified fact |
|---|---|
| Rule hash today | `checks/runner.logic_hash(rule)` (line 785) hashes the effective rule without the runner's `_` keys through `checks/lifecycle.rule_hash` (line 78, first 16 hex of sha256 over sorted JSON). `run_checks` writes it to `result.details["rule_hash"]` at `checks/runner.py:923`. It is not a column. Readers: `api/routes/run_timeline.py:643` (`details->>'rule_hash'`), `api/services/score_delta.py:79`. |
| Rule versions | `rule_versions` is created by migration 057, not 054 (the docstring of `checks/lifecycle.py` and the brief both say 054; 054 adds `finding_records.field_values`). Columns: `rule_id`, `version` (integer), `body`, `state` (`draft`, `in_review`, `active`, `retired`), one active version per rule. A shipped rule has no row; its identity is its content hash plus the application version (`lifecycle.shipped_info`). |
| Findings | `findings` is unique on `(version_id, check_id, tenant_id)`; the insert is one `executemany` in `workers/tasks/run_checks.py` (about line 437) with `ON CONFLICT ... DO UPDATE`. A re-analysis runs on the same version (`reanalyse=True`), so `version_id` already names the data; what is missing is the link to the sealed manifest. |
| Scoring exclusions | `lifecycle.for_scoring(results, rules, records)` drops suppressed rules from the score and marks `details.suppressed`. `run_checks.feed()` keeps suppressed rules out of root-cause clusters and the clean-record tracker (lines 909 and 912). Suppressions are part of the rule set fingerprint (`governance["_suppressed"]`, line 821). |
| Precision today | `api/services/pilot_scorecard.rate_rules` computes precision per rule from `record_issues.steward_verdict` with `MIN_REVIEWED = 10` and `TARGET_PRECISION = 0.9`. `checks/self_tune.propose` drafts an exclusion or a one-step severity downgrade as a draft rule version; `GET /rule-tuning` and `POST /rule-tuning/{id}/draft` live in `api/routes/rules.py` (line 664 onward). Nothing demotes a rule by itself and nothing chooses which records to review. |
| Wilson interval | `api/services/fix_calibration.wilson(k, n, z=1.96)` and `MIN_N = 30`. Reused, not copied. |
| Owners | `data_owners` (`kind IN ('object','rule','system')`, `ref`, `owner_user_id`, `steward_user_id`). In-app notifications through `api/services/notifications.create_notification_sync`. |
| Golden keys | `api/services/golden_keys.py` (37 lines): `qualify`, `plain`, `contribution_systems`, `pick_key`. A key seen in a second system is stored as `<key>@@<system_id>`. Used by `workers/tasks/build_golden_records.py`, `workers/tasks/run_match.py` (`master_keys`), `api/services/golden_writeback.py`, `api/services/entry_duplicates.py`. It detects a cross-system key clash one record at a time, at golden build, and proposes nothing. |
| Merge | `api/services/mdm_merge.merge_master_records` merges two clusters of one domain, writes `mdm_merge_events`, and honours `mdm_pair_constraints` (`do_not_match`). `unmerge`, `undo_last_merge`, `revert_event` reverse it. No function says what a merge means for SAP numbers. |
| Number ranges | `api/services/config_intelligence/discovery._detect_number_ranges` (line 582) infers FI document ranges from `BELNR` prefixes and only names `NRIV` as the reference table. `NRIV` is not in `sap/extraction_registry.py` or `sap/spro_tables.py`, so it is never read today. |
| System pairs | `system_pairs` (migration 152) holds a source and target system per module with `key_map`. `transfer_value_mappings` (migrations 048, 075, 130) holds confirmed source to target value maps with maker and checker. `api/services/system_compare.py` translates a key field through those maps before matching. |
| Normalisers | `api/services/standardisers.sap_uom` is a fixed 27-entry map; `material_description` upper-cases and applies seven fixed abbreviations. `api/services/country_normalisers.py` holds phone, postcode and tax normalisers with the `NormResult` contract. `api/services/cleaning_engine.CleaningEngine.detect_standardisation_issues` (line 211) applies them row by row with `df.iterrows()` and writes `cleaning_queue` candidates with `category = 'standardisation'` and `rule_id = None`. |
| Unit tables | `sap/field_status_config.conversion_maps` already builds the `CUNIT` map from the system's own `T006A` (`MSEHI`, `MSEH3`, `SPRAS`), English first. `checks/frames.internal_format` applies it. Live configuration tables are stored as `config_snapshots` rows (`config_table`, `config_data`), read by `run_checks._live_config_frames`. |
| Glossary | `glossary_terms` (unique on tenant, `sap_table`, `sap_field`) is the business glossary of fields. It is not a word list for descriptions. Wave 2 adds a separate table and shows both on the glossary screen. |
| Cleaning decisions | Approve, reject and apply of a cleaning proposal are in `api/routes/cleaning.py` (`override_data` carries a steward's edited value). They write `cleaning_queue`, not `record_issue_events`, so the Wave 1 ledger does not see them. |
| SAP dictionary | Present under `sap/dictionaries/ecc6/tables`: `NRIV`, `T006`, `T006A`, `T134`, `T077D`, `T077K`, `TB001`, `MARA`, `MAKT`, `MARM`, `MARC`, `MARD`, `MBEW`, `KNA1`, `KNB1`, `LFA1`, `LFB1`, `BUT000`, `T001K`, `T001W`, `T023T`, `CVI_CUST_LINK`, `CVI_VEND_LINK`. Absent: `T006B`, `T006D`, `T134T`, `TNRO`. `sap/dictionaries/s4hana/tables` holds `MATDOC` only. |
| Registry defects found | `sap/extraction_registry.py` lists `MTBEZ` under `T134` and `sap/spro_tables.py` lists `MSEHL` under `T006`. Neither field is in that table's dictionary entry. Wave 2 does not cite them and does not fix them (out of scope; reported in section 18). |
| Frontend | Rules screen views: `drafts`, `learned`, `coverage`, `packs`, `fix-drafts`, `library` (`frontend/ui/screens/rules/Rules.tsx`). Rule detail has five tabs already (`Rule.tsx` line 77). `/load/compare` lists pairs (`Pairs.tsx`), a pair has three tabs (`Pair.tsx` line 121). `/mdm/glossary` is `ui/screens/mdm/catalogue/GlossaryScreen.tsx`, no tabs. The cleaning queue (`ui/screens/work/CleaningQueue.tsx`) already has nine tabs. |

---

## 2. Design decisions in one page

1. **A rule result names its rule three ways, as columns:** `check_id` (already), `rule_hash` (the logic that ran) and `rule_revision` (a readable number per tenant and rule that goes up when the hash changes). It names its data by `version_id` (already) and `snapshot_id` (the sealed manifest).
2. **Precision is measured per rule revision.** Evidence against an old revision never condemns a new one. A changed rule starts clean.
3. **Precision comes from the decision ledger.** Not an issue (`reject`) is a false positive. `accept`, `fix_value` and `waive` are real. Only decisions that still stand count (`decision_current`).
4. **A rule is demoted only when the evidence is strong:** the upper end of the Wilson interval is below the floor, on enough decisions, from more than one person. Otherwise the demotion is a proposal a person confirms.
5. **No floor, no demotion.** The floor is a tenant decision with a name and a date on it. Until one is agreed the feature measures and queues reviews and changes nothing.
6. **Advisory means the rule still runs and its records are still reviewable,** but it does not count in the score, the gates, the clean-record count, the service levels or automatic assignment. A hidden rule could never earn its way back.
7. **The review queue is a sampler.** It picks the rules where a few more decisions would settle the question, and inside a rule it picks records in a keyed pseudo-random order spread across context values, so the measured precision is not biased by stewards doing the easy records first.
8. **A key forecast is a scenario plus a run.** Row-level results are Parquet objects read through the Wave 1 columnar engine; Postgres holds scenarios, summaries, mapping rules and the exceptions a person decided.
9. **Whether two records are the same thing is not decided twice.** The forecast reads golden clusters, match scores and pair constraints first and falls back to exact identity fields. A steward merge writes the mapping it implies.
10. **Mapping is rules first, exceptions second.** A strategy per source group (keep, offset, external range, new internal numbers) covers the bulk; per-record overrides cover what a person decided.
11. **Units come from the system's own unit tables.** The fixed map in `standardisers.py` becomes a seeded fallback. A unit is never mapped to a code the system does not hold.
12. **A description template is governed like a rule:** draft, in review, active, retired, with a second person approving. Normalisation only ever writes a proposal to the existing cleaning queue.
13. **The word list grows by proposal.** Learning counts what stewards typed and what they accepted or rejected; a person activates a learned word. Nothing learned applies itself.
14. **Wave 1 tables and triggers are not altered.** The ledger's columns, hash functions and capture triggers stay as they are.

---

## 3. Settings and feature flags

Add to `api/config.py` (`Settings`, with `validation_alias`) and `.env.example`. Workers read the same variables.

| Variable | Default | Meaning |
|---|---|---|
| `MERIDIAN_RULE_IDENTITY` | `true` | Write `rule_hash`, `rule_revision`, `snapshot_id` on findings and keep `rule_revisions`. |
| `MERIDIAN_RULE_TUNING` | `shadow` | `off` (measure nothing), `shadow` (measure, queue reviews, record what would be demoted, change nothing) or `on`. |
| `MERIDIAN_RULE_TUNING_DEMOTE_CRITICAL` | `false` | When false a critical rule is never demoted by the engine; it gets a proposal. |
| `MERIDIAN_REVIEW_QUEUE` | `true` | Fill the review queue. |
| `MERIDIAN_REVIEW_QUEUE_PER_STEWARD` | `20` | Pending queue items per assignee. |
| `MERIDIAN_REVIEW_QUEUE_PER_RULE` | `10` | Pending queue items per rule. |
| `MERIDIAN_KEY_FORECAST` | `true` | Allow key forecast runs and write merge mappings. |
| `MERIDIAN_KEY_FORECAST_HEADROOM` | `0.2` | Share of spare capacity a target internal range must keep after absorbing source records. |
| `MERIDIAN_NORMALISE` | `true` | Use the system unit tables, templates and word list in the cleaning run. When false the cleaning run behaves as before Wave 2. |
| `MERIDIAN_GLOSSARY_LEARN` | `true` | Run the nightly learning task. |
| `MERIDIAN_GLOSSARY_MIN_SUPPORT` | `5` | Steward decisions a word needs before it is proposed. |

Tenant policy, key `rule_tuning.policy` in `tenant_settings` (read and written through `api/services/tenant_settings`):

| Field | Default when a floor is agreed | Meaning |
|---|---|---|
| `floor` | none (the screen suggests 0.80) | Precision below which a rule becomes advisory. Must be at most `pilot_scorecard.TARGET_PRECISION`. |
| `min_decisions` | `30` (`fix_calibration.MIN_N`) | Effective decisions a revision needs before it is judged. |
| `confidence` | `0.95` | Wilson interval level. `z = statistics.NormalDist().inv_cdf(0.5 + confidence / 2)`. |
| `min_actors` | `2` | Distinct people behind the decisions for an automatic demotion. |
| `bulk_cap` | `25` | Most decisions one person's one-minute burst adds to the count (section 6.2). |
| `agreed_by`, `agreed_by_label`, `agreed_at` | set by the endpoint | Who agreed the floor. |

---

## 4. Wave 1 interfaces this wave uses

Used as specified in Wave 1, never changed: `snapshot_manifests` (`id`, `version_id`, `manifest_sha256`), `snapshot_store.manifest`, `snapshot_store.current_objects`; `columnar.connect`, `columnar.table_view`, `columnar.register_rows`, `columnar.stream`, `columnar.copy_to` and its rules (no unbounded `.df()`, constant SQL with bound parameters, results as Arrow batches or `COPY`); `decision_ledger`, `decision_current`, `ledger.ACTIVE`, `ledger.tenant_key`, `ledger.head`; `purge.write_audit_row`; the checks slot locks of `run_checks`.

Two facts about the ledger matter here:

- `decision_ledger.rule_hash` is filled by the Wave 1 capture trigger from `findings.details->>'rule_hash'`. Wave 2 keeps writing that key in `details` so the trigger is untouched.
- `decision_current.ledger_id` can point at a `carry` or `anchor` row. The rule revision a person judged is the `rule_hash` of the newest row of the key with `origin IN ('steward','approval','review','backfill')`. Section 6.2 uses that row.

---

## 5. Part A: rule result identity

### 5.1 Columns and table (migration 210)

**`findings`** gains:

| Column | Type | Notes |
|---|---|---|
| `rule_hash` | text NULL | `checks.runner.logic_hash` of the effective rule. NULL on rows from before the upgrade until back-filled. |
| `rule_revision` | integer NULL | `rule_revisions.revision` for `(tenant, check_id, rule_hash)`. |
| `snapshot_id` | uuid NULL | `snapshot_manifests.id` of the version at run time. NULL when the version has no manifest. No foreign key, as in Wave 1. |
| `advisory` | boolean NOT NULL DEFAULT false | The rule was advisory in this run (section 6.4). |

Index `ix_findings_tenant_check_hash (tenant_id, check_id, rule_hash)`.

`finding_records` gains nothing: its primary key `(version_id, check_id, record_key)` joins to the finding, and a column on up to 5.3 million rows would buy no query.

**`rule_revisions`** (one row per tenant, rule and logic hash ever run)

| Column | Type | Notes |
|---|---|---|
| `id` | uuid pk | |
| `tenant_id` | uuid NOT NULL | RLS as every table |
| `check_id` | text NOT NULL | |
| `rule_hash` | text NOT NULL | `UNIQUE (tenant_id, check_id, rule_hash)` |
| `revision` | integer NOT NULL | 1, 2, 3 per rule. `UNIQUE (tenant_id, check_id, revision)` |
| `module` | text NOT NULL | |
| `source` | text NOT NULL | `CHECK IN ('shipped','tenant_version','authored','generated')` |
| `tenant_version` | integer NULL | `rule_versions.version` when a tenant version was active |
| `app_version` | text NULL | `api.services.version.APP_VERSION` |
| `first_version_id` | uuid NOT NULL | The run that first used it. No foreign key |
| `first_seen_at`, `last_seen_at` | timestamptz NOT NULL | |

All new tables in this wave: `tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE`, `ENABLE` and `FORCE ROW LEVEL SECURITY`, policy `<table>_rls` with `USING` and `WITH CHECK (tenant_id = current_setting('app.tenant_id')::uuid)`, as migration 152.

### 5.2 Where it is written

1. `checks/base.py`: `CheckResult` gains `rule_hash: Optional[str] = None`.
2. `checks/runner.py:923`: set `result.rule_hash = logic[i]` and keep `details["rule_hash"]` as it is.
3. `api/services/rule_identity.py` (new):

```python
def register(session, tenant_id: str, version_id: str, rules: list[tuple[dict, str]]) -> dict[tuple[str, str], int]
    # (rule, rule_hash) pairs of this run -> {(check_id, rule_hash): revision}; idempotent
def snapshot_id(session, tenant_id: str, version_id: str) -> str | None
def current(session, tenant_id: str, check_ids: list[str] | None = None) -> dict[str, dict]   # check_id -> newest revision row
def history(session, tenant_id: str, check_id: str) -> list[dict]
def backfill(session, tenant_id: str, batch: int = 50_000) -> dict
```

`register` takes `pg_advisory_xact_lock(hashtext('rule_revisions:' || tenant_id))`, copies the pairs into a temporary table, inserts the missing ones with `revision = COALESCE(max(revision) of the rule, 0) + row_number()` in one statement, updates `last_seen_at` of the rest, and returns the map. `source` is `authored` for an id not in `lifecycle.shipped_rules()`, `generated` for an id in `checks.runner.generated_rule_ids()`, `tenant_version` when the governance override carries a `body`, else `shipped`.

4. `workers/tasks/run_checks.py`: once per module, after its results are in, call `register` and set the revision on each finding row; read `snapshot_id` once per run; add the four columns to the `INSERT INTO findings` and to its `ON CONFLICT` update. `_restore_module` (checkpoint resume) reads `rule_hash` back from the column. All behind `MERIDIAN_RULE_IDENTITY`; when false the columns stay NULL and nothing else changes.
5. Readers move to the column with the old key as fallback: `api/routes/run_timeline.py:643` becomes `COALESCE(rule_hash, details->>'rule_hash')`. `score_delta` is fed by that query and needs no change.

### 5.3 Back-fill

`rule_identity.backfill`, run by the nightly task, 50,000 rows a batch: `findings.rule_hash` from `details->>'rule_hash'`; `snapshot_id` from `snapshot_manifests` on `version_id`; `rule_revisions` rows for the hashes found, numbered in order of the finding's `created_at`; then `rule_revision`. Not done in the migration, so the upgrade takes no long lock.

---

## 6. Part B: self-tuning rules (feature 7)

### 6.1 Tables (migration 211)

**`rule_precision`** (the measurement, rebuilt by `measure`; one row per rule revision)

| Column | Type | Notes |
|---|---|---|
| `tenant_id`, `check_id`, `rule_hash` | | Primary key of the three. `rule_hash = ''` holds decisions made before hashes were tracked |
| `revision` | integer NULL | |
| `module` | text NOT NULL | |
| `is_current` | boolean NOT NULL | The revision the rule runs with now |
| `real`, `reject` | integer NOT NULL | Standing ledger decisions, raw counts |
| `queue_real` | integer NOT NULL | Queue verdicts "real" with no ledger decision on the key (section 7.4) |
| `real_eff`, `reject_eff` | integer NOT NULL | After the bulk cap |
| `actors` | integer NOT NULL | Distinct `actor_user_id` |
| `precision` | numeric NULL | `real_eff / (real_eff + reject_eff)`; NULL at zero |
| `wilson_low`, `wilson_high` | numeric NULL | |
| `open_undecided` | integer NOT NULL | Open issues of the rule with no standing decision |
| `ledger_seq_at` | bigint NOT NULL | Ledger position measured at |
| `computed_at` | timestamptz NOT NULL | |

**`rule_demotions`** (current state and history)

| Column | Type | Notes |
|---|---|---|
| `id` | uuid pk | |
| `tenant_id`, `check_id`, `rule_hash`, `module`, `severity` | | |
| `state` | text NOT NULL | `CHECK IN ('shadow','proposed','advisory','restored','dismissed')` |
| `restore_reason` | text NULL | `CHECK IN ('rule_changed','precision_recovered','manual')` |
| `floor`, `precision`, `wilson_low`, `wilson_high` | numeric | The evidence at the time |
| `n_eff`, `actors` | integer | |
| `ledger_seq_at` | bigint | |
| `proposed_because` | text NULL | `critical`, `single_actor`: why the engine did not demote by itself |
| `hold_n` | integer NULL | After a person restores or dismisses: no new demotion of this revision until `n_eff` reaches this |
| `decided_by` | uuid NULL | |
| `decided_by_label`, `note` | text NULL | |
| `notified_at` | timestamptz NULL | |
| `created_at`, `updated_at`, `ended_at` | timestamptz | |

`UNIQUE (tenant_id, check_id) WHERE state IN ('shadow','proposed','advisory')`: one live row per rule. Index `(tenant_id, state)`.

**`rule_review_queue`** (section 7)

| Column | Type | Notes |
|---|---|---|
| `id` | uuid pk | |
| `tenant_id`, `check_id`, `rule_hash`, `module` | | |
| `issue_id` | uuid NOT NULL | `REFERENCES record_issues(id) ON DELETE CASCADE`. The record key is read through the issue and is not copied, so an erasure needs no extra step |
| `stratum` | text NULL | One context code, such as `MARA.MTART=DIEN`. Codes only, as `checks/record_context.py` guarantees |
| `reason` | text NOT NULL | `CHECK IN ('unrated','near_floor','stratum','recheck')` |
| `priority` | numeric NOT NULL | |
| `order_key` | text NOT NULL | Section 7.3 |
| `assigned_to` | uuid NULL | `REFERENCES users(id) ON DELETE SET NULL` |
| `status` | text NOT NULL DEFAULT 'pending' | `CHECK IN ('pending','decided','confirmed_real','skipped','expired')` |
| `decided_by` | uuid NULL | |
| `decided_by_label`, `note` | text NULL | |
| `created_at`, `decided_at` | timestamptz | |

`UNIQUE (tenant_id, issue_id) WHERE status = 'pending'`. Indexes `(tenant_id, assigned_to, status, priority DESC)` and `(tenant_id, check_id, status)`.

Also `CREATE INDEX ix_record_issues_check_open ON record_issues (tenant_id, check_id) WHERE status IN ('open','in_progress')`, for the candidate read of section 7.3.

### 6.2 Measuring precision

`api/services/rule_precision.py`:

```python
REAL = ("accept", "fix_value", "waive")
FALSE_POSITIVE = ("reject",)

def policy(session, tenant_id: str) -> dict                                   # defaults filled; floor None when not agreed
def set_policy(session, tenant_id: str, body: dict, actor) -> dict            # validates, stamps agreed_by, audits 'rule_tuning.policy'
def z_of(confidence: float) -> float
def interval(real: int, n: int, confidence: float) -> tuple[float, float]     # fix_calibration.wilson(real, n, z_of(confidence))
def measure(session, tenant_id: str, check_ids: list[str] | None = None) -> int   # rules measured; upserts rule_precision
def evidence(session, tenant_id: str, check_id: str) -> dict | None           # the counts a demotion is judged on
def list_rules(session, tenant_id: str, *, state: str | None = None, module: str | None = None,
               limit: int = 50, after: str | None = None) -> dict
def detail(session, tenant_id: str, check_id: str) -> dict | None             # evidence, revisions, demotion history
```

`measure`, set-based SQL in Postgres:

1. **Standing decisions.** `decision_current` of the tenant with `decision IN ledger.ACTIVE` and a scope that does not start with `sandbox:`.
2. **Judged revision.** For each, the newest `decision_ledger` row of the same `(scope, check_id, key_hash)` with `origin IN ('steward','approval','review','backfill')` gives `rule_hash` (NULL becomes `''`), `actor_user_id` and `decided_at`. The index `ix_decision_ledger_key` serves it.
3. **Class.** `reject` is a false positive. `accept`, `fix_value`, `waive` are real.
4. **Bulk cap.** Group by `(check_id, rule_hash, class, actor_user_id, date_trunc('minute', decided_at))`. A group adds `LEAST(count, bulk_cap)` to the effective count. One person signing off 5,000 records in one action is one judgment about a pattern, not 5,000 independent trials; the cap stops a single click from carrying a demotion. Raw counts are kept beside the effective ones.
5. **Queue verdicts.** `rule_review_queue` rows with `status = 'confirmed_real'` whose issue has no standing decision add to `queue_real` and to `real_eff` (one each; they are single judgments).
6. **Interval.** `interval(real_eff, real_eff + reject_eff, confidence)`.
7. **Current revision.** `is_current` from `rule_identity.current`.

`evidence(check_id)` is the current revision's row. While the rule's current revision is 1, the `''` row (decisions from before tracking) is added to it: those decisions were made on the only logic the tenant has run. From revision 2 on they are history only.

What this precision is and is not, stated so nobody over-reads it: it is the share of human-judged records that were real, on records people chose or were given. It is not recall. An issue that a later run found fixed, with no human decision, is not counted (`pilot_scorecard` counts those; that scorecard is left as it is, section 18).

### 6.3 Deciding a demotion

`api/services/rule_tuning.py`:

```python
def advisory_ids(session, tenant_id: str) -> set[str]                          # rules with a live 'advisory' row
def evaluate(session, tenant_id: str, mode: str) -> dict                       # opened, restored, proposed, shadow counts
def confirm(session, tenant_id: str, demotion_id: str, actor) -> dict          # proposed -> advisory
def restore(session, tenant_id: str, demotion_id: str, note: str, actor) -> dict   # advisory -> restored (manual)
def dismiss(session, tenant_id: str, demotion_id: str, note: str, actor) -> dict   # proposed or shadow -> dismissed
def notify_owners(session, tenant_id: str, demotion_ids: list[str]) -> int
```

`evaluate`, per rule with evidence, when the policy has a floor:

| Condition | `on` | `shadow` |
|---|---|---|
| No live row, `n_eff >= min_decisions`, `wilson_high < floor`, not held (`hold_n` unset or `n_eff >= hold_n`), severity not critical (or the flag allows it), `actors >= min_actors` | New row `advisory`; audit `rule.demoted`; owners notified | New row `shadow` |
| Same, but the rule is critical and the flag is false, or `actors < min_actors` | New row `proposed` with `proposed_because`; owners notified | New row `shadow` |
| Live row and the rule's current hash differs from the row's | `restored`, `restore_reason = 'rule_changed'`; audit `rule.restored` | Row closed the same way |
| Live `advisory` or `proposed` row and `wilson_low >= floor` | `restored`, `precision_recovered` | Same |
| Anything else | Nothing | Nothing |

The gap between demoting on `wilson_high < floor` and restoring on `wilson_low >= floor` is deliberate: a rule near the floor does not flip between runs.

A person's actions: `confirm` needs `approve`; `restore` and `dismiss` need `manage_rules` and a note. Both set `hold_n = n_eff + min_decisions`, so the same evidence does not demote the rule again the next night. Every action writes an audit row.

Without a floor `evaluate` returns `{"status": "no_floor"}` and writes nothing.

### 6.4 What advisory changes, exactly

In `workers/tasks/run_checks.py`, where `lifecycle.load_suppressions` is called (about line 716), also read `advisory = rule_tuning.advisory_ids(session)` when `MERIDIAN_RULE_TUNING = on`.

| Place | Change |
|---|---|
| Governance fingerprint (line 821) | Add `"_advisory": sorted(advisory)`. A change of the advisory set is a change of the rule set, so score comparison and checkpoint resume see it. The Wave 1 input bundle captures the governance dict, so a replay reproduces it. |
| The rule itself | Runs as before. Its finding has `advisory = true` and `details.advisory = {"since", "precision", "floor"}`. |
| Score | `lifecycle.for_scoring` gains a keyword `advisory: set[str] | frozenset = frozenset()`. Results of those rules are dropped from scoring and marked `details.advisory`, not `details.suppressed`. Both call sites (lines 989 and 1116) pass it. The critical caps and the 70 and 85 gates follow from the score. |
| Clean records and root-cause clusters (lines 909 and 912) | Treated as suppressed rules are: a record failing only advisory rules is clean. |
| Record issues | Tracked as before (`record_issues.track`), so stewards can still judge them. |
| Service levels and assignment | `api/services/triage.auto_assign` and `apply_sla` skip issues whose rule has a live `advisory` row (one `NOT EXISTS` on `rule_demotions`). |
| Work lists | Rows carry `advisory: true` from the same join; the screens show a chip and a filter. Default lists exclude advisory rows. |

A demotion takes effect at the next run. The current run's stored score is not recomputed (section 18, decision 6).

### 6.5 Owner notification

`notify_owners`: recipients are `data_owners` of `kind = 'rule'` and `ref = check_id` (owner and steward), else of `kind = 'object'` and `ref = module`, else every active user holding `manage_rules`. One in-app notification each through `create_notification_sync`, type `rule_demoted` (or `rule_demotion_proposed`, `rule_restored`), title naming the rule id, body "Stewards judged {reject} of {n} reviewed records not an issue. Precision {p}, agreed floor {floor}.", link `/rules?view=precision&rule=<check_id>`. Counts only; no record key or value. `notified_at` is stamped so a re-run does not notify twice.

### 6.6 Link to the existing self-tune

`checks/self_tune.propose` and `GET /rule-tuning` are unchanged. A demoted rule that has a self-tune proposal shows it beside the demotion, so the owner's next step (draft the tuned version) is one click. When the tuned version becomes active the hash changes and the rule is restored by the `rule_changed` row of the table above.

---

## 7. Part B continued: the review queue (active learning)

### 7.1 Purpose

Choose which records a steward should judge next so that the fewest decisions settle whether each rule is above or below the floor, and so that the decisions are a fair sample.

### 7.2 Which rules

`api/services/review_queue.py`:

```python
SEVERITY_WEIGHT = {"critical": 4.0, "high": 3.0, "medium": 2.0, "low": 1.0, "info": 0.5}

def rule_weight(e: dict, policy: dict, demoted: bool) -> tuple[str, float] | None    # (reason, weight); None when settled
def order_key(salt: str, record_key: str) -> str                                    # md5 hex of salt + record_key
def pick_records(candidates: list[dict], decided_by_stratum: dict[str, int], quota: int) -> list[dict]
def plan(session, tenant_id: str) -> dict                                           # refills the queue; idempotent
def close(session, tenant_id: str) -> dict                                          # decided and expired counts
def list_items(session, tenant_id: str, *, assignee: str | None, check_id: str | None, status: str = "pending",
               limit: int = 50, after: str | None = None) -> dict
def summary(session, tenant_id: str, user_id: str | None) -> dict
def verdict(session, tenant_id: str, ids: list[str], verdict: str, note: str | None, actor) -> dict   # 'real' | 'skip'
```

`rule_weight`, for a rule with at least one open undecided issue on its current revision:

| Case | Reason | Weight |
|---|---|---|
| Live `advisory` or `proposed` row | `recheck` | `1.0 * severity` (a demoted rule always gets reviews, so it can recover) |
| `n_eff < min_decisions` | `unrated` | `(1 - n_eff / min_decisions) * severity * log10(1 + open_undecided)` |
| The interval contains the floor, or contains `TARGET_PRECISION` | `near_floor` | `(wilson_high - wilson_low) * severity * log10(1 + open_undecided)` |
| The interval lies wholly above the target, or wholly below the floor with a live row already counted above | settled | None |

With no floor agreed, the target alone is used. Rules are taken in descending weight (ties by `check_id`), each with a quota of `min(MERIDIAN_REVIEW_QUEUE_PER_RULE, open_undecided)`, until the pending total reaches `MERIDIAN_REVIEW_QUEUE_PER_STEWARD` times the number of assignees. `recheck` rules are placed first and take at least one tenth of the budget.

### 7.3 Which records

For a chosen rule:

1. **Candidates:** `record_issues` of the rule with `status IN ('open','in_progress')`, last seen in the newest run of their scope, whose finding in that run has the rule's current `rule_hash`, with no standing decision and no pending queue row. Read at most 2,000, `ORDER BY md5(:salt || record_key)`. The salt is the hex of `HMAC-SHA256(ledger.tenant_key, b"review-queue")`, so the order is fixed per tenant, not guessable from the key, and the same on every plan run.
2. **Strata:** each candidate's context values, exactly the `(TABLE.FIELD, value)` pairs `self_tune._candidates` would consider (later key parts the rule resolves, and `record_issues.context` codes that are still context columns of the rule). `_candidates` is made public as `self_tune.candidates` with no change of behaviour. A record with none is in the stratum `(none)`.
3. **Pick** (`pick_records`): repeat until the quota is met: take the stratum value with the fewest decided plus already-picked records that still has an unpicked candidate (ties by value), and from it the candidate with the smallest `order_key`. This spreads reviews so each context value reaches `self_tune.MIN_SUPPORT`, which is what lets self-tune find an exclusion, and inside a value it is a uniform sample.
4. **Assign:** `COALESCE(record_issues.assigned_to, rule steward, object steward)` from `data_owners`; NULL goes to the shared pool. An assignee at the per-steward cap is skipped for this run.

### 7.4 Deciding from the queue

The queue adds no decision path of its own for the two outcomes that already exist:

- **Not an issue:** the existing `POST /work/decide` (`not_an_issue`). The Wave 1 trigger writes `reject`.
- **Fix it or accept the risk:** the existing flows. The trigger writes `fix_value`, `accept` or `waive`.

One outcome is new, because the ledger vocabulary has no light "yes, this is real, it will be fixed in due course" and waiting for a fix to pass approval would starve the measurement of positives:

- **Real issue:** `POST /review-queue/verdict` with `verdict = 'real'` sets the queue row to `confirmed_real`, sets `record_issues.steward_verdict = 'real'` where it is NULL (so self-tune sees it), and writes a `record_issue_events` row with `action = 'verdict'` (not captured by the ledger trigger, which takes `status` and `decision_*` only). Section 6.2 step 5 counts it until a ledger decision on the key replaces it.
- **Cannot judge:** `verdict = 'skip'` with a note; counts for nothing; the record is not queued again for this revision.

`close` (called at the start of every `plan` and of every list read for the caller's rows): a pending row whose key has a standing decision becomes `decided`; a pending row whose issue is resolved, whose rule hash is no longer current, or that is older than 30 days becomes `expired`.

---

## 8. Part C: key and number collision forecast (feature 3)

### 8.1 What it answers

Before two systems, company codes or plants are merged: which material, customer, vendor and business partner numbers would collide, which collisions are the same object held twice and which are two different objects under one number, which numbers do not fit the target's number ranges or will be reached by the target's internal counter later, how full each target range would be afterwards, and what mapping from old number to new number resolves it.

### 8.2 Objects and SAP fields

`api/services/golden_keys.py` gains one table of objects. Every table and field below is in `sap/dictionaries/ecc6/tables`.

| Object | MDM domain | Key | Group field | Group to range | Created on | Identity fields (exact, after normalisation) | Org segments |
|---|---|---|---|---|---|---|---|
| `material` | `material_master` | `MARA.MATNR` | `MARA.MTART` | `T134.MTART` to `T134.NUMKI` (internal) and `T134.NUMKE` (external); `T134.ENVOP` | `MARA.ERSDA` | `MARA.MTART`, `MARA.MEINS`, `MARA.MFRPN`, `MAKT.MAKTX` (same `MAKT.SPRAS`) | Plant: `MARC` (`MATNR`, `WERKS`), `MARD` (`MATNR`, `WERKS`, `LGORT`), `MBEW` (`MATNR`, `BWKEY`) through `T001W.BWKEY` |
| `customer` | `sd_customer_master` | `KNA1.KUNNR` | `KNA1.KTOKD` | `T077D.KTOKD` to `T077D.NUMKR` | `KNA1.ERDAT` | `KNA1.NAME1`, `KNA1.LAND1`, `KNA1.ORT01`, `KNA1.PSTLZ`, `KNA1.STCEG`, `KNA1.STCD1` | Company code: `KNB1` (`KUNNR`, `BUKRS`) |
| `vendor` | `accounts_payable` | `LFA1.LIFNR` | `LFA1.KTOKK` | `T077K.KTOKK` to `T077K.NUMKR` | `LFA1.ERDAT` | `LFA1.NAME1`, `LFA1.LAND1`, `LFA1.ORT01`, `LFA1.PSTLZ`, `LFA1.STCEG`, `LFA1.STCD1` | Company code: `LFB1` (`LIFNR`, `BUKRS`) |
| `business_partner` | `business_partner` | `BUT000.PARTNER` | `BUT000.BU_GROUP` | `TB001.BU_GROUP` to `TB001.NRRNG` | `BUT000.CRDAT` | `BUT000.TYPE`, `BUT000.NAME_ORG1`, `BUT000.NAME_LAST`, `BUT000.NAME_FIRST` | None in Wave 2 |

Number range intervals: `NRIV.OBJECT`, `NRIV.SUBOBJECT`, `NRIV.NRRANGENR`, `NRIV.TOYEAR`, `NRIV.FROMNUMBER`, `NRIV.TONUMBER`, `NRIV.NRLEVEL`, `NRIV.EXTERNIND`. Plant to company code: `T001W.BWKEY` to `T001K.BWKEY` and `T001K.BUKRS`. Customer and vendor to business partner, where the system holds the link: `CVI_CUST_LINK.CUSTOMER` and `CVI_VEND_LINK.VENDOR` with `PARTNER_GUID`, to `BUT000.PARTNER_GUID`.

The value of `NRIV.OBJECT` per object (`MATERIALNR`, `DEBITOR`, `KREDITOR`, `BU_PARTNER`) is a data value, not a dictionary field. It is held in one constant, `golden_keys.RANGE_OBJECTS`, and a tenant can override it through the setting `key_forecast.range_objects`. Lane B's first task is to confirm the four values and the join from the group field's range number to `NRIV.NRRANGENR` against a real extract. Where the join finds no interval, the forecast reports `range_state = 'unresolved'` for those keys and lists the group under `coverage.ranges_unresolved`. It never guesses an interval.

The MDM domain of each object is the module id the golden build uses; lane B confirms the four against `workers/tasks/build_golden_records.py` before relying on them.

### 8.3 Reading the configuration

`NRIV` is not read today. The spine adds it and the missing fields to the existing configuration registry, so they arrive as `config_snapshots` rows like every other configuration table:

| Table | Fields to read (all in the dictionary) |
|---|---|
| `NRIV` (new entry) | `OBJECT`, `SUBOBJECT`, `NRRANGENR`, `TOYEAR`, `FROMNUMBER`, `TONUMBER`, `NRLEVEL`, `EXTERNIND`. Only rows of the objects in `RANGE_OBJECTS`: selected at read where the reader takes a selection, else filtered before the snapshot is stored |
| `T134` | add `NUMKI`, `NUMKE`, `ENVOP` |
| `T077D`, `T077K` | add `NUMKR` |
| `TB001` | add `NRRNG` |
| `T006` | add `ZAEHL`, `NENNR`, `EXP10`, `ADDKO`, `ISOCODE`, `PRIMARY`, `ANDEC` (part D) |
| `T006A` | add `MSEH6`, `MSEHT` (part D) |

`NRIV.NRLEVEL` can run ahead of the last number really used when the range is buffered. The forecast therefore takes `issued_to = GREATEST(NRLEVEL, highest existing key inside the interval)`.

### 8.4 Scenario

A scenario names what would be merged into what.

| Kind | Source | Target | What is compared |
|---|---|---|---|
| `system` | One or more systems (optionally only the objects that have a segment in given company codes or plants) | One system | Numbers at client level, number ranges, then segments |
| `company_code` | Company codes of one system | One company code of the same or another system | Company code segments (`KNB1`, `LFB1`); numbers too when the systems differ |
| `plant` | Plants of one system | One plant of the same or another system | Plant segments (`MARC`, `MARD`, `MBEW`); numbers too when the systems differ |

Each side reads a sealed snapshot: the named version, or the newest version of the system that has a manifest when none is named. A side without a manifest cannot be forecast (HTTP 409).

### 8.5 Tables (migration 212)

**`key_merge_scenarios`**: `id`, `tenant_id`, `name` (`UNIQUE (tenant_id, name)`), `kind` (`CHECK IN ('system','company_code','plant')`), `target_system_id uuid NOT NULL REFERENCES sap_systems(id) ON DELETE CASCADE`, `target_version_id uuid NULL`, `target_org text NULL` (a `BUKRS` or `WERKS` value, required for the two org kinds), `sources jsonb NOT NULL` (`[{"system_id", "version_id" or null, "org": [values]}]`), `objects text[] NOT NULL`, `status` (`CHECK IN ('draft','forecast','agreed','archived')`), `agreed_by`, `agreed_by_label`, `agreed_at`, `created_by`, `created_at`, `updated_at`.

**`key_forecast_runs`**: `id`, `tenant_id`, `scenario_id` (cascade), `status` (`CHECK IN ('queued','running','done','failed')`), `inputs jsonb` (per side: `system_id`, `version_id`, `manifest_sha256`), `summary jsonb` (per object: counts by class and by range state), `ranges jsonb` (section 8.7), `segments jsonb` (section 8.8), `coverage jsonb` (`tables_missing`, `ranges_unresolved`, `identity_fields_missing`), `result_prefix text`, `result_sha256 text`, `task_id`, `error`, `requested_by`, `requested_by_label`, `created_at`, `finished_at`. Index `(tenant_id, scenario_id, created_at DESC)`.

**`key_mapping_rules`** (one strategy per object, source system and group): `id`, `tenant_id`, `scenario_id` (cascade), `object`, `source_system_id`, `group_value text NOT NULL` (the `MTART`, `KTOKD`, `KTOKK` or `BU_GROUP` value; `''` for all), `strategy` (`CHECK IN ('keep','offset','external_range','renumber_internal')`), `params jsonb` (`{"offset": n}`, `{"range": NRRANGENR, "offset": n}`, `{"range": NRRANGENR}`), `basis jsonb` (the counts behind the proposal), `status` (`CHECK IN ('proposed','confirmed','rejected')`), `proposed_by_label` (`system` or a user), `decided_by`, `decided_by_label`, `decided_at`, `created_at`. `UNIQUE (scenario_id, object, source_system_id, group_value)`.

**`key_mapping_overrides`** (per-record exceptions): `id`, `tenant_id`, `scenario_id` (cascade), `object`, `source_system_id`, `source_key`, `action` (`CHECK IN ('map_to_existing','new_number','keep','exclude')`), `target_key text NULL`, `origin` (`CHECK IN ('forecast','steward','merge')`), `merge_event_id uuid NULL`, `status` (`CHECK IN ('proposed','confirmed','rejected')`), `note`, `decided_by`, `decided_by_label`, `decided_at`, `created_at`. `UNIQUE (scenario_id, object, source_system_id, source_key)`.

Maker and checker on both mapping tables as `transfer_value_mappings` (migration 130): the person who confirms is not the person who proposed, unless the proposal is the system's.

### 8.6 Row-level results

Stored as Parquet, written by DuckDB `COPY`, at `staging/<tenant>/_keymaps/<run id>/<object>.parquet` and, once built, `staging/<tenant>/_keymaps/<run id>/mapping.<object>.parquet`. They stay under `staging/<tenant>/` for the reason Wave 1 gave for `_delta`: the suppression filter, the erasure scan and the tenant storage sweep already cover that prefix. Key columns are named as staged tables name them (`KNA1.KUNNR`), so the erasure scan treats them as a staged table. They hold keys and codes only, never a name, address or tax number.

Collision file, one row per source key:

| Column | Content |
|---|---|
| `<TABLE.KEYFIELD>` | The source key, as extracted (internal format) |
| `source_system_id`, `object`, `group_value` | |
| `class` | `free`, `same_object`, `different_object`, `duplicate_of` |
| `target_key` | The colliding or duplicate target key; NULL when free |
| `evidence` | `golden_cluster`, `match_score`, `pair_constraint`, `identity_fields`, `none` |
| `fields_compared`, `fields_equal` | Integers, for `identity_fields` |
| `range_state` | `fits_external`, `in_internal_issued`, `in_internal_ahead`, `outside_all`, `unchecked_by_config`, `unresolved` |
| `reached_in_months` | For `in_internal_ahead`: when the target counter would reach the key; NULL when the rate is unknown |
| `strategy`, `proposed_target_key` | From the proposed rule of its group |
| `needs_decision` | True when a person must decide this record |

Runs are deleted with their scenario; the task removes the prefix. A scenario keeps its newest three runs.

### 8.7 The forecast, step by step

`api/services/key_forecast.py`:

```python
def create_scenario(session, tenant_id: str, body: dict, actor) -> dict
def request_run(session, tenant_id: str, scenario_id: str, actor) -> dict           # creates the run row, returns id and job id
def execute(session, tenant_id: str, run_id: str) -> dict
def collisions_page(session, tenant_id: str, run_id: str, object: str, *, cls: str | None, group: str | None,
                    needs_decision: bool | None, limit: int, after: str | None) -> dict
def propose_rules(summary: dict, ranges: dict, key_length: int, headroom: float) -> list[dict]     # pure
def set_rule(session, tenant_id: str, scenario_id: str, body: dict, actor) -> dict
def decide_rules(session, tenant_id: str, ids: list[str], decision: str, actor) -> dict
def set_override(session, tenant_id: str, scenario_id: str, body: dict, actor) -> dict
def decide_overrides(session, tenant_id: str, ids: list[str], decision: str, actor) -> dict
def materialise(session, tenant_id: str, scenario_id: str) -> dict                  # builds mapping files; returns counts
def validate(session, tenant_id: str, scenario_id: str) -> dict                     # violations[]; empty means safe
def agree(session, tenant_id: str, scenario_id: str, actor) -> dict
def open_mapping(session, tenant_id: str, scenario_id: str, object: str, fmt: str) -> Iterator[bytes]   # 'csv' | 'parquet'
```

`execute` runs in a worker, one DuckDB connection (`columnar.connect`), every statement constant SQL with bound parameters:

1. **Views.** For each object and side, `columnar.table_view` on the key table with only the columns of section 8.2 that the snapshot holds; a missing table goes to `coverage.tables_missing` and the object is skipped; a missing identity column goes to `coverage.identity_fields_missing` and is left out of the comparison. An org filter is a semi-join on the segment table (`KNB1.BUKRS`, `LFB1.BUKRS`, `MARC.WERKS`). Configuration tables come from `config_snapshots` as Arrow tables (`columnar.register_rows`).
2. **Same key.** When source and target are different systems: inner join on the key, right-trimmed. Keys of a file upload side are first put in internal format with `checks.frames.internal_format`. When they are the same system this step is skipped; numbers cannot collide inside one client.
3. **Same object or not,** for each same-key pair, first hit wins:
   1. `mdm_pair_constraints` holds `do_not_match` for the two golden keys: `different_object`, evidence `pair_constraint`.
   2. Both golden keys (`golden_keys.plain` and `qualify`) are in one cluster of `master_records` (`merged_into`): `same_object`, evidence `golden_cluster`.
   3. `match_scores` holds the pair at or above `merge_explain.AUTO_MERGE`, or with `steward_decision` of merge: `same_object`, evidence `match_score`.
   4. Identity fields: normalise both sides (upper case, inner spaces collapsed, `MAKT.MAKTX` through `standardisers.material_description`); count the fields populated on both sides and those equal. At least two compared and all equal: `same_object`. Otherwise `different_object`. Fewer than two compared: `different_object` with evidence `none` and `needs_decision`.
   When unsure the forecast says collision. A wrong "same object" silently merges two things; a wrong "different" costs one review.
4. **Same object, other key.** Clusters and auto-match scores that join a source key to a target key with a different number: `duplicate_of` with that target key, and one `key_mapping_overrides` row `map_to_existing`, `origin = 'forecast'`, `status = 'proposed'`.
5. **Range state,** per source key, against the target's intervals for the key's group (the same group code, or the confirmed `transfer_value_mappings` value for the group field when one exists):
   - `fits_external`: inside an interval with `EXTERNIND = 'X'`.
   - `in_internal_issued`: inside an internal interval at or below `issued_to`. The target has already passed this number.
   - `in_internal_ahead`: inside an internal interval above `issued_to`. Free today, and the target's own counter will reach it. `reached_in_months = (key - issued_to) / rate`.
   - `outside_all`: in no interval of the group.
   - `unchecked_by_config`: a material whose target type has `T134.ENVOP` set (external numbers are not validated against the interval).
   - `unresolved`: no interval found (section 8.2).
   Numeric comparison when the key and both bounds are digits only (cast to `HUGEINT`; `NRIV` bounds are 20 characters). A key with letters is compared as text against external intervals of equal length, else `unresolved`.
6. **Rate and capacity,** per target interval: `issued = issued_to - FROMNUMBER + 1`, `left = TONUMBER - issued_to`, `rate` = target records of the groups using the interval created in the last 12 months (`MARA.ERSDA`, `KNA1.ERDAT`, `LFA1.ERDAT`, `BUT000.CRDAT`) divided by 12, `months_left = left / rate`. Where a second sealed snapshot of the target exists at least 30 days older, the rate is taken from the growth of `issued_to` between the two and the source is named (`rate_basis`: `nriv_delta` or `created_dates`). With no usable date or history the rate is NULL and the screen says the date cannot be forecast.
7. **Source and target range overlap,** per object: every pair of a source interval and a target interval that intersect, with both `issued_to` values. This is the cause shown to the reader: two systems drawing from the same band.
8. **Proposals** (`propose_rules`, pure, per object, source system and group):

   | Situation of the group | Proposed strategy |
   |---|---|
   | No `different_object`, and every key is `fits_external`, `unchecked_by_config` or already equal to a target key of the same object | `keep` |
   | Collisions or range conflicts, and the target group has an external interval with a free band (no existing key, no proposed key) at least as wide as the group's key span | `external_range` with the smallest offset that places the keys in that band |
   | Else, numeric keys: the smallest `10^k` such that every shifted key is free in the target, inside no internal interval above `issued_to`, and no longer than the target key field's dictionary length | `offset` |
   | Else, the target internal interval has `left >= count * (1 + headroom)` | `renumber_internal`; the ranges result shows `left_after` and `months_left_after` |
   | Else | No proposal; the group is listed under `range_exhausted` (the range must be extended in SAP first) |

   `ranges` per target interval holds: `object`, `NRRANGENR`, `EXTERNIND`, `FROMNUMBER`, `TONUMBER`, `issued_to`, `left`, `rate`, `rate_basis`, `months_left`, `incoming` (source records the proposed strategies send into it), `left_after`, `months_left_after`, `overlaps`.
9. **Unit conflicts** (one count per scenario, from part D): same-object material pairs whose `MARA.MEINS` differ, reported as `summary.material.base_unit_differs`. A merge of those needs a unit decision before a number decision.
10. **Write** the collision files with `columnar.copy_to`, hash them, fill the run row, set the scenario to `forecast`, audit `key_forecast.run`.

`materialise` applies confirmed rules and confirmed overrides (an override wins over its group's rule) and writes `mapping.<object>.parquet` with `source_system_id`, source key, `target_key`, `basis` (`rule:<strategy>`, `override:<action>`, `same_object`), using `golden_keys.shift` for the arithmetic.

`validate` returns violations, each with a count and up to 20 example keys: two sources mapped to one target without `map_to_existing`; a target key that exists in the target and is not `same_object` or `map_to_existing`; a target key longer than the field; a target key inside an internal interval above `issued_to`; a `needs_decision` row with no confirmed override; a group with no confirmed rule. `agree` (needs `approve`) refuses while `validate` returns any, then sets `agreed`, audits `key_forecast.agreed`, and writes the confirmed `map_to_existing` overrides to `transfer_value_mappings` (`module`, `target_field` = the key field, pair scope) so `system_compare` matches those records at once. Rule-based mappings are delivered as the mapping file; teaching `system_compare` to apply an offset rule is left for a later wave (section 18).

### 8.8 Segments

For the kinds `company_code` and `plant`, and for a `system` scenario after the key mapping is applied: per segment table, the keys with a segment on both sides, on the source only, on the target only. For keys on both sides, DuckDB compares every non-key column both snapshots hold and returns a histogram of differing fields (field name and count, top 30). No value is stored. For a plant merge the result also states whether the two plants share a valuation area (`T001W.BWKEY`) and a company code (`T001K.BUKRS`); when they do not, `MBEW` is reported as not comparable and the reason is given. `segments` in the run row holds these counts; the per-key list is a second Parquet file `segments.<TABLE>.parquet` (key, `side`, `fields_differing`).

### 8.9 Extending `golden_keys.py`

Added, all pure:

```python
@dataclass(frozen=True)
class KeyObject:
    object: str; domain: str; table: str; key: str; group: str; created: str
    range_table: str; range_group: str; range_internal: str; range_external: str | None
    identity: tuple[str, ...]; segments: dict[str, tuple[str, ...]]

KEY_OBJECTS: dict[str, KeyObject]
RANGE_OBJECTS: dict[str, str]

def split(key: str) -> tuple[str, str | None]                       # ('1000', system id) for a qualified key
def object_of(domain: str) -> KeyObject | None
def shift(key: str, strategy: str, params: dict, length: int) -> str | None      # None when it does not fit
def target_key(key: str, system_id: str, rules: dict, overrides: dict) -> tuple[str | None, str]   # (new key, basis)
```

`qualify`, `plain`, `contribution_systems` and `pick_key` are unchanged, so golden builds behave exactly as today. `target_key` is what turns a qualified golden key (`1000@@<system>`) into the number it will have after the merge, for display, for the consolidation pack and for the mapping file.

### 8.10 Extending `mdm_merge.py`

```python
async def key_impact(db: AsyncSession, tenant_id: str, domain: str, survivor_key: str, merged_key: str) -> dict
async def _sync_key_overrides(db: AsyncSession, tenant_id: str, domain: str, event_id: str,
                              survivor_keys: list[str], merged_keys: list[str], undo: bool = False) -> int
```

- `key_impact` (read only): the systems of both records (`_systems`, `golden_keys.split`), whether the merge crosses systems, the open scenarios (`draft` or `forecast`) whose target system holds the survivor and one of whose sources holds the merged record, and for each the mapping the merge implies (`source_key` to `target_key`).
- `merge_master_records` calls `_sync_key_overrides` after `_event`: for each such scenario, upsert a `key_mapping_overrides` row `map_to_existing`, `origin = 'merge'`, `status = 'confirmed'`, `merge_event_id`, decided by the merging user. A merge is already an approved steward decision; it is not asked for twice.
- `unmerge`, `undo_last_merge` and `revert_event` call it with `undo = True`: rows with that `merge_event_id` are set to `rejected`.
- Skipped when `MERIDIAN_KEY_FORECAST` is false or the domain has no `KeyObject`. A failure is logged and never fails the merge.

`api/services/consolidation_pack.pack_rows` gains one optional argument `mapping: dict[str, str] | None`; when given, `{survivor}` is the mapped target key.

---

## 9. Part D: normalisation (feature 15)

### 9.1 Units of measure

`api/services/country_normalisers.py` gains, with the same `NormResult` contract (unknown or unresolvable values are returned unchanged; idempotent):

```python
@dataclass(frozen=True)
class UnitTable:
    internal: frozenset[str]                       # T006.MSEHI
    dimension: dict[str, str]                      # MSEHI -> T006.DIMID
    si: dict[str, tuple[int, int, int, Decimal]]   # MSEHI -> (ZAEHL, NENNR, EXP10, ADDKO)
    iso_primary: dict[str, str]                    # T006.ISOCODE -> MSEHI where PRIMARY = 'X'
    external: dict[str, dict[str, str]]            # SPRAS -> {MSEH3 or MSEH6: MSEHI}
    text: dict[str, dict[str, str]]                # SPRAS -> {lower(MSEHT) or lower(MSEHL): MSEHI}, unambiguous entries only
    synonyms: dict[str, str]                       # lower(word) -> MSEHI, from the word list (kind 'unit')

def unit_table(config: dict[str, list[dict]], synonyms: dict[str, str] | None = None) -> UnitTable | None
def normalise_unit(value: str, units: UnitTable | None, language: str = "E") -> NormResult
def unit_dimension(units: UnitTable, role: str) -> str | None       # role: 'mass' | 'length' | 'volume'
def same_dimension(units: UnitTable, a: str, b: str) -> bool | None
def si_factor(units: UnitTable, unit: str) -> Decimal | None
```

`normalise_unit` resolves in this order and stops at the first hit: the value is already an internal code (`unchanged`); the commercial code of the given language, then English (`T006A.MSEH3`, the map `sap.field_status_config.conversion_maps` already builds, reused); the technical code (`T006A.MSEH6`); the primary ISO code (`T006.ISOCODE` with `T006.PRIMARY`); an exact unit text (`T006A.MSEHT`, `T006A.MSEHL`, case ignored); a tenant synonym; the built-in map of `standardisers.sap_uom`, only when its answer is an internal code of this system. A value that resolves to more than one internal code has status `ambiguous` and no proposal. A value that resolves to nothing has status `invalid`. `NormResult.status` gains the value `ambiguous`.

With `units = None` (no `T006` snapshot: an upload, or a system whose configuration was never read) the function falls back to `standardisers.sap_uom`, which is today's behaviour.

`unit_dimension` finds the system's own dimension key for a role from the unit whose ISO code is `KGM` (mass), `MTR` (length) or `MTQ` (volume), so no SAP dimension key is hard-coded.

Checks the cleaning run makes with the unit table, each a proposal or a flag, never a silent change:

| Check | Fields | Outcome |
|---|---|---|
| Unit not in internal form | `MARA.MEINS`, `MARA.BSTME`, `MARA.GEWEI`, `MARA.VOLEH`, `MARA.MEABM`, `MARM.MEINH`, and the unit columns `_UOM_COLS` finds in other objects | Proposal with the internal code, confidence 90; `ambiguous` and `invalid` are flags (category `validation`), no value |
| Wrong dimension | `MARA.GEWEI` not a mass unit, `MARA.VOLEH` not a volume unit, `MARA.MEABM` not a length unit | Flag, no value |
| Conversion contradicts the unit table | `MARM.UMREZ` / `MARM.UMREN` for an alternative unit `MARM.MEINH` of the same dimension as `MARA.MEINS`, against the ratio of the two units' SI factors (`T006.ZAEHL`, `NENNR`, `EXP10`), beyond the rounding of `T006.ANDEC` | Flag with both ratios, no value |

### 9.2 Description templates

`api/services/standardisers.py` gains, all pure:

```python
@dataclass(frozen=True)
class Terms:
    preferred: dict[str, str]        # variant phrase (lower, single spaced) -> governed phrase
    abbreviations: dict[str, str]    # governed phrase -> approved shorter form
    nouns: frozenset[str]
    stopwords: frozenset[str]

@dataclass(frozen=True)
class RenderResult:
    text: str | None
    status: str                      # 'conforms' | 'normalised' | 'reordered' | 'shortened' | 'too_long' | 'no_noun'
    parts: list[dict]                # [{part, value, source}]
    unknown: list[str]               # tokens no term or unit explains
    dropped: list[str]

def tokenise(desc: str) -> list[str]
def apply_terms(tokens: list[str], terms: Terms) -> list[str]
def parse_description(desc: str, template: dict, terms: Terms, units: "UnitTable | None") -> dict
def render_description(template: dict, attrs: dict[str, str], parsed: dict, terms: Terms, max_len: int) -> RenderResult
def token_diff(before: str, after: str) -> list[tuple[str, str]]     # (variant phrase, steward's phrase), section 9.5
```

`material_description(desc)` keeps its signature and behaviour; it is `render` with the built-in seven abbreviations and no template, and is the fallback when the tenant has no word list.

A template is a pattern for one material type:

- Scope: `MARA.MTART` value (`''` is the tenant default), optional `MARA.MATKL`, language (`MAKT.SPRAS`).
- Parts, in order, each `{part, source, required, unit}` where `part` is `noun`, `modifier`, `attribute` or `literal`, and `source` is one of: `token` (taken from the existing description), `MARA.GROES`, `MARA.NORMT`, `MARA.WRKST`, `MARA.MFRPN`, or `T023T.WGBEZ` (the material group text of `MARA.MATKL`). No other field can be named; the editor offers exactly this list.
- `separator` (default one space), `case` (`upper`, `title`, `as_is`), `abbreviate` (use approved abbreviations when the text is too long), `max_len` (default and ceiling: the dictionary length of `MAKT.MAKTX`, 40).

`render_description`: build the parts; replace every variant by its governed phrase; apply the case; if longer than `max_len`, abbreviate governed phrases that have an approved abbreviation, last part first; if still too long, drop optional parts from the end; if the required parts alone do not fit, status `too_long` and no text. A token is never cut. `MAKT.MAKTG` is never proposed: SAP derives it.

Guarantees, each with a test: idempotent (`render(parse(render(x))) == render(x)`); no token of the source is lost unless it is listed in `dropped`; a description that already conforms returns `conforms` and the same text; output never exceeds `max_len`.

Classification characteristics as a source of attributes are not in Wave 2 (section 18).

### 9.3 Tables (migration 213)

**`description_templates`**: `id`, `tenant_id`, `name`, `material_type text NOT NULL DEFAULT ''`, `material_group text NULL`, `language text NOT NULL DEFAULT 'E'`, `version integer NOT NULL`, `body jsonb NOT NULL` (parts, separator, case, abbreviate, max_len), `state` (`CHECK IN ('draft','in_review','active','retired')`), `note`, `created_by`, `created_by_label`, `approved_by`, `approved_by_label`, `approved_at`, `created_at`, `updated_at`. `UNIQUE (tenant_id, material_type, COALESCE(material_group, ''), language, version)` and a partial unique index on the first four `WHERE state = 'active'`. Transitions and permissions as `checks/lifecycle.TRANSITIONS`; the approver is not the author.

**`normalisation_terms`** (the word list)

| Column | Type | Notes |
|---|---|---|
| `id` | uuid pk | |
| `tenant_id` | uuid NOT NULL | |
| `kind` | text NOT NULL | `CHECK IN ('synonym','abbreviation','noun','unit','stopword')` |
| `language` | text NOT NULL DEFAULT 'E' | `MAKT.SPRAS` value |
| `material_type` | text NOT NULL DEFAULT '' | `''` applies to all |
| `term` | text NOT NULL | The variant as written |
| `term_key` | text NOT NULL | Lower case, single spaced |
| `preferred` | text NULL | The governed phrase, the abbreviation, or for `unit` the internal code. NULL for `noun` and `stopword` |
| `status` | text NOT NULL | `CHECK IN ('proposed','active','rejected','retired')` |
| `origin` | text NOT NULL | `CHECK IN ('seed','steward','learned')` |
| `support`, `against` | integer NOT NULL DEFAULT 0 | Steward decisions for and against |
| `conflict` | boolean NOT NULL DEFAULT false | Another row maps the same variant to a different phrase |
| `evidence` | jsonb NOT NULL DEFAULT '{}' | Ledger sequence numbers and cleaning item ids, at most 20. No description text |
| `impact_n` | integer NULL | Descriptions it would change in the newest snapshot |
| `impact_at` | timestamptz NULL | |
| `proposed_by`, `decided_by` | uuid NULL | |
| `proposed_by_label`, `decided_by_label` | text NULL | |
| `decided_at`, `created_at`, `updated_at` | timestamptz | |

`UNIQUE (tenant_id, kind, language, material_type, term_key, preferred) WHERE status IN ('proposed','active')`. Index `(tenant_id, status, kind)`.

Seed: the seven abbreviations of `material_description` and the entries of `sap_uom` are inserted per tenant as `origin = 'seed'`, `status = 'active'` by the migration for existing tenants and by `api/services/tenant_seed.py` for new ones. Behaviour is therefore unchanged on day one, and each built-in word can now be retired.

**`normalisation_runs`**: `id`, `tenant_id`, `version_id`, `object_type` (`UNIQUE (tenant_id, version_id, object_type)`), `summary jsonb` (per material type: `total`, `conforming`, `proposals`, `too_long`, `no_template`, top 20 `unknown` tokens with counts; units: `total`, `normalised`, `ambiguous`, `invalid`, `wrong_dimension`, `conversion_mismatch`), `learn_seq bigint NULL` (ledger position the word list had learned to), `created_at`.

### 9.4 The cleaning run

`api/services/normalisation.py` (database side; the engine stays pure):

```python
@dataclass
class NormContext:
    units: UnitTable | None
    templates: list[dict]            # active, most specific first
    terms: dict[str, Terms]          # language -> Terms
    language: str
    stats: dict                      # filled by the engine

def load_context(session, tenant_id: str, system_id: str | None) -> NormContext
def template_for(templates: list[dict], material_type: str, material_group: str | None, language: str) -> dict | None
def save_run(session, tenant_id: str, version_id: str, object_type: str, stats: dict) -> None
def list_terms(...) -> dict; def propose_term(...) -> dict; def decide_terms(session, tenant_id, ids, decision, actor) -> dict
def list_templates(...) -> list[dict]; def save_template(...) -> dict; def transition_template(...) -> dict
def preview_template(session, tenant_id: str, body: dict, version_id: str | None, sample: int = 20) -> list[dict]
def learn(session, tenant_id: str) -> dict                                            # section 9.5
def conformance(session, tenant_id: str, version_id: str | None, object_type: str) -> dict | None
```

`api/services/cleaning_engine.py`:

- `detect_candidates(df, object_type, version_id, tenant_id, norm: NormContext | None = None)`. The new argument is optional, so every other caller is unaffected.
- New method `detect_normalisation(df, object_type, version_id, tenant_id, norm)`. When `norm` is given, `detect_standardisation_issues` leaves out its two legacy pairs (`_UOM_COLS` with `sap_uom`, `_DESC_COLS` with `material_description`) so a record never gets two proposals for one field.
- It works on distinct values, not rows: the distinct units of each unit column and the distinct `(material type, material group, language, description, attributes)` tuples are normalised once and joined back with a pandas merge. No `iterrows`. This is what holds the budget of section 15.
- Columns are found with the existing `_find_col`; two lists are added, `_MTART_COLS = ["material_type", "mtart"]` and `_LANG_COLS = ["language", "spras"]`. A description row is handled only when its language has an active template; without a material type column the tenant default template applies.
- Candidates are `cleaning_queue` rows as today (`category = 'standardisation'`), now with `rule_id` set: `NORM_UOM` for a unit, `NORM_DESC:<template id>:<version>` for a description, and `priority = 40`. Confidence: 90 for a change that is only governed words, case or spacing (status `normalised`); 75 when parts were reordered; 60 when anything was dropped (`shortened`). At 60 and 75 the existing threshold (`DEFAULT_THRESHOLD = 0.9`) keeps the proposal out of any automatic approval.
- `too_long`, `no_noun`, `ambiguous`, `invalid`, wrong dimension and conversion mismatch are candidates of `category = 'validation'` with no after value.
- `norm.stats` is filled as the summary of section 9.3.

`workers/tasks/run_cleaning.py`: when `MERIDIAN_NORMALISE` is true, call `load_context` (the system id from the version's metadata), pass it to `detect_candidates`, and call `save_run` after the candidates are stored.

### 9.5 Learning from steward decisions

`normalisation.learn`, nightly and on demand. Two sources, read from where the last run stopped:

| Source | What counts |
|---|---|
| Wave 1 ledger: rows with `decision = 'fix_value'` and `field` a description field (`MAKT.MAKTX`) or a unit field, `value_before` and `value_after` present, `ledger_seq` above the stored cursor (`tenant_settings` key `normalise.learn_seq`) | The steward typed the right value. `token_diff(value_before, value_after)` gives candidate pairs |
| `cleaning_queue` rows with `rule_id LIKE 'NORM_%'`, updated since the stored time | Approved as proposed: `support + 1` for each word the proposal used. Approved with `override_data`: `token_diff(proposed, override)` gives candidate pairs and `against + 1` for the words the steward undid. Rejected: `against + 1` for each word used |

`token_diff` aligns the two token lists with `difflib.SequenceMatcher` and returns only `replace` blocks of at most three tokens on each side. A pair is an `abbreviation` when the steward's phrase is shorter and its letters appear in order in the variant, else a `synonym`. For a unit field the pair is a `unit` word and is kept only when the steward's value is an internal code of the system.

A candidate becomes a `proposed` row when `support >= MERIDIAN_GLOSSARY_MIN_SUPPORT`, the support comes from at least two different records, and `against <= support / 10`. Two proposals for one variant with different phrases both get `conflict = true`. A person with the `approve` permission activates, rejects or retires words (the permission `api/routes/glossary.py` uses for approving a term). A word a person proposed by hand needs a different person to activate it. Nothing learned is ever active without a person.

Counts on an active word keep moving. When `against` passes `support / 4` on an active learned word, the owner of the object is notified once (type `word_disputed`); the word is not retired by the engine.

`workers.tasks.normalisation.term_impact` fills `impact_n` for a proposed word with one DuckDB scan of `MAKT.MAKTX` in the newest sealed snapshot, so the approver sees how many descriptions the word would touch.

Personal data: description and unit fields are not personal. `learn` skips any field `checks.profiling.is_sensitive` marks, and `evidence` holds identifiers only.

---

## 10. SAP tables and fields cited

Every one is present in `sap/dictionaries/ecc6/tables`. No other SAP field is introduced by this wave.

| Table | Fields |
|---|---|
| `NRIV` | `OBJECT`, `SUBOBJECT`, `NRRANGENR`, `TOYEAR`, `FROMNUMBER`, `TONUMBER`, `NRLEVEL`, `EXTERNIND` |
| `T134` | `MTART`, `NUMKI`, `NUMKE`, `ENVOP` |
| `T077D` | `KTOKD`, `NUMKR` |
| `T077K` | `KTOKK`, `NUMKR` |
| `TB001` | `BU_GROUP`, `NRRNG` |
| `MARA` | `MATNR`, `MTART`, `MATKL`, `MEINS`, `BSTME`, `GEWEI`, `VOLEH`, `MEABM`, `GROES`, `NORMT`, `WRKST`, `MFRPN`, `ERSDA` |
| `MAKT` | `MATNR`, `SPRAS`, `MAKTX`, `MAKTG` (named only to say it is never proposed) |
| `MARM` | `MATNR`, `MEINH`, `UMREZ`, `UMREN` |
| `MARC` | `MATNR`, `WERKS` |
| `MARD` | `MATNR`, `WERKS`, `LGORT` |
| `MBEW` | `MATNR`, `BWKEY` |
| `KNA1` | `KUNNR`, `KTOKD`, `NAME1`, `LAND1`, `ORT01`, `PSTLZ`, `STCEG`, `STCD1`, `ERDAT` |
| `KNB1` | `KUNNR`, `BUKRS` |
| `LFA1` | `LIFNR`, `KTOKK`, `NAME1`, `LAND1`, `ORT01`, `PSTLZ`, `STCEG`, `STCD1`, `ERDAT` |
| `LFB1` | `LIFNR`, `BUKRS` |
| `BUT000` | `PARTNER`, `PARTNER_GUID`, `TYPE`, `BU_GROUP`, `NAME_ORG1`, `NAME_LAST`, `NAME_FIRST`, `CRDAT` |
| `CVI_CUST_LINK` | `PARTNER_GUID`, `CUSTOMER` |
| `CVI_VEND_LINK` | `PARTNER_GUID`, `VENDOR` |
| `T001W` | `WERKS`, `BWKEY` |
| `T001K` | `BWKEY`, `BUKRS` |
| `T006` | `MSEHI`, `DIMID`, `ZAEHL`, `NENNR`, `EXP10`, `ADDKO`, `ANDEC`, `ISOCODE`, `PRIMARY` |
| `T006A` | `SPRAS`, `MSEHI`, `MSEH3`, `MSEH6`, `MSEHT`, `MSEHL` |
| `T023T` | `SPRAS`, `MATKL`, `WGBEZ` |

For an S/4HANA system the same names are read through that system's own dictionary. A table or field the system does not hold is reported under `coverage` and left out; it is never assumed.

---

## 11. Endpoints

All under `/api/v1`, with `Depends(licensed_module())`, tenant RLS set as the sibling routes do, Pydantic request and response models, no stack traces. Lists are cursor paged (`limit` default 50, maximum 500).

### 11.1 Rule precision and review queue (`api/routes/rule_precision.py`, lane A)

| Method and path | Permission | Request | Response |
|---|---|---|---|
| `GET /rule-precision` | `view` | `state` (`measured`, `unrated`, `shadow`, `proposed`, `advisory`), `module`, `limit`, `after` | `{policy, mode, items: [RulePrecision], next}` |
| `GET /rule-precision/{check_id}` | `view` | | `{rule: RulePrecision, revisions: [{revision, rule_hash, source, tenant_version, first_seen_at, real, reject, precision}], demotions: [Demotion]}`; 404 when the rule never ran |
| `GET /rule-precision/policy` | `view` | | `{floor, min_decisions, confidence, min_actors, bulk_cap, agreed_by_label, agreed_at, suggested_floor: 0.8, target: 0.9}` |
| `PUT /rule-precision/policy` | `manage_settings` | `{floor (0.5 to target), min_decisions (10 to 1000), confidence (0.8 to 0.99), min_actors (1 to 5), bulk_cap (1 to 1000)}` | The policy; audited |
| `POST /rule-precision/recompute` | `manage_settings` | | 202 `{job_id}` |
| `POST /rule-demotions/{id}/confirm` | `approve` | | `Demotion`; 409 when not `proposed` |
| `POST /rule-demotions/{id}/restore` | `manage_rules` | `{note}` (required) | `Demotion`; 409 when not `advisory` |
| `POST /rule-demotions/{id}/dismiss` | `manage_rules` | `{note}` (required) | `Demotion`; 409 when not `proposed` or `shadow` |
| `GET /review-queue` | `view` | `mine: bool`, `check_id`, `status` (default `pending`), `limit`, `after` | `{items: [QueueItem], next, total}` |
| `GET /review-queue/summary` | `view` | | `{pending, mine, rules, by_reason: {unrated, near_floor, stratum, recheck}}` |
| `POST /review-queue/verdict` | `steward` actions as `POST /work/decide` requires | `{ids: [uuid] (1 to 200), verdict: 'real' or 'skip', note}` (`note` required for `skip`) | `{updated, skipped: [{id, reason}]}` |

`RulePrecision`: `check_id`, `module`, `severity`, `message`, `revision`, `rule_hash`, `real`, `reject`, `queue_real`, `n_eff`, `actors`, `precision`, `wilson_low`, `wilson_high`, `rated: bool`, `state`, `open_undecided`, `has_tuning_proposal: bool`, `computed_at`.
`Demotion`: `id`, `check_id`, `state`, `restore_reason`, `floor`, `precision`, `wilson_low`, `wilson_high`, `n_eff`, `actors`, `proposed_because`, `decided_by_label`, `note`, `created_at`, `ended_at`.
`QueueItem`: `id`, `issue_id`, `check_id`, `rule_message`, `module`, `record_key`, `stratum`, `reason`, `field_values` (masked, from `finding_records`), `assigned_to`, `created_at`.

Existing responses gain fields, not paths: findings and work rows gain `rule_revision`, `snapshot_id` and `advisory`; `GET /findings` and the work list endpoints gain the filter `advisory` (`only`, `include`, default exclude). The lane lists each route it touched in its pull request.

### 11.2 Key forecast (`api/routes/key_forecasts.py`, lane B)

| Method and path | Permission | Request | Response |
|---|---|---|---|
| `GET /key-forecasts/scenarios` | `view` | | `{items: [Scenario]}` |
| `POST /key-forecasts/scenarios` | `analyse` | `{name, kind, target: {system_id, version_id?, org?}, sources: [{system_id, version_id?, org?: [str]}], objects: [str]}` | 201 `Scenario`; 400 for an org kind without `target.org`, an unknown object, or a source equal to the target with no org |
| `GET /key-forecasts/scenarios/{id}` | `view` | | `Scenario` with `latest_run` |
| `PATCH /key-forecasts/scenarios/{id}` | `analyse` | Any field of the create body; `status: 'archived'` | `Scenario`; 409 when `agreed` |
| `DELETE /key-forecasts/scenarios/{id}` | `manage_settings` | | 204; removes its runs and stored files |
| `POST /key-forecasts/scenarios/{id}/run` | `analyse` | | 202 `{run_id, job_id}`; 409 when a side has no sealed snapshot |
| `GET /key-forecasts/runs/{run_id}` | `view` | | `Run` |
| `GET /key-forecasts/runs/{run_id}/collisions` | `view`, object scope | `object` (required), `class`, `group`, `needs_decision`, `limit`, `after` | `{items: [Collision], next}` |
| `GET /key-forecasts/runs/{run_id}/segments` | `view` | `table`, `side`, `limit`, `after` | `{tables: [{table, both, source_only, target_only, fields: [{field, differing}], comparable, reason}], items, next}` |
| `GET /key-forecasts/scenarios/{id}/rules` | `view` | | `{items: [MappingRule]}` |
| `PUT /key-forecasts/scenarios/{id}/rules` | `analyse` | `{object, source_system_id, group_value, strategy, params}` | `MappingRule` (status `proposed`) |
| `POST /key-forecasts/rules/decide` | `approve` | `{ids, decision: 'confirm' or 'reject'}` | `{updated, skipped}`; the proposer cannot confirm their own |
| `GET /key-forecasts/scenarios/{id}/overrides` | `view` | `object`, `status`, `limit`, `after` | `{items: [Override], next}` |
| `PUT /key-forecasts/scenarios/{id}/overrides` | `analyse` | `{object, source_system_id, source_key, action, target_key?, note?}` | `Override` |
| `POST /key-forecasts/overrides/decide` | `approve` | `{ids, decision}` | `{updated, skipped}` |
| `POST /key-forecasts/scenarios/{id}/validate` | `view` | | `{ok, violations: [{code, count, examples: [str]}]}` |
| `POST /key-forecasts/scenarios/{id}/agree` | `approve` | | `Scenario`; 409 with the violations when not valid |
| `GET /key-forecasts/scenarios/{id}/mapping` | `export` | `object`, `format=csv|parquet` | A streamed file; audited `key_forecast.export` |
| `GET /key-forecasts/merge-impact` | `view` | `domain`, `survivor`, `merged` | `{cross_system, scenarios: [{id, name, source_key, target_key}]}` |

`Run`: `id`, `scenario_id`, `status`, `inputs`, `summary`, `ranges`, `segments`, `coverage`, `result_sha256`, `error`, `requested_by_label`, `created_at`, `finished_at`.
`Collision`: `source_system_id`, `source_key`, `group_value`, `class`, `target_key`, `evidence`, `fields_compared`, `fields_equal`, `range_state`, `reached_in_months`, `strategy`, `proposed_target_key`, `needs_decision`, `override` (the row's override, if any).

The collisions and segments pages are bounded reads through `columnar` in the API process (one file, `LIMIT` at most 500, 256 MB, one thread), as Wave 1 allows.

### 11.3 Normalisation (`api/routes/normalisation.py`, lane C)

| Method and path | Permission | Request | Response |
|---|---|---|---|
| `GET /normalisation/units` | `view` | `system_id` | `{source: 'system' or 'built_in', units, dimensions, languages: [str], synonyms: [Term]}` |
| `GET /normalisation/terms` | `view` | `kind`, `status`, `language`, `q`, `limit`, `after` | `{items: [Term], next, proposed: int}` |
| `POST /normalisation/terms` | `analyse` | `{kind, language, material_type?, term, preferred?}` | 201 `Term` (status `proposed`, origin `steward`); 409 on an active duplicate; 400 when a `unit` word's `preferred` is not an internal code |
| `POST /normalisation/terms/decide` | `approve` | `{ids (1 to 200), decision: 'activate', 'reject' or 'retire'}` | `{updated, skipped: [{id, reason}]}` (`own_proposal`, `conflict`) |
| `GET /normalisation/templates` | `view` | `state` | `{items: [Template]}` |
| `POST /normalisation/templates` | `manage_rules` | `{name, material_type, material_group?, language, body}` | 201 `Template` (draft, version 1 or next); 400 when a part names a source outside the list of section 9.2 or `max_len` exceeds the field length |
| `PUT /normalisation/templates/{id}` | `manage_rules` | `{name?, body?, note?}` | `Template`; 409 unless `draft` |
| `POST /normalisation/templates/{id}/transition` | as `lifecycle.TRANSITIONS` | `{to}` | `Template`; activating retires the previous active version of the same scope; the author cannot approve |
| `POST /normalisation/templates/preview` | `view` | `{body, material_type, language, version_id?, sample (1 to 50)}` | `{items: [{record_key, before, after, status, dropped, unknown}], conforming, total_sampled}` |
| `GET /normalisation/conformance` | `view` | `version_id?`, `object_type` | The `normalisation_runs` summary of the version (newest when omitted), or 404 |
| `POST /normalisation/learn` | `manage_settings` | | 202 `{job_id}` |

`Term`: `id`, `kind`, `language`, `material_type`, `term`, `preferred`, `status`, `origin`, `support`, `against`, `conflict`, `impact_n`, `proposed_by_label`, `decided_by_label`, `decided_at`.
`Template`: `id`, `name`, `material_type`, `material_group`, `language`, `version`, `state`, `body`, `note`, `created_by_label`, `approved_by_label`, `approved_at`.

---

## 12. Celery tasks

All: `bind=True`, `soft_time_limit` and `time_limit`, idempotent, `workers.db.get_sync_engine()`, tenant set before any query, `{"status": "disabled"}` at once when the flag is off. Cross-lane calls use `celery_app.send_task(<name>, ...)`.

| Task name | File | Runs when | Limits (soft, hard) |
|---|---|---|---|
| `workers.tasks.rule_tuning.tune(tenant_id)` | `workers/tasks/rule_tuning.py` | Sent by name at the end of `_run_checks`, after Wave 1's carry-forward; and `POST /rule-precision/recompute`. Steps: `rule_precision.measure`, `rule_tuning.evaluate`, `review_queue.close`, `review_queue.plan`, `notify_owners` | 10 min, 12 min |
| `workers.tasks.rule_tuning.nightly()` | same | Beat, daily 02:10 UTC. Per tenant: `rule_identity.backfill` until done, then the steps of `tune` | 1 h, 1 h 5 min |
| `workers.tasks.key_forecast.run_forecast(tenant_id, run_id)` | `workers/tasks/key_forecast.py` | `POST /key-forecasts/scenarios/{id}/run`. Takes a checks slot as Wave 1's replay does, so it never shares worker memory with an analysis | 30 min, 35 min |
| `workers.tasks.key_forecast.materialise(tenant_id, scenario_id)` | same | Before `validate`, `agree` and the mapping download when rules or overrides changed since the last build | 15 min, 17 min |
| `workers.tasks.normalisation.learn(tenant_id)` | `workers/tasks/normalisation.py` | `POST /normalisation/learn` | 15 min, 17 min |
| `workers.tasks.normalisation.nightly()` | same | Beat, daily 02:40 UTC. Per tenant: `learn`, then `term_impact` for proposed words without a count | 1 h, 1 h 5 min |
| `workers.tasks.normalisation.term_impact(tenant_id, term_id)` | same | After a word is proposed | 10 min, 12 min |

Normalisation detection itself is not a new task: it runs inside the existing `workers.tasks.run_cleaning.run_cleaning`.

---

## 13. Frontend

Every string goes through `t`, `tn` or `lc` with English, German and Japanese entries. No middle dot. Tokens only. Each view has loading, empty and error states built with the kit parts the same screen already uses (`Skeleton`, `EmptyState`, `ErrorState` from `@/ui/kit`). Forms open with the suggested value filled in.

### 13.1 API client and fixtures

| File | Content |
|---|---|
| `frontend/lib/api/v2/rule-precision.ts` (new) | `getRulePrecision`, `getRulePrecisionOf`, `getPrecisionPolicy`, `putPrecisionPolicy`, `confirmDemotion`, `restoreDemotion`, `dismissDemotion`, `getReviewQueue`, `getReviewQueueSummary`, `postQueueVerdict`, with their types |
| `frontend/lib/api/v2/key-forecast.ts` (new) | `getScenarios`, `createScenario`, `getScenario`, `patchScenario`, `runForecast`, `getForecastRun`, `getCollisions`, `getSegments`, `getMappingRules`, `putMappingRule`, `decideMappingRules`, `getOverrides`, `putOverride`, `decideOverrides`, `validateScenario`, `agreeScenario`, `downloadMapping`, `getMergeImpact` |
| `frontend/lib/api/v2/normalisation.ts` (new) | `getUnits`, `getTerms`, `proposeTerm`, `decideTerms`, `getTemplates`, `saveTemplate`, `transitionTemplate`, `previewTemplate`, `getConformance` |
| `frontend/lib/api/v2/fixtures/rule-precision.ts`, `key-forecast.ts`, `normalisation.ts` (new) | Fixture answers for every read above, registered in `fixtures/index.ts` |
| `frontend/lib/api/v2/pilot.ts`, `findings.ts`, `work.ts` | The added fields `rule_revision`, `snapshot_id`, `advisory` on the existing types |
| `frontend/lib/v2/i18n/en.ts`, `de.ts`, `ja.ts` | New strings |

### 13.2 Rule identity (part A)

| File | Change |
|---|---|
| `frontend/ui/screens/rules/RuleTabs.tsx` (History tab table, about line 86) | Column "Revision" (the number, Geist Mono) and a marker row "Rule changed" where the revision differs from the row above |
| `frontend/ui/screens/work/FindingDepth.tsx` | One line "Rule revision {n} on stored data {digest}" (first 12 characters of the manifest digest) linking to the Wave 1 stored data card; "Stored data not sealed" when `snapshot_id` is null |

States: these are fields on data the screens already load; a null value renders the fallback text, no new loading state.

### 13.3 Rule precision (feature 7)

Where the owner looks: the Rules screen. `frontend/ui/screens/rules/Rules.tsx` gains a seventh view `precision` ("Precision"), rendered by a new file `frontend/ui/screens/rules/Precision.tsx` with its test.

- Policy card. With no floor: "No precision floor is agreed. Rules are measured and nothing is demoted." with the action "Agree a floor" (needs `manage_settings`), which opens a sheet (register `precision-policy` in `frontend/ui/sheets.ts`, body in `frontend/ui/screens/rules/RuleSheet.tsx`) with the floor filled as 80%, 30 decisions, 95%, two people. With a floor: "Floor {floor}, agreed by {name} on {date}" and "Change".
- Shadow line when the mode is `shadow`: "Shadow mode: {n} rules would be advisory. Nothing was changed."
- Table: rule (`FieldChip`), object, revision, precision with its interval drawn as a bar against the floor and the target (the kit has no interval part today; lane D builds it from the score ruler part and lists it in `ui/kit/README.md`), "{reject} of {n} not an issue", people, state chip (Measured, Needs more reviews, Proposed, Advisory, Shadow), open records to review. Chips filter by state.
- Row actions by state: "Confirm as advisory" (`approve`), "Restore" and "Dismiss" (`manage_rules`, each asks for a reason), "Open tuning proposal" when the rule has one (existing `RuleFix` flow), "Review its records" (the queue filtered to the rule).
- Loading: `Skeleton lines={6} label="Loading rule precision"`. Empty: heading "No rule has been judged yet", body "Precision appears when stewards sign records off as not an issue, fix them or accept the risk." Error: heading "Rule precision could not be loaded", retry "Try again".

Rule detail, `frontend/ui/screens/rules/Rule.tsx`: no sixth tab. A card "Measured precision" in a new file `frontend/ui/screens/rules/RulePrecisionCard.tsx` on the Why tab: the interval bar, the counts, the per-revision list, the demotion history in words ("Made advisory on {date}: {reject} of {n} judged not an issue", "Restored on {date}: the rule changed"). Banner at the top of the rule when advisory: "Advisory since {date}. It still runs. It does not count in the score." Empty: "Not judged yet". Error and loading as above.

Advisory marker elsewhere, a chip "Advisory" with the tip "Below the agreed precision floor. Shown for review, not counted in the score.":

| File | Where |
|---|---|
| `frontend/ui/screens/rules/RuleBoard.tsx` | Rule rows |
| `frontend/ui/screens/object/RuleGrid.tsx` | Rule cells of an object |
| `frontend/ui/screens/work/FindingsBoard.tsx` | Finding rows, plus a filter chip "Advisory" (off by default) |
| `frontend/ui/screens/work/fix/RuleRail.tsx` | Rule list of the fix screen |

Review queue, `frontend/ui/screens/work/Queues.tsx` (route `/work/queues`): a card "Reviews that teach the rules" under Wave 1's "Decisions to review", in a new file `frontend/ui/screens/work/TeachQueue.tsx` with its test.

- Header: "{n} records to judge across {m} rules" and a "Mine" toggle. The URL parameter `teach=<check_id>` preselects a rule.
- Table: rule, object, record key (Geist Mono), why it was chosen ("Rule not rated yet", "Close to the floor", "Few reviews for {stratum}", "Advisory rule being rechecked"), the judged values.
- Row and bulk actions: "Real issue" (`postQueueVerdict`), "Not an issue" (the existing decide call, asks for the reason as today), "Fix it" (opens the record, existing flow), "Cannot judge" (asks for a reason).
- Loading: `Skeleton lines={5} label="Loading records to judge"`. Empty: heading "No record needs judging", body "When a rule needs a few more decisions to be rated, the records to judge show here." Error: heading "The records to judge could not be loaded", retry.

`frontend/ui/screens/work/CleanBoard.tsx`: a count chip "To judge: {n}" linking to `/work/queues?teach=all`, hidden at zero.

### 13.4 Key forecast (feature 3)

New routes, because the screen is a task of its own and no existing route can hold it: `frontend/app/(app)/load/keys/page.tsx` and `frontend/app/(app)/load/keys/[id]/page.tsx`, each with `loading.tsx` as their siblings have. Both map to the help chapter `v2:migration` in `frontend/lib/v2/help.ts` (the route map about line 180 and the pattern function about line 284).

| File | Content |
|---|---|
| `frontend/ui/screens/load/Load.tsx` (the list about line 46) | Entry "Key forecast", note "Number collisions before systems, company codes or plants are merged." |
| `frontend/ui/screens/load/KeyForecasts.tsx` (new, with test) | The scenario list: name, kind, sources to target, status, last run, collisions needing a decision. Action "New forecast" opens a sheet (register `key-scenario` in `frontend/ui/sheets.ts`): kind, target system (and company code or plant), sources, objects with all four ticked. Loading: `Skeleton lines={4} label="Loading forecasts"`. Empty: heading "No merge has been forecast", body "Name the systems, company codes or plants to merge and see which numbers would collide." Error: heading "The forecasts could not be loaded", retry |
| `frontend/ui/screens/load/KeyForecast.tsx` (new, with test) | The scenario, five tabs (the limit): Summary, Collisions, Number ranges, Mapping, Segments. Header actions "Run forecast" (job hairline while running), "Check mapping", "Agree" (`approve`; disabled with the first violation as its tip), "Download mapping" |
| `frontend/ui/screens/load/KeyForecastTabs.tsx` (new, with test) | The tab bodies below |
| `frontend/ui/screens/load/Pair.tsx` | A fourth tab "Keys": the newest forecast whose target and source are the pair's systems, as four counts and a link; when there is none, "No key forecast for these two systems" with the action "Forecast keys" |
| `frontend/ui/screens/mdm/ClusterDetail.tsx`, `frontend/ui/screens/mdm/MatchCluster.tsx` | In the merge confirmation, from `getMergeImpact`: "This merge maps {source key} in {system} to {target key} in the forecast {name}." Nothing shown when the merge does not cross systems or the request fails |

Tab bodies:

- **Summary.** Per object, tiles: keys compared, free, same object, different object under one number, same object under another number, outside the target ranges, reached by the target counter later. Under them "Base unit differs on {n} materials held in both" and the coverage notes ("Not read: {tables}", "Number ranges not resolved for {groups}"). Empty before the first run: heading "Not forecast yet", action "Run forecast".
- **Collisions.** Object chips, class chips, "Needs a decision" toggle. `DataTable`: source key, group, class in words, target key, why ("Same golden record", "Matched at {score}", "{a} of {b} identity fields equal", "Marked as different by a steward", "Not enough fields to compare"), range state in words, proposed new number. Row action "Decide" opens a sheet (register `key-override`): map to an existing number, give a new number, keep, leave out; a note. Paged by cursor. Empty: "No collision of this kind".
- **Number ranges.** Per object, a table of target intervals: range, internal or external, from, to, issued to, left, monthly rate with its basis, months left now and after the merge (error tone under 12, warning under 24), incoming records. Below it "Ranges both sides draw from" listing overlaps. Where the rate is unknown the cell reads "No date to forecast from". Empty: "No number range was read for this system. Read its configuration first." with a link to the system's configuration sync.
- **Mapping.** One row per source system, object and group: records, collisions, proposed strategy in words ("Keep the numbers", "Shift by {offset}", "Move into external range {range}", "New numbers from range {range}", "No room: extend the range in SAP"), status, actions "Change" (sheet `key-rule`) and "Confirm" or "Reject" (`approve`). Under it the overrides table with the same decide actions. The result of "Check mapping" shows as a list of violations with counts, or "The mapping is complete and safe".
- **Segments.** Per segment table: on both sides, source only, target only, and the fields that differ most. A row opens the per-key list. For a plant merge the line "The two plants are valued in different company codes, so valuation data is not compared" when that holds. Hidden for a business partner only scenario.

Every tab: `Skeleton` while its read is pending; error heading "This part of the forecast could not be loaded" with retry. A failed run shows its error text and "Run again".

### 13.5 Normalisation (feature 15)

`frontend/ui/screens/mdm/catalogue/GlossaryScreen.tsx` (route `/mdm/glossary`) gains `Tabs` with four views: "Business terms" (today's content, unchanged), "Description words", "Description standards", "Units". The three new bodies live in a new file `frontend/ui/screens/mdm/catalogue/Wording.tsx` with its test.

- **Description words.** Chips by status with "Proposed {n}" first, and by kind. `DataTable`: the variant, the governed phrase, kind, language, material type, "{support} for, {against} against", "Would change {impact_n} descriptions", origin in words ("Built in", "Added by {name}", "Learned from steward decisions"), status. A conflict row carries the chip "Two phrases proposed". Actions: "Add a word" (sheet `term-word`), and on proposed rows "Use this word" and "Reject" (`approve`), on active rows "Retire". Loading: `Skeleton lines={6} label="Loading the word list"`. Empty: heading "No word proposed", body "Words appear here when stewards correct descriptions the same way several times." Error: heading "The word list could not be loaded", retry.
- **Description standards.** List of templates: material type, group, language, version, state. "New standard" and row "Edit" open a sheet (register `description-template` in `frontend/ui/sheets.ts`, body in a new file `frontend/ui/screens/mdm/catalogue/TemplateSheet.tsx` with its test): the ordered parts, each with its source chosen from the fixed list, required or optional; separator; case; maximum length filled with 40; and a live preview of 20 sample materials from `previewTemplate` (before, after, what was dropped, words not recognised), with "{n} of {m} already follow this standard". Lifecycle actions as on rule versions: "Send for review", "Approve" (not the author), "Retire". Empty: heading "No description standard yet", body "A standard says which parts a description has, in which order, for one material type."
- **Units.** System picker (`useSystemPick` from `catalogue/shared.tsx`). The line "Units are read from this system's own unit tables" or "This system's unit tables were not read. The built-in list is used." Table of tenant unit synonyms with the same propose and decide actions. Empty: "No extra unit word".

Proposals need no new screen. They are `cleaning_queue` rows and show in `/work/clean`.

| File | Change |
|---|---|
| `frontend/ui/screens/work/CleaningQueue.tsx` | Group title for the new `rule_id` values: "Description standard: {template name}" and "Unit of measure". No new tab (the screen has nine) |
| `frontend/ui/screens/object/ObjectExtras.tsx` | For the material object, a stat from `getConformance`: "Descriptions that follow the standard: {p}" and "Units in SAP's own codes: {p}", each linking to the cleaning queue filtered to that group. Hidden on 404 |

### 13.6 Documentation and journeys owned by the frontend lane

`frontend/docs/guide/rules.md` (precision, advisory, the floor), `frontend/docs/guide/work.md` (records to judge), `frontend/docs/guide/migration.md` (key forecast), `frontend/docs/guide/glossary.md` (words, standards, units) gain a section each; run `npm run help:index`. Journeys, so each feature sits in one: `docs/journeys/monthly-governance.md` (agree a floor, read precision, confirm or restore), `docs/journeys/find-fix-approve-send.md` (judge queued records; approve a normalisation proposal), `docs/journeys/migration-wave.md` (forecast, decide collisions, agree the mapping). Playwright on fixtures: extend `frontend/e2e/journeys-work.spec.ts` (judge one record real, one not an issue) and add the forecast flow to `frontend/e2e/load-journeys.spec.ts`.

---

## 14. Back-fill, privacy and rollback

### 14.1 Back-fill

- **Rule identity.** Section 5.3. Findings whose `details` holds no hash stay NULL and are shown as "revision not recorded".
- **Precision.** `measure` reads the whole ledger, including Wave 1's back-filled decisions (`origin = 'backfill'`, no rule hash). They land on the `''` row and count for a rule's first revision only (section 6.2). The first `evaluate` after an upgrade can therefore propose demotions from old decisions; this is the reason the default mode is `shadow` and the reason no floor exists until a person agrees one.
- **Word list.** Seeded by migration 213. The first `learn` reads the ledger from sequence 0.
- **Key forecast.** Nothing to back-fill. `NRIV` and the added fields arrive at the next configuration sync; until then `coverage.ranges_unresolved` says so.

### 14.2 Privacy and retention

- `api/services/semantic_erasure.py` (new, spine stub, lane B body): `erase_subject(session, tenant_id, record_keys: list[str]) -> dict` deletes `key_mapping_overrides` rows whose `source_key` or `target_key` is one of the keys' values. The spine adds the one call in `subject_requests.erase` beside Wave 1's `ledger.erase_subject`.
- `rule_review_queue` holds no key (it references the issue).
- The files under `staging/<tenant>/_keymaps/` are covered by the existing erasure scan, suppression filter, tenant sweep and `purge` because of where they are. Lane B proves it with a test, and proves that `load_dataset` and the process discovery listing do not see `_keymaps` as a table.
- `retention._purge_tenant` deletes the new tables' rows through the `ON DELETE CASCADE` on `tenant_id`.
- No LLM is called anywhere in this wave. Every number comes from a Python or SQL function.

### 14.3 Rollback

| Level | Action | Effect |
|---|---|---|
| Behaviour | `MERIDIAN_RULE_TUNING=off`, `MERIDIAN_REVIEW_QUEUE=false`, `MERIDIAN_KEY_FORECAST=false`, `MERIDIAN_NORMALISE=false`, `MERIDIAN_GLOSSARY_LEARN=false`, `MERIDIAN_RULE_IDENTITY=false`; restart api and worker | The platform behaves as after Wave 1. Tables stay. Nothing is lost. |
| One demotion | `POST /rule-demotions/{id}/restore` | The rule counts again from the next run. |
| All demotions | `MERIDIAN_RULE_TUNING=shadow` | `advisory_ids` returns nothing; live rows stay as a record and are shown as shadow. |
| Normalisation proposals already queued | Reject them in the cleaning queue (bulk reject by group) | Proposals are never applied without approval, so nothing in SAP or in staged data changed. |
| A word or a standard | Retire it | The next cleaning run no longer uses it. |
| An agreed scenario | `PATCH` it to `archived`; reject the `transfer_value_mappings` rows it wrote (they carry the pair scope) | |
| Schema | `alembic downgrade 200` | Drops 213, 212, 211, 210 in that order. Export first: `GET /rule-precision`, the mapping files, `GET /normalisation/terms`. The four `findings` columns are dropped; `details.rule_hash` is still there, so nothing that existed before is lost. Objects under `_keymaps/` are removed by the tenant storage sweep. |

A score computed while a rule was advisory is not recomputed by a rollback; the next run scores with the rule counted.

---

## 15. Performance budget

| Item | Budget | How it is held |
|---|---|---|
| Existing 400k check | `tests/checks/test_perf_400k.py` keeps `BUDGET_SECONDS = 60`, unchanged, with rule identity on | The engine does no new work per row; the file is not edited |
| `rule_identity.register` | 19,000 rules of one run in at most 2 s | One `COPY` and two statements |
| Findings insert | At most 5% slower than before for 19,000 rows | Four scalar columns |
| `rule_precision.measure` | 100,000 standing decisions over 2,000 rules in at most 5 s | Set-based SQL on `ix_decision_ledger_key` |
| `review_queue.plan` | 400,000 open issues over 500 rules in at most 10 s | Partial index `ix_record_issues_check_open`; at most 2,000 candidates read per chosen rule |
| Advisory in a run | No measurable cost | One set lookup per result |
| Key forecast | 400,000 source keys against 400,000 target keys, four identity fields, 200 intervals: classification, range state and files in at most 30 s; peak resident growth at most the DuckDB `memory_limit` plus 256 MB | DuckDB joins on projected columns, results written by `COPY`; new perf test |
| Key forecast pages | p95 under 500 ms for a page of 500 from a 400,000-row file | Parquet with row groups of 50,000, sorted by `class` then key; projection and filter pushed down |
| Normalisation in the cleaning run | 400,000 material rows with 40,000 distinct descriptions and five unit columns in at most 20 s, and at most 300 MB above the frame | Distinct values first, merge back; no `iterrows`; new perf test |
| `normalisation.learn` | 50,000 ledger rows in at most 30 s | Streamed with a server-side cursor |
| API reads | Rule precision list, queue list, scenario, terms list: p95 under 300 ms | The indexes of sections 6.1, 8.5 and 9.3 |

The three new perf tests carry the marker `perf` and are added to `.github/workflows/perf-400k.yml` by the spine.

---

## 16. Acceptance tests

Postgres tests end in `_pg.py` like their siblings. Each lane's tests live in its own files.

### Spine

| Test | Asserts |
|---|---|
| `tests/test_migration_210_213_pg.py::test_tables_have_forced_rls` | Every new table has `relrowsecurity` and `relforcerowsecurity`, and a second tenant reads no row |
| `::test_findings_columns_default` | An existing finding row has `rule_hash`, `rule_revision`, `snapshot_id` NULL and `advisory` false |
| `::test_one_live_demotion_per_rule` | A second live row for one rule is refused by the partial unique index |
| `::test_one_pending_queue_row_per_issue` | The same for `rule_review_queue` |
| `::test_seed_words_present` | Each tenant has the seven built-in abbreviations and the built-in unit words as active seed rows |
| `tests/test_migration_round_trip_pg.py` (existing) | Upgrade to head and downgrade to 200 leave the schema as before |
| `tests/test_config_registry_fields.py::test_every_registered_wave2_field_is_in_the_dictionary` | `NRIV` and each field the spine added to `sap/spro_tables.py` and `sap/extraction_registry.py` exists in `sap/dictionaries/ecc6/tables/<TABLE>.json` |

### Lane A (rule identity and self-tuning)

| Test | Asserts |
|---|---|
| `tests/test_rule_identity_pg.py::test_same_logic_same_revision` | Two runs of an unchanged rule give one `rule_revisions` row and `rule_revision = 1` on both findings |
| `::test_changed_logic_next_revision` | Activating a tenant version changes the hash; the next finding has `rule_revision = 2`, `source = 'tenant_version'` and the version number |
| `::test_yaml_key_order_is_not_a_change` | Reordering a rule's keys gives the same hash and revision |
| `::test_finding_carries_snapshot_id` | With a sealed manifest the finding's `snapshot_id` is the manifest id; without one it is NULL |
| `::test_details_rule_hash_still_written` | `details->>'rule_hash'` equals the column (the Wave 1 trigger depends on it) |
| `::test_resume_restores_rule_hash` | A checkpoint-resumed module's findings keep `rule_hash` and `rule_revision` |
| `::test_backfill_from_details_is_idempotent` | Rows with only the `details` key get the column, revisions numbered by time; a second run changes nothing |
| `::test_flag_off_writes_nothing` | With `MERIDIAN_RULE_IDENTITY=false` the columns stay NULL and the run's results are otherwise equal |
| `tests/test_rule_precision.py::test_interval_reuses_wilson` | `interval(k, n, 0.95)` equals `fix_calibration.wilson(k, n, 1.96)` to six places; `n = 0` gives `(0, 1)` |
| `tests/test_rule_precision_pg.py::test_reject_is_false_positive_and_the_rest_real` | One each of `reject`, `waive`, `accept`, `fix_value` gives `real = 3`, `reject = 1`, precision 0.75 |
| `::test_withdrawn_and_reopened_decisions_do_not_count` | After `withdraw` or `reopen` the key is not counted |
| `::test_carried_decision_counts_on_the_judged_revision` | A decision made on revision 1 and carried into a run of revision 2 counts for revision 1 only |
| `::test_backfilled_decisions_count_only_while_revision_is_one` | Decisions with no hash are in the evidence at revision 1 and out of it at revision 2 |
| `::test_bulk_cap_limits_one_burst` | 500 rejects by one person in one minute add `bulk_cap` to `reject_eff` and 500 to `reject` |
| `::test_sandbox_scope_is_ignored` | A `sandbox:` decision changes nothing |
| `::test_queue_real_counts_until_a_ledger_decision` | A `confirmed_real` verdict adds one; after a `reject` on the same key it no longer does |
| `::test_100k_decisions_within_budget` (perf) | Section 15 |
| `tests/test_rule_tuning_pg.py::test_no_floor_no_demotion` | With no agreed floor `evaluate` writes no row |
| `::test_demotes_when_upper_bound_below_floor` | 40 decisions, 10 real, two people, floor 0.8, mode `on`: one `advisory` row, an audit row `rule.demoted`, one notification to the rule owner |
| `::test_does_not_demote_on_point_estimate_alone` | Precision under the floor with an interval that still reaches it: no row |
| `::test_too_few_decisions_no_demotion` | `n_eff` below `min_decisions`: no row |
| `::test_single_actor_gives_proposal` | The same evidence from one person gives `proposed` with `proposed_because = 'single_actor'` |
| `::test_critical_rule_gives_proposal` | A critical rule gives `proposed` with `critical`; with the flag true it gives `advisory` |
| `::test_shadow_mode_changes_nothing` | State `shadow`; `advisory_ids` is empty; no notification |
| `::test_restored_when_rule_changes` | A new hash closes the row with `rule_changed` |
| `::test_restored_only_when_lower_bound_reaches_floor` | Precision back above the floor with the lower bound under it stays advisory; with the lower bound at the floor it is restored |
| `::test_manual_restore_holds_until_more_evidence` | After `restore` the next `evaluate` on the same counts writes nothing; after `min_decisions` more decisions it can demote again |
| `::test_confirm_restore_dismiss_permissions_and_notes` | 403 without the permission; 400 without a note; 409 from the wrong state |
| `::test_notification_holds_counts_only_and_is_sent_once` | No record key or value in the inbox row; a second `evaluate` sends nothing |
| `tests/test_advisory_run_pg.py::test_advisory_rule_runs_and_is_marked` | The finding exists with `advisory = true` and its failing records are stored |
| `::test_advisory_rule_is_out_of_the_score` | The module score equals the score of the same run without that rule; a critical advisory rule does not cap the score |
| `::test_record_failing_only_advisory_rules_is_clean` | It is counted clean |
| `::test_advisory_set_is_in_the_rule_set_fingerprint` | Demoting a rule changes `metadata.rule_set` |
| `::test_advisory_issues_get_no_sla_or_auto_assignment` | `triage.run_tenant` leaves them unassigned with no deadline |
| `::test_work_lists_exclude_advisory_by_default` | Default list has none; `advisory=only` has only them |
| `tests/test_review_queue.py::test_rule_weight_cases` | Each row of the table in section 7.2, including None for a settled rule |
| `::test_pick_spreads_over_strata_then_by_order_key` | With three context values and a quota of six, two of each are picked, lowest `order_key` first; a value already decided twice gets fewer |
| `::test_order_key_is_stable_and_salted` | Same inputs, same key; another salt, another order |
| `tests/test_review_queue_pg.py::test_plan_respects_per_rule_and_per_steward_caps` | No rule above its quota; no assignee above the cap |
| `::test_plan_is_idempotent` | A second `plan` adds no row |
| `::test_recheck_rules_get_a_share` | With an advisory rule and a full budget, at least one tenth of the rows are its records |
| `::test_decided_and_stale_rows_are_closed` | A decision closes its row as `decided`; a resolved issue, a changed rule and a 31-day-old row become `expired` |
| `::test_verdict_real_sets_steward_verdict_and_event` | `record_issues.steward_verdict = 'real'`, an event with `action = 'verdict'`, no ledger row |
| `::test_skip_needs_a_note_and_is_not_requeued` | 400 without a note; the next `plan` does not pick the record |
| `::test_400k_issues_within_budget` (perf) | Section 15 |
| `tests/test_rule_precision_route_pg.py` | Shapes of section 11.1; policy bounds; tenant isolation |

### Lane B (key forecast)

| Test | Asserts |
|---|---|
| `tests/test_golden_system_keys.py::test_existing_functions_unchanged` | `qualify`, `plain`, `pick_key`, `contribution_systems` give today's answers on today's test cases |
| `::test_split_round_trips_qualify` | `split(qualify(k, s)) == (k, s)`; a plain key gives `(k, None)` |
| `::test_shift_offset_keeps_padding_and_length` | `0000001000` shifted by 9000000 is `0009001000`; a result longer than the field is None; a key with letters is None for `offset` |
| `::test_target_key_override_wins_over_rule` | An override `map_to_existing` beats the group's `offset` rule; basis says which |
| `::test_key_objects_cite_only_dictionary_fields` | Every table and field named in `KEY_OBJECTS` exists in the ECC dictionary |
| `tests/test_key_forecast.py::test_propose_rules_table` | Each row of the table in section 8.7 step 8, including no proposal when the range is exhausted |
| `::test_offset_is_smallest_free_power_of_ten` | With target keys in 1 to 5000 and source keys 1 to 3000, the offset is 10000; with an internal interval ahead at 10000 to 99999 it is 100000 |
| `tests/test_key_forecast_pg.py::test_free_same_and_different_objects` | Three source customers: one number unused in the target (`free`), one with equal identity fields (`same_object`), one with a different name and city (`different_object`) |
| `::test_golden_cluster_beats_identity_fields` | Two records in one cluster are `same_object` with evidence `golden_cluster` though their names differ |
| `::test_do_not_match_forces_different` | A pair constraint gives `different_object`, evidence `pair_constraint`, though the fields are equal |
| `::test_too_few_fields_needs_decision` | One comparable field: `different_object`, evidence `none`, `needs_decision` true |
| `::test_duplicate_under_other_number_proposes_map_to_existing` | A cluster joining source 1000 to target 7000 gives `duplicate_of` and a proposed override |
| `::test_range_states` | One key in each of `fits_external`, `in_internal_issued`, `in_internal_ahead`, `outside_all`; `ENVOP` set gives `unchecked_by_config`; a group with no interval gives `unresolved` and is listed in coverage |
| `::test_issued_to_uses_highest_existing_key_when_above_nrlevel` | A target key above `NRLEVEL` inside the interval moves `issued_to` |
| `::test_reached_in_months_from_created_dates` | 120 records created in the last 12 months and a key 50 above `issued_to` give 5 months; no dates gives NULL |
| `::test_rate_from_two_snapshots_is_preferred` | With an older sealed snapshot the basis is `nriv_delta` |
| `::test_overlapping_source_and_target_intervals_are_listed` | Present in `ranges[].overlaps` |
| `::test_capacity_after_merge` | `incoming`, `left_after` and `months_left_after` for a `renumber_internal` proposal |
| `::test_company_code_scenario_same_system_has_no_number_collisions` | Number classes are skipped; `segments` holds `KNB1` counts and the differing-field histogram |
| `::test_plant_scenario_reports_valuation_area_mismatch` | Different `T001K.BUKRS` behind the two plants: `MBEW` not comparable, with the reason |
| `::test_missing_table_is_coverage_not_failure` | Without `BUT000` in a snapshot the run is `done`, the object is under `tables_missing`, the others are forecast |
| `::test_base_unit_conflicts_counted` | A same-object material pair with different `MARA.MEINS` is counted |
| `::test_result_files_hold_keys_and_codes_only` | The Parquet schema has no column outside section 8.6 |
| `::test_keymaps_are_not_listed_as_tables` | `load_dataset` and the process discovery listing of the tenant's staging prefix see no `_keymaps` object |
| `::test_erasure_removes_subject_from_keymaps_and_overrides` | After an erasure of a customer the key is in no result file and no override row |
| `::test_run_is_deterministic` | Two runs on the same snapshots give the same `result_sha256` |
| `::test_validate_catches_each_violation` | One scenario per violation code of section 8.7 |
| `::test_agree_refuses_until_valid_then_publishes_exceptions` | 409 with violations; after they are resolved the scenario is `agreed` and each confirmed `map_to_existing` override is a confirmed `transfer_value_mappings` row |
| `::test_proposer_cannot_confirm_own_rule` | Skipped with the reason; a system proposal can be confirmed by anyone with `approve` |
| `::test_unsealed_side_is_409` | |
| `tests/test_mdm_merge_keys_pg.py::test_cross_system_merge_writes_confirmed_override` | Merging a source-system record into a target-system record with an open scenario gives one override, `origin = 'merge'`, with the event id |
| `::test_unmerge_and_undo_reject_the_override` | Each of `unmerge`, `undo_last_merge`, `revert_event` sets it to `rejected` |
| `::test_same_system_merge_writes_nothing` | No override |
| `::test_override_failure_never_fails_the_merge` | With the override insert made to raise, the merge still commits |
| `::test_key_impact_is_read_only` | It returns the implied mapping and writes no row |
| `tests/test_key_forecast_perf.py::test_400k_by_400k_within_budget` (perf) | Section 15, time and memory |
| `tests/test_key_forecast_route_pg.py` | Shapes of section 11.2; object scope on the collisions page; tenant isolation |

### Lane C (normalisation)

| Test | Asserts |
|---|---|
| `tests/test_unit_normaliser.py::test_internal_code_is_unchanged` | `ST` with `ST` in `T006.MSEHI` gives `unchanged` |
| `::test_commercial_code_maps_through_t006a` | `PC` gives `ST` from the English `MSEH3` row; the given language is tried first |
| `::test_technical_iso_and_text_forms` | A `MSEH6` value, a primary `ISOCODE` and an exact `MSEHL` text each resolve; a non-primary ISO code does not |
| `::test_ambiguous_is_not_guessed` | A text mapping to two internal codes gives status `ambiguous` and the value unchanged |
| `::test_never_maps_to_a_code_the_system_lacks` | The built-in `each` to `EA` is used only when `EA` is in `T006.MSEHI`; otherwise `invalid` |
| `::test_idempotent` | `normalise_unit(normalise_unit(x)) == normalise_unit(x)` for every case above |
| `::test_without_unit_table_falls_back_to_sap_uom` | `units = None` gives today's `sap_uom` answer |
| `::test_dimension_found_from_iso_code` | `unit_dimension(units, 'mass')` is the `DIMID` of the unit with ISO code `KGM`; None when the table has none |
| `::test_si_factor_and_same_dimension` | Kilogram to gram is 1000 from `ZAEHL`, `NENNR`, `EXP10`; units of two dimensions are not the same dimension |
| `tests/test_description_template.py::test_render_orders_parts_and_applies_case` | Noun, modifier, size in template order, upper case |
| `::test_variants_become_governed_phrases` | `STAINLESS STEEL` and `S/STEEL` both give the governed phrase |
| `::test_never_exceeds_max_len_and_never_cuts_a_token` | For 1,000 generated inputs the output is at most `max_len` and every output token is a whole governed token |
| `::test_abbreviates_before_dropping_and_drops_optional_parts_last_first` | The order of shortening is as section 9.2 says; `dropped` lists what went |
| `::test_required_parts_too_long_gives_no_text` | Status `too_long`, `text` None |
| `::test_conforming_description_is_returned_unchanged` | Status `conforms` |
| `::test_idempotent` | `render(parse(render(x))) == render(x)` |
| `::test_unknown_tokens_are_kept_and_reported` | An unknown token is in the output and in `unknown` |
| `::test_material_description_unchanged_for_existing_callers` | Today's seven cases give today's output |
| `::test_token_diff_finds_replacements_only` | `S/STEEL BOLT M10` to `SS BOLT M10` gives `[("S/STEEL", "SS")]`; an insertion or a block of more than three tokens gives nothing |
| `tests/test_cleaning_normalisation.py::test_unit_proposal_uses_system_code` | A candidate with `rule_id = 'NORM_UOM'`, before and after for the unit column, confidence 90 |
| `::test_description_proposal_names_template_and_version` | `rule_id = 'NORM_DESC:<id>:<version>'`; confidence 90, 75 or 60 by status |
| `::test_no_double_proposal_with_legacy_standardiser` | With a context, one candidate per field; without, today's candidates |
| `::test_maktg_is_never_proposed` | No candidate touches the matchcode column |
| `::test_too_long_and_ambiguous_are_flags_without_value` | Category `validation`, no after value |
| `::test_wrong_dimension_and_conversion_mismatch_are_flagged` | A volume unit in the weight unit column; an alternative unit ratio that contradicts the SI factors |
| `::test_only_rows_in_a_template_language_are_handled` | A German description with only an English template gets no candidate |
| `::test_stats_summary` | Totals, conforming count and top unknown tokens per material type |
| `tests/test_normalisation_pg.py::test_context_loads_active_templates_and_words_only` | Draft templates and proposed words are not in the context |
| `::test_most_specific_template_wins` | Type and group beats type; type beats the default |
| `::test_template_lifecycle_and_four_eyes` | The author cannot approve; activating retires the previous active version; one active per scope |
| `::test_template_source_outside_the_list_is_refused` | 400 for a part naming any other field |
| `::test_learn_from_fix_value_proposes_after_min_support` | Five ledger `fix_value` rows on `MAKT.MAKTX` with the same replacement, from two records, give one `proposed` word with `support = 5`; four give none |
| `::test_learn_from_cleaning_override_counts_against` | An approval with an edited value adds `against` to the word undone and support to the steward's phrase |
| `::test_learn_is_incremental_and_idempotent` | A second run from the stored cursor changes no count |
| `::test_conflicting_phrases_are_flagged` | Two proposals for one variant both have `conflict` true |
| `::test_learned_word_is_never_active_without_a_person` | After `learn` no learned row is `active` |
| `::test_own_proposal_cannot_be_activated_by_proposer` | Skipped with `own_proposal` |
| `::test_unit_word_must_be_an_internal_code` | 400 otherwise |
| `::test_retired_seed_word_stops_applying` | After retiring the built-in abbreviation the next context no longer uses it |
| `::test_sensitive_field_is_not_learned` | A ledger row on a field `is_sensitive` marks produces no candidate |
| `tests/test_normalisation_perf.py::test_400k_descriptions_within_budget` (perf) | Section 15, time and memory |
| `tests/test_normalisation_route_pg.py` | Shapes of section 11.3; tenant isolation |

### Lane D (frontend)

| Test | Asserts |
|---|---|
| `frontend/ui/screens/rules/Precision.test.tsx` | Loading, empty, error and filled states; the no-floor card and the prefilled sheet; the shadow line; each state chip; actions disabled without the permission, with the reason |
| `frontend/ui/screens/rules/RulePrecisionCard.test.tsx` | The interval, the per-revision list, each demotion sentence, the advisory banner |
| `frontend/ui/screens/work/TeachQueue.test.tsx` | The four states; each "why chosen" sentence; "Cannot judge" asks for a reason; "Not an issue" calls the existing decide |
| `frontend/ui/screens/load/KeyForecasts.test.tsx`, `KeyForecast.test.tsx`, `KeyForecastTabs.test.tsx` | The four states of the list and of each tab; each class and range state in words; "Agree" disabled with the first violation; the unknown-rate cell |
| `frontend/ui/screens/mdm/catalogue/Wording.test.tsx`, `TemplateSheet.test.tsx` | The four states of each view; the conflict chip; the source list holds exactly the allowed sources; the preview; the author cannot approve |
| `RuleTabs.test.tsx`, `FindingDepth.test.tsx`, `RuleBoard.test.tsx`, `FindingsBoard.test.tsx`, `Queues.test.tsx`, `Pair.test.tsx`, `ClusterDetail.test.tsx`, `CleaningQueue.test.tsx`, `ObjectExtras.test.tsx`, `GlossaryScreen.test.tsx`, `Load.test.tsx` (extended) | The added column, chip, card, tab or line, and that each hides or falls back when its read fails or returns 404 |
| `frontend/lib/api/v2/fixtures/fixtures.test.ts` (existing) | New fixtures registered |
| `frontend/lib/v2/help.test.ts` (existing) | `/load/keys` and `/load/keys/[id]` map to a chapter |
| Existing gates | `npm run lint:tokens`, `node scripts/i18n-extract.mjs` (0 untranslated, 0 missing, 0 gaps), the middle dot test, `pageHeader-routes.test.ts` |
| `frontend/e2e/journeys-work.spec.ts`, `frontend/e2e/load-journeys.spec.ts` (extended) | On fixtures: judge two queued records; run a forecast, decide one collision, see the mapping check pass |

---

## 17. Build lanes

One short serial step, then four lanes in separate worktrees. File ownership is disjoint. A lane that needs a change in a file it does not own stops and reports it; it does not edit the file.

### 17.1 Step 0: spine (one agent, merges first)

Owns:

- `db/migrations/versions/210_rule_result_identity.py` (revision `"210"`, `down_revision = "200"`), `211_rule_tuning.py`, `212_key_forecast.py`, `213_normalisation.py` (each revises the one before; the integrator renumbers). Each with a working `downgrade`.
- `db/schema.py` (models for the new tables and columns)
- `api/config.py`, `.env.example`
- `api/main.py` (register the three new routers)
- `workers/celery_app.py`, `workers/scheduler.py` (task imports and the two beat entries)
- `sap/spro_tables.py`, `sap/extraction_registry.py` (the `NRIV` entry and the fields of section 8.3)
- `api/services/subject_requests.py` (the one call to `semantic_erasure.erase_subject`)
- `.github/workflows/perf-400k.yml` (the three new perf test paths)
- Interface stubs with the exact signatures of this document, bodies raising `NotImplementedError` (routers empty, tasks returning `{"status": "disabled"}`, perf tests skipping): `api/services/rule_identity.py`, `rule_precision.py`, `rule_tuning.py`, `review_queue.py`, `key_forecast.py`, `semantic_erasure.py`, `normalisation.py`; `api/routes/rule_precision.py`, `key_forecasts.py`, `normalisation.py`; `workers/tasks/rule_tuning.py`, `key_forecast.py`, `normalisation.py`; `tests/test_key_forecast_perf.py`, `tests/test_normalisation_perf.py`
- `tests/test_migration_210_213_pg.py`, `tests/test_config_registry_fields.py`
- `CLAUDE.md` (migration head and counts)

After the spine merges, the stub files belong to the lanes below.

### 17.2 Lanes

**Lane A: rule identity and self-tuning** (parts A and B)

- `checks/base.py`, `checks/runner.py`, `checks/lifecycle.py`, `checks/self_tune.py` (only the rename of `_candidates` to a public name)
- `workers/tasks/run_checks.py`
- `api/services/rule_identity.py`, `rule_precision.py`, `rule_tuning.py`, `review_queue.py`
- `api/services/triage.py` (the advisory exclusion)
- `api/routes/rule_precision.py`, `api/routes/run_timeline.py` (the one `COALESCE`), and the `advisory` field and filter on the findings and work list routes it names in its pull request
- `workers/tasks/rule_tuning.py`
- Tests: `tests/test_rule_identity_pg.py`, `test_rule_precision.py`, `test_rule_precision_pg.py`, `test_rule_tuning_pg.py`, `test_advisory_run_pg.py`, `test_review_queue.py`, `test_review_queue_pg.py`, `test_rule_precision_route_pg.py`

**Lane B: key and number collision forecast** (part C)

- `api/services/golden_keys.py`, `api/services/mdm_merge.py`, `api/services/consolidation_pack.py`
- `api/services/key_forecast.py`, `api/services/semantic_erasure.py`
- `api/routes/key_forecasts.py`, `workers/tasks/key_forecast.py`
- Tests: `tests/test_golden_system_keys.py` (extended), `test_key_forecast.py`, `test_key_forecast_pg.py`, `test_mdm_merge_keys_pg.py`, `test_key_forecast_perf.py`, `test_key_forecast_route_pg.py`

Uses lane C by interface only: the base unit count of step 9 needs no lane C code (it compares `MARA.MEINS` values as extracted).

**Lane C: normalisation** (part D)

- `api/services/country_normalisers.py`, `api/services/standardisers.py`, `api/services/cleaning_engine.py`
- `api/services/normalisation.py`, `api/services/tenant_seed.py` (the seed words)
- `workers/tasks/run_cleaning.py`, `workers/tasks/normalisation.py`
- `api/routes/normalisation.py`
- Tests: `tests/test_unit_normaliser.py`, `test_description_template.py`, `test_cleaning_normalisation.py`, `test_normalisation_pg.py`, `test_normalisation_perf.py`, `test_normalisation_route_pg.py`

**Lane D: frontend** (section 13)

- Everything under `frontend/` named in section 13
- `docs/journeys/monthly-governance.md`, `docs/journeys/find-fix-approve-send.md`, `docs/journeys/migration-wave.md`

Builds on fixtures against the response shapes of section 11 and needs no backend lane to be finished.

### 17.3 Merge order

1. Spine
2. Lane A (it changes the run and the findings rows; the others read them)
3. Lane B and lane C, in either order (no shared file, no dependency)
4. Lane D (any time after the spine; last by default, so its e2e run sees the real API shapes)

No lane other than the spine adds a migration. A lane that finds it needs a schema change reports it; the change is added as 214 after the spine's four.

After the last merge, on the first customer box: leave `MERIDIAN_RULE_TUNING=shadow`, run two analyses, read the shadow list with the rule owners, agree a floor, then switch to `on`. Run a configuration sync so `NRIV` and the unit fields are present before the first forecast and the first cleaning run.

---

## 18. Open decisions, and the choice made

| # | Question | Choice made in this specification |
|---|---|---|
| 1 | What is a rule version? | The logic hash is the identity; a per-tenant, per-rule integer `rule_revision` is its readable form. `rule_versions.version` is kept as an attribute of the revision, because a shipped rule has no such number and most rules are shipped. |
| 2 | What is the snapshot id on a result? | `snapshot_manifests.id`. `version_id` already names the data; the new column ties the result to the sealed proof, and is NULL when the data was not sealed. |
| 3 | Is there a default precision floor? | No. Demotion needs a floor a named person agreed. The screen suggests 0.80. |
| 4 | When exactly is a rule demoted? | When the upper end of the 95% Wilson interval is below the floor on at least 30 effective decisions from at least two people. A point estimate below the floor is not enough. Restoring needs the lower end at or above the floor, or a changed rule, or a person. |
| 5 | Can one bulk click demote a rule? | No. One person's decisions inside one minute count for at most 25, and a single person's evidence gives a proposal, not a demotion. |
| 6 | Does a demotion rescore the last run? | No. It applies from the next run, and the advisory set is part of the rule set fingerprint, so two runs are compared knowingly. Rescoring a finished run would change a number people have already reported. |
| 7 | Are critical rules demoted automatically? | No, by default. They get a proposal a person with `approve` confirms. `MERIDIAN_RULE_TUNING_DEMOTE_CRITICAL=true` changes that. |
| 8 | Is an advisory rule hidden? | No. It runs, its records are tracked and reviewable, and the queue keeps sampling it, or it could never be restored. It is out of the score, the gates, clean-record counts, service levels and automatic assignment. |
| 9 | The ledger has no "real, fix later" decision. How do positives arrive fast enough? | A queue verdict "Real issue" is kept on the queue row and counted until a ledger decision on the key replaces it. The Wave 1 ledger vocabulary and triggers are not changed. |
| 10 | Two precision figures now exist (ledger based here, `steward_verdict` based in the pilot scorecard). | The ledger figure is the one that demotes and the one the rule screens show. The pilot scorecard and `self_tune.propose` are left as they are in this wave; moving them to the ledger figure is a small later change once both have run side by side. |
| 11 | Does a decision from before hashes were tracked count? | Yes, for a rule's first revision only. It is the only logic the tenant ran. From the second revision on it is history. |
| 12 | Where do forecast rows live? | Parquet under `staging/<tenant>/_keymaps/<run>/`, keys and codes only, so erasure, suppression and purge already cover them. Postgres holds scenarios, summaries, rules and decided exceptions. |
| 13 | How is "same object" decided for a colliding number? | Golden cluster, then match score, then pair constraint, then exact identity fields; when unsure, different. No second fuzzy matcher is built. Fuzzy pair scoring of every colliding pair through the match engine is left for a later wave. |
| 14 | `NRIV.OBJECT` values and the group to interval join | Held in one overridable constant and confirmed against a real extract as lane B's first task. An interval that cannot be found is reported as unresolved, never assumed. |
| 15 | `NRLEVEL` on buffered ranges | Issued-to is the greater of `NRLEVEL` and the highest existing key in the interval. |
| 16 | How far does an agreed mapping travel? | Decided exceptions go to `transfer_value_mappings`, so system comparison uses them at once. Rule-based mappings are delivered as the mapping file. Applying offset rules inside `system_compare` and the migration engine is a later wave. |
| 17 | Does a steward merge need a second confirmation as a key mapping? | No. A cross-system merge writes its mapping as confirmed, and undoing the merge rejects it. |
| 18 | Does the forecast change how golden keys are built? | No. `pick_key` and the `@@` form are unchanged. The forecast adds `target_key` for what a key becomes after a merge. |
| 19 | Business partner segments and classification-based description attributes | Not in Wave 2. Business partner is forecast at number level only; description parts come from the listed `MARA` fields, the material group text and the existing description. |
| 20 | Is the normalisation word list the business glossary? | No. `glossary_terms` describes fields. `normalisation_terms` is a separate table, shown as a second view of the same glossary screen. |
| 21 | Can a learned word apply itself? | Never. Learning proposes; a person activates. A disputed active word notifies its owner and stays until a person retires it. |
| 22 | What happens to the built-in unit map and abbreviations? | Seeded as active words per tenant, so day-one behaviour is equal and each one can now be retired. The functions stay as the fallback for a tenant with no word list and a system with no unit tables. |
| 23 | Is the dimension key hard-coded? | No. Mass, length and volume are found from the system's own units by ISO code (`KGM`, `MTR`, `MTQ`). |
| 24 | Two registry entries name fields that are not in their table's dictionary (`T134.MTBEZ`, `T006.MSEHL`). | Not cited and not fixed here; reported for a separate fix, since they predate this wave and changing them could alter existing reads. |
| 25 | New routes or existing screens only? | Two new routes, `/load/keys` and `/load/keys/[id]`, for the forecast. Everything else lands on existing screens. |

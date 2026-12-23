# Meridian Phase 2, Wave 5 (Scale and Aletheia): build specification

Author: NXT Meridian
Date: 2026-12-23
Branch: `feat/phase2-w5` (from the Wave 1 specification commit; built after Waves 1 to 4 are merged)
Status: spine built (migrations 226 to 230); bindings verified in section 1.1. This document is the contract for the build lanes in section 17. It contains no production code.

Wave 5 closes Phase 2. It adds five features and one proof:

| # | Feature | One line |
|---|---|---|
| 5 | Precision gate | No induced rule becomes active without a precision estimate from a steward's review of a sample of the records it would flag. |
| 6 | Intent check | A rule written from plain language reads itself back in words and shows real records it fails and passes; a steward approves the rule and its tests before it goes to the gate. |
| 14 | Attributes from text | Values for classification characteristics and structured fields are found in free text, each with a confidence and the exact span of text it came from. Low confidence goes to a steward. |
| 20 | Record-level contracts | A data contract is judged on every changed record of a delta extraction, not only on a run's score. |
| 21 | Rule packs | A tenant's rule set is exported and imported without data, in global, regional and country layers, with every override visible, as a signed file. |
| Scale | Large tenant proof | The whole Phase 2 path is run and budgeted at tens of millions of rows and hundreds of company codes. |

Aletheia stays on premises. No record value, text or key leaves the customer network in any part of this wave.

---

## 1. What was verified in the code, and what could not be

Every statement in the first table was read in the worktree. Builders must re-check line numbers.

| Topic | Verified fact |
|---|---|
| Rule activation today | Three writers put a rule into the running set. `api/routes/learned_rules.approve_sync` inserts an `active` row in `rule_versions` under a new `LR-` id. `api/services/rule_promotion.enable` flips or inserts a `rules` row with `source = 'promotion'` (honoured by `checks/overrides.load_overrides` for generated ids only). `api/routes/rule_authoring.publish_draft` upserts a `rules` row with `source = 'custom'` from an `ai_proposed_rules` draft. A fourth path is the rule lifecycle move `in_review` to `active` (`checks/lifecycle.TRANSITIONS`, written in `api/routes/rules.py`). |
| Learned rule evidence | `api/services/learned_rule_review.py` is pure: lift, DDIC anchor, out-of-dictionary values, redundancy. It has no precision figure and reads no steward verdict. |
| Promotion evidence | `api/services/rule_promotion.classify` (read from `origin/main`) sorts generated rules into `promote`, `review`, `skip_unused`, `needs_value_set` by populated share and failure rate. State is one `tenant_settings` row per module (`rule_promotion.<module>`). The dry run loads the dataset inside the API request (`api/routes/rule_promotion._evaluate`). |
| Rule authoring | `api/services/rule_authoring.py`: the prompt holds field metadata and whitelisted aggregate statistics only (`SAFE_STATS`, `assert_no_values`, `redact_ctx`). `validate_rule_yaml` checks class, severity, dimension and that every column is a dictionary field. `dry_run` returns counts and a masked sample. Nothing compares the compiled rule with what the author meant. |
| Rule scoping | A rule can carry `applies_when` (`checks/runner.apply_context`): a per-field filter with `not_in`, `contains_any`, `populated` and others. The scoped population is what `total_count` and `pass_rate` describe. There is no notion of an organisational layer. |
| Suppressions | `rule_suppressions` with a NULL `record_key` keeps a whole rule out of the score until `expires_at` (`checks/lifecycle.for_scoring`). |
| Kept failing keys | `checks/base.MAX_FAILING_KEYS = 100_000`. A rule keeps the first 100,000 failing records in frame order. |
| Contracts | `contract_compliance.evaluate_run` judges quality by dimension scores, volume by module row counts, and schema terms against `master_records` with `status = 'golden'`. `contract_enforcement.object_breaches` judges a run's stored `dqs_summary` per object. Neither looks at a changed record. `drift_alerts.py` is about configuration drift (`config_drift_log`), not data. |
| Packs and bundles | `policy_packs.py` reads the static `sap/policy_packs.yaml` and materialises classes per tenant. `config_bundle.py` is a pure diff over six sections (`KEYS`); `api/routes/admin_tools.py` exports and imports it, additive, with a dry run. The bundle is not signed and has no layers. |
| Signing | `api/middleware/licence_keys.py` verifies Ed25519 signatures with `cryptography` against vendor public keys compiled into the image (`public_keys()`, `verify(signature, message)`). `api/utils/crypto.py` holds the Fernet helper that encrypts stored secrets. |
| Aletheia sidecar | `api/services/aletheia_engine.py` calls `/health`, `/license`, `/api/tenants`, `/learn`, `/model-insights` and the fact graph routes. It has no extraction route. `docs/project/aletheia-capability-map.md` records that Meridian holds no contract for the sidecar's question answering or chat-completion surface. `aletheia_records.py` records the owner's decision that a run's records may go to the self-hosted sidecar and never to an external model. |
| Language model | `llm/provider.get_llm()` returns whatever the tenant configured, which can be a cloud provider. `build_llm_from_config(provider, model, base_url, ...)` builds a client for one named endpoint. |
| Classification tables | Present in `sap/dictionaries/ecc6/tables`: `CABN`, `CAWN`, `AUSP`, `KSSK`, `KLAH`, `INOB`, `MAKT`, `MARA`, `T001`, `T001W`, `T001K`. `sap/extraction_registry.py` extracts `MARA` and `MAKT` (English only, `SPRAS = 'EN'`) for `material_master`; it does not extract the classification tables. `api/services/material_360.py` knows `AUSP`, `KSSK`, `INOB` by object key `OBJEK`. |
| Long text tables | **Not present.** `STXH` and `STXL` are not in `sap/dictionaries` (the only mention of `STXH` in the repository is a detection hint in `api/services/exception_engine.py`). `KSML` (characteristics of a class), `CABNT` and `CAWNT` (texts) are also absent. No field of those tables is cited in this document. |
| Delta limit | `api/services/delta_extraction.HASH_ROW_LIMIT = 2_000_000`. A table above it is not compared, so Wave 1 writes no delta set for it. |
| Worker | `docker-compose.yml`: worker `mem_limit` `${MERIDIAN_WORKER_MEM_LIMIT:-8g}`, `--concurrency=4`, one default queue. |
| Perf harness | `pytest.ini` marker `perf` (opt-in), `tests/checks/test_perf_400k.py`, workflow `.github/workflows/perf-400k.yml`. |
| Frontend | Rules live in `frontend/ui/screens/rules` (`Rules.tsx` has six views already; `RulesViews.tsx`, `LearnedReview.tsx`, `DraftReview.tsx`, `DryRun.tsx`, `Promotion.tsx`, `RuleSheet.tsx`, `RuleTabs.tsx`). Contracts are `frontend/ui/screens/people/Contracts.tsx` and `ContractTerms.tsx` (route `/people/contracts`). The configuration bundle panel is `BundlePanel` in `frontend/ui/screens/admin/access/SettingsPanels.tsx`. The material view is `frontend/ui/screens/object-tabs/Material360.tsx`. |

### 1.1 Bindings to Waves 1 to 4

This section was first written before Waves 2 to 4 existed. Every name below was read in the code of the worktree
(branch `feat/phase2-w5`, stacked on W4 at migration 225) on 2026-12-23 and corrected where the first text was wrong.
Corrections to the first text are marked **corrected**; names the first text did not give are marked **added**. A
lane that finds a name that has moved changes only the adapter call that uses it.

#### Wave 1

| Used for | Real name | Bound in |
|---|---|---|
| Reading a sealed table in DuckDB | `columnar.table_view(con, session, tenant_id, version_id, table, *, kind="table", columns=None, view=None) -> view name`, `columnar.connect(*, memory_mb=None, threads=None)`, `register_rows`, `stream(con, sql, params=None, batch_rows=50_000)`, `copy_to(con, sql, params, path, fmt)`, `filesystem()`. `connect` has no `slot` argument yet: the scale step adds it (section 13.3). The setting `MERIDIAN_DUCKDB_SLOTS` already exists (spine) | lanes B, C |
| Manifest, sealing a delta | **corrected:** `snapshot_store.seal(...)` is idempotent per version: a second call returns the first manifest id and adds nothing. A delta object is therefore created **before** the seal and appended to the `sealed` list of `run_extraction` (`store_side_object(tenant_id, version_id, "delta", table, bytes)` at `run_extraction.py` line 576 is the W1 pattern). The new version's table object is not in the manifest yet at that point, so `diff_columnar` cannot read it through `table_view`. Its signature is `diff_columnar(session, tenant_id, version_id, baseline_version_id, table, key_fields, *, new_object_key) -> {"inserted", "updated", "deleted", "object": SealedObject or None}`: it reads the baseline through `table_view` and the new table straight from `new_object_key` (`pyarrow.dataset` on `columnar.filesystem()`), and the caller appends `object` to `sealed`. A streaming describe for a large delta object needs a public wrapper over `snapshot_store._stream_describe`; lane C adds it | lane C, section 7.1 |
| Per-table change log | **corrected:** `extraction_changes` has `mode` (check: `full`, `change_documents`, `change_date`), the counts and `duration_s`, and no method column. Migration 229 adds `extraction_changes.method text NULL` (`'hash'` or `'columnar'`); `mode` is not touched. `track_table` skips a table above `delta_extraction.HASH_ROW_LIMIT` (line 146); that is where `diff_columnar` is called from | lane C |
| Keyed hash of a record | **corrected:** the key hash is the SQL function `ledger_key_hash(t uuid, s text, k text) -> bytea` (migration 200): `sha256(tenants.ledger_hash_key || convert_to(scope || E'\x1f' || coalesce(record_key, ''), 'UTF8'))`. Python has no twin: call it in SQL (`SELECT ledger_key_hash(CAST(:t AS uuid), :scope, :key)`) or build the same bytes from `ledger.tenant_key(session, tenant_id)`. `ledger.keyed(key, digest)` is an HMAC and is **not** the same value; do not use it for `key_hash` columns | lanes A, B, C |
| Ledger and erasure | `ledger.erase_subject(session, tenant_id, record_keys, user_names=None)`; the caller is `subject_requests.py` around line 844. The spine adds `_erase_w5`, called next to `semantic_erasure.erase_subject`, which calls the four `erase_subject` functions and skips a stub that raises `NotImplementedError`. Each lane implements its own `erase_subject` and the skip then never fires | all |
| Source edit guard | **corrected:** the task is `workers.tasks.decision_guard.run_source_guard(tenant_id, version_id)`, sent by `run_extraction._send_source_guard` (line 766, called at line 698). The record contract `send_task` goes next to that call | lane C |
| Rule suppressions, kept keys | `rule_suppressions` (model at `db/schema.py`), `checks.lifecycle.for_scoring`, `checks.base.MAX_FAILING_KEYS = 100_000`: as the first text | lane A |
| Retention and purge | `api/routes/retention._tenant_storage_prefixes` (the spine adds `attrs/<tenant>/` and `rule-packs/<tenant>/`), `api/services/purge.DELETE_ORDER` and `_storage_targets` (the spine adds the samples, tests, attribute and contract run rows of a version, and `attrs/<tenant>/<run>/`). Violations, reviews and checks outlive a version on purpose | spine |

#### Wave 2

| Used for | Real name | Bound in |
|---|---|---|
| Rule identity | **corrected:** a rule id is `findings.check_id`. `findings` also holds `rule_hash`, `rule_revision`, `snapshot_id`, `advisory` (migration 210); `rule_revisions (tenant_id, check_id, rule_hash, revision, module, source, ...)`; `rule_identity.register/current/history/backfill`. The gate's own `rule_hash` column is **not** W2's: W2's is `checks.runner.logic_hash(rule)` (the whole rule without `_` keys, severity and message included); the gate's is `checks.lifecycle.rule_hash` of the body with severity, message and narrative keys removed, 16 hex characters, so a severity edit keeps a review valid. Never compare the two; the gate compares only gate hashes | lane A |
| Precision of a live rule | **added:** `api/services/rule_precision.py` already estimates per-rule precision from ledger decisions: `interval(real, n, confidence)`, `measure`, `evidence(session, tenant_id, check_id)`, `policy`. `rule_gate.evidence` is a different thing (a sample review, before the rule runs) and keeps its name; the two modules do not import each other. The gate's Wilson bound is `fix_calibration.wilson(k, n, z)[0]` with `z = 1.959964` (W2's `interval` rounds z to 1.96; the three-place golden values of section 14 are the same either way) | lane A |
| Demotion | **corrected:** W2 demotes through `rule_tuning` (`rule_demotions.state` in `shadow`, `proposed`, `advisory`, `restored`, `dismissed`; `confirm` at line 187 sets `advisory` and writes the audit `rule.demoted`). A demoted rule keeps running and is out of the score. The one integrator line that asks the gate for a new review is in `rule_tuning.confirm` after the state change: `rule_gate.revoke(session, tenant_id, check_id, "demoted")`. The gate's provisional state uses `rule_suppressions`, not W2's advisory, so the two never touch the same flag | integrator |
| Induced-rule writers | `api/routes/learned_rules.approve_sync(s, tenant_id, pid, severity, note, me)` is sync and takes a SQLAlchemy `Session`; `api/routes/rule_promotion.preview/apply/promote_anyway` and `rule_authoring.publish_draft` are async routes on `AsyncSession`. The gate functions take a sync `Session`; an async route calls them through `await db.run_sync(lambda s: ...)` | lane A |

#### Wave 3

| Used for | Real name | Bound in |
|---|---|---|
| Fix-after-create rules | `fix_mining` (and `workers/tasks/mining/house_rules.py`) write `learned_rule_proposals` rows (kinds `null`, `invalid_value`, ...). They reach activation only through `approve_sync`, so the gate covers them with no further change, as the first text said | lane A |
| Blast and its gate | `api/services/blast.py` and the setting `MERIDIAN_BLAST_GATE` (`off`, `warn`, `enforce`) are about batch size, not rules. **added:** the names are close (`MERIDIAN_RULE_GATE` and `MERIDIAN_BLAST_GATE`); both stay, and the UI says "sample review" for this wave | none |
| Process evidence | Not used by Wave 5. `process_evidence` tables are read by no W5 function | none |

#### Wave 4

| Used for | Real name | Bound in |
|---|---|---|
| Signing | **corrected:** `api/services/signing.py` (per-tenant Ed25519, table `signing_keys` whose `purpose` check admits only `'evidence'`, seed sealed by `signing._seal`). Wave 5 does **not** use it: a pack key is a public key a peer tenant must trust out of band and rotate separately, so migration 230 adds `pack_signing_keys` and `pack_trusted_keys`. `api/services/signing.sign_with/verify` are a pattern, not a dependency. The vendor path is `api.middleware.licence_keys.verify(signature: bytes, message: bytes)` (**corrected:** the first text had the arguments the other way round) | lane C |
| Policy packs | **corrected:** `policy_packs.apply(db, tenant_id, p, user_id, user_label)` and `set_gate(db, tenant_id, pack_id, class_id, min_severity, user_id, ...)` are `async` over an `AsyncSession`. `export_state` and `import_state` (section 8.5) are therefore `async` as well, and `import_pack` (sync `Session`) leaves the policy section to the route, which awaits `policy_packs.import_state` after `import_pack` returns | lane C |
| Evidence pack content | Wave 5 edits no W4 file. Gate reviews and record contract violations are exposed by `rule_gate.list_reviews` and `record_contracts.list_violations`; adding them to `evidence.build_handover` is an integrator change after W4 merges | integrator |
| Shadow load, readiness, cutover | Not used by Wave 5 code. The scale step re-runs their budgets (section 13.2) | scale step |

#### Corrections to other sections found while building the spine

| Where | Correction |
|---|---|
| 4.7 back-fill | `grandfather` must not wait for the daily task: between the merge of lane A and the first beat tick the backstop would hold back every active induced rule. `checks.overrides.load_overrides` calls `rule_gate.grandfather` for the tenant when the tenant has no review row and no tenant setting `rule_gate.grandfathered_at` (idempotent, one query on the fast path), and sets that setting. The daily task keeps its own call as a safety net |
| 3 settings | `MERIDIAN_DUCKDB_SLOTS` is the only new DuckDB setting; `MERIDIAN_DUCKDB_MEMORY_MB`, `MERIDIAN_DUCKDB_THREADS` and `MERIDIAN_DUCKDB_TEMP_MAX_GB` already exist (`api/config.py`) with the defaults of 13.3 |
| 7.4 `contract_breaches` | The table's unique key is `(contract_id, version_id, module, metric)`; a record breach row per clause fits it with `metric = 'records:<clause id>'` and `module` = the contract's module |
| 10 beat | The daily task is registered as `rule-gate-reassess-0220` at 02:20 UTC, not 02:10: three tasks already run at 02:10 |
| 6.8 acceptance | `remediation_items.proposal_source` has a check constraint. Migration 228 adds the value `attribute_extraction`; without it the insert in section 6.8 fails |
| 17.1 | Built by the spine beyond the first list: the three catalogue files of section 6 (`sap/attr_sources.yaml`, `sap/attr_targets.yaml`, `sap/attr_units.yaml`) and `tests/test_attr_catalogue.py`, so lane B starts on a checked catalogue. `CABN` has no `KLART` column: only `AUSP`, `KSSK`, `KLAH` and `INOB` are filtered by class type |

---

## 2. Design decisions in one page

1. **One gate, one function.** `rule_gate.require(...)` is the only thing an activation path calls. It is added to the four writers, and a backstop in `checks/overrides.load_overrides` keeps a rule with no passing review out of the run even if a writer forgets.
2. **Precision is estimated by people, on a random sample.** The sample is drawn over the rule's whole failing set, not the first 100,000 kept keys. The pass test is a Wilson lower bound, so a small lucky sample cannot pass.
3. **A rule nobody violates is provisional, not passed.** It runs, is held out of the score by the existing whole-rule suppression, and is reviewed as soon as it flags enough records.
4. **The intent check is deterministic.** The rule's reading in words is built from templates, and its tests are real records chosen by the engine. The language model never sees a test record.
5. **A model only points; it never supplies a value.** In attribute extraction the on-premises model returns character offsets. The value is read from that span by a deterministic parser and validated against `CABN` and `CAWN`. An offset whose text does not parse to a valid value is dropped.
6. **On premises is enforced in code.** The extraction client does not use the tenant's configured provider. It builds its own client for an endpoint whose host must be on a private-network allowlist, and refuses otherwise.
7. **Long texts are a source type, not a table read.** The SAP text tables are not in the dictionary, so Wave 5 ships with `MAKT.MAKTX` and the free-text fields of `MARA`, plus an uploaded text source. Reading SAP long texts directly waits for the dictionary (decision 5 in section 18).
8. **Record contracts cost in proportion to the change.** They judge the rows of the Wave 1 delta set, joined in DuckDB, and name who changed the record from the change documents.
9. **Large tables get a columnar delta.** Tables above `HASH_ROW_LIMIT` are compared in DuckDB between two snapshots, so contracts and the source edit guard are not blind exactly where the tenant is largest.
10. **One rule id across layers.** A layer override is evaluated as a scoped variant and merged back into one result, so findings, issues and ledger decisions keep their key.
11. **An imported rule is not a trusted rule.** Toggles of shipped rules apply on import. Authored and learned rules arrive as gate candidates in the target tenant.
12. **A pack is checked for data before it is signed.** Record keys, samples, evidence and value lists on sensitive or key fields are stripped or the rule is left out, and the file says which.

---

## 3. Settings and feature flags

Add to `api/config.py` (`Settings`) and `.env.example`. Workers read the same variables.

| Variable | Default | Meaning |
|---|---|---|
| `MERIDIAN_RULE_GATE` | `enforce` | `off`, `advise` (reviews are created and shown, nothing is blocked) or `enforce`. |
| `MERIDIAN_RULE_GATE_SAMPLE` | `30` | Records in a gate sample. |
| `MERIDIAN_RULE_GATE_MIN_LOW` | `0.80` | Minimum Wilson 95% lower bound of precision for a sampled review to pass. |
| `MERIDIAN_RULE_GATE_MIN_PRECISION` | `0.90` | Minimum precision when every failing record was judged (a census). |
| `MERIDIAN_RULE_GATE_MIN_EVIDENCE` | `10` | Fewest judged failing records for `passed`. Below it the result is `provisional`. |
| `MERIDIAN_RULE_GATE_PROVISIONAL_DAYS` | `90` | Life of the whole-rule suppression of a provisional rule; renewed while it stays provisional. |
| `MERIDIAN_RULE_INTENT` | `true` | Require an approved intent check before an authored draft goes to the gate. |
| `MERIDIAN_RULE_INTENT_TESTS` | `5` | Test records per side (fail, pass). |
| `MERIDIAN_ATTR_EXTRACT` | `false` | Turn attribute extraction on. Off by default: it needs the classification tables extracted. |
| `MERIDIAN_ATTR_MODEL` | `off` | `off` (deterministic stages only), `ollama`, `aletheia` or `custom`. |
| `MERIDIAN_ATTR_MODEL_URL` | empty | Endpoint of the on-premises model. Empty means `OLLAMA_BASE_URL` for `ollama`. |
| `MERIDIAN_ATTR_MODEL_NAME` | empty | Model name at that endpoint. |
| `MERIDIAN_ONPREM_HOSTS` | `ollama,aletheia,localhost,127.0.0.1` | Host names the extraction client may call without an address check. Any other host must resolve only to private, loopback or link-local addresses. |
| `MERIDIAN_ATTR_AUTO_CONFIDENCE` | `0.90` | At or above it a value is `proposed`; below it `review`. |
| `MERIDIAN_ATTR_MODEL_MAX_TEXTS` | `20000` | Distinct texts sent to the model per run. |
| `MERIDIAN_ATTR_CLASS_TYPES` | `001` | Values of `KSSK.KLART` in scope. |
| `MERIDIAN_RECORD_CONTRACTS` | `true` | Judge record contracts after each delta extraction. |
| `MERIDIAN_CONTRACT_MAX_VIOLATIONS` | `50000` | Violation rows stored per contract per run; the rest are counted. |
| `MERIDIAN_DELTA_COLUMNAR` | `true` | Compare tables above `HASH_ROW_LIMIT` in DuckDB. |
| `MERIDIAN_DELTA_COLUMNAR_MAX_ROWS` | `200000000` | Above this a table is still not compared, and is reported. |
| `MERIDIAN_RULE_LAYERS` | `false` | Apply regional and country layer entries in the check engine. Off: only the global layer applies, which is today's behaviour. |
| `MERIDIAN_PACK_ALLOW_UNSIGNED` | `false` | Allow import of a pack with no valid signature from a trusted key. The dry run is always allowed. |
| `MERIDIAN_DUCKDB_SLOTS` | `1` | Concurrent DuckDB tasks per worker host, held by advisory lock (section 13.3). |

Tenant-level overrides of the five gate thresholds live in the tenant setting `rule_gate.thresholds`, read like `rule_promotion.thresholds`.

---

## 4. Feature 5: precision gate

### 4.1 What counts as an induced rule

| Source | Candidate | Writer that calls the gate |
|---|---|---|
| `learned` | A `learned_rule_proposals` row, from data mining, fix mining or W3 | `api/routes/learned_rules.approve_sync` |
| `promotion` | A generated rule of a `*.generated.yaml` pack | `api/routes/rule_promotion.apply` and `promote_anyway` |
| `authored` | An `ai_proposed_rules` draft of domain `dq_rule:<module>` | `api/routes/rule_authoring.publish_draft` |
| `lifecycle` | A `rule_versions` row for an id that is not shipped, moving to `active` | the transition handler in `api/routes/rules.py` |
| `pack` | An authored or learned rule arriving in an imported pack | `rule_pack.import_pack` (section 8) |
| `extractor` | One (target, method) pair of attribute extraction, before bulk acceptance | `attr_extraction.accept_bulk` (section 6) |

Hand-written shipped rules and a tenant's severity or on/off change to a shipped rule are not induced and are not gated.

### 4.2 Tables (migration 226)

Both tables: `tenant_id uuid NOT NULL REFERENCES tenants(id)`, `ENABLE` and `FORCE ROW LEVEL SECURITY`, policy `<table>_rls`, as in migration 071.

**`rule_gate_reviews`**

| Column | Type | Notes |
|---|---|---|
| `id` | uuid pk | |
| `tenant_id` | uuid | |
| `source` | text NOT NULL | `CHECK IN ('learned','promotion','authored','lifecycle','pack','extractor')` |
| `source_ref` | text NOT NULL | Proposal id, `<module>:<rule id>`, draft id, rule version id, `<import id>:<rule id>`, or `<target>:<method>` |
| `module` | text NOT NULL | |
| `rule_id` | text NULL | Known for promotion and lifecycle; set at activation for the others |
| `rule_hash` | text NOT NULL | `checks.lifecycle.rule_hash` of the candidate body with severity, message and narrative keys removed (not W2's `findings.rule_hash`, section 1.1) |
| `rule_body` | jsonb NOT NULL | The body that was sampled |
| `version_id` | uuid NULL | The snapshot sampled. No foreign key |
| `manifest_sha256` | text NULL | From the Wave 1 manifest |
| `population` | bigint NULL | Records the rule judged |
| `hits` | bigint NULL | Records it fails |
| `sample_size` | integer NOT NULL DEFAULT 0 | |
| `sample_seed` | text NULL | Hex |
| `census` | boolean NOT NULL DEFAULT false | Every failing record is in the sample |
| `strata` | jsonb NULL | Display only: `{field, groups_total, groups_in_sample}` |
| `status` | text NOT NULL DEFAULT 'sampling' | `CHECK IN ('sampling','open','passed','provisional','failed','revoked','grandfathered','error')` |
| `correct`, `wrong`, `unsure` | integer NOT NULL DEFAULT 0 | |
| `precision` | numeric NULL | `correct / (correct + wrong)` |
| `precision_low` | numeric NULL | Wilson 95% lower bound |
| `thresholds` | jsonb NOT NULL | The five values in force when the review was closed |
| `reason` | text NULL | Why it failed, was revoked, or errored |
| `intent_id` | uuid NULL | The intent check that fed it (feature 6) |
| `created_by` | uuid NULL | |
| `created_by_label` | text NOT NULL | `system` for the miner |
| `closed_by` | uuid NULL | |
| `closed_by_label` | text NULL | |
| `created_at`, `closed_at` | timestamptz | |

`UNIQUE (tenant_id, source, source_ref, rule_hash)`. Index `(tenant_id, status, module)`, and `(tenant_id, rule_id) WHERE rule_id IS NOT NULL`.

**`rule_gate_samples`**

| Column | Type | Notes |
|---|---|---|
| `id` | uuid pk | |
| `tenant_id` | uuid | |
| `review_id` | uuid NOT NULL | `REFERENCES rule_gate_reviews(id) ON DELETE CASCADE` |
| `ordinal` | integer NOT NULL | Order in the sample |
| `grain` | text NULL | |
| `record_key` | text NULL | Nulled by a subject erasure |
| `key_hash` | bytea NOT NULL | `ledger_key_hash(tenant, scope, record_key)` (SQL function, migration 200) |
| `field_values` | jsonb NULL | The rule's columns, masked by `checks.base.failing_values` |
| `origin` | text NOT NULL DEFAULT 'sample' | `CHECK IN ('sample','intent_test','top_up')` |
| `verdict` | text NULL | `CHECK IN ('correct','wrong','unsure')` |
| `note` | text NULL | |
| `verdict_by` | uuid NULL | |
| `verdict_by_label` | text NULL | |
| `verdict_at` | timestamptz NULL | |

`UNIQUE (review_id, key_hash)`. A subject erasure nulls `record_key`, `field_values` and `note` of matching rows (`rule_gate.erase_subject`, called from `ledger.erase_subject`'s caller in `subject_requests`).

### 4.3 Drawing the sample

New function in `checks/runner.py`, next to `run_rule`:

```python
def failing_sample(rule: dict, frames, refs: dict | None, n: int, seed: int) -> dict
# {"evaluated": bool, "reason": str | None, "population": int, "hits": int, "census": bool,
#  "keys": list[str], "grain": str | None, "values": list[dict], "strata": dict | None}
```

It runs the rule exactly as `run_rule` does (same frame, population exclusions, `applies_when`, reference values) and then, from the check's own failing mask (`check.evaluation.failing`, already used by `_auto_fixes`), picks `min(n, hits)` row positions with `numpy.random.default_rng(seed).choice(..., replace=False)`. Record keys (`checks.base.record_keys`) and masked values (`failing_values`) are computed for those rows only. The 100,000 cap on kept keys does not apply, so the sample is uniform over every failing record.

`strata` is filled when the rule's frame holds a `BUKRS` or `WERKS` column of the rule's own table: how many distinct values the failing set has and how many the sample touched. It is shown to the reviewer ("the sample covers 14 of 212 company codes") and does not change the draw.

The seed is the first eight bytes of `sha256(review id)`, stored as `sample_seed`. The same frame and seed give the same sample.

Where it runs: Celery task `workers.tasks.rule_gate.draw_sample(tenant_id, review_id)`. It takes a checks slot with the same advisory locks as `run_checks`, loads the latest finished version of the module with `workers.dataset.load_dataset(path, dictionary, [module], columns=rule_columns(rule), lazy=True)`, calls `failing_sample`, and writes the samples. A version with no stored dataset sets `status = 'error'` with the reason.

### 4.4 The verdict, exactly

A steward marks each sample row `correct` (the rule is right to flag this record), `wrong` (it should not be flagged) or `unsure`.

```
judged     = correct + wrong
precision  = correct / judged
z          = 1.959964
low        = (precision + z^2/(2*judged) - z*sqrt(precision*(1-precision)/judged + z^2/(4*judged^2))) / (1 + z^2/judged)
```

A review can be closed when every row has a verdict and `unsure <= 20%` of the sample. Otherwise closing answers 409 with the count still open.

| Case | Result |
|---|---|
| `judged < MIN_EVIDENCE` (this includes a rule with no failing record) and `wrong = 0` | `provisional` |
| `judged < MIN_EVIDENCE` and `wrong > 0` | `failed`, reason `too few records and at least one wrong` |
| Census, `judged >= MIN_EVIDENCE` | `passed` when `precision >= MIN_PRECISION`, else `failed` |
| Sample, `judged >= MIN_EVIDENCE` | `passed` when `low >= MIN_LOW`, else `failed` |

Worked figures at the defaults, sample of 30: 30 correct gives a lower bound of 0.886 (pass); 29 correct gives 0.833 (pass); 28 correct gives 0.787 (fail). A failed review may be extended once: "Review 30 more" draws a top-up from the same seed sequence (`origin = 'top_up'`), and the verdict is recomputed over all rows.

Separation of duties: for `authored` and `lifecycle` candidates, the user who closes the review must not be `created_by`. A tenant with one eligible user gets 409 with that reason; there is no bypass.

### 4.5 Provisional rules

A provisional rule is activated by its writer, and in the same transaction `rule_gate` inserts a `rule_suppressions` row (`check_id` = the rule id, `record_key` NULL, `reason = 'On trial: too few failing records to estimate precision'`, `expires_at = now() + PROVISIONAL_DAYS`). The rule runs and its findings are stored and marked suppressed; it does not move the score.

Beat task `workers.tasks.rule_gate.reassess()` (daily): for each provisional review whose rule now fails at least `MIN_EVIDENCE` records in the newest run, draw a fresh sample (`status` back to `open`, notify users with `approve` on the object). On `passed` the suppression is deleted. On `failed` the rule is switched off through the writer's own revert (`rule_promotion.revert`, `rule_versions` to `retired`, `rules.enabled = false`). A provisional review that is not yet assessable has its suppression renewed, so the rule never scores without an estimate.

Lane A must confirm whether a suppressed rule's failing records open work items (`record_issues.track`). If they do, the Clean board labels them "Rule on trial" from the review status; no issue is hidden.

### 4.6 Enforcement

```python
# api/services/rule_gate.py
SOURCES = ("learned", "promotion", "authored", "lifecycle", "pack", "extractor")
PASSING = ("passed", "provisional", "grandfathered")

@dataclass(frozen=True)
class Candidate:
    source: str
    source_ref: str
    module: str
    rule_id: str | None
    body: dict

class GateRequired(Exception):            # carries the review dict; routes answer 409 with it
    review: dict

def mode() -> str                                                     # off | advise | enforce
def candidate_hash(body: dict) -> str
def wilson_low(correct: int, judged: int) -> float                    # fix_calibration.wilson(correct, judged, 1.959964)[0]
def decide(correct: int, wrong: int, unsure: int, hits: int, census: bool, th: dict) -> tuple[str, str | None]
def thresholds(session, tenant_id: str) -> dict
def open_review(session, tenant_id: str, cand: Candidate, actor=None, intent_id: str | None = None) -> dict   # idempotent; queues draw_sample
def fill_sample(session, tenant_id: str, review_id: str, sample: dict, version_id: str) -> None
def answer(session, tenant_id: str, review_id: str, answers: list[dict], actor) -> dict
def top_up(session, tenant_id: str, review_id: str, actor) -> dict
def close(session, tenant_id: str, review_id: str, actor) -> dict
def require(session, tenant_id: str, cand: Candidate) -> dict | None   # None when mode is off
def bind_rule(session, tenant_id: str, review_id: str, rule_id: str) -> None
def revoke(session, tenant_id: str, rule_id: str, reason: str) -> int
def passing_rules(session) -> dict[str, str]                           # rule id -> rule hash, RLS scoped
def grandfather(session, tenant_id: str) -> int
def evidence(session, tenant_id: str, rule_id: str) -> dict | None     # {correct, wrong, precision, precision_low, closed_at}
def list_reviews(session, tenant_id: str, *, status=None, module=None, source=None, limit=50, after=None) -> dict
def erase_subject(session, tenant_id: str, record_keys: list[str]) -> int
```

`require`: finds the review for `(source, source_ref, candidate_hash(body))`. No review: opens one and raises `GateRequired`. Status not in `PASSING`: raises `GateRequired`. In `advise` mode it never raises and returns the review with `advice: true`. A changed body has a new hash, so an edited rule needs a new review.

Changes to existing files, all additive:

| File | Change |
|---|---|
| `api/routes/learned_rules.py` | `approve_sync` builds the candidate from the proposal body and calls `require` before the insert; after the insert calls `bind_rule`. The route turns `GateRequired` into 409 `{detail: "sample_review_required", review: {...}}`. |
| `api/routes/rule_promotion.py` | `apply` skips (and reports under a new response key `needs_review`) every rule whose `require` raises; `promote_anyway` answers 409 for them. `preview` adds a `gate` object to each rule row. Response models gain optional fields only. |
| `api/services/rule_promotion.py` | **Append-only.** Another session has uncommitted edits to this file on another branch, so no existing line is changed, moved or reformatted. One block is added at the end of the file under the comment `# ---- precision gate (Phase 2, Wave 5)`: `gate_candidate(module: str, rule: dict) -> dict` (the body the gate hashes and samples: the generated rule with `enabled` set true) and `with_gate(ev: dict, review: dict | None) -> dict` (adds `gate: {review_id, status, precision, precision_low, sample_size}` to an evidence dict). `BUCKETS`, `classify`, `enable` and `revert` are untouched; the gate is called from the route. |
| `api/services/learned_rule_review.py` | `review(...)` gains an optional keyword `gate: dict | None = None` and returns it under the new key `precision` (`{status, precision, precision_low, sample_size, correct, wrong, review_id}` or None). Callers that do not pass it are unchanged. |
| `api/routes/rule_authoring.py` | `publish_draft` calls `require` (section 5.5). |
| `api/routes/rules.py` | The `in_review` to `active` move of a rule id that is not shipped calls `require` with source `lifecycle`. |
| `checks/overrides.py` | Backstop, behind `MERIDIAN_RULE_GATE = enforce`: `load_overrides` reads `rule_gate.passing_rules(session)` once. A promoted generated id, or an active `rule_versions` body for an id that is not shipped, is applied only when its id is in that map. Ids held back are returned under the reserved key `"__gate_blocked__"` and written to the run's metadata as `gate_blocked` by the caller. A missing table (before migration 226) means no backstop, as the neighbouring `try` blocks do. |

`rules` rows with `source = 'custom'` (published authored drafts) are gated at `publish_draft`. Lane A must trace how those rows reach the runner and, if they do not pass through `load_overrides`, add the same one-line check at the place they are loaded.

### 4.7 Back-fill

`rule_gate.grandfather` runs once per tenant from the daily task: every rule that is active through one of the four paths and has no review gets a row with `status = 'grandfathered'`, `sample_size = 0`. Grandfathered rules keep running. The Rules screen shows them as "Active before sample reviews" with the action "Review a sample", which opens a normal review; its result replaces the grandfathered status, and a `failed` result switches the rule off only after the reviewer confirms.

---

## 5. Feature 6: intent check for plain-language rules

### 5.1 Flow

```
describe -> generate (model, metadata only) -> validate -> dry run
        -> intent check: reading in words + test records   (new)
        -> steward answers every test, approves             (new)
        -> precision gate sample review                     (feature 5)
        -> publish
```

### 5.2 The reading in words

```python
# api/services/rule_authoring.py (new functions)
def paraphrase(rule: dict, dictionary) -> dict     # {"text": str, "complete": bool, "parts": [{"kind", "text"}]}
```

Deterministic, no model. One template per check class for the twelve classes listed in `aletheia_cleaning._CLASS_WHY` (reuse that table's wording), field names rendered as "description (TABLE.FIELD)" from the dictionary, then one clause per `applies_when` entry and per operator, then the population exclusions that `checks.population.exclusions` would apply. Example: "Flags a material when Material Group (MARA.MATKL) is empty. Only for materials whose Material type (MARA.MTART) is FERT or HALB. Materials flagged for deletion are not judged."

A check class with no template, or a key the templates do not cover (`fail_when` expressions are shown verbatim), sets `complete = false`. The screen then says "Part of this rule has no plain reading; read the rule text", and approval needs an extra explicit confirmation.

### 5.3 Test records

```python
def build_tests(rule: dict, frames, *, per_side: int, seed: int) -> list[dict]
def mutate(rule: dict, row: dict) -> tuple[dict, str] | None     # a failing variant of a passing record, and what was changed
def replay_tests(rule: dict, frames, tests: list[dict]) -> list[dict]   # [{id, expected, actual, ok}]
```

`build_tests` evaluates the rule once and returns, chosen with the seeded generator of section 4.3:

| Kind | Count | Chosen from |
|---|---|---|
| `real_fail` | up to `per_side` | Records the rule fails |
| `real_pass` | up to `per_side` | Records in the rule's population that pass, preferring records whose judged field is filled |
| `out_of_scope` | up to 2 | Records `applies_when` or the population exclusions leave out |
| `derived_fail` | up to `per_side`, only when there is no `real_fail` | A `real_pass` record changed by `mutate` |

`mutate` covers two classes in Wave 5: `null_check` (the judged field is emptied) and `domain_value_check` (the judged field is set to the marker `<not in the list>`). The mutated record is evaluated by the rule to confirm it fails. Other classes get no derived test; the intent check then says "No record in the data fails this rule" and the gate result will be provisional.

Each test carries the record key, the rule's columns masked as `rule_authoring._mask` does today, the kind, the engine's outcome (`fail`, `pass`, `out_of_scope`), and for a derived test the sentence describing the change. Test records are built in the worker from the stored snapshot and are never placed in a prompt; `generate` is not called again after tests exist.

### 5.4 Tables (migration 227)

**`rule_intent_checks`**: `id`, `tenant_id`, `draft_id uuid NOT NULL` (the `ai_proposed_rules` row; no foreign key so the record outlives the draft), `module`, `description text` (what the author asked for), `paraphrase text`, `paraphrase_complete boolean`, `rule_body jsonb`, `rule_hash text`, `version_id uuid`, `status text CHECK IN ('building','open','approved','mismatch','stale','error')`, `gate_review_id uuid NULL`, `created_by`, `created_by_label`, `approved_by`, `approved_by_label`, `created_at`, `approved_at`. `UNIQUE (tenant_id, draft_id, rule_hash)`.

**`rule_tests`**: `id`, `tenant_id`, `intent_id uuid REFERENCES rule_intent_checks(id) ON DELETE CASCADE`, `rule_id text NULL` (set at publish), `ordinal`, `kind text CHECK IN ('real_fail','real_pass','out_of_scope','derived_fail')`, `grain`, `record_key text NULL`, `key_hash bytea`, `field_values jsonb` (masked), `input_hash bytea NULL` (the Wave 1 keyed input hash of the judged values, so a later replay can tell that the record changed), `change_note text NULL`, `actual text`, `expected text NULL` (`CHECK IN ('fail','pass','out_of_scope')`), `answered_by`, `answered_by_label`, `answered_at`. `UNIQUE (intent_id, kind, key_hash)`. Erased with the subject like gate samples.

### 5.5 Service and behaviour

```python
# api/services/rule_tests.py
def open_check(session, tenant_id: str, draft_id: str, description: str, actor) -> dict     # creates the row, queues build
def fill(session, tenant_id: str, intent_id: str, paraphrase: dict, tests: list[dict], version_id: str) -> None
def answer(session, tenant_id: str, intent_id: str, answers: list[dict], actor) -> dict     # [{test_id, expected}]
def approve(session, tenant_id: str, intent_id: str, actor, read_rule_text: bool = False) -> dict
def get(session, tenant_id: str, intent_id: str) -> dict
def for_draft(session, tenant_id: str, draft_id: str, rule_hash: str) -> dict | None
def replay(session, tenant_id: str, rule_id: str, body: dict) -> dict                       # {ok, results, stale}
def bind_rule(session, tenant_id: str, intent_id: str, rule_id: str) -> None
```

- `answer`: the steward states for each test whether the record should fail, pass, or be out of scope. Any answer that differs from `actual` sets the check to `mismatch`. A mismatch cannot be approved; the author edits the description or the rule, which changes the hash and starts a new check. The mismatching tests are shown on the new check so the author sees whether the edit fixed them.
- `approve`: needs `approve` or `review_ai_rules`, every test answered, no mismatch, and `read_rule_text = true` when `paraphrase_complete` is false. It then calls `rule_gate.open_review` with source `authored` and `intent_id`. The confirmed `real_fail` tests are copied into the gate sample as rows with `origin = 'intent_test'`, `verdict = 'correct'` and the approver as `verdict_by`; the rest of the sample is drawn as usual. Derived tests are not copied: they are not real records.
- `publish_draft` (`api/routes/rule_authoring.py`): when `MERIDIAN_RULE_INTENT` is true, 409 `intent_check_required` unless an approved check exists for the draft's current hash; then `rule_gate.require`; on success `rule_tests.bind_rule` and `rule_gate.bind_rule`.
- Regression: whenever a rule that has bound tests gets a new version (`api/routes/rules.py`, draft to `in_review`), `rule_tests.replay` runs the stored tests against the new body on the tests' own snapshot. A test whose snapshot is purged, or whose record's input hash no longer matches, is `stale` and is reported, not failed. A failing test blocks the move to `in_review` with the list of tests that changed outcome; the author either fixes the rule or re-answers the test, which is recorded.

Celery task `workers.tasks.rule_gate.build_intent(tenant_id, intent_id)` does the loading, with the same slot and loader as `draw_sample`.

---

## 6. Feature 14: attributes from text

### 6.1 Sources

`STXH` and `STXL` are not in the dictionary, so no SAP long text is read in Wave 5. Sources are declared in a new file `sap/attr_sources.yaml` and checked by a test against the dictionary:

| Source kind | Fields | Notes |
|---|---|---|
| `field` | `MAKT.MAKTX` with language `MAKT.SPRAS` | 40 characters. The registry extracts English only today; lane B widens the filter to the languages the tenant lists in the setting `attr.languages` (default `E`). |
| `field` | `MARA.GROES`, `MARA.WRKST`, `MARA.NORMT`, `MARA.FERTH`, `MARA.ZEINR` | Free-text fields that often hold structured values. Lane B adds those not yet extracted to the `material_master` target in `sap/extraction_registry.py`. |
| `upload` | A flat upload with the columns `OBJECT_KEY`, `LANGUAGE`, `TEXT_ID`, `TEXT` | The route for real long texts until the dictionary holds the text tables. Registered per object with `POST /attributes/sources`. Stored and sealed like any upload. |

### 6.2 Targets

| Target kind | Definition | Validation |
|---|---|---|
| `characteristic` | A row of `CABN`: `ATINN`, name `ATNAM`, data type `ATFOR`, length `ANZST`, decimals `ANZDZ`, unit `MSEHI`, single value `ATEIN`, additional values allowed `ATSON`, intervals allowed `ATINT` | Format from `ATFOR`, `ANZST`, `ANZDZ`. A character value must be one of `CAWN.ATWRT` for the `ATINN` unless `ATSON` is set. A numeric value must fall in a `CAWN.ATFLV` to `CAWN.ATFLB` range when ranges exist. The unit must be `MSEHI` or convertible to it by the unit table of section 6.4. |
| `field` | A structured field listed in a new file `sap/attr_targets.yaml`. Wave 5 lists `MARA.NORMT`, `MARA.GROES`, `MARA.BRGEW` and `MARA.NTGEW` with unit `MARA.GEWEI`, and `MARA.LAENG`, `MARA.BREIT`, `MARA.HOEHE` with unit `MARA.MEABM` | DDIC type and length of the field; `checks` domain values where the dictionary has them. |

Which characteristics a material is expected to have: `KSML` is not in the dictionary, so the set is derived from data. For each class (`KSSK.CLINT`, `KSSK.KLART` in `MERIDIAN_ATTR_CLASS_TYPES`, named by `KLAH.CLASS`), a characteristic is expected when at least 5% of the class's objects, and at least 20, hold a value for it in `AUSP` (`OBJEK`, `ATINN`, `KLART`, `MAFID`). The object key is `AUSP.OBJEK` matched to `MARA.MATNR`, or through `INOB` (`CUOBJ` to `OBJEK` where `OBTAB = 'MARA'`) when the tenant's class type uses internal object numbers. A gap is an object of the class with no `AUSP` row for an expected characteristic. Extraction looks for gap values first, and also reports conflicts where the text contradicts a stored value.

Lane B adds extraction targets for `KSSK`, `AUSP`, `CABN`, `CAWN`, `KLAH` and `INOB` to `material_master` (fields named above only), each filtered by `KLART` where the table has it.

### 6.3 Three stages

All stages work on **distinct texts**, not on records. A material description shared by 400 materials is parsed once and the result joined back. At large tenants this removes most of the work.

**Stage 1, allowed-value and unit parser (deterministic, always on).** For each text and each candidate target:

- Character characteristic: a token or token sequence of the text equals a `CAWN.ATWRT` value after normalisation (upper case, white space collapsed, punctuation trimmed). Method `allowed_value`.
- Numeric characteristic or field with a unit: a number followed by a unit token that maps to the target's unit. Method `number_unit`. Decimal comma and point are both read; a number with both is read by position.
- Pattern targets from `sap/attr_targets.yaml`: `MARA.NORMT` (a standards body token followed by a number), `MARA.GROES` (two or three numbers joined by `x`). Method `pattern`.

Each hit records the half-open character span `[start, end)` in the source text.

**Stage 2, lexicon (deterministic, learned from the tenant's own data).** `attr_lexicon` holds token to value pairs mined from materials that are already classified: for an expected characteristic, a token that occurs in the texts of at least 20 objects, of which at least 95% hold the same `AUSP.ATWRT`, becomes a lexicon entry with that share as its confidence. Example: the token `SS316` in texts whose material characteristic is `1.4401`. Method `lexicon`. Steward corrections add entries with `source = 'steward'`.

**Stage 3, on-premises model (optional).** Only for texts where stages 1 and 2 found nothing for a gap, capped at `MERIDIAN_ATTR_MODEL_MAX_TEXTS` per run, longest texts first. The request holds the text and, for each candidate target, its name, format, unit and up to 50 allowed values. The response must be JSON: a list of `{target, start, end}`. Nothing else is read from the response. For each item the span text is passed through the stage 1 parser for that target; if the parser does not produce a valid value from that span, the item is dropped and counted as `model_rejected`. Method `model_span`.

So the model can only point at text. It cannot invent a value, and every extraction has a span that a person can read.

### 6.4 Units

New file `sap/attr_units.yaml`: text tokens to a unit and a factor to a base unit, for length, mass, volume, pressure, voltage, current, power and temperature (no conversion for temperature). A value is converted only between units of the same dimension. A unit the table does not hold, or a target unit that is not in the table, gives the outcome `unit_unknown` and the value goes to a steward with the raw span.

### 6.5 Confidence

| Method | Starting confidence |
|---|---|
| `allowed_value` | 0.95 |
| `number_unit`, `pattern` | 0.90 |
| `lexicon` | The entry's mined share |
| `model_span` | 0.60 |

Two methods that agree on the same value for the same target raise the confidence to `1 - (1 - a) * (1 - b)`. Two candidates with different values for a single-value target (`CABN.ATEIN` set) both go to review as `ambiguous`.

Once a (target, method) pair has at least 20 steward decisions, its confidence is the observed acceptance rate, Laplace smoothed, reusing the calibration pattern of `api/services/fix_calibration.py`. The screen always shows which of the two the figure is.

At or above `MERIDIAN_ATTR_AUTO_CONFIDENCE` a value is `proposed`. Below it, or `ambiguous`, `unit_unknown` or `conflict`, it is `review`. Nothing is ever written to SAP by this feature.

Bulk acceptance of `proposed` values for a (target, method) pair goes through the precision gate: `attr_extraction.accept_bulk` calls `rule_gate.require` with source `extractor`. The sample is 30 proposed values; "correct" means the value is right for the record.

### 6.6 The on-premises client

```python
# api/services/aletheia_extract.py
class NotOnPremises(Exception): ...

def target() -> dict | None                 # {"kind", "base_url", "model"} or None when off or not allowed
def allowed(base_url: str) -> tuple[bool, str]     # (ok, reason)
def status() -> dict                        # configured, kind, host, allowed, reason, reachable, model
def spans(texts: list[dict], targets: list[dict]) -> list[list[dict]]     # per text: [{target, start, end}]
```

- `allowed`: the host is in `MERIDIAN_ONPREM_HOSTS`, or every address it resolves to is private, loopback or link-local (`ipaddress`). The check runs at every call; the connection is made to the address that was checked. A URL with credentials in it is refused.
- `target`: `ollama` builds its client with `llm.provider.build_llm_from_config(provider="ollama", base_url=<checked url>, model=...)`. It never calls `get_llm()`, so a tenant whose assistant uses a cloud provider still extracts on premises or not at all. `custom` is the same with an OpenAI-compatible endpoint. `aletheia` answers `not_configured`: the sidecar publishes no extraction contract (the same position `aletheia_engine.reason` takes), and Meridian does not guess one. When the licensor publishes it, only this function changes.
- `spans`: batches of 16 texts, 60 second timeout a batch, JSON only. Any failure returns empty lists; extraction continues with stages 1 and 2.
- Audit: one `llm_audit_log` row per batch through `api.utils.llm_logger.log_llm_call`, with the prompt replaced by `attr_extract: <n> texts, <chars> characters, sha256 <digest>`. Text is not written to the audit log.
- A sensitive source field (`checks.profiling.is_sensitive`) is never sent to stage 3.

### 6.7 Storage (migration 228)

Proposals are a Parquet artefact, not Postgres rows: a run over millions of materials can produce millions of values. `attrs/<tenant>/<run id>/proposals.parquet` in the uploads bucket holds one row per proposed value: `object_key`, `target_kind`, `target`, `target_name`, `value`, `value_num`, `unit`, `source`, `language`, `span_start`, `span_end`, `span_text`, `method`, `confidence`, `outcome`, `existing_value`. It is read through `columnar`.

**`attr_extraction_runs`**: `id`, `tenant_id`, `version_id`, `module`, `status CHECK IN ('queued','running','done','failed')`, `model_kind text NULL`, `model_name text NULL`, `counts jsonb` (texts, distinct texts, gaps, proposed, review, conflict, ambiguous, model_sent, model_rejected, by method), `object_key text` (the artefact), `sha256 text`, `error`, `requested_by`, `requested_by_label`, `created_at`, `finished_at`. `UNIQUE (tenant_id, version_id, module) WHERE status IN ('queued','running')`.

**`attr_extractions`** (only rows a person must see or has decided): `id`, `tenant_id`, `run_id`, `module`, `object_key text NULL`, `key_hash bytea`, `target_kind`, `target`, `target_name`, `value`, `unit`, `source`, `language`, `span_start int`, `span_end int`, `span_text text NULL`, `context_text text NULL` (the whole source text, at most 400 characters around the span), `method`, `confidence numeric`, `outcome CHECK IN ('review','conflict','ambiguous','unit_unknown','sample')`, `existing_value text NULL`, `status CHECK IN ('open','accepted','corrected','rejected','superseded')`, `corrected_value text NULL`, `decided_by`, `decided_by_label`, `decided_at`, `item_id uuid NULL`, `created_at`. Index `(tenant_id, module, status, target)`. At most 200,000 open rows per run are inserted, lowest confidence last; the run's counts say how many were left in the artefact. Erased with the subject (keys and texts nulled).

**`attr_lexicon`**: `id`, `tenant_id`, `module`, `target`, `token`, `value`, `support bigint`, `confidence numeric`, `source CHECK IN ('mined','steward')`, `enabled boolean`, `created_at`, `updated_at`. `UNIQUE (tenant_id, module, target, token)`.

**`attr_sources`**: `id`, `tenant_id`, `module`, `kind CHECK IN ('upload')`, `file_id uuid`, `label`, `created_by_label`, `created_at`.

### 6.8 Service

```python
# api/services/attr_extraction.py
def sources(module: str) -> list[dict]                                   # from sap/attr_sources.yaml
def targets(con, session, tenant_id: str, version_id: str, module: str) -> list[dict]   # characteristics and fields, with expected-by-class
def parse(text: str, target: dict, units: dict) -> list[dict]            # stage 1; pure
def mine_lexicon(con, session, tenant_id: str, version_id: str, module: str) -> int
def run(session, tenant_id: str, run_id: str) -> dict                     # the whole pipeline
def page(session, tenant_id: str, run_id: str, *, status="open", target=None, outcome=None, limit=50, after=None) -> dict
def for_object(session, tenant_id: str, module: str, object_key: str) -> list[dict]     # from the newest run's artefact
def decide(session, tenant_id: str, ids: list[str], action: str, corrected: dict | None, actor) -> dict   # accept | correct | reject
def accept_bulk(session, tenant_id: str, run_id: str, target: str, method: str, actor) -> dict
def calibration(session, tenant_id: str, module: str) -> list[dict]
```

`run` in DuckDB: build the distinct-text table from the sources; build gaps from `KSSK`, `AUSP`, `INOB`; stream distinct texts as Arrow batches through `parse` and the lexicon; optionally stage 3; validate; join back to objects; `COPY` the artefact; insert the review rows.

Acceptance: an accepted or corrected value becomes a remediation item with `proposal_source = 'attribute_extraction'` in a draft batch, so that a second person approves it and the Wave 1 capture trigger writes the ledger row (`accept`, or `fix_value` when corrected). For a `field` target the item's field is the `TABLE.FIELD`. For a `characteristic` target lane B must first confirm that `remediation_items` and the load path can carry a characteristic key (`AUSP.ATINN` with `AUSP.ATWRT`). If they cannot, characteristic values stay in `attr_extractions` with their own second-person approval (`decided_by` must differ from the approver) and are delivered as a classification load file (`GET /attributes/runs/{id}/export`); this is decision 6 in section 18. A correction adds a steward lexicon entry when the corrected value came from a token of the text.

---

## 7. Feature 20: record-level contracts on change streams

### 7.1 Columnar delta for large tables

Record contracts read the Wave 1 delta sets. Wave 1 writes none for a table above 2,000,000 rows, which at a large tenant is every table that matters. Lane C adds:

```python
# api/services/delta_extraction.py
def diff_columnar(session, tenant_id: str, version_id: str, baseline_version_id: str, table: str,
                  key_fields: list[str], *, new_object_key: str) -> dict     # {"inserted", "updated", "deleted", "object": SealedObject | None}
```

With `MERIDIAN_DELTA_COLUMNAR` true and a table above `HASH_ROW_LIMIT` (and at or under `MERIDIAN_DELTA_COLUMNAR_MAX_ROWS`): register both snapshots' objects with `columnar.table_view`, compute per row `md5` of the non-key columns joined with U+001F inside DuckDB, full outer join on the key fields, and `COPY` the rows where one side is missing or the digests differ into a delta object of exactly the Wave 1 schema (key columns, `record_key`, `op`, `hash_before`, `hash_after`). The object is described and returned for the caller to append to the list `run_extraction` seals (kind `delta`; the manifest cannot be added to after the seal, section 1.1). `record_hashes` in Postgres is not written for these tables. The digest differs from the 16-hex hash of `record_hashes`; that is recorded in `extraction_changes.method` (added by migration 229) as `'columnar'` so nobody compares the two.

Called from `run_extraction` where `track_table` is skipped for size today. The source edit guard and carry-forward of Wave 1 then cover large tables with no change of their own.

### 7.2 The contract term

`contracts` gains `record_contract jsonb NULL` (migration 229). Shape:

```json
{
  "module": "material_master",
  "clauses": [
    {"id": "c1", "rule": "MM013"},
    {"id": "c2", "field": "MARA.MATKL", "mandatory": true},
    {"id": "c3", "field": "MARA.MTART", "allowed_values": ["FERT", "HALB"]},
    {"id": "c4", "field": "MARA.MEINS", "format": "^[A-Z0-9]{1,3}$"},
    {"id": "c5", "table": "MARA", "no_delete": true}
  ],
  "applies_when": {"MARA.MTART": ["FERT", "HALB"]},
  "tolerance": {"max_violations": 0},
  "stream": {"max_changed": null, "max_changed_pct": 5, "max_deleted": 0},
  "schema": {"frozen": true},
  "on_breach": ["notify", "exception"]
}
```

- A `rule` clause names an existing rule id (shipped or tenant). The clause is that rule, with the tenant's overrides, judged on changed records.
- A `field` clause compiles to a rule of an existing check class: `mandatory` to `null_check`, `allowed_values` to `domain_value_check`, `format` to `regex_check`. Compiled ids are `CT-<first 8 of contract id>-<clause id>`. No new check logic is written.
- `no_delete`: a deleted record of the table is a violation.
- `stream`: limits on the delta itself, from its counts.
- `schema.frozen`: the table's `schema_hash` in the manifest must equal the baseline's.
- Wave 5 limit: a clause's rule must read one table only (`rule_columns` all in one table) and must not be a uniqueness or group check, because those need records that did not change. `validate` refuses other rules with the sentence "This rule compares records with each other or across tables, so it is judged in a full run, not per changed record."

`enforce` on the contract keeps its meaning: a breach blocks pinning the baseline.

### 7.3 Evaluation

```python
# api/services/record_contracts.py
def validate(record_contract: dict, dictionary) -> list[str]
def compile_clauses(contract: dict, dictionary, overrides: dict) -> list[dict]       # rules, each with "_clause"
def changed_rows(con, session, tenant_id: str, version_id: str, table: str, columns: list[str],
                 batch_rows: int = 200_000) -> Iterator["pd.DataFrame"]             # ops I and U, with op and record_key
def schema_drift(session, tenant_id: str, version_id: str, tables: list[str]) -> list[dict]
def stream_terms(session, tenant_id: str, version_id: str, contract: dict) -> list[dict]
def evaluate(session, tenant_id: str, version_id: str) -> dict
def backfill(session, tenant_id: str, contract_id: str, version_id: str) -> dict     # judge every record once
def list_violations(session, tenant_id: str, contract_id: str, *, status="open", clause=None, limit=50, after=None) -> dict
def summary(session, tenant_id: str, contract_id: str) -> dict
def resolve(session, tenant_id: str, ids: list[str], action: str, note: str, actor) -> dict   # waive | reopen
```

`evaluate`, for a delta extraction with a manifest (skipped with a reason otherwise, and for sandbox scopes):

1. Load active contracts that have a `record_contract` and whose tables appear in the manifest.
2. Per table, per contract: `changed_rows` registers the table view and the delta view and runs a semi-join on the key columns with `op IN ('I','U')`, projecting only the columns the clauses and `applies_when` read. Batches leave DuckDB as Arrow and become pandas frames of at most 200,000 rows.
3. Each batch is wrapped as a single-table frame set and each compiled rule is run with `checks.runner.run_rule`. Failing keys and masked values are collected.
4. Deleted keys (`op = 'D'`) are violations of a `no_delete` clause.
5. Who and when: failing keys are joined to the `changedocs` object exactly as the source edit guard does (`OBJECTCLAS`, `OBJECTID`, latest by `UDATE`, `UTIME`), giving `changed_by`, `changed_tcode`, `changed_at` for the three mapped object classes.
6. Upsert `contract_record_violations`; a key that was open and is in this delta and now passes becomes `resolved` with `resolved_version`; a key that was deleted becomes `resolved` with reason `deleted` unless `no_delete` applies.
7. `schema_drift` and `stream_terms` add their violations.
8. One `contract_record_runs` row per contract. When violations exceed `tolerance.max_violations`: one `contract_breaches` row per clause with `metric = 'records:<clause id>'`, `threshold` = the tolerance, `actual` = the count (new function `contract_enforcement.record_breaches`), so the existing enforcement, receipt and landscape pick it up; the existing exception upsert through `contract_compliance._record` with violations of `type = 'record'`; and `drift_alerts.record_contract_alert`.

A table with contract clauses but no delta set (not compared, above the columnar ceiling, or a full extraction) is listed in `tables_not_compared`. It is never reported as compliant.

A contract judges changes from its activation onward. `backfill` judges every record of the table once, as a worker job, for a tenant that wants a starting position.

Additions to existing files:

| File | Change |
|---|---|
| `api/services/contract_compliance.py` | `evaluate_records(session, tenant_id, version_id) -> list[dict]`: calls `record_contracts.evaluate` and records one compliance history row per contract. `evaluate_schema` and the rest are unchanged. |
| `api/services/contract_enforcement.py` | `record_breaches(session, tenant_id, version_id, contract: dict, counts: dict[str, int], tolerance: int) -> int`. `breaches_of` and `object_breaches` are unchanged; record breaches reach the same table. |
| `api/services/drift_alerts.py` | `record_contract_alert(session, tenant_id: str, contract: dict, run: dict) -> dict | None`: reuses `_owners`, sends one notification per owner (type `contract_breach`, link to the contract, counts only, no value, key or user name), queues the webhook event `contract.record_breach`. Turned off with the automation setting `drift_alerts.enabled` like its neighbour. |
| `api/routes/contracts.py` | Accept, validate and version `record_contract` in create and update; refuse activation when `validate` returns errors. |
| `workers/tasks/run_extraction.py` | Next to the Wave 1 line that sends the source guard task: send `workers.tasks.record_contracts.evaluate` for a delta extraction. One line. |

### 7.4 Tables (migration 229)

**`contract_record_runs`**: `id`, `tenant_id`, `contract_id`, `contract_version int`, `version_id`, `baseline_version_id`, `status CHECK IN ('done','skipped','failed')`, `changed_records bigint`, `judged bigint`, `violations bigint`, `stored bigint`, `new_violations`, `resolved`, `by_clause jsonb`, `stream jsonb`, `schema_changes jsonb`, `tables_not_compared text[]`, `breached boolean`, `duration_s`, `created_at`. `UNIQUE (tenant_id, contract_id, version_id)`.

**`contract_record_violations`**: `id`, `tenant_id`, `contract_id uuid REFERENCES contracts(id)`, `clause_id text`, `module`, `table_name`, `record_key text NULL`, `key_hash bytea`, `op text`, `field text NULL`, `field_values jsonb NULL` (masked), `changed_by text NULL`, `changed_tcode text NULL`, `changed_at timestamptz NULL`, `status CHECK IN ('open','resolved','waived')`, `first_version uuid`, `last_version uuid`, `resolved_version uuid NULL`, `resolution text NULL`, `waived_by_label`, `waive_note`, `created_at`, `updated_at`. `UNIQUE (tenant_id, contract_id, clause_id, key_hash)`. Index `(tenant_id, contract_id, status, clause_id)`. `changed_by` follows the Wave 1 rule for `CDHDR.USERNAME`: shown only with `view` on the object, never in a notification, cleared by an erasure of that user name.

---

## 8. Feature 21: rule packs and layers

### 8.1 Layers

A layer is one of `global` (exactly one per tenant, implicit), `region` (a tenant-named set of countries) or `country` (one `T001.LAND1` value). A rule's effective definition for a record is the global definition, changed by the record's region entry if any, changed by its country entry if any. The most specific layer wins, and the screen shows all three.

Which layer a record belongs to is decided by an organisational field of the rule's own table: `BUKRS` (country from `T001.LAND1`), `WERKS` (country from `T001W.LAND1`) or `LAND1` itself. A rule on a table with none of the three, such as `MARA`, can only be set globally; saving a regional or country entry for it is refused with that reason. Other organisational fields are left for a later wave.

### 8.2 Tables (migration 230)

**`rule_layers`**: `id`, `tenant_id`, `kind CHECK IN ('region','country')`, `code text` (region code chosen by the tenant, or the country key), `name`, `countries text[]` (region only), `created_by_label`, `created_at`, `updated_at`. `UNIQUE (tenant_id, kind, code)`. A country may sit in at most one region (checked in the service).

**`rule_layer_entries`**: `id`, `tenant_id`, `layer_id uuid REFERENCES rule_layers(id) ON DELETE CASCADE`, `rule_id text`, `action CHECK IN ('disable','severity','body')`, `severity text NULL`, `body jsonb NULL` (a partial override merged onto the rule, as a `rule_versions` body is), `note text`, `origin_pack text NULL`, `origin_version text NULL`, `origin_hash text NULL` (hash of the entry as imported, to show "changed locally since import"), `updated_by`, `updated_by_label`, `created_at`, `updated_at`. `UNIQUE (tenant_id, layer_id, rule_id)`.

Global entries are not stored here: the global layer is what the tenant has today (`rules` toggles, `rule_versions` active bodies, promotions).

**`rule_pack_exports`**: `id`, `tenant_id`, `pack_id text`, `pack_version text`, `name`, `layers text[]`, `counts jsonb`, `guard jsonb`, `sha256 text`, `key_id text`, `object_key text` (the file, in the reports bucket), `created_by_label`, `created_at`.

**`rule_pack_imports`**: `id`, `tenant_id`, `pack_id`, `pack_version`, `name`, `sha256`, `signer text` (`vendor`, `tenant` or `none`), `key_id text NULL`, `verified boolean`, `diff jsonb` (totals), `applied jsonb` (totals, and review ids opened), `imported_by_label`, `created_at`. `UNIQUE (tenant_id, pack_id, pack_version, sha256)`.

**`pack_signing_keys`**: `tenant_id` pk, `key_id text`, `public_key text` (base64 of the raw 32 bytes), `private_key_enc text` (encrypted with `api/utils/crypto`), `created_at`. Created on first export.

**`pack_trusted_keys`**: `id`, `tenant_id`, `key_id`, `public_key`, `label` (who it belongs to), `added_by_label`, `created_at`. `UNIQUE (tenant_id, key_id)`.

### 8.3 Layers in the check engine

New module `checks/layers.py`, pure:

```python
ORG_FIELDS = ("BUKRS", "WERKS", "LAND1")

def org_field(columns: list[str], table: str) -> str | None
def variants(rule: dict, entries: list[dict], org_values: dict[str, list[str]]) -> list[dict]
def merge(rule: dict, results: list["CheckResult"]) -> "CheckResult"
```

- `checks/overrides.load_overrides`, when `MERIDIAN_RULE_LAYERS` is true: reads the layers and entries, resolves each layer to explicit lists of company codes and plants from `T001` and `T001W` (live configuration snapshot first, the run's extracted table second), and sets `out[rule_id]["layers"] = [{"layer", "kind", "field", "values", "action", "severity", "body"}]`. Because the lists are explicit and sit in the overrides dict, the Wave 1 replay bundle captures them and a replay applies the same layers. A layer that cannot be resolved (no `T001` in either place) is left out and named under the reserved key `"__layers_unresolved__"`, which the caller writes to the run's metadata. It is never applied by guesswork.
- `checks/overrides.apply` attaches the list to the rule as `_layers`.
- `checks/runner.run_rule`: when the rule has `_layers`, it runs `layers.variants(...)`: one variant per layer entry, scoped by an added `applies_when` on the organisational field, and the base rule scoped with `not_in` over every value a layer entry covers. A `disable` entry produces no variant, so those records leave the rule's population and are counted in `details.layer_excluded`. `layers.merge` sums the counts, concatenates failing keys and input digests in order, recomputes `pass_rate` with `checks.base.pass_rate_of`, and records `details.layers = [{layer, total, affected}]`. The result keeps the rule's own id. Severity of a merged result is the base severity; a layer severity is recorded per layer in details and applied when the finding is listed by layer.
- `checks.runner.logic_hash` already hashes the rule dict, so `_layers` is part of `rule_hash`.

The precision gate treats a `body` entry as a new candidate (source `lifecycle`, `source_ref` = the entry id): a regional rewrite of a rule's logic is a new rule for that region. `disable` and `severity` entries are not gated.

### 8.4 The pack file

Format name `meridian.rule-pack`, version 1, one JSON file (`<pack id>-<pack version>.mrp.json`).

```json
{
  "format": "meridian.rule-pack",
  "version": 1,
  "pack": {"id": "acme-finance", "version": "3", "name": "...", "description": "...", "created_at": "...",
           "engine_version": "...", "catalogue": "<rule_set fingerprint of the shipped rules it was built on>",
           "layers": ["global", "region:EMEA", "country:ZA"]},
  "sections": {
    "layers": [{"kind": "region", "code": "EMEA", "name": "...", "countries": ["ZA", "DE"]}],
    "toggles": [{"rule_id": "MM013", "module": "material_master", "enabled": false, "severity": null}],
    "promotions": [{"rule_id": "...", "module": "..."}],
    "authored_rules": [{"rule_id": "LR-000012", "module": "...", "body": {}, "kind": "learned"}],
    "entries": [{"layer": "country:ZA", "rule_id": "FI021", "action": "severity", "severity": "high", "body": null, "note": "..."}],
    "policy": {"applied": ["gdpr"], "gates": [{"pack_id": "gdpr", "class_id": "identity", "min_severity": "critical"}]},
    "record_contracts": [{"name": "...", "module": "...", "record_contract": {}}]
  },
  "guard": {"stripped": [{"rule_id": "...", "why": "..."}], "excluded": [{"rule_id": "...", "why": "..."}]},
  "signature": {"alg": "Ed25519", "signer": "tenant", "key_id": "<first 16 hex of sha256(public key)>",
                "public_key": "<base64>", "signed_sha256": "<hex>", "value": "<base64>"}
}
```

The signature covers the canonical bytes of the document without the `signature` member: `json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False)` in UTF-8, the same canonical form as the Wave 1 replay artefact.

**The data guard** (`rule_pack.guard`) runs before signing and again on import:

| Never in a pack | How it is kept out |
|---|---|
| Record keys, sample keys, evidence, counts, test records, gate samples | The export reads none of those columns. |
| Record-level suppressions | Only whole-rule state is exported. |
| Value lists that are data | For each literal list in a rule body (`allowed`, `allowed_values`, `values`, `applies_when` lists) the field it constrains is looked up. If the field is sensitive (`checks.profiling.is_sensitive`, `api.utils.pii_fields`), or is a key field of its own table in the dictionary, the list is removed and the rule is exported with `needs_values: true` and listed under `guard.stripped`. A rule that is nothing without its list is listed under `guard.excluded` and left out. |
| Free text that may quote records | `note` and `message` are kept; `why_it_matters` and the other narrative keys of `rule_authoring._NARRATIVE` are dropped. |
| Tenant identity | The tenant name is not written unless the exporter fills `pack.name` with it. |

On import the guard rejects a file that holds any key outside the schema above (HTTP 422), so a hand-edited file cannot carry extra content through.

**Signers.** `tenant`: the exporting tenant's own Ed25519 key, made on first export. The importing tenant must have that key in `pack_trusted_keys`; an administrator adds it by pasting the public key and confirming its key id, which the exporter reads out or sends separately. `vendor`: a pack published by Meridian, verified with `api.middleware.licence_keys.verify`. A pack with no signature, a bad signature or an untrusted key can be dry-run but not applied, unless `MERIDIAN_PACK_ALLOW_UNSIGNED` is true, in which case the import is audited as unverified.

### 8.5 Import

```python
# api/services/rule_pack.py
FORMAT, VERSION = "meridian.rule-pack", 1

def canonical(doc: dict) -> bytes
def guard(doc: dict, dictionary) -> dict                               # {"stripped": [...], "excluded": [...], "errors": [...]}
def build(session, tenant_id: str, *, pack_id: str, pack_version: str, name: str, description: str,
          layers: list[str], include: list[str]) -> dict               # the unsigned document
def sign(session, tenant_id: str, doc: dict) -> dict
def verify(session, tenant_id: str, doc: dict) -> dict                  # {signer, key_id, verified, reason}
def current(session, tenant_id: str, layers: list[str]) -> dict         # the tenant's own sections, for the diff
def diff(session, tenant_id: str, doc: dict) -> dict                    # per section: add, change, same, kept, items
def import_pack(session, tenant_id: str, doc: dict, actor, *, sections: list[str] | None = None) -> dict
def overrides(session, tenant_id: str, *, rule_id: str | None = None) -> list[dict]
def rule_layers(session, tenant_id: str, rule_id: str) -> dict          # global, region and country values side by side
```

- `diff` reuses `config_bundle.diff`. `api/services/config_bundle.py` gains pack sections in `KEYS` (`layers` keyed by `kind:code`, `toggles` by `module:rule_id`, `promotions` by `module:rule_id`, `authored_rules` by `rule_id`, `entries` by `layer:rule_id`, `record_contracts` by `name`) and a second tuple `PACK_SECTIONS`; `SECTIONS` and `validate` for the tenant bundle are unchanged. Import is additive, as the bundle import is: it adds and changes, and never deletes what the pack leaves out (counted as `kept`).
- What applies at once: `layers`, `toggles`, `entries` with action `disable` or `severity`, `policy` (through new functions `policy_packs.export_state(db, tenant_id) -> dict` and `policy_packs.import_state(db, tenant_id, state, user_id, user_label) -> dict`, which call the existing `apply` and `set_gate`), and `record_contracts` as **draft** contracts.
- What does not: `promotions`, `authored_rules` and `entries` with action `body`. Each becomes a precision gate candidate in the importing tenant (source `pack`), sampled on the importing tenant's own data. A rule with `needs_values` arrives as a draft that cannot be sampled until its list is filled. The import result lists the reviews it opened.
- An entry imported from a pack keeps `origin_pack`, `origin_version` and `origin_hash`. A later local edit leaves the origin and changes the content, so `overrides` can report "differs from pack acme-finance 3". Importing a newer version of the same pack shows, per item, whether the local value still equals what the older version brought (safe to update) or was changed locally (shown as a conflict; the importer chooses per item, default keep local).
- Rule ids: a shipped id that does not exist in the importing release's catalogue is reported under `unknown_rules` and skipped. Authored rules get a new `LR-` id in the importing tenant at activation; the pack's id is kept as `origin` on the gate review.
- Every export and import writes an audit row (`rule_pack.export`, `rule_pack.import`) with the pack id, version, sha256, signer and totals.

---

## 9. Endpoints

All under `/api/v1`, with `Depends(licensed_module())`, tenant RLS set as sibling routes do, Pydantic response models, no stack traces, cursor paging (`limit` default 50, maximum 500).

### 9.1 Precision gate (`api/routes/rule_gate.py`, lane A)

| Method and path | Permission | Request | Response |
|---|---|---|---|
| `GET /rule-gate/reviews` | `view` | `status`, `module`, `source`, `limit`, `after` | `{items: [GateReview], next, open: int}` |
| `GET /rule-gate/reviews/{id}` | `view`, object scope | | `GateReview` with `samples: [GateSample]` |
| `POST /rule-gate/reviews` | `manage_rules` | `{source, source_ref}` | 202 `GateReview`. Starts a review for a candidate or a grandfathered rule |
| `POST /rule-gate/reviews/{id}/answers` | `approve` or `review_ai_rules`, object scope | `{answers: [{sample_id, verdict, note}]}` (1 to 200) | `{answered, open}` |
| `POST /rule-gate/reviews/{id}/top-up` | same | | 202 `GateReview`. 409 when already topped up |
| `POST /rule-gate/reviews/{id}/close` | same | | `GateReview`. 409 with the reason when rows are open, too many are unsure, or the closer is the maker |
| `GET /rule-gate/thresholds`, `PUT /rule-gate/thresholds` | `view`, `manage_rules` | the five values | values and defaults; the change is audited |

`GateReview`: `id`, `source`, `source_ref`, `module`, `rule_id`, `rule_message`, `status`, `population`, `hits`, `sample_size`, `census`, `strata`, `correct`, `wrong`, `unsure`, `open`, `precision`, `precision_low`, `thresholds`, `reason`, `version_id`, `created_by_label`, `closed_by_label`, `created_at`, `closed_at`. `GateSample`: `id`, `ordinal`, `grain`, `record_key`, `field_values`, `origin`, `verdict`, `note`, `verdict_by_label`.

Existing responses that change: `POST /learned-rules/{id}/approve`, `POST /rule-promotion/apply`, `POST /rule-promotion/promote-anyway`, `POST /rule-authoring/drafts/{id}/publish` and the rule lifecycle transition may answer 409 `{detail: "sample_review_required", review: GateReview}`. `GET /learned-rules/review` items gain `precision`. `GET /rule-promotion/preview` rules gain `gate`; `POST /rule-promotion/apply` gains `needs_review: [rule id]`.

### 9.2 Intent check (in `api/routes/rule_authoring.py`, lane A)

| Method and path | Permission | Request | Response |
|---|---|---|---|
| `POST /rule-authoring/drafts/{draft_id}/intent` | `manage_rules` | `{description}` | 202 `IntentCheck` (status `building`) |
| `GET /rule-authoring/intent/{id}` | `manage_rules` or `approve` | | `IntentCheck` with `tests: [RuleTest]` |
| `POST /rule-authoring/intent/{id}/answers` | `approve` or `review_ai_rules` | `{answers: [{test_id, expected}]}` | `{answered, open, mismatches: [test_id]}` |
| `POST /rule-authoring/intent/{id}/approve` | `approve` or `review_ai_rules` | `{read_rule_text: bool}` | `{intent: IntentCheck, review: GateReview}` |
| `GET /rules/{rule_id}/tests` | `view` | | `{items: [RuleTest], last_replay: {...} or null}` |

`IntentCheck`: `id`, `draft_id`, `module`, `description`, `paraphrase`, `paraphrase_complete`, `status`, `version_id`, `gate_review_id`, `created_by_label`, `approved_by_label`. `RuleTest`: `id`, `kind`, `grain`, `record_key`, `field_values`, `change_note`, `actual`, `expected`, `answered_by_label`.

### 9.3 Attributes (`api/routes/attributes.py`, lane B)

| Method and path | Permission | Request | Response |
|---|---|---|---|
| `GET /attributes/status` | `view` | | `{enabled, model: {configured, kind, host, allowed, reason, reachable, model}, sources: [...]}` |
| `POST /attributes/runs` | `analyse` | `{module, version_id or null}` | 202 `{id, job_id}`. 409 when the classification tables are not in the version |
| `GET /attributes/runs` | `view` | `module` | `{items: [AttrRun]}` |
| `GET /attributes/runs/{id}` | `view` | | `AttrRun` with counts and calibration |
| `GET /attributes/runs/{id}/items` | `view`, object scope | `status`, `target`, `outcome`, `limit`, `after` | `{items: [AttrItem], next, total}` |
| `POST /attributes/items/decide` | `edit` on the object | `{ids: [uuid] (1 to 500), action: 'accept'|'correct'|'reject', corrected: {value, unit} or null}` | `{updated, skipped: [{id, reason}], batch_id}` |
| `POST /attributes/runs/{id}/accept-bulk` | `approve` | `{target, method}` | `{accepted, batch_id}`, or 409 `sample_review_required` with the review |
| `GET /attributes/objects/{module}/{object_key:path}` | `view`, object scope | | `{items: [AttrItem]}` for one object |
| `GET /attributes/runs/{id}/export` | `approve` | | The classification load file; audited |
| `GET /attributes/lexicon`, `PUT /attributes/lexicon/{id}` | `view`, `manage_rules` | `{enabled}` | lexicon entries |
| `POST /attributes/sources` | `manage_rules` | `{module, file_id, label}` | the source |

`AttrItem`: `id`, `object_key`, `target_kind`, `target`, `target_name`, `value`, `unit`, `source`, `language`, `span_start`, `span_end`, `span_text`, `context_text`, `method`, `confidence`, `confidence_basis` (`prior` or `observed`), `outcome`, `existing_value`, `status`.

### 9.4 Record contracts (in `api/routes/contract_breaches.py`, lane C)

| Method and path | Permission | Request | Response |
|---|---|---|---|
| `GET /contracts/{id}/records` | `view`, object scope | `status`, `clause`, `limit`, `after` | `{items: [RecordViolation], next, total}` |
| `GET /contracts/{id}/records/summary` | `view` | | `{open, by_clause, last_run: ContractRecordRun or null, not_compared: [table]}` |
| `GET /contracts/{id}/records/runs` | `view` | `limit` | `{items: [ContractRecordRun]}` |
| `POST /contracts/{id}/records/resolve` | `approve` | `{ids, action: 'waive'|'reopen', note}` | `{updated}`; a waive needs a note |
| `POST /contracts/{id}/records/backfill` | `admin` | `{version_id}` | 202 `{job_id}` |
| `POST /contracts/records/validate` | `manage_rules` | `{record_contract, system_id}` | `{errors: [str], clauses: [{id, rule_id, check_class, reading}]}` (the reading is `rule_authoring.paraphrase`) |

`RecordViolation`: `id`, `clause_id`, `clause_reading`, `table_name`, `record_key`, `op`, `field`, `field_values`, `changed_by`, `changed_tcode`, `changed_at`, `status`, `first_version`, `last_version`.

### 9.5 Layers and packs (`api/routes/rule_packs.py`, lane C)

| Method and path | Permission | Request | Response |
|---|---|---|---|
| `GET /rule-layers` | `view` | | `{enabled, layers: [Layer], unresolved: [code]}` |
| `POST /rule-layers`, `PUT /rule-layers/{id}`, `DELETE /rule-layers/{id}` | `manage_rules` | `{kind, code, name, countries}` | `Layer`. Delete is refused while entries exist |
| `GET /rules/{rule_id}/layers` | `view` | | `{org_field or null, global: {...}, layers: [{layer, action, severity, body, origin_pack, changed_locally}]}` |
| `PUT /rules/{rule_id}/layers/{layer_id}`, `DELETE ...` | `manage_rules` | `{action, severity, body, note}` | the entry. 422 when the rule's table has no organisational field. 409 `sample_review_required` for a `body` entry |
| `GET /rule-layers/overrides` | `view` | `layer`, `module` | `{items: [{rule_id, module, layer, action, from, to, origin_pack, changed_locally}]}` |
| `POST /rule-packs/export` | `manage_settings` | `{pack_id, pack_version, name, description, layers, include}` | the signed file as a download; header `X-Meridian-Pack-Sha256` |
| `POST /rule-packs/import?dry_run=` | `manage_settings` | the file | Dry run (default): `{verified, signer, key_id, reason, guard, unknown_rules, sections: {...}, totals}`. Apply: the same plus `applied` and `reviews: [id]`. 422 on a schema or guard error; 403 on an unverified pack when unsigned packs are not allowed |
| `GET /rule-packs/history` | `manage_settings` | | `{exports: [...], imports: [...]}` |
| `GET /rule-packs/keys`, `POST /rule-packs/keys`, `DELETE /rule-packs/keys/{id}` | `manage_settings` | `{public_key, label}` | own key id and public key, and the trusted keys |

---

## 10. Celery tasks

All: `bind=True`, `soft_time_limit` and `time_limit`, idempotent, `workers.db.get_sync_engine()`, tenant set before any query, `{"status": "disabled"}` at once when the flag is off. Cross-lane calls use `celery_app.send_task(<name>, ...)`.

| Task | File | Runs when | Limits (soft, hard) |
|---|---|---|---|
| `workers.tasks.rule_gate.draw_sample(tenant_id, review_id)` | `workers/tasks/rule_gate.py` | `rule_gate.open_review`, top-up | 30 min, 35 min |
| `workers.tasks.rule_gate.build_intent(tenant_id, intent_id)` | same | `rule_tests.open_check` | 30 min, 35 min |
| `workers.tasks.rule_gate.reassess()` | same | Beat, daily 02:20 UTC: grandfather once, reassess provisional rules, renew suppressions | 1 h, 1 h 5 min |
| `workers.tasks.attributes.run_extraction(tenant_id, run_id)` | `workers/tasks/attributes.py` | `POST /attributes/runs`; holds a DuckDB slot | 4 h, 4 h 10 min; resumable by distinct-text checkpoint |
| `workers.tasks.record_contracts.evaluate(tenant_id, version_id)` | `workers/tasks/record_contracts.py` | Sent from `run_extraction` after the seal, for a delta extraction; holds a DuckDB slot | 30 min, 35 min |
| `workers.tasks.record_contracts.backfill(tenant_id, contract_id, version_id)` | same | `POST /contracts/{id}/records/backfill` | 2 h, 2 h 5 min |

Pack export and import run in the request: they read and write metadata only.

---

## 11. Frontend

No new route. Every string goes through `t`, `tn` or `lc` with English, German and Japanese entries. No middle dot. Tokens only. Every view below has loading, empty and error states built from `Skeleton`, `EmptyState` and `ErrorState` of `@/ui/kit`.

### 11.1 API client and fixtures

| File | Content |
|---|---|
| `frontend/lib/api/v2/rule-gate.ts` (new) | Gate and intent calls and types |
| `frontend/lib/api/v2/attributes.ts` (new) | Attribute calls and types |
| `frontend/lib/api/v2/record-contracts.ts` (new) | Record contract calls and types |
| `frontend/lib/api/v2/rule-packs.ts` (new) | Layer and pack calls and types |
| `frontend/lib/api/v2/fixtures/rule-gate.ts`, `attributes.ts`, `record-contracts.ts`, `rule-packs.ts` (new) | Fixture answers, registered in `fixtures/index.ts` |
| `frontend/lib/v2/i18n/en.ts`, `de.ts`, `ja.ts` | New strings |

### 11.2 Sample review (feature 5)

Journey: rules (J5), step "approve a rule".

- New file `frontend/ui/screens/rules/GateReview.tsx` with its test: a sheet (register `rule-gate-review` in `frontend/ui/sheets.ts`). Header: the rule in words, "This rule would flag {hits} of {population} records. Judge {n} of them." and the strata line when present. Table: record key (Geist Mono), the rule's fields, and three buttons per row: "Right to flag", "Should not be flagged", "Cannot tell". A row opens the record (`RecordDetail`) in a second sheet. Footer: progress "{answered} of {n}", the running precision, and "Finish review". After closing: "Passed: at least {low}% precise (estimate {precision}%, {n} records judged)", or "Not passed: {wrong} of {judged} should not be flagged" with "Review 30 more", or "On trial: too few failing records to judge. The rule runs but does not count in the score."
- `frontend/ui/screens/rules/LearnedReview.tsx`: a "Precision" block from the new `precision` key, with the action "Review a sample" that opens the sheet.
- `frontend/ui/screens/rules/RulesViews.tsx`: `LearnedView` and `DraftsView` get a column "Sample review" (chip: not started, {answered} of {n}, passed, on trial, not passed). "Approve" and "Publish" are disabled until passed or on trial, with the tip "Review a sample of the records first". A 409 from the server opens the sheet.
- `frontend/ui/screens/rules/Promotion.tsx`: the same column on the promote table; "Enable" reports "{a} enabled, {b} need a sample review".
- `frontend/ui/screens/rules/RulesHero.tsx`: a count "Sample reviews waiting: {n}", hidden at zero. `frontend/ui/screens/rules/RuleBoard.tsx`: a chip "On trial" and "Active before sample reviews" on the rule row.
- `frontend/ui/screens/work/Queues.tsx`: a line in "My queue", "{n} rules wait for your sample review", linking to `/rules?view=learned`.
- Loading: `Skeleton lines={6} label="Drawing the sample"` while status is `sampling` (polled). Empty: heading "No record fails this rule", body "It can go live on trial. It will not count in the score until it has flagged enough records to judge." Error: heading "The sample could not be drawn", body from `reason`, retry.

### 11.3 Intent check (feature 6)

- `frontend/ui/screens/rules/DryRun.tsx` (route `/rules/dry-run`): a kit `Stepper` with "Describe", "Rule", "Check the meaning", "Sample review", "Publish".
- New file `frontend/ui/screens/rules/IntentCheck.tsx` with its test, used by `DryRun.tsx` and `DraftReview.tsx`. Top: two columns, "You asked for" (the description) and "The rule does this" (the reading in words; when incomplete, an information line and the rule text in `YamlView`). Below: three groups, "Records it flags", "Records it passes", "Records it does not judge". Each row shows the key and fields and asks "Is that right?" with "Yes" and "No, it should {pass|fail}". A derived test shows its change note ("Material Group emptied for this test"). A "No" marks the check "The rule does not do what you asked" and offers "Change the description" and "Edit the rule".
- Loading: `Skeleton lines={5} label="Finding test records"`. Empty: heading "No stored data to test against", body "Extract this object first." Error: heading "The test records could not be built", retry.
- `frontend/ui/screens/rules/RuleTabs.tsx`: in the existing rule detail, a card "Tests" from `GET /rules/{id}/tests` with the last replay result.

### 11.4 Attributes from text (feature 14)

Journey: find, fix, approve, send.

- `frontend/ui/screens/object-tabs/Fixes.tsx`: a card "Attributes found in text" for objects with sources (material master in Wave 5): the newest run's counts ("{a} ready to accept, {b} to review, {c} disagree with the stored value"), "Find attributes" to start a run (job hairline), and "Review".
- New file `frontend/ui/screens/object-tabs/AttributeReview.tsx` with its test: a sheet (register `attribute-review`). Filter chips by outcome and by characteristic. Each row: record key, characteristic name, the value and unit, confidence with its basis ("observed over {n} decisions" or "starting value"), and the source text with the span marked (a new kit part `TextSpan` in `frontend/ui/kit`, a `mark` element styled by tokens; the rest of the text muted). Actions: "Accept", "Correct" (value and unit fields), "Not this". Bulk accept for a characteristic opens the gate sheet when the server asks for it.
- `frontend/ui/screens/object-tabs/Material360.tsx`: for one material, a section "Found in text" listing its extractions with the same span view, and a conflict line "The text says {x}; SAP holds {y}."
- `frontend/ui/screens/work/CleanBoard.tsx`: a count chip "Attributes to review: {n}".
- `frontend/ui/screens/admin/ops/Engine.tsx`: a block "Reading text" from `GET /attributes/status`: "On-premises model: {host} ({model})", or "Off: only the built-in parser is used", or in error tone "Refused: {host} is not inside your network."
- Loading: `Skeleton lines={5} label="Loading attributes"`. Empty: heading "Nothing found in text yet", body "Run it after an extraction that includes classification." Error: heading "The attributes could not be loaded", retry. Not available: "Classification tables are not in this extraction" with the tables named.

### 11.5 Record contracts (feature 20)

- `frontend/ui/screens/people/ContractTerms.tsx`: a section "Rules for each changed record": add a clause by picking an existing rule (`DdicPicker` and the rule search already used in the rules screens) or by a field term (mandatory, allowed values, format), each showing its reading in words from the validate call; limits on the change itself; "Schema must not change". Errors from `validate` appear under the clause.
- New file `frontend/ui/screens/people/ContractRecords.tsx` with its test, shown in `ContractDetailPane` of `frontend/ui/screens/people/Contracts.tsx` under the existing breach list: stat tiles (open, new in the last extraction, resolved), a `DataTable` of violations (record key, clause in words, what changed, "Changed by {user} with {tcode} on {date}" or "Changed in SAP, no change document", first seen), row action "Open record", bulk "Waive" with a reason. A line "Not checked: {tables}" when the last run lists any.
- `frontend/ui/screens/runs/Extract.tsx`: a line under the Wave 1 stored-data card, "{n} changed records break a contract", linking to the contract.
- `frontend/ui/screens/insights/Monitor.tsx`: the contract tile counts record breaches.
- Loading: `Skeleton lines={5} label="Loading changed records"`. Empty: heading "No changed record breaks this contract", body "Each delta extraction is checked against these rules." Error: heading "The changed records could not be loaded", retry.

### 11.6 Layers and packs (feature 21)

`Rules.tsx` already has six views, one over the five-view rule, so no seventh is added.

- `frontend/ui/screens/rules/RuleTabs.tsx`: a card "Layers" on a rule: three rows, Global, Region, Country, each with its state and severity; a row that overrides the one above is marked "Overrides {layer above}", with "From pack {name} {version}" and "Changed here since import" when true. Edit opens a small sheet. A rule whose table has no company code or plant shows "This rule can only be set globally: {table} has no company code or plant."
- `frontend/ui/screens/rules/RuleBoard.tsx`: a filter "Has overrides" and an "Overrides" count that opens a `DataTable` of `GET /rule-layers/overrides`.
- `frontend/ui/screens/admin/access/SettingsPanels.tsx`: next to `BundlePanel`, a new `RulePackPanel` in a new file `frontend/ui/screens/admin/access/RulePackPanel.tsx` with its test: "Regions and countries" (layer list and editor); "Export a rule pack" (name, version, layers, what to include; after export a summary with "{n} value lists were left out because they hold record values"); "Import a rule pack" (file, then the check: signature state in words, the per-section diff reusing the bundle diff table, conflicts with a per-item choice, and "Apply"; after apply, "{n} rules wait for a sample review" linking to the rules screen); "Trusted keys".
- Signature states in words: "Signed by {label}", "Signed by Meridian", "Signed by a key you have not trusted: {key id}", "Not signed", "The file was changed after it was signed" (error tone, apply disabled).
- Loading: `Skeleton lines={4} label="Checking the pack"`. Empty: heading "No rule pack has been exported or imported". Error: heading "The pack could not be read", body from the server's sentence.

### 11.7 Documentation owned by the frontend lane

`frontend/docs/guide/rules.md` (sample review, meaning check, layers), `frontend/docs/guide/people.md` (changed records), `frontend/docs/guide/object.md` (attributes), `frontend/docs/guide/administration.md` (rule packs). `docs/journeys/find-fix-approve-send.md`, `docs/journeys/monthly-governance.md` and `docs/journeys/migration-wave.md` gain the steps, so each feature sits in a journey. Run `npm run help:index`. Playwright: extend `frontend/e2e/journeys-work.spec.ts` and `frontend/e2e/journeys-people.spec.ts` on fixtures with one sample review, one changed-record waive and one pack dry run.

---

## 12. Privacy and security rules for this wave

1. No endpoint, notification, webhook or pack carries a record value or key outside the tenant's deployment. Notifications carry counts and links only.
2. The language model of `rule_authoring.generate` still receives metadata only. Tests, samples and extractions are built after generation and are never added to a prompt; a unit test asserts that `build_prompt` output is unchanged by the presence of an intent check.
3. Text goes to a model only through `aletheia_extract`, only to an endpoint that passes `allowed`, and only when `MERIDIAN_ATTR_MODEL` is not `off`. A test resolves a public address and asserts refusal.
4. Sample rows, test rows, extraction rows and violation rows hold masked values for sensitive columns, and are covered by subject erasure through `erase_subject` functions called from `api/services/subject_requests.py` (integrator adds the three calls).
5. New storage prefixes `attrs/<tenant>/` and pack files in the reports bucket are added to `retention._tenant_storage_prefixes` and to `purge_version` targets where they belong to a version.
6. The pack private key is encrypted at rest and never returned by any endpoint.

---

## 13. Scale: the large tenant proof

### 13.1 The reference tenant

| Profile | Company codes | Plants | Countries | `MARA` | `MARC` | `MAKT` | `AUSP` | `KSSK` | Vendor and customer company rows | Standing decisions | Ledger rows | Daily delta |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| S (every pull request that touches a scale file) | 15 | 60 | 4 | 250,000 | 2,000,000 | 400,000 | 3,000,000 | 300,000 | 2,500,000 | 100,000 | 250,000 | 1% |
| M (nightly) | 75 | 300 | 12 | 1,250,000 | 10,000,000 | 2,000,000 | 15,000,000 | 1,500,000 | 12,500,000 | 500,000 | 1,250,000 | 1% |
| L (before release, on demand) | 300 | 1,200 | 40 | 5,000,000 | 40,000,000 | 8,000,000 | 60,000,000 | 6,000,000 | 50,000,000 | 2,000,000 | 5,000,000 | 1% |

Delta mix: 20% inserts, 75% updates, 5% deletes. Text: 25% distinct descriptions. Reference worker for L: 32 GiB memory limit, 8 cores, 200 GB of local disk for the DuckDB temporary directory; Postgres 16 GiB.

`scripts/perf/make_tenant.py` writes the profile as Parquet with DuckDB `range()` and seeded hashes (no random state, so two runs give identical files), in the staging layout of Wave 1, to a local directory used through `MERIDIAN_SNAPSHOT_FS=local:<dir>`, with row groups of 500,000 rows. It writes a baseline and one delta version, seals both, and fills the ledger and decisions through the public service functions so the triggers run.

### 13.2 What is measured

Tests in `tests/perf/`, marker `perf_scale` (new, opt-in, added to `pytest.ini`), parametrised by profile. Each test records wall time, peak resident memory (`resource.getrusage`), DuckDB temporary directory high-water mark and Postgres statement time, and writes one JSON line to `perf-results/<profile>.jsonl` that the workflow uploads.

| Stage | Budget at L | Budget at S | Held by |
|---|---|---|---|
| Seal the manifest | At most 2% of extraction wall time | same | Wave 1 |
| Columnar delta of one 40,000,000-row table, 1% changed | 4 min; peak memory at most `memory_limit` plus 512 MB; temporary disk at most 30 GB | 20 s | Section 7.1 |
| Source edit guard, 2,000,000 decisions against 400,000 changed keys | 60 s | 10 s | Wave 1 |
| Record contracts, 400,000 changed rows, 20 clauses | 3 min, of which the semi-join scan of the 40,000,000-row table at most 90 s | 20 s | Section 7.3 |
| Analysis of the largest object | Finishes inside `MERIDIAN_CHECKS_TIME_LIMIT` under the worker memory limit with no out-of-memory kill. Measured and recorded; the engine is not changed in this wave | 400k test unchanged | Existing |
| Input digests | At most 5% added to the analysis | same | Wave 1 |
| Carry-forward, 2,000,000 decisions against the run's finding records | 5 min | 15 s | Wave 1 |
| Ledger verify, 5,000,000 rows | 10 min | 30 s | Wave 1 |
| Replay | At most 1.25 times the analysis | same | Wave 1 |
| Gate sample of one rule on a 40,000,000-row grain | 2 min; memory is the rule's own columns | 15 s | Section 4.3 |
| Intent tests on a 5,000,000-row table | 30 s | 5 s | Section 5.3 |
| Attribute extraction, stages 1 and 2, 8,000,000 texts (2,000,000 distinct), 60,000,000 `AUSP` rows | 15 min; temporary disk at most 40 GB | 60 s | Section 6 |
| Attribute extraction, stage 3 | Not a wall-time budget: bounded by `MERIDIAN_ATTR_MODEL_MAX_TEXTS` and the task limit, resumable, and the throughput is reported | same | Section 6.3 |
| Layered rule, 300 company codes in 40 country layers | At most 1.3 times the same rule with no layers | same | Section 8.3 |
| Pack export and import, 20,000 entries | 10 s each; signature check under 50 ms | same | Section 8 |
| API reads (gate review, violations page, overrides list, ledger trail) | p95 under 300 ms | same | Indexes in sections 4.2, 7.4, 8.2 |
| Waves 2, 3 and 4 | Each wave's own budgets, re-run on the M and L data. The scale step adds one test per W2 to W4 task that scans snapshot data, taking the budget from that wave's specification | | Section 1.1 |

A stage that misses its budget at L is a release blocker for that feature's flag, not for the wave: the feature ships off by default at that tenant size and the miss is recorded with its measured figure.

### 13.3 DuckDB and worker limits

| Setting | Default (8 GiB worker) | Large tenant (32 GiB worker) | Rule |
|---|---|---|---|
| `MERIDIAN_WORKER_MEM_LIMIT` | `8g` | `32g` | |
| `MERIDIAN_DUCKDB_MEMORY_MB` | `0` (automatic: 1,024) | `4096` | At most one eighth of the worker limit per connection |
| `MERIDIAN_DUCKDB_THREADS` | `2` | `4` | At most half the cores |
| `MERIDIAN_DUCKDB_TEMP_MAX_GB` | `20` | `120` | The disk must hold it; the task checks free space before it starts and refuses with a clear message |
| `MERIDIAN_DUCKDB_SLOTS` | `1` | `2` | `slots * 1.5 * memory_limit` plus the checks slots' share must stay under 60% of the worker limit; `columnar.connect` refuses a configuration that breaks this |
| `MERIDIAN_CHECKS_SLOTS` | `1` | `1` | Unchanged. A DuckDB task and an analysis may overlap only when the sum above holds |
| Celery `--concurrency` | 4 | 4 | Unchanged |

The slot is a pair of Postgres advisory locks taken in `columnar.connect` (new optional argument `slot: bool = False`, used by the tasks of this wave and recommended for Wave 1's source guard and replay). A task that cannot take a slot retries with the backoff `run_checks` uses. No new worker service or queue is added; a dedicated columnar worker is the upgrade when two large jobs must overlap.

Known ceilings, stated so nobody assumes otherwise:

| Ceiling | Where | At a large tenant |
|---|---|---|
| 100,000 kept failing keys per rule | `checks/base.MAX_FAILING_KEYS` | Unchanged. Counts are exact; the list of records is capped. The gate samples the full failing set regardless. |
| 200,000,000 rows per table for the columnar delta | `MERIDIAN_DELTA_COLUMNAR_MAX_ROWS` | Above it the table is reported as not compared. |
| One object per table | Wave 1 staging layout | DuckDB reads row groups by range, so the scale step verifies that extraction writes row groups of at most 1,000,000 rows and fixes the writer's `row_group_size` if it writes one group. |
| Check engine on pandas | Wave 1 decision 4 | Measured at L. If the largest object cannot finish under the limit, the remedy is evaluation in organisational partitions (decision 12), which is not built in this wave. |
| 50,000 stored violations per contract per run; 200,000 open attribute rows per run | Sections 3 and 6.7 | Counts stay exact; the remainder is in the artefact or the next run. |

### 13.4 Workflow

`.github/workflows/perf-scale.yml`: S on pull requests that touch `tests/perf/**`, `scripts/perf/**`, `api/services/columnar.py`, `api/services/delta_extraction.py` or any service of this wave; M nightly; L by `workflow_dispatch` on a self-hosted runner that matches the reference worker. The job fails when a budget is missed and posts the result table.

---

## 14. Acceptance tests

Postgres tests end in `_pg.py`. Each lane's tests live in its own files.

### Spine

| Test | Asserts |
|---|---|
| `tests/test_migration_226_230_pg.py::test_tables_have_forced_rls` | Every new table has forced row security and a second tenant reads no row |
| `::test_unique_and_check_constraints` | Each `UNIQUE` and `CHECK` named in sections 4.2, 5.4, 6.7, 7.4, 8.2 refuses a bad row |
| `tests/test_migration_round_trip_pg.py` (existing) | Upgrade to head and downgrade to the Wave 4 head leave the schema as before |

### Lane A (features 5 and 6)

| Test | Asserts |
|---|---|
| `tests/test_rule_gate.py::test_wilson_golden_values` | 30 of 30 gives 0.886, 29 of 30 gives 0.833, 28 of 30 gives 0.787, to three places |
| `::test_decide_table` | Every row of the table in section 4.4, including zero hits and a census below and above the evidence floor |
| `::test_candidate_hash_ignores_severity_and_message` | A severity or message edit keeps the hash; a field or threshold edit changes it |
| `tests/checks/test_failing_sample.py::test_sample_is_uniform_beyond_the_key_cap` | With 300,000 failing rows the sample holds positions above 100,000, and its mean position is within tolerance of the middle |
| `::test_same_seed_same_sample`, `::test_counts_match_run_rule` | Determinism; `population` and `hits` equal `run_rule`'s counts, with `applies_when` and population exclusions |
| `::test_sensitive_columns_are_masked` | A sensitive column is masked in `values` |
| `tests/test_rule_gate_pg.py::test_learned_approval_is_refused_without_a_passed_review` | `POST /learned-rules/{id}/approve` answers 409 with a review; no `rule_versions` row is written |
| `::test_learned_approval_succeeds_after_a_passed_review` | After 30 correct verdicts and close, approval writes the active rule and binds the rule id |
| `::test_failed_review_blocks_and_top_up_can_rescue` | 27 of 30 fails; a top-up of 30 correct passes |
| `::test_promotion_apply_skips_rules_that_need_review` | `needs_review` lists them and no `rules` row is flipped for them |
| `::test_authored_closer_must_not_be_the_maker` | 409 for the same user; another user closes |
| `::test_edited_rule_needs_a_new_review` | A passed review does not cover a changed body |
| `::test_zero_hit_rule_is_provisional_and_suppressed` | The rule is active, a whole-rule suppression exists, the score ignores it |
| `::test_provisional_rule_is_reassessed_when_it_flags_enough` | The daily task opens a sample; a pass deletes the suppression; a fail switches the rule off |
| `::test_backstop_holds_back_a_rule_with_no_review` | An active `LR-` row inserted directly is not run under `enforce`, appears in `gate_blocked`, and is run under `off` |
| `::test_grandfather_keeps_existing_rules_running` | Rules active before the migration run, with status `grandfathered` |
| `::test_advise_mode_blocks_nothing` | Approval succeeds and a review exists |
| `::test_revoke_requires_a_new_review` | After `revoke`, `require` raises again |
| `::test_erasure_nulls_sample_rows` | Keys and values are NULL after a subject erasure |
| `tests/test_rule_promotion_additive.py::test_existing_functions_unchanged` | The source of `classify`, `enable`, `revert`, `drift` and `BUCKETS` in the merged file equals `origin/main`'s, compared by `inspect.getsource`; only names in the gate block are new |
| `tests/test_rule_intent.py::test_paraphrase_per_check_class` | One golden sentence per templated class; an untemplated class gives `complete = false` |
| `::test_paraphrase_renders_applies_when_and_population` | Scope and exclusions appear in words |
| `::test_build_tests_kinds_and_counts` | Fail, pass and out-of-scope records, each truly in that state when the rule is run on it |
| `::test_derived_fail_only_when_no_real_fail_and_only_two_classes` | A mutated record fails the rule; an unsupported class gets none |
| `::test_prompt_never_contains_a_test_record` | `build_prompt` output is byte-equal with and without an existing intent check, and holds no test key or value |
| `tests/test_rule_intent_pg.py::test_mismatch_blocks_approval` | One "should pass" answer on a failing record sets `mismatch`; approve answers 409 |
| `::test_approval_opens_gate_and_seeds_confirmed_fail_tests` | The gate sample holds the confirmed real fail tests as correct verdicts; derived tests are not copied |
| `::test_publish_needs_intent_then_gate` | 409 `intent_check_required`, then 409 `sample_review_required`, then success |
| `::test_incomplete_paraphrase_needs_read_rule_text` | Approval without the flag answers 422 |
| `::test_replay_blocks_a_version_that_breaks_a_test` | A new version that flips a test outcome cannot move to `in_review`; a stale test is reported, not failed |

### Lane B (feature 14)

| Test | Asserts |
|---|---|
| `tests/test_attr_sources.py::test_every_cited_field_is_in_the_dictionary` | Every table and field in `sap/attr_sources.yaml` and `sap/attr_targets.yaml`, and every classification field the service reads, resolves in the dictionary |
| `tests/test_attr_parse.py::test_allowed_value_with_span` | The span's text normalises to the returned value; offsets are exact |
| `::test_number_unit_and_decimal_comma` | `12,5 mm` and `12.5mm` give 12.5 with the right span; a converted unit gives the target unit |
| `::test_unknown_unit_goes_to_review` | Outcome `unit_unknown`, raw span kept |
| `::test_value_outside_cawn_is_rejected_unless_additional_values` | Follows `CABN.ATSON` |
| `::test_two_values_for_a_single_value_characteristic_are_ambiguous` | Both in review |
| `tests/test_attr_lexicon_pg.py::test_mined_entry_needs_support_and_agreement` | 20 objects at 95% makes an entry; 19, or 90%, does not |
| `tests/test_aletheia_extract.py::test_public_address_is_refused` | A host resolving to a public address gives `allowed = False` and no request is made |
| `::test_allowlisted_and_private_hosts_pass`, `::test_url_with_credentials_is_refused` | |
| `::test_cloud_tenant_provider_is_never_used` | With the tenant's assistant set to a cloud provider, `target()` still returns the on-premises endpoint or None, and `get_llm` is not called |
| `::test_model_span_that_does_not_parse_is_dropped` | A span whose text is not a valid value produces no extraction and counts `model_rejected` |
| `::test_model_cannot_supply_a_value` | Extra keys in the model's JSON, including a `value`, are ignored |
| `::test_audit_row_holds_no_text` | The `llm_audit_log` row has counts and a digest only |
| `::test_sensitive_source_is_not_sent` | |
| `tests/test_attr_extraction_pg.py::test_distinct_texts_are_parsed_once` | 400 objects with one text call the parser once |
| `::test_gap_is_filled_and_conflict_is_reported` | An empty expected characteristic gets a proposal; a stored value that differs gives `conflict` |
| `::test_expected_characteristics_come_from_class_usage` | The 5% and 20-object rule |
| `::test_low_confidence_goes_to_review_and_high_to_proposed` | Around `MERIDIAN_ATTR_AUTO_CONFIDENCE` |
| `::test_accept_creates_a_draft_batch_item_and_never_writes_sap` | A remediation item with source `attribute_extraction`; no connector write |
| `::test_bulk_accept_needs_the_gate` | 409 with a review of source `extractor` |
| `::test_observed_confidence_replaces_the_prior_after_20_decisions` | |
| `::test_run_without_classification_tables_is_409` | With the tables named |
| `::test_erasure_nulls_keys_and_text` | |

### Lane C (features 20 and 21)

| Test | Asserts |
|---|---|
| `tests/test_delta_columnar_pg.py::test_matches_the_hash_delta_on_a_small_table` | For a table under the limit, the columnar delta's keys and ops equal Wave 1's delta set |
| `::test_object_is_sealed_in_the_manifest_with_the_wave_1_schema` | |
| `::test_table_above_the_ceiling_is_reported_not_compared` | |
| `tests/test_record_contracts.py::test_field_clauses_compile_to_existing_check_classes` | `mandatory`, `allowed_values`, `format` |
| `::test_cross_record_and_cross_table_rules_are_refused` | With the sentence of section 7.2 |
| `tests/test_record_contracts_pg.py::test_only_changed_records_are_judged` | An unchanged record that would fail is not a violation; a changed one is |
| `::test_violation_names_who_changed_it` | `changed_by`, `changed_tcode`, `changed_at` from the change documents |
| `::test_violation_resolves_when_a_later_delta_fixes_it` | |
| `::test_deleted_record_breaks_no_delete` | |
| `::test_tolerance_decides_the_breach_and_enforcement_blocks_the_baseline` | A `contract_breaches` row with metric `records:<clause>`; pinning is refused for an enforced contract |
| `::test_schema_change_and_stream_limits` | A new column breaks `frozen`; a delta over `max_changed_pct` breaks the stream term |
| `::test_table_without_delta_is_listed_never_passed` | |
| `::test_storage_cap_keeps_exact_counts` | |
| `::test_alert_holds_counts_only` | The notification and webhook carry no value, key or user name |
| `::test_rerun_is_idempotent` | |
| `tests/checks/test_layers.py::test_country_overrides_region_overrides_global` | A record's layer entry is the most specific one |
| `::test_merged_result_keeps_the_rule_id_and_exact_counts` | Totals equal the sum of the variants; keys and digests stay parallel |
| `::test_disabled_layer_leaves_the_population` | Counted in `layer_excluded` |
| `::test_rule_without_org_field_refuses_layer_entries` | |
| `::test_unresolved_layer_is_reported_not_applied` | |
| `::test_flag_off_means_no_layers` | |
| `tests/test_rule_layers_replay_pg.py::test_replay_applies_the_run_s_layers` | A replay `as_run` after a layer change still matches the original |
| `tests/test_rule_pack.py::test_canonical_bytes_and_signature_round_trip` | Sign then verify; one changed byte fails |
| `::test_guard_strips_value_lists_on_sensitive_and_key_fields` | Listed under `stripped`; a rule that is only its list is `excluded` |
| `::test_pack_holds_no_record_key_sample_or_evidence` | A recursive scan of the exported document for the fixture tenant's keys and sample values finds none |
| `::test_unknown_key_is_rejected_on_import` | 422 |
| `tests/test_rule_pack_pg.py::test_untrusted_or_unsigned_pack_can_be_dry_run_not_applied` | 403 on apply; allowed and audited as unverified when the setting is on |
| `::test_vendor_signed_pack_verifies_with_licence_keys` | |
| `::test_import_is_additive_and_reports_kept` | Nothing the pack leaves out is deleted |
| `::test_authored_rules_arrive_as_gate_candidates_not_active` | No active rule; reviews with source `pack` |
| `::test_toggles_and_severity_entries_apply_at_once` | |
| `::test_local_change_after_import_is_a_conflict_on_upgrade` | Default keeps local; the override list says "changed here since import" |
| `::test_unknown_shipped_rule_is_reported_and_skipped` | |
| `::test_private_key_is_encrypted_and_never_returned` | |

### Lane D (frontend)

| Test | Asserts |
|---|---|
| `frontend/ui/screens/rules/GateReview.test.tsx` | Sampling, empty, error and filled states; the three result sentences; top-up offered only after a fail |
| `frontend/ui/screens/rules/IntentCheck.test.tsx` | Both columns; a "No" shows the mismatch state; the incomplete-reading confirmation |
| `frontend/ui/screens/object-tabs/AttributeReview.test.tsx` | The span is marked at the given offsets; correct asks for value and unit; the not-available state names the tables |
| `frontend/ui/screens/people/ContractRecords.test.tsx` | States; "Changed by" line and its fallback; "Not checked" line; waive asks for a reason |
| `frontend/ui/screens/admin/access/RulePackPanel.test.tsx` | Each signature sentence; apply disabled for a tampered file; the conflict choice; the left-out value lists line |
| `RulesViews.test.tsx`, `LearnedReview.test.tsx`, `Promotion.test.tsx`, `RuleTabs.test.tsx`, `ContractTerms.test.tsx`, `Material360.test.tsx`, `Fixes.test.tsx`, `Extract.test.tsx` (extended) | The new columns, cards and lines, and that they hide when the endpoint answers 404 |
| Existing gates | `npm run lint:tokens`, `node scripts/i18n-extract.mjs` (0 untranslated, 0 missing, 0 gaps), the middle dot test, `lib/v2/help.test.ts`, `fixtures.test.ts` |

### Scale step

The tests of section 13.2, plus `tests/perf/test_make_tenant.py::test_two_runs_are_identical` (the generator is deterministic) and `::test_duckdb_slot_configuration_is_refused_when_it_cannot_fit`.

---

## 15. Performance budget for ordinary tenants

The large tenant budgets are in section 13.2. For today's 8 GiB worker:

| Item | Budget |
|---|---|
| Existing 400k check (`tests/checks/test_perf_400k.py`) | Unchanged at 60 s with the gate backstop on and layers off. The file is not edited. |
| Gate backstop in `load_overrides` | One indexed query, at most 20 ms at 20,000 reviews |
| Gate sample draw, 400,000-row table | 10 s |
| Intent tests | 10 s |
| Record contracts, 4,000 changed rows, 20 clauses | 10 s |
| Attribute extraction stages 1 and 2, 100,000 materials | 60 s |
| Layered rule | At most 1.3 times the unlayered rule |
| Pack export, import dry run | 3 s each at 2,000 entries |

---

## 16. Back-fill and rollback

### 16.1 Back-fill

- **Gate.** Existing active induced rules are grandfathered (section 4.7). No rule stops running at upgrade.
- **Intent.** Drafts that exist at upgrade need an intent check before publishing. Published rules have no tests until a steward builds them from the rule page.
- **Record contracts.** Existing contracts have no `record_contract` and behave as before.
- **Layers.** None exist. The global layer is the tenant's present state.

### 16.2 Rollback

| Level | Action | Effect |
|---|---|---|
| Gate | `MERIDIAN_RULE_GATE=advise` or `off` | Activation is not blocked and the backstop is off. Reviews and provisional suppressions stay; `off` also stops the daily renewal, so suppressions lapse at their expiry. To lift them at once: delete `rule_suppressions` rows whose reason starts with `On trial:`. |
| Intent | `MERIDIAN_RULE_INTENT=false` | Publishing asks for the gate only. |
| Attributes | `MERIDIAN_ATTR_EXTRACT=false`; `MERIDIAN_ATTR_MODEL=off` keeps the parser and stops every model call | Draft batches already made stay and can be discarded as any batch. |
| Record contracts | `MERIDIAN_RECORD_CONTRACTS=false` | No evaluation. Open violations stay visible; `contract_breaches` rows with metric `records:%` keep blocking an enforced baseline until deleted or the contract's `record_contract` is cleared. |
| Columnar delta | `MERIDIAN_DELTA_COLUMNAR=false` | Large tables are again not compared, and are reported as such. |
| Layers | `MERIDIAN_RULE_LAYERS=false` | Only the global layer is applied from the next run. Findings of earlier runs keep their layer details. |
| Packs | Nothing to turn off; an import is undone by importing the pack exported before it, or item by item. Take an export before every import; the import screen offers it. | |
| Schema | `alembic downgrade` to the Wave 4 head | Drops 230 to 226 in reverse (and the remediation source value, `contracts.record_contract` and `extraction_changes.method`). `contracts.record_contract` is dropped. Objects under `attrs/` and pack files are left for the tenant storage sweep. |

A rule that a failed review switched off stays off after a rollback; it is switched on again by its normal path.

---

## 17. Build lanes

One short serial step, four parallel lanes in separate worktrees, then one serial scale step. File ownership is disjoint. A lane that needs a change in a file it does not own stops and reports it.

### 17.1 Step 0: spine (one agent, merges first)

Owns:

- `api/config.py`, `.env.example` (section 3), `pytest.ini` (marker `perf_scale`)
- `db/migrations/versions/226_rule_gate.py`, `227_rule_intent.py`, `228_attr_extraction.py`, `229_record_contracts.py`, `230_rule_layers_packs.py` (renumbered from 240 to 244 to follow the Wave 4 head 225; each revises the one before). Built by the spine.
- `db/schema.py` (models for the new tables and `contracts.record_contract`)
- `api/main.py` (register `rule_gate`, `attributes`, `rule_packs` routers), `workers/celery_app.py`, `workers/scheduler.py` (task imports and the one beat entry)
- Interface stubs with the exact signatures of this document, bodies raising `NotImplementedError`, routers empty, tasks returning `{"status": "disabled"}`: `api/services/rule_gate.py`, `api/services/rule_tests.py`, `api/services/attr_extraction.py`, `api/services/aletheia_extract.py`, `api/services/record_contracts.py`, `api/services/rule_pack.py`, `checks/layers.py`, `api/routes/rule_gate.py`, `api/routes/attributes.py`, `api/routes/rule_packs.py`, `workers/tasks/rule_gate.py`, `workers/tasks/attributes.py`, `workers/tasks/record_contracts.py`
- `api/services/subject_requests.py`, `api/routes/retention.py`, `api/services/purge.py` (the erasure calls and storage prefixes of section 12)
- `tests/test_migration_226_230_pg.py`
- `CLAUDE.md` (migration head and counts)

After the spine merges, the stub files belong to the lanes below.

### 17.2 Lanes

**Lane A: rules (features 5 and 6)**

- `api/services/rule_gate.py`, `api/services/rule_tests.py`
- `api/services/learned_rule_review.py`, `api/services/rule_authoring.py`
- `api/services/rule_promotion.py` (the appended block only; see section 4.6)
- `api/routes/rule_gate.py`, `api/routes/learned_rules.py`, `api/routes/rule_promotion.py`, `api/routes/rule_authoring.py`, `api/routes/rules.py` (the transition handler only)
- `checks/runner.py` (`failing_sample` only), `checks/overrides.py` (the backstop only)
- `workers/tasks/rule_gate.py`
- Tests listed under Lane A

Before it starts, lane A rebases `api/services/rule_promotion.py` onto whatever the other session has merged to `main`, and adds its block at the end of that version.

**Lane B: attributes from text (feature 14)**

- `api/services/attr_extraction.py`, `api/services/aletheia_extract.py`
- `api/routes/attributes.py`, `workers/tasks/attributes.py`
- `sap/attr_sources.yaml`, `sap/attr_targets.yaml`, `sap/attr_units.yaml` (new)
- `sap/extraction_registry.py` (the `material_master` targets of sections 6.1 and 6.2 only)
- Tests listed under Lane B

Calls lane A through `rule_gate.require` only.

**Lane C: contracts, layers and packs (features 20 and 21)**

- `api/services/record_contracts.py`, `api/services/contract_compliance.py`, `api/services/contract_enforcement.py`, `api/services/drift_alerts.py`
- `api/services/delta_extraction.py` (`diff_columnar`), `workers/tasks/run_extraction.py` (the call to it and the one `send_task` line)
- `api/routes/contracts.py`, `api/routes/contract_breaches.py`, `workers/tasks/record_contracts.py`
- `api/services/rule_pack.py`, `api/services/policy_packs.py`, `api/services/config_bundle.py`
- `api/routes/rule_packs.py`
- `checks/layers.py`
- Tests listed under Lane C

Lane C needs two small changes in lane A's files, which it does not make itself: the layers block in `checks/overrides.py` (`load_overrides` and `apply`) and the `_layers` branch in `checks/runner.run_rule`. Lane C writes them as a patch file `docs/phase2/w5-lane-c-engine.patch` against the spine; lane A applies it after its own changes to those two files, in the merge step. `rule_pack.import_pack` calls `rule_gate.open_review`, and the validate endpoint calls `rule_authoring.paraphrase`, through the spine's signatures.

**Lane D: frontend**

- Everything under `frontend/` named in section 11
- `docs/journeys/find-fix-approve-send.md`, `docs/journeys/monthly-governance.md`, `docs/journeys/migration-wave.md`

Builds on fixtures against the response shapes of section 9.

### 17.3 Step 5: scale (one agent, after A, B and C merge)

Owns `scripts/perf/**`, `tests/perf/**`, `.github/workflows/perf-scale.yml`, and the `slot` argument in `api/services/columnar.py`. It may change default values of settings and the Parquet `row_group_size` of the extraction writer. Any other defect it finds goes back to the owning lane as a failing test.

### 17.4 Merge order

1. Spine
2. Lane A (with lane C's engine patch applied to `checks/overrides.py` and `checks/runner.py` once lane C has produced it; if lane C is not ready, A merges without it and the patch merges with C)
3. Lane B
4. Lane C
5. Lane D
6. Scale step, S and M profiles green before the release; L run and recorded

A, B and C do not depend on each other's implementations, only on the spine's stubs; B and C can merge in either order. No lane other than the spine adds a migration. A schema change found later is added as the next number after 230.

After the last merge, on the first customer box: leave `MERIDIAN_RULE_GATE=enforce` (nothing running is affected, because existing rules are grandfathered), keep `MERIDIAN_RULE_LAYERS=false` and `MERIDIAN_ATTR_EXTRACT=false` until their screens have been walked with the customer, and read two delta extractions' record contract runs before turning `enforce` on for any contract.

---

## 18. Open decisions, and the choice made

| # | Question | Choices | Choice made in this specification |
|---|---|---|---|
| 1 | May a rule be activated without a sample review by a named person with a reason (a waiver)? | (a) No waiver. (b) Waiver with `approve`, a reason and an audit row. | (a). The requirement is that no rule activates without an estimate. `MERIDIAN_RULE_GATE=advise` is the deployment-wide escape and is visible in settings. |
| 2 | A rule that fails no record today | (a) Refuse it. (b) Pass it. (c) Run it on trial, out of the score, and review it when it flags enough. | (c). Refusing blocks every preventive rule; passing gives an estimate nobody made. |
| 3 | Pass test | (a) Point precision at or above 0.90. (b) Wilson 95% lower bound at or above 0.80 on 30 records. (c) A larger sample of 60. | (b), with (a) for a census. 30 records is about ten minutes of a steward's time and cannot pass on luck: two wrong of 30 fails. |
| 4 | How the sample is drawn | (a) Uniform over all failing records. (b) Stratified by company code or plant. | (a), with coverage of company codes shown to the reviewer. Stratifying changes what the estimate means and needs weights; it can be added behind the same function. |
| 5 | SAP long texts | (a) Ship without them: description, free-text fields and uploaded text. (b) Add the text tables to the dictionary from a real system's DDIC and read them through the text-read function module. | (a) now. (b) needs a DDIC export from a customer system, since no field may be invented, and the function module's interface is not in the repository. It is one new source kind in `sap/attr_sources.yaml` when the dictionary has the tables. |
| 6 | Where accepted characteristic values go | (a) Remediation items and the existing load path. (b) Their own approval and a classification load file. | (a) if lane B confirms the item and load model can carry a characteristic key, otherwise (b). Field targets always use (a). |
| 7 | Which on-premises model reads text | (a) The bundled Ollama. (b) The Aletheia sidecar. (c) None. | (c) by default, (a) when switched on. (b) waits for a published extraction contract from the licensor; the client has the branch ready and answers `not_configured`. |
| 8 | What the model may return | (a) Values. (b) Spans only, values read deterministically. | (b). It keeps every value traceable to text and removes invented values by construction, at the cost of missing values that need inference. |
| 9 | Record contract scope | (a) Single-table, per-record rules on changed rows. (b) Also uniqueness, group and cross-table rules. | (a). (b) needs unchanged records and joins, which is a full run; those rules stay score-level terms. |
| 10 | Does a contract judge records that have not changed since activation? | (a) No, changes only, with an optional one-off back-fill. (b) Always back-fill at activation. | (a). |
| 11 | How a layer override reaches the engine | (a) Scoped variants merged into one result under one rule id. (b) Separate rule ids per layer. | (a). (b) would split findings, issues and ledger decisions for the same rule. Behind `MERIDIAN_RULE_LAYERS`, default off. |
| 12 | Check engine at tens of millions of rows | (a) Measure only in this wave. (b) Build evaluation in organisational partitions now. | (a). The engine stays as Wave 1 left it; the L profile decides whether (b) becomes the first item of the next phase. |
| 13 | Organisational fields that define a layer | (a) `BUKRS`, `WERKS`, `LAND1`. (b) Also sales and purchasing organisations. | (a). The others need mapping tables that lane C would have to verify in the dictionary first. |
| 14 | Are imported authored rules trusted? | (a) Active on import. (b) Gate candidates in the importing tenant. (c) Active when the pack is vendor-signed. | (b) for all signers. A rule proven on one tenant's data is not proven on another's. |
| 15 | Who signs a pack | (a) The exporting tenant's own key, trusted by the importer out of band. (b) Only Meridian. (c) Both. | (c). (a) lets a group move packs between its own deployments with no vendor step; vendor packs verify with the licence keys already in the image. |
| 16 | Value lists in exported rules | (a) Export all. (b) Strip lists on sensitive and key fields, flag the rule. | (b). A list of vendor numbers is data. Lists of configuration codes are exported. |
| 17 | Pack upgrades | (a) Two-way diff with a "changed here since import" flag, per-item choice. (b) Three-way merge. | (a). |
| 18 | Default of the gate at upgrade | (a) `enforce`. (b) `advise` first. | (a), because existing rules are grandfathered and a blocked activation loses nothing. |
| 19 | Large-table delta digest | (a) `md5` in DuckDB, marked as a different method. (b) Reproduce the 16-hex Python hash in DuckDB. | (a). The delta set only needs to say that a row changed. |
| 20 | Dedicated worker for DuckDB tasks | (a) Slots by advisory lock on the existing worker. (b) A second worker service and queue. | (a). (b) is the upgrade when two large jobs must overlap. |

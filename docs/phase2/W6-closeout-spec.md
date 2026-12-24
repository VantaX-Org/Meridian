# Meridian Phase 2, Wave 6: close-out

Author: NXT Meridian
Status: specification, written before the build and corrected after it where the build found the facts to differ (section 14)
Base: `main` at `ad66ba58a` (v0.0.840, migrations up to 230)
Migrations: 231 and 232, chaining from `230`

Waves 1 to 5 each left a short list of things for "a later wave". This wave builds them, closes the gaps the Wave 5
release note admitted, corrects one piece of specification text and removes one unreliable test. Nothing here is a new
feature area. Each section names the earlier section that deferred the work.

Rules that hold for every section:

- Nothing connects to SAP that did not before, except the one read in section 3, which is off until an administrator
  turns it on.
- No SAP table or field is named here unless it is in `sap/dictionaries/ecc6/tables/`. Where a field was considered and
  left out, the section says so and why.
- Every number comes from a Python function over stored data. No model is involved anywhere in this wave.
- Every table carries `tenant_id` and a row-level security policy, as all others do.

---

## 1. What is built

| # | Item | Deferred by | Flag | Default |
|---|---|---|---|---|
| 2 | Rebuild a stored report, byte for byte | W1 section 9.1, decision 15 | `MERIDIAN_REPORT_REBUILD` | on |
| 3 | Field detail in the source edit guard | W1 decision 13 | `MERIDIAN_SOURCE_GUARD_FIELDS` | off |
| 4 | Agreed key mappings applied in comparison and migration | W2 section 8, decision 16 | `MERIDIAN_KEY_MAPPING_APPLY` | on |
| 5 | Scoring of colliding numbers by the match engine | W2 decision 13 | `MERIDIAN_KEY_FUZZY` | on |
| 6 | Rule layers by more organisational fields | W5 section 8.1 | `MERIDIAN_RULE_LAYERS` (existing) | off |
| 7 | Attributes from text: erasure, bulk accept, language and class type | W5 release note | none | |
| 8 | Missing tests | W5 integration | none | |
| 9 | Specification text corrected | W2 | none | |
| 10 | Unreliable acceptance test 5 | PR 984 | none | |

Settings added to `api/config.py` and `.env.example`:

| Variable | Type | Default | Meaning |
|---|---|---|---|
| `MERIDIAN_REPORT_REBUILD` | bool | true | Off: the rebuild routes answer 404 |
| `MERIDIAN_SOURCE_GUARD_FIELDS` | bool | false | On: a delta extraction also reads `CDPOS` for the changed objects |
| `MERIDIAN_SOURCE_GUARD_CDPOS_MAX_ROWS` | int | 200000 | Stop reading `CDPOS` at this many rows per extraction and say so |
| `MERIDIAN_KEY_MAPPING_APPLY` | bool | true | Off: comparison and migration behave as in Wave 2 |
| `MERIDIAN_KEY_MAPPING_MAX_ROWS` | int | 2000000 | A mapping with more changed keys than this is not applied, and that is reported |
| `MERIDIAN_KEY_FUZZY` | bool | true | Off: colliding numbers are classed as in Wave 2 |
| `MERIDIAN_KEY_FUZZY_MAX_PAIRS` | int | 20000 | Pairs scored per source system and object in one forecast run |

---

## 2. Rebuild a stored report, byte for byte

### 2.1 What "rebuild" means

Wave 1 proved that a past run can be replayed: the same sealed snapshot and the same rules give the same findings,
compared by digest. It did not rebuild the PDF or workbook a person downloaded, because those files changed with the
clock. This section makes the files reproducible and adds the check.

The chain a rebuild proves, link by link:

1. The sealed snapshot and the rules of the run still give the same findings. This is the Wave 1 replay
   (`replay_runs.matches_original`).
2. The findings stored for the run are those findings. The rebuild computes the canonical findings digest of the
   stored rows (`replay.canonical_findings`) and compares it with the replay's `findings_sha256`.
3. The inputs of the report are what they were. Every render records a digest of its inputs; the rebuild computes it
   again.
4. The same inputs give the same file. The render is deterministic (2.2), so the rebuilt file has the same sha256 as
   the stored one.

A report draws on more than findings (the run summary, scoring settings, the tenant's name, the system's name,
cleaning progress). Those are not in the replay artefact, so the rebuild reads them from the database as the first
render did, and link 3 says whether any of them changed since. When one did, the rebuild says which and does not
claim a match. It never reports a match it has not computed.

### 2.2 The deterministic render

New module `api/services/report_render.py`. A render is deterministic when these five things hold; the module
provides each and a test holds each.

1. **One clock.** `render_clock()` returns the render time: UTC, whole seconds. It is taken once before a builder
   runs and is the only time a report builder may read. `pinned(at)` is a context manager that fixes it. Builders in
   `pdf_reports.py`, `workbook_report.py`, `cleaning_workbook.py` and `branded_xlsx.py` call `render_clock()` where
   they called `datetime.now`. A test fails if any of those modules reads the wall clock another way.
2. **No file metadata that moves.** PDF: no creation date, no modification date and no random identifier are written
   (WeasyPrint writes none unless the template asks; the templates do not, and a test renders the same HTML twice,
   two seconds apart, and compares bytes). Workbook: the core properties `created` and `modified` are the render
   clock, and `normalise_xlsx(data, at)` rewrites the archive so every member carries the render clock as its
   timestamp, in the order written, with one compression level.
3. **Stable order.** Every list a builder renders is sorted by a total order. Where a loader ordered by a column that
   is not unique, the record key or id is added as the last sort key. Dictionaries are rendered in sorted key order
   wherever their order reaches the file.
4. **Recorded inputs.** `inputs_digest(name, context)` gives `{"template": name, "keys": {key: sha256}, "sha256":
   overall}`: one digest per top-level key of the render context (canonical JSON: sorted keys, no white space,
   `default=str`), and one over all of them. The render clock is part of the context and so of the digest.
5. **Recorded renderer.** `renderer()` gives one string: the application version, the WeasyPrint and openpyxl
   versions, and a sha256 over the files in `templates/`. A file rendered by a different renderer is not expected to
   match, and the result says so.

`pdf_reports.render` and `branded_xlsx.build_workbook` report their inputs to a per-render record
(`report_render.recording()`), which the two places that store report files read: the download route class in
`api/routes/reports.py` and `report_history.generate_report` for schedules. `store_report_file` gains the arguments
`render_at`, `render_inputs` and `renderer` and stores them.

### 2.3 Tables (migration 231)

`report_files` gains: `render_at timestamptz NULL`, `render_inputs jsonb NULL`, `renderer text NULL`. All are NULL for
files stored before this wave; such a file cannot be rebuilt and the route says so. `render_inputs` also holds `args` (the
builder and the arguments it was called with, because a report's kind alone does not say which earlier run a
comparison used or which material a record sheet is for) and `bundle` (true when one download held several reports).

New table **`report_rebuilds`**, append only:

| Column | Type | Notes |
|---|---|---|
| `id` | uuid pk | |
| `tenant_id` | uuid NOT NULL | RLS |
| `file_id` | uuid NOT NULL | `REFERENCES report_files(id) ON DELETE CASCADE` |
| `replay_id` | uuid NULL | The replay used for links 1 and 2. No foreign key |
| `status` | text NOT NULL | `CHECK IN ('match','mismatch','inputs_changed','failed')` |
| `original_sha256` | text NOT NULL | Of the stored file |
| `sha256` | text NULL | Of the rebuilt file; NULL when it was not rendered |
| `inputs_changed` | text[] NOT NULL DEFAULT '{}' | Top-level input keys whose digest differs |
| `findings_match` | boolean NULL | Link 2; NULL when there is no replay |
| `guarantee` | jsonb NOT NULL DEFAULT '{}' | `{"byte_exact": bool, "reasons": [...]}` |
| `error` | text NULL | |
| `duration_s` | double precision NULL | |
| `requested_by` | uuid NULL | |
| `requested_by_label` | text NULL | |
| `created_at` | timestamptz NOT NULL DEFAULT now() | |

Index `(tenant_id, file_id, created_at DESC)`. The rebuilt bytes are not kept: on a match they are the stored file,
and on a mismatch the digests and the changed input keys are the finding.

### 2.4 The rebuild (`report_render.rebuild(session, tenant_id, file_id, *, replay_id=None, actor=None) -> dict`)

1. Load the file row. Refuse with `not_rebuildable` and a reason when: it has no `version_id` (`no_run`); it has no
   `render_at` (`stored_before_wave_6`); its kind is not in `REBUILDABLE` (`kind`); its `source` is not a render
   (`certificate` and other signed files are verified by their signature, not rebuilt); it bundles several reports
   (`bundle`, the cleaning zip).
   `REBUILDABLE` = `board`, `workbook`, `executive`, `analysis`, `extraction`, `cleaning`, `trend`, `owners`,
   `object`, `cleaning_workbook`, `compare`, `record`. The `analysis` kind is rebuilt by rendering, never by reading
   the stored PDF back. An analysis download that hands out the PDF the worker stored at the end of the run was
   not rendered in the request, records no inputs, and is refused as `stored_before_wave_6`.
2. Replay: the given `replay_id`, else the newest `done` replay of the version with `rules = 'as_run'`. A given replay
   that is of another version (`not_a_replay_of_this_run`), not done or not `as_run`
   (`not_a_finished_replay_with_the_rules_as_run`) is refused (409). With a replay, `findings_match` is computed
   (link 2). Without one the rebuild still runs, `findings_match` is NULL and the reason `no_replay` is listed.
3. Inside `pinned(file.render_at)`, build the report again with the stored `kind`, `version_id` and `params`, without
   storing it. Compare the new input digests with `render_inputs`.
   - Inputs differ: `status = 'inputs_changed'`, `inputs_changed` lists the keys, `sha256` is the new file's.
   - Inputs equal and file digest equal: `status = 'match'`.
   - Inputs equal and file digest differs: `status = 'mismatch'`. With the same renderer this is a defect and is
     logged as an error.
4. `guarantee.byte_exact` is true only when the status is `match`, the renderer string equals the stored one, the
   replay has `matches_original` true and `guarantee.byte_exact` true, and `findings_match` is true. Otherwise each
   failing condition is listed: `renderer_changed`, `no_replay`, `replay_differs`, `replay_not_exact`,
   `findings_differ`, `inputs_changed`, `file_differs`.
5. One `report_rebuilds` row, one audit row `report.rebuilt` with the status. The stored file is never changed.

A subject erased since the first render changes the inputs; the rebuild then reports `inputs_changed`, which is the
truth, and the erased values are not brought back.

### 2.5 Routes (in `api/routes/report_library.py`, prefix `/api/v1/reports`)

| Route | Permission | Body | Returns |
|---|---|---|---|
| `POST /history/{file_id}/rebuild` | `export` (the router's) and `view_audit` | `{replay_id?: uuid}` | 200 `RebuildOut`; 404 unknown file or flag off; 409 `{detail: "not_rebuildable", reason}`; 409 `{detail: "replay_not_usable", reason}` |
| `GET /history/{file_id}/rebuilds` | `export` | | `{items: RebuildOut[]}`, newest first, at most 20 |

`RebuildOut`: `id`, `file_id`, `replay_id`, `status`, `original_sha256`, `sha256`, `inputs_changed`, `findings_match`,
`guarantee {byte_exact, reasons}`, `error`, `duration_s`, `requested_by_label`, `created_at`.

`ReportFileOut` (the history list) gains `rebuildable: bool` and `sha256`.

The render runs in the request, as a download does, in a worker thread with its own tenant session (the replay
digest reader streams rows, which the request's async session cannot do, and the PDF render must not hold the event
loop). The 409 bodies are top level: `{"detail": ..., "reason": ...}`. `status` in `RebuildOut` is one of `match`,
`mismatch`, `inputs_changed`, `failed`. Auditors and administrators hold `view_audit`.

### 2.6 Screen

Reports, History: each row that is `rebuildable` has the action "Rebuild and check". It opens a sheet (`report-rebuild`)
that runs the rebuild and shows one sentence and the evidence:

- match: "This file was rebuilt from run {run} and is identical, byte for byte." with both digests.
- inputs_changed: "The data behind this report has changed since it was made: {keys}. The file was not expected to
  match."
- mismatch: "The rebuilt file differs although its inputs are the same. Tell your administrator."
- Under it, the reasons that stop the full guarantee, each in words, and "Replay this run" when there is no replay.

### 2.7 Tests

| Test | Proves |
|---|---|
| `tests/test_report_render.py::test_pdf_same_inputs_same_bytes` | One context rendered twice, two seconds apart, under one pinned clock: equal bytes; under two clocks: different |
| `::test_workbook_same_inputs_same_bytes` | The same for the workbook, including archive timestamps |
| `::test_builders_read_only_the_render_clock` | No `datetime.now`, `utcnow`, `time.time` or `date.today` in the four builder modules |
| `::test_inputs_digest_names_the_changed_key` | A change in one context key changes that key's digest and no other |
| `tests/test_report_rebuild_pg.py::test_past_report_rebuilds_byte_for_byte` | The Wave 1 exit test: a stored board pack and a stored workbook of a finished run each rebuild to `match` with the stored sha256 |
| `::test_changed_input_is_named_not_matched` | The tenant is renamed; the rebuild is `inputs_changed` and names the key |
| `::test_file_stored_before_wave_6_is_refused` | 409 `not_rebuildable` |
| `::test_replay_carries_into_the_guarantee` | With a matching replay `byte_exact` is true; without one the reason is `no_replay` |
| `::test_tenant_isolation` | Another tenant's file is 404 |

---

## 3. Field detail in the source edit guard

### 3.1 What changes

Today the guard says that a record with a standing decision was changed in SAP, by whom and through which
transaction (`CDHDR`). It cannot say which fields changed, so a steward cannot tell an edit of the judged field from
an edit of an unrelated one. This section adds the changed fields from `CDPOS`.

### 3.2 The read

Only when `MERIDIAN_SOURCE_GUARD_FIELDS` is true. In the delta extraction, after `CDHDR` is read for the mapped object
classes (`api/services/connectivity_manager.py`, where `delta.changedocs` is filled), `CDPOS` is read for the same
change documents:

- Fields, all in `sap/dictionaries/ecc6/tables/CDPOS.json`: `OBJECTCLAS`, `OBJECTID`, `CHANGENR`, `TABNAME`, `TABKEY`,
  `FNAME`, `CHNGIND`. `VALUE_OLD` and `VALUE_NEW` are never read: the guard needs field names, not values, and the
  values can be personal data.
- Selection: by `OBJECTCLAS` and `OBJECTID` in batches, which is the leading part of the table's key, so the read is
  indexed. Only the objects `CDHDR` returned are asked for.
- Cap: reading stops at `MERIDIAN_SOURCE_GUARD_CDPOS_MAX_ROWS`; the extraction records `cdpos_partial = true` in the
  run's `metadata.delta` and the guard reports field detail as partial. A read that ends exactly at the cap is
  reported as partial.
- A failure of this read never fails the extraction: it is logged, and the guard runs as before without field detail.
- The frame is sealed as a second side object of kind `changedocs`, table `CDPOS`, beside `CDHDR`.

The object classes are the three already mapped (`MATERIAL`, `DEBI`, `KRED`). None is added.

### 3.3 The guard (`api/services/source_guard.py`)

For each decision the guard flags, when a `CDPOS` object is sealed for the version:

1. The positions of the change documents after the decision's snapshot (the same time rule as today), for the
   decision's object.
2. Narrowed to the record where it can be: a position counts when its `TABNAME` is the decision's grain table and its
   `TABKEY` contains each key value of the decision, or when its `TABNAME` is another table of the same object class
   (reported, but never used for step 4).
3. `changed_fields` on the review = the distinct `TABNAME.FNAME`, sorted, at most 50. `FNAME = 'KEY'` (SAP's marker for
   a created or deleted row) is written as `TABNAME.(row created)` or `TABNAME.(row deleted)` from `CHNGIND` (`I`, `D`,
   `E`).
4. `judged_field_changed`: true when a changed field is one the rule reads (the rule's `field` and the fields named in
   its condition, which the ledger already holds per decision as `decision_ledger.field_set`, the set behind the input
   hash); false when positions exist and none is;
   NULL when there is no field detail.

The match, timing and who-and-when rules of Wave 1 are unchanged. A review that already exists is not rewritten.

### 3.4 Tables (migration 232)

- `decision_reviews` gains `judged_field_changed boolean NULL`. `changed_fields text[]` exists and is now also filled
  for `kind = 'source_edit'`.
- `source_guard_runs` gains `field_detail text NOT NULL DEFAULT 'none'` (`CHECK IN ('none','partial','full')`) and
  `flagged_judged integer NOT NULL DEFAULT 0` (reviews opened with `judged_field_changed` true).

### 3.5 Routes

No new route. `Review` (`GET /api/v1/decision-reviews`) gains `judged_field_changed: bool | null`. `GuardRun`
(`GET /api/v1/source-guard/runs`) gains `field_detail` and `flagged_judged`. `GET /decision-reviews` gains the filter
`judged=true|false`.

### 3.6 Screen

The source edit review card shows, under who and when: "Fields changed: {list}". When `judged_field_changed` is true:
"The field this decision judged was changed." When false: "The judged field was not changed." The guard run line
shows "field detail: full, partial or none".

### 3.7 Personal data

Field names are not personal data. No value is read. Erasure is unchanged.

### 3.8 Tests

`tests/test_source_guard_fields.py` (pure): key narrowing by `TABKEY`; `KEY` positions named as row created or
deleted; the 50 cap; judged field true, false and NULL. `tests/test_source_guard_fields_pg.py`: a delta with `CDHDR`
and `CDPOS` opens a review with the fields and the judged flag; without `CDPOS` the review is as in Wave 1; a partial
read is reported as partial; the run is idempotent. `tests/test_delta_cdpos.py`: the read asks only for the named
fields, only for objects `CDHDR` returned, stops at the cap, and is not made when the flag is off.

---

## 4. Agreed key mappings applied in comparison and migration

### 4.1 What changes

When a key forecast is agreed, its decided exceptions already travel to `transfer_value_mappings`. Its rules (keep,
shift by an offset, move into an external range) were only delivered as a file. From this wave the agreed mapping is
applied wherever a source key is translated: system comparison, the migration engine and reconciliation.

### 4.2 How

The agreed mapping is the file the forecast already writes at agreement: `mapping.<object>.parquet`, one row per
source key: the key (column named `TABLE.KEY`, padded), `source_system_id`, `target_key` and `basis`
(`override:<action>`, `same_object`, `rule:<strategy>` or `none`). An excluded record is `override:exclude` with no
target key; a renumbered one is `rule:renumber_internal` with no target key. It is built from the confirmed rules and confirmed overrides, and validated before
agreement. Applying the file, not the rules, means comparison and migration use exactly what was agreed and
validated, with no second implementation of the offset arithmetic.

New function in `api/services/key_forecast.py`:

```python
def agreed_key_maps(session, tenant_id: str, module: str, source_system_id: str | None,
                    target_system_id: str | None) -> tuple[dict[str, dict[str, str]], dict]
```

- Finds the newest scenario with `status = 'agreed'` whose target is `target_system_id` and whose sources include
  `source_system_id`, for the key objects of `module`.
- Reads the rows of the mapping file for that source system where the target key differs from the source key and the
  row is not excluded.
- Returns `{"KNA1.KUNNR": {source key: target key}}`, keyed `TABLE.FIELD` the way `load_value_maps` keys its result,
  and a report: `{"scenario_id", "agreed_at", "objects": {object: {"mapped": n, "applied": bool, "reason": null |
  "too_large" | "no_file", "awaiting_numbers": n}}}`.
- More changed keys than `MERIDIAN_KEY_MAPPING_MAX_ROWS`: the object is not applied and the reason is `too_large`.
- Returns `({}, {})` when the flag is off, either system id is missing, or no scenario is agreed.

`workers.tasks.run_migration.load_value_maps` merges this result under the confirmed rows of
`transfer_value_mappings` for the same field, so a decided exception still wins over a rule. Every caller of
`load_value_maps` (migration analysis, load simulation, reconciliation) therefore applies the mapping, and so does a
field whose check table is the key's table (`tf.check_ref`), which is how a partner or reference field follows its
header. The key field itself is translated too, in the migration engine and in the load file export, which it was
not before (a key has no check table of its own). Numeric keys are matched without their leading zeros. System
comparison (`workers/tasks/run_system_compare.py`) loads the same maps for its key fields and for the fields of the
module's other tables that refer to the key.

Not translated, by design: a reference field whose check table is not the key's table; the record keys Meridian
shows on findings, which stay the source keys; any module with no agreed scenario for the pair.

A renumbered group (`renumber_internal`) has no target key before SAP issues one. Those records are not mapped, are
counted, and are named in the report as `awaiting_numbers`.

A source record created after the agreement has no row in the file. It is not mapped. The count of such keys is
reported as `not_in_mapping`, and when it is above zero the comparison says "The agreed mapping is older than this
data. Run the forecast again."

### 4.3 What a person sees

- System comparison, per table: `key_mapped` (exists) now includes keys translated by the agreed mapping, and the
  comparison result carries `key_mapping` (the report above plus `not_in_mapping` and `awaiting_numbers`).
- Migration run detail carries the same `key_mapping` block.

No route is added. On a comparison the block is `key_mapping` (stored in the comparison summary): the report above
plus `not_in_mapping` and `message`. On a migration run it is `key_mapping: {module: block}`.

### 4.4 Tests

`tests/test_key_mapping_apply.py` (pure, with a local mapping file): an offset group's keys match after translation
and did not before; an override beats the rule; a kept group is untouched; a renumbered group is counted, not
mapped; over the row cap nothing is applied and the reason is given; flag off gives the Wave 2 result.
`tests/test_key_mapping_apply_pg.py`: agree a scenario, then `load_value_maps` returns the mapping under the
overrides; an unagreed scenario contributes nothing; another tenant's scenario contributes nothing.

---

## 5. Scoring of colliding numbers by the match engine

### 5.1 What changes

When the same number exists in source and target, Wave 2 decides "same object" from, in order: golden cluster, a
stored match score, a pair constraint, exact identity fields. A pair with none of these and unequal identity fields
was classed `different_object`. Many such pairs are the same customer with a different spelling. This section scores
them with the match engine that exists (`api/services/match_engine.py`), so there is still one matcher.

### 5.2 How

In `key_forecast`, after the four kinds of evidence and before a clashing key falls to `different_object`:

1. Candidates: clashing keys with evidence `none` (identity fields unequal or missing), per source system and object,
   in key order, at most `MERIDIAN_KEY_FUZZY_MAX_PAIRS`. Keys over the cap keep their Wave 2 class and are counted in
   `coverage.fuzzy_not_scored`.
2. Each pair (the source record, the target record with the same number) is scored under the tenant's active match
   rules for the object's domain by `merge_explain.explain_pair`, the function the match engine itself scores with,
   with the engine's own thresholds. `match_engine.score_candidate_pair` is not called per pair: it issues two
   queries for every pair and, for a rule of type `semantic`, can call a language model. The forecast loads the rules
   once, leaves semantic rules out, and so stays deterministic and model free. Nothing is written to `match_scores`.
   A domain with no usable rule, or whose rule fields are on neither sealed side, is not scored, and
   `coverage.fuzzy_unavailable` counts those keys. Only rule fields of the object's own table are read.
3. The engine's own thresholds decide: its auto-match action gives `same_object`; its auto-dismiss action gives
   `different_object`; anything between stays `different_object` and is marked `needs_decision`, so a person decides
   it as an override. When unsure, different: the Wave 2 rule stands.
4. Evidence value `fuzzy_score` is added to `EVIDENCE`; the collision row carries the score (0 to 1, four places).
   A collisions file written before this wave has no score column and lists with `score` null.

Only the fields the match rules name are read, from the sealed extractions both sides already hold. No value leaves
the worker.

### 5.3 Routes and screen

No new route. The collisions list already returns `evidence`; `fuzzy_score` is a new value and each item gains
`score: number | null`. The screen names it "Match score {score}". The run summary's coverage block shows the two new
counts.

### 5.4 Tests

`tests/test_key_fuzzy.py`: a pair above the auto-match threshold becomes `same_object` with evidence `fuzzy_score`;
below the dismiss threshold `different_object`; between, `needs_decision`; a pair with a golden cluster is never
scored; the cap is honoured and counted; no match rules gives `fuzzy_unavailable`; flag off gives the Wave 2 classes;
the same inputs give the same file.

---

## 6. Rule layers by more organisational fields

### 6.1 Fields added

A layer is a set of countries. A record belongs to a layer through an organisational field of the rule's own table.
Wave 5 knew three. This wave adds three, each with a path to a country that exists in SAP standard tables and in the
dictionary:

| Field | Path to the country | Dictionary |
|---|---|---|
| `BUKRS` (existing) | `T001.LAND1` | `T001` |
| `WERKS` (existing) | `T001W.LAND1` | `T001W` |
| `LAND1` (existing) | itself | |
| `BWKEY` valuation area | `T001K.BUKRS`, then `T001.LAND1` | `T001K` |
| `VKORG` sales organisation | `TVKO.BUKRS`, then `T001.LAND1` | `TVKO` |
| `EKORG` purchasing organisation | `T024E.BUKRS`, then `T001.LAND1` | `T024E` |

Order of preference when a table carries several: `BUKRS`, `WERKS`, `LAND1`, `BWKEY`, `VKORG`, `EKORG`. The first
three keep their order, so no rule that is layered today changes.

Where a table carries a plant as well, the plant decides: `EINE` has `WERKS`, so it is layered by plant, not by
purchasing organisation. Tables layered by `EKORG` are those where it is the first of the six, such as `LFM1`.

A purchasing organisation that serves several company codes has an empty `T024E.BUKRS`. It belongs to no country:
its records stay in the global layer and are counted in `details.layer_unassigned`. The same holds for any value not
found in its table. Nothing is assigned by guesswork.

### 6.2 Fields considered and left out

- `LGORT` storage location: unique only within a plant, and every table that carries it carries `WERKS`, which
  already decides the layer. Adding it would change nothing.
- `KOKRS` controlling area: `TKA02` assigns many company codes to one controlling area, and they can sit in different
  countries. There is no single country, so it is left out.
- `VSTEL` shipping point, `VTWEG` distribution channel, `SPART` division, `GSBER` business area: no path to one
  country was confirmed in the dictionary. Left out.

### 6.3 Changes

- `checks/layers.py`: `ORG_FIELDS` extended; `resolve_values` resolves the three new fields through their table and
  `T001`; `frame_tables` and `_config_rows` also take `T001K`, `TVKO` and `T024E` (configuration snapshot first, the
  run's extract second, as today). A layer whose table is missing is left out and named in `__layers_unresolved__`,
  as today, and for the new fields the entry also names the tables to read (`needs`).
- `T001K`, `TVKO` and `T024E` are not in the configuration sync (`sap/spro_tables.py`). They are read with a run
  whenever the run reads a table that carries `BWKEY`, `VKORG` or `EKORG` (`sap/extraction_plan.py`, organisational
  context), so they reach a layer through the run's own extract. No SAP read was added for them.
- The refusal text for a table with no organisational field lists the six fields.
- No table changes. No route changes. The resolved value lists sit in the overrides dict, so the replay bundle
  captures them as before.

### 6.4 Tests

`tests/checks/test_layers_org_fields.py`: a rule on `MVKE` is layered by `VKORG`; on `LFM1` by `EKORG`; on `MBEW` by
`BWKEY`; a table with `BUKRS` and `VKORG` still uses `BUKRS`; an `EKORG` with empty `T024E.BUKRS` is unassigned and
counted; a missing `TVKO` leaves the layer unresolved and named; the merged result equals the sum of its variants.

---

## 7. Attributes from text: three gaps

### 7.1 Erasure removes the stored artefact

`attr_extraction.erase_subject` cleared the rows but left the run's Parquet file
(`attrs/<tenant>/<run>/proposals.parquet`) with the subject's key and text. It now also rewrites every run artefact
of the tenant that holds one of the subject's keys, without those rows, replaces the object, and updates
`attr_extraction_runs.sha256` and the row count. A gate review that sampled the old file keeps its answers; its
`artefact_sha256` no longer matches, so a bulk accept on that run asks for a new sample. A file that cannot be
rewritten fails the erasure loudly; it is never reported as done. In the artefact a key is matched both as given and
as the `MATNR` or `OBJEK` value of a `FIELD=value` record key, which is the form an erasure request passes.

Test `tests/test_attr_erasure_artefact_pg.py`: after erasure the artefact holds no row with the key, other rows are
intact, the digest changed, and a second erasure is a no-op.

### 7.2 Bulk accept writes decision rows

A single accept marks the `attr_extractions` row accepted, with who and when, and links it to its remediation item;
approving the batch then writes the ledger row, and the calibration counts it. A bulk accept created the batch only.
It now writes the same rows: for each accepted value an `attr_extractions` row with `status = 'accepted'`,
`decided_by`, `decided_by_label`, `decided_at` and `item_id` (inserted when the value existed only in the artefact,
updated when a row was open), in one statement per 1,000 values. Other open proposals for the same object and target
become `superseded`, as in a single accept. The response gains `decided: n`. An inserted row has `outcome = 'review'`,
the value the table's check allows for a row a person decided.

Test `tests/test_attr_bulk_accept_pg.py`: after a bulk accept every accepted value has a decision row linked to its
item; approving the batch writes one ledger row per value; calibration counts them; a second bulk accept of the same
pair accepts nothing.

### 7.3 Language and class type per tenant

The material text extract read `MAKT` with a fixed language and the classification tables with class type `001`.
Both are now tenant settings (`tenant_settings`):

| Key | Default | Used by |
|---|---|---|
| `extract.text_languages` | `E` | The `MAKT` filter (`SPRAS`), and the default of `attr.languages` |
| `extract.class_types` | `001` | The `AUSP`, `KSSK`, `KLAH` and `INOB` filters (`KLART`), and attribute extraction in place of the process-wide `MERIDIAN_ATTR_CLASS_TYPES`, which stays as the fallback |

Only the `MAKT` text filter is governed by the language setting. SAP holds the language key internally as one
character (`E` for English) and `RFC_READ_TABLE` compares the stored value, so a filter on the ISO code `EN` reads no
row. The registry held `EN` until v0.0.841; a check against stored data on a live system confirmed the stored keys
are one character (`E`, `D`, `P`), and the default was changed to `E` as a decision of its own (section 14). The
fixed general ledger text filter on `SKAT` was changed from `EN` to `E` for the same reason. A tenant that had set
`extract.text_languages` itself keeps its value.

Values are validated before they reach a filter: a language is one or two letters or digits; a class type is three
letters or digits; at most ten of each. Anything else is refused with 422, so no text from a setting is ever placed
in a `WHERE` clause unchecked. The filter is built in one function, `sap.extraction_registry.text_filters(settings)`.

Routes, in `api/routes/attributes.py`: `GET /api/v1/attributes/extract-settings` (`view`) returns `{text_languages,
class_types, defaults}`; `PUT /api/v1/attributes/extract-settings` (`manage_settings`) sets them, audited as
`attributes.extract_settings`. The Attributes screen shows the two values under "Sources" with "Change" for an
administrator, and the sentence "Takes effect at the next extraction."

Tests `tests/test_extract_text_filters.py`: defaults give the filters of today, character for character; two
languages give `SPRAS IN (...)`; a bad value is refused. `tests/test_attr_extract_settings_pg.py`: the routes, the
permission, the audit row, tenant isolation.

---

## 8. Missing tests

- `tests/test_run_checks_gate_blocked_pg.py`: a run with one custom rule that has no passed gate review and one that
  has: the first is not run, the run's `metadata.gate_blocked` lists its rule id, the second runs; with the gate
  off or advising nothing is blocked and the list is empty (the task always writes the key). This runs the task, not a unit of it.
- `frontend/ui/screens/rules/RuleFix.test.tsx`: sending a rule for review that answers 409 `rule_tests_changed` shows
  the message, reloads the tests and leaves the rule in draft.

---

## 9. Specification text corrected

`docs/phase2/W2-semantic-spec.md` says `admin` for routes that the code guards with `manage_settings` or
`require_any_permission(...)`. The code is right, because `admin` is a role and routes are guarded by permission.
Each such row and sentence is changed to name the permission the code checks. No code changes.

---

## 10. Unreliable acceptance test 5

`frontend/e2e/acceptance.spec.ts`, test 5 ("steward: a decision and a proposed fix in Work"), failed twice and then
passed on PR 984. The cause is found from the failed runs' traces and fixed where it is: in the screen if the screen
lets a second action start before the first is settled, in the test if the test asserts on something that can
already be on the page from the step before. The fix is recorded in section 13 when known. A retry or a longer
timeout is not a fix.

---

## 11. Permissions

| Route | Permission |
|---|---|
| `POST /api/v1/reports/history/{file_id}/rebuild` | `export` and `view_audit` |
| `GET /api/v1/reports/history/{file_id}/rebuilds` | `export` |
| `GET /api/v1/attributes/extract-settings` | `view` |
| `PUT /api/v1/attributes/extract-settings` | `manage_settings` |

Every dependency is written inline in the route decorator, as the permission matrix test requires.

## 12. Rollback

Each flag off returns the behaviour of v0.0.840. Migrations 231 and 232 only add nullable columns, columns with
defaults and one table; their downgrades drop them. Sections 6 and 7.3 change nothing for a tenant that has not set
a layer on the new fields or changed a setting.

## 13. Decisions

| # | Question | Decision |
|---|---|---|
| 1 | Is a report rebuilt from the replay artefact alone? | No. The artefact holds findings and records, and a report needs more. The rebuild renders from the stored run, proves by digest that the stored findings are the replayed findings, and proves by digest that every other input is unchanged. |
| 2 | What makes two renders identical? | One pinned clock, no moving file metadata, total sort orders, the same inputs and the same renderer. Each is recorded and each is tested. |
| 3 | Are rebuilt files kept? | No. Digests and the changed input keys are kept. |
| 4 | Does the guard read `CDPOS` values? | No. Field names only. |
| 5 | Is the `CDPOS` read on by default? | No. It is one more read on the customer's SAP system per delta, so an administrator turns it on. |
| 6 | Are offset rules computed again in comparison and migration? | No. The agreed and validated mapping file is applied, so there is one implementation of the arithmetic. |
| 7 | What about records created after agreement? | Not mapped, counted, and the screen says to run the forecast again. |
| 8 | Does fuzzy scoring write match scores? | No. It is a dry run through the one match engine. |
| 9 | What does a score between the thresholds mean? | Different, and a person decides. |
| 10 | Which organisational fields are added? | `BWKEY`, `VKORG`, `EKORG`. `LGORT`, `KOKRS`, `VSTEL`, `VTWEG`, `SPART` and `GSBER` are left out, with the reason in 6.2. |
| 11 | Where do language and class type live? | `tenant_settings`, validated. Class type default unchanged; language default corrected from `EN` to `E` after the build (section 14). |
| 12 | Cause of the unreliable test | Both failed attempts stopped at the first "Your decision is saved." after the fix on the first record, never reaching the second decision. `useDo` (`frontend/ui/screens/work/shared.ts`) waited for every active query to refetch before it showed the confirmation, so a slow list refetch on a loaded runner held the message past the 30 second limit. The confirmation now shows as soon as the decision is stored and the refetch follows; the test waits for the decision call itself. With that fixed the test failed at its second step every time, which showed a second fault the old assertion had hidden: "Not an issue" in the record panel sent no reason, the API refuses a sign-off without one (400), and the old test passed that step only because the first save's message was still on the page. The panel now asks for the reason before it signs a finding off, as the teach queue does, and the test gives one. |

## 14. Open after the build

- Closed after the build: the `MAKT` default language value was `EN` (7.3). Stored data of a live system holds
  one-character keys, so the default and the `SKAT` filter are now `E`
  (`tests/test_extract_text_filters.py`).
- Closed after the build: sealed tables hold their columns as `TABLE.FIELD`. Attribute extraction, the
  organisational units of the readiness forecast and the open document totals were written against plain field names
  and failed on stored data with a binder error. They now read through `columnar.table_view(..., bare=True)` or
  `columnar.bare_view`, test fixtures are built as stored (`tests/snapshot_support.py`), and
  `scripts/verify_phase2_on_snapshot.py` proves every Phase 2 reader against a stored version without writing.
- `T001K`, `TVKO` and `T024E` could be added to the configuration sync so that a layer on the new fields resolves
  before a run has read them. Not done here: it would be a new read on the customer's system.
- The report loaders in scope were given tie-breaks where an ORDER BY was not unique; every list in every report was
  not audited one by one. A rebuild that reports `mismatch` with unchanged inputs would be the sign of a missed one.

---
author: NXT Jidoku
date: 2026-12-05
---

# Aletheia capability matrix

Author: NXT Jidoku. Written on 5 December 2026 from the Aletheia engine at vantax-aletheia `origin/main` (commit d1a5637, `cortex0/server.py` and the `cortex0` modules, read only) and NXT Meridian's engine client (`api/services/aletheia_engine.py`). It replaces the older inventory in [the capability map](../project/aletheia-capability-map.md) and builds on [the cleaning coverage page](../project/aletheia-capability-coverage.md).

## How to read it

Aletheia is a Veridical Intelligence engine. It has two parts with different jobs. The spiking network (the cortical-column encoder behind `model-insights`, the `SpikingSentinel` class and the foresight network) senses novelty and drift: it says that something is new or has moved. The fact graph answers: every sentence and every figure comes from facts with a source. The spiking network never produces an answer, and NXT Meridian never presents it as one. In NXT Meridian the answer to "why" stays with the rule findings, the cleaning plan and the deterministic layers.

Owner decision of 5 December 2026 ("It's all on premise"): extracted records go to NXT Meridian's own self-hosted engine sidecar, for every object including SuccessFactors and ECC HCM. They never go to an external or vendor language model, and prompts to a language model stay aggregate-only. What comes back is filtered by the caller's object access before any screen shows it. Every engine result sits beside a deterministic result that still answers when the engine is off, unreachable or unlicensed, and every result shows its evidence.

Status values: used (called and shown with evidence), partly (some of the path is missing), unused (reachable, not called, with a reason), not applicable (no product use).

## Summary

| Status | Count |
|---|---|
| Used | 10 |
| Partly | 2 |
| Unused | 7 |
| Not applicable | 0 |
| Total rows | 19 |

The spiking encoder (`model-insights`) and the learned ranges (`learn`) are now used per object as well as for the whole lineage. Both feed the new sentinel on the object Monitor and in the Aletheia chat.

## Matrix

| # | Engine capability | Route | Exposed by sidecar | Called by NXT Meridian backend | Surfaced in UI (screen) | Evidence shown | Gap or fix |
|---|---|---|---|---|---|---|---|
| 1 | Health and version | `GET /health` | Yes | Yes, `aletheia_engine.status` | Administration, Aletheia engine | Version, reachability | None |
| 2 | Licence verdict, expiry, usage | `GET /api/{tenant}/license` | Yes | Yes, gates every call (`_gate`) | Administration, Aletheia engine | Verdict, expiry, usage | None |
| 3 | Tenant registry | `GET`, `POST /api/tenants` | Yes | Yes, `_ensure_tenant` once; `aletheia_records.register_engine_tenant` after each record send points the tenant at the records folder | None needed | Not applicable | `POST /api/tenants` replaces the tenant's whole config; one engine tenant serves the deployment |
| 4 | Learned normal ranges and lead and lag links | `POST /api/{tenant}/learn` | Yes | Yes: Insights drivers, Foresight, cleaning plan, and from this branch the per-object sentinel drift layer | Insights "What moves the score", Foresight, Object Fixes cleaning plan, Object Monitor sentinel card | Mean, range, latest value, runs, method | Done on this branch for the object Monitor |
| 5 | Spiking encoder plus JEPA world model (novelty) | `POST /api/{tenant}/model-insights` | Yes | Yes: Foresight for the lineage; from this branch per object in `GET /api/v1/aletheia/sentinel` and the chat "sentinel" intent | Foresight, Object Monitor sentinel card, Aletheia chat | Measure, expected, observed, robust z, runs, method text that says the network senses and does not answer why | Done on this branch, including the monitor alert when the latest run is novel or drift |
| 6 | Dynamic reasoning over one snapshot | `POST /api/{tenant}/reason` | Yes | Gated, call held | Reason screen (deterministic layer only) | Deterministic evidence only | The request and response contract is not published in the engine repository, so NXT Meridian does not guess it. Implement when the contract is published |
| 7 | Foresight: spiking network over the answer ledger | `GET /api/{tenant}/foresight` | Yes | Yes, `aletheia_engine.foresight`, route `GET /api/v1/aletheia/fact-graph/foresight` | Administration, Aletheia engine, Answers at risk | Chance each standing answer changes in 7 days, the answer it would change, the unrated count | Used. Rated from how often the facts behind each answer moved before |
| 8 | Standing answers with shelf-life (recheck) | `GET /api/{tenant}/standing` | Yes | Yes, `aletheia_engine.standing`, route `.../fact-graph/standing` | Administration, Aletheia engine, Standing answers | Question, status (stands, revised, withdrawn, live again), earlier answer, facts that moved | Used. A new run's record file changes the engine's data signature, so each new extract re-checks the answers |
| 9 | What the engine wants to learn next | `GET /api/{tenant}/learn` | Yes | Yes, `aletheia_engine.to_learn`, route `.../fact-graph/learn` | Administration, Aletheia engine, Terms to teach | Term, questions asked, questions it would unlock, an example | Used |
| 10 | Teach a term | `POST /api/{tenant}/teach` | Yes | Yes, `aletheia_engine.teach`, route `POST .../fact-graph/teach` (needs `manage_rules`) | Administration, Aletheia engine, Terms to teach (form) | The engine's reply; the list refreshes | Used |
| 11 | Record of what was said, taken back, expected to change | `GET /api/{tenant}/record` | Yes | No | None | Not applicable | Unused: standing answers (row 8) and foresight (row 7) show the same statuses per answer |
| 12 | Fact-graph chat | `GET /api/{tenant}/chat` | Yes | Yes, `aletheia_engine.chat`, route `.../fact-graph/chat`; Ask Meridian falls back to it when its own figures do not cover a question | Administration, Aletheia engine, Ask the fact graph; Ask Meridian | Answer, confidence, coverage, shelf life, the facts it rests on (entity, attribute, value, source, version) | Used. Facts are never passed to the language model; a withheld or low-confidence answer is refused |
| 13 | Grounded question answering, conversation, search, node lookup | `/ask`, `/converse`, `/search`, `/node` | Yes | `GET /memory/search` only, route `.../fact-graph/search` | Administration, Aletheia engine, Ask the fact graph (Matching facts) | Matching facts with source | Partly. `/ask`, `/converse` and `/node` are not called; chat (row 12) covers the answer path |
| 14 | Business findings costed in money | `POST /api/{tenant}/insights` | Yes | No | None | Not applicable | Unused by choice: costs business KPIs, not data quality. The money figure stays the tenant-set impact model |
| 15 | Voice | `/api/voice/speak`, `/api/{tenant}/voice/...` | Yes | No | None | Not applicable | Unused: no buyer need in a data-quality product |
| 16 | OpenAI-compatible model surface | `GET /v1/models`, chat completions | Yes | No | None | Not applicable | Unused: language model tiers stay in `llm/provider.py` |
| 17 | Operator and licensor routes | `/metrics`, `/status`, `/updates`, `/terms`, `/api/admin/...`, `/api/download/...`, licence heartbeat | Yes | No | None | Not applicable | Unused: operator functions, not product features |
| 18 | `SpikingSentinel` class | None (library only, used inside `gsi.py`) | No | No | None | Not applicable | Unused: no HTTP route. The per-object sentinel reaches the same spiking encoder through `model-insights`. A direct route needs an engine release |
| 19 | Other library modules (forecasting, causal discovery, golden records, reconciliation, comparison, temporal analysis, active inference) | None | No | No | None | Not applicable | Unused: no HTTP route. NXT Meridian has deterministic equivalents for most |

## Built on this branch

- `api/services/aletheia_sentinel.py`: the sentinel for one object. Three layers over the object's run trend: novelty (spiking encoder plus world model), drift (learned range) and the deterministic expanding-window z-score. Each layer degrades on its own with its reason and carries its own evidence. The verdict names the strongest signal on the latest run, in this order: novel, drift, unusual, too few runs, steady.
- `GET /api/v1/aletheia/sentinel?module=&version_id=&system_id=&limit=12`: returns the sentinel. An unknown module answers 422. `insights_aggregate.trends` gained a module filter so the trend is per object.
- Aletheia chat: a "sentinel" intent ("anything new or unusual", "has it drifted") answers with the verdict, the measures behind it and a link to the object Monitor.
- Object Monitor: the Sentinel card under the monitor strip, with the verdict badge, a table of what the sentinel saw (measure with its label, expected, observed, deviation), a table of the three layers and their status, and one evidence note per layer.
- Typed client `getSentinel` in `frontend/lib/api/v2/aletheia-engine.ts`, fixture in `frontend/lib/api/v2/fixtures/insights.ts`, strings in en, de and ja.

## Monitor alert

When a run finishes and is the newest run of its system, `workers/tasks/run_checks.py` calls `monitor.notify_sentinel` next to the post-cleanup monitor. For each object the run scored, it reads the object's run trend and the sentinel verdict. If the run is the object's latest and the verdict is novel or drift, it raises the alert through the existing post-cleanup monitoring path: the same in-app `monitor` notification as `monitor.notify`, and the same immediate alert channels (`build_alert` with a new `sentinel` trigger, `_channels("immediate_critical")`, `deliver`). The notice names the verdict, the top three measures with expected and observed values (or the learned range), and the evidence method with its run span. It links to the object page for that run, where the Monitor strip and the sentinel card sit. `metadata.sentinel_alert` on the run lists the objects already alerted, so one run alerts once per object.

## Records to the engine sidecar

After each run, `workers/tasks/run_checks.py` queues `workers.tasks.aletheia_records.send_records`. For every object the run scored it writes one JSON Lines file per tenant and object into the engine's data folder (`api/services/aletheia_records.py`). The first line is a manifest with tenant, object, run id, record count and run date. Each further line is one record keyed as the check engine keys it, prefixed with its object (`material_master:MATNR=...`). A newer run replaces the file atomically, and an older run never overwrites a newer one. The worker then points the engine tenant at that folder.

The send switch is per object. It is on by default for every object, SuccessFactors and HCM included; `ALETHEIA_RECORD_SEND_OFF` lists objects to leave out. Environment: `ALETHEIA_RECORDS_DIR` (worker side; unset means nothing is written), `ALETHEIA_RECORDS_ENGINE_DIR` (the same folder as the engine sees it, default `/data/records`), `ALETHEIA_RECORD_SEND_OFF` (comma list, default empty) and `ALETHEIA_RECORDS_MAX` (records per object per run, default 500000). `docker/docker-compose.customer.yml` mounts the engine's data volume into the API and worker.

New routes under `/api/v1/aletheia/fact-graph/`: `records`, `standing`, `foresight`, `learn`, `search`, `chat` and `teach`. Each answers with the lineage, whether the engine was available and why not, the result, and how many items were withheld. Every route filters what it returns by the caller's object access (`objects_for_request`): an item that names an object the caller is not assigned is dropped, and a chat answer whose facts or text name such an object is withheld. A module the caller is not assigned answers 403. The Administration, Aletheia engine screen shows five cards: records sent, standing answers, answers at risk, ask the fact graph, and terms to teach.

Known limits:

- The engine release in use (cortex0 1.7.0) has no reader for the record files. Its fact graph is built from billing extracts, KPIs and the taught lexicon. Until an engine release reads them, a new record file changes the data signature (re-analysis and the standing re-check) but adds no record facts.
- The access filter is text-based. It matches object ids, record keys and check ids in each item. An answer the engine derived from an object's records without naming the object or a key is not caught.
- One engine tenant serves the deployment, and `POST /api/tenants` replaces that tenant's config.

## Tests

- `tests/test_aletheia_sentinel.py`: steady without the engine, unusual from the deterministic layer, too few runs, verdict order, and the route with validation.
- `tests/test_assistant.py`: the sentinel intent.
- `tests/test_aletheia_sentinel.py` (monitor alert): drift alerts once per run and not again on a second pass, novel names the spiking evidence, and no alert when steady, only unusual, or the run is not the object's latest.
- `tests/test_aletheia_records.py`: the send switch default on for every object including SF and HCM, the record file and manifest, older runs, record keys, the access filter (a material-only caller loses SF and HCM facts and the answer is withheld; an admin keeps everything), the routes (withheld counts, 403 on an unassigned module, teach needs `manage_rules`) and Ask Meridian's fallback, which never passes facts to the language model.
- `frontend/ui/screens/object/ObjectExtras.test.tsx`: the card names the verdict, what it saw, each layer and its evidence.

## What remains

- Implement the `reason` engine call once its contract is published.
- Ask the licensor for an HTTP route to `SpikingSentinel` if per-measure spike trains are wanted beyond what `model-insights` returns.
- An engine-side reader for the record files (see Records to the engine sidecar).
- Engine tagging of each fact with the record file it came from, to replace the text-based access filter.
- One engine tenant per Meridian tenant, if a deployment ever serves more than one.

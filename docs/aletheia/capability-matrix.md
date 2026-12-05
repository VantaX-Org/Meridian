---
author: NXT Jidoku
date: 2026-12-05
---

# Aletheia capability matrix

Author: NXT Jidoku. Written on 5 December 2026 from the Aletheia engine at vantax-aletheia `origin/main` (commit d1a5637, `cortex0/server.py` and the `cortex0` modules, read only) and NXT Meridian's engine client (`api/services/aletheia_engine.py`). It replaces the older inventory in [the capability map](../project/aletheia-capability-map.md) and builds on [the cleaning coverage page](../project/aletheia-capability-coverage.md).

## How to read it

Aletheia is a Veridical Intelligence engine. It has two parts with different jobs. The spiking network (the cortical-column encoder behind `model-insights`, the `SpikingSentinel` class and the foresight network) senses novelty and drift: it says that something is new or has moved. The fact graph answers: every sentence and every figure comes from facts with a source. The spiking network never produces an answer, and NXT Meridian never presents it as one. In NXT Meridian the answer to "why" stays with the rule findings, the cleaning plan and the deterministic layers.

The rules that bound every use are unchanged. Only run-level aggregates (scores and counts keyed by measure name) go to the engine; no SAP or SuccessFactors record value, personal data or free text does. Every engine result sits beside a deterministic result that still answers when the engine is off, unreachable or unlicensed, and every result shows its evidence.

Status values: used (called and shown with evidence), partly (some of the path is missing), unused (reachable, not called, with a reason), not applicable (cannot be used without breaking the aggregates-only rule, or has no HTTP route).

## Summary

| Status | Count |
|---|---|
| Used | 5 |
| Partly | 1 |
| Unused | 6 |
| Not applicable | 7 |
| Total rows | 19 |

The spiking encoder (`model-insights`) and the learned ranges (`learn`) are now used per object as well as for the whole lineage. Both feed the new sentinel on the object Monitor and in the Aletheia chat.

## Matrix

| # | Engine capability | Route | Exposed by sidecar | Called by NXT Meridian backend | Surfaced in UI (screen) | Evidence shown | Gap or fix |
|---|---|---|---|---|---|---|---|
| 1 | Health and version | `GET /health` | Yes | Yes, `aletheia_engine.status` | Administration, Aletheia engine | Version, reachability | None |
| 2 | Licence verdict, expiry, usage | `GET /api/{tenant}/license` | Yes | Yes, gates every call (`_gate`) | Administration, Aletheia engine | Verdict, expiry, usage | None |
| 3 | Tenant registry | `GET`, `POST /api/tenants` | Yes | Yes, `_ensure_tenant` once | None needed | Not applicable | None |
| 4 | Learned normal ranges and lead and lag links | `POST /api/{tenant}/learn` | Yes | Yes: Insights drivers, Foresight, cleaning plan, and from this branch the per-object sentinel drift layer | Insights "What moves the score", Foresight, Object Fixes cleaning plan, Object Monitor sentinel card | Mean, range, latest value, runs, method | Done on this branch for the object Monitor |
| 5 | Spiking encoder plus JEPA world model (novelty) | `POST /api/{tenant}/model-insights` | Yes | Yes: Foresight for the lineage; from this branch per object in `GET /api/v1/aletheia/sentinel` and the chat "sentinel" intent | Foresight, Object Monitor sentinel card, Aletheia chat | Measure, expected, observed, robust z, runs, method text that says the network senses and does not answer why | Done on this branch, including the monitor alert when the latest run is novel or drift |
| 6 | Dynamic reasoning over one snapshot | `POST /api/{tenant}/reason` | Yes | Gated, call held | Reason screen (deterministic layer only) | Deterministic evidence only | The request and response contract is not published in the engine repository, so NXT Meridian does not guess it. Implement when the contract is published |
| 7 | Foresight: spiking network over the answer ledger | `GET /api/{tenant}/foresight` | Yes | No | None | Not applicable | Not applicable. It learns from the ledger of fact-graph answers. NXT Meridian never puts records into the fact graph, so the ledger holds nothing to learn from. NXT Meridian's own Foresight (Holt forecast plus the engine's learned range and world-model surprises) covers the need |
| 8 | Standing answers with shelf-life (recheck) | `GET /api/{tenant}/standing` | Yes | No | None | Not applicable | Not applicable for the same reason: it rechecks earlier fact-graph answers. The sentinel gives the equivalent signal for run measures |
| 9 | What the engine wants to learn next | `GET /api/{tenant}/learn` | Yes | No | None | Not applicable | Not applicable: reads the fact graph |
| 10 | Teach a term | `POST /api/{tenant}/teach` | Yes | No | None | Not applicable | Not applicable: writes into the fact graph |
| 11 | Record of what was said, taken back, expected to change | `GET /api/{tenant}/record` | Yes | No | None | Not applicable | Not applicable: reads the answer ledger |
| 12 | Fact-graph chat | `GET /api/{tenant}/chat` | Yes | No | None | Not applicable | Not applicable: answers over tenant facts. NXT Meridian's Aletheia chat answers from its own database aggregates with evidence chips |
| 13 | Grounded question answering, conversation, search, node lookup | `/ask`, `/converse`, `/search`, `/node` | Yes | No | None | Not applicable | Not applicable: needs record text in the engine corpus |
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

## Tests

- `tests/test_aletheia_sentinel.py`: steady without the engine, unusual from the deterministic layer, too few runs, verdict order, and the route with validation.
- `tests/test_assistant.py`: the sentinel intent.
- `tests/test_aletheia_sentinel.py` (monitor alert): drift alerts once per run and not again on a second pass, novel names the spiking evidence, and no alert when steady, only unusual, or the run is not the object's latest.
- `frontend/ui/screens/object/ObjectExtras.test.tsx`: the card names the verdict, what it saw, each layer and its evidence.

## What remains

- Implement the `reason` engine call once its contract is published.
- Ask the licensor for an HTTP route to `SpikingSentinel` if per-measure spike trains are wanted beyond what `model-insights` returns.
- Rows 7 to 13 stay not applicable while the aggregates-only rule holds.

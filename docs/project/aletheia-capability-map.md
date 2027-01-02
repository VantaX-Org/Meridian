# Aletheia capability map

This page lists what the Aletheia engine (the licensed sidecar at `http://aletheia:8000`, internal codename `cortex0`) can do over HTTP, where Meridian uses each capability, and what we propose for the ones it does not use. It was written on 11 November 2026 from the engine's request handler (`cortex0/server.py`, read only) and Meridian's client (`api/services/aletheia_engine.py`).

Two rules bound every use. Only run-level aggregates (scores and counts keyed by metric name) go to the engine; no extracted SAP record, field value, personal data or free text does. Deterministic checks stay primary: every engine result sits beside a deterministic result that answers when the engine is off, unreachable or unlicensed.

## HTTP capabilities

| Capability | Engine route | Used by Meridian (where) | Proposed use |
|---|---|---|---|
| Health and version | `GET /health` | Used: engine status, Administration, Aletheia engine (`/api/v1/aletheia/engine`, `design/v2/admin/engine.tsx`) | Keep |
| Licence verdict, expiry, usage | `GET /api/{tenant}/license` | Used: the same status call; every engine call is gated on it (`_gate`) | Keep |
| Tenant registry | `GET` and `POST /api/tenants` | Used: Meridian registers its own engine tenant once (`_ensure_tenant`) | Keep |
| Self-learning: normal ranges and lead and lag links | `POST /api/{tenant}/learn` | Used: Insights, "What moves the score" (`/api/v1/insights/engine-drivers`); new on this branch, the composite's learned normal range on Foresight | Keep |
| World-model surprise (spiking encoder plus JEPA latent dynamics) | `POST /api/{tenant}/model-insights` | Used from this branch: Foresight, "What the engine did not expect" (`/api/v1/aletheia/foresight`, `design/v2/screens/AletheiaForesight.tsx`). Unused before | Done. Next: raise a monitor alert when the latest run is a surprise |
| Dynamic reasoning: KPI anomalies and causal risks over one snapshot | `POST /api/{tenant}/reason` | Screen built (Reason, `/aletheia/reason`); engine call not made | The contract is now read from the engine source (`cortex0/dynamic_rules.dynamic_reason`, the same on v1.8.0 and main): `{function: {kpi: value}}` over a business-function ontology of 115 KPIs in 25 functions with 50 causal edges. No data-quality measure is in it, so the engine layer answers `not_applicable` and Meridian's deterministic reasoning answers. Mapping data-quality scores onto business KPIs would invent a reading |
| Business findings costed in money | `POST /api/{tenant}/insights` | Unused | Not proposed. Its money figure is costed for business KPIs (cost of capital), not data quality; Meridian's money figure stays the tenant-set config impact model. The model-insights client already drops it |
| Grounded question answering and conversation | `POST /api/{tenant}/ask`, `/converse`, `GET .../search`, `.../node` | Unused | Not proposed. They answer over a text corpus held by the engine; feeding it would send record text, which the aggregates-only rule forbids |
| Voice | `/api/voice/speak`, `/api/{tenant}/voice/...` | Unused | Not proposed: no buyer need in a data-quality product |
| OpenAI-compatible model surface | `GET /v1/models`, chat completions | Unused | Not proposed: Meridian's language model tiers are set in `llm/provider.py`; routing them to the engine would mix the two products' boundaries |
| Metrics, status, updates, terms, admin billing and downloads | `/metrics`, `/status`, `/updates`, `/terms`, `/api/admin/...`, `/api/download/...` | Unused | Not proposed: operator and licensor functions, not product features |

## Library capabilities with no HTTP route

The engine repository also holds forecasting, causal discovery, golden records, a rules store, reconciliation, comparison, temporal analysis and active inference as Python modules. None is reachable over HTTP, and Meridian contains none of the engine's code, so Meridian cannot use them without a new engine release. Meridian already has deterministic equivalents for most of them: the predictive score forecast, the fix simulator, readiness, learned rules and rule promotion, survivorship, learned monitors, anomaly rules and cause clusters. If the licensor exposes forecasting over HTTP, the natural use is a second, engine-learned band beside Foresight's deterministic band.

## Before and after this branch

| | Before | After |
|---|---|---|
| Engine routes called | 4 (`/health`, `/license`, `/api/tenants`, `/learn`) | 5 (adds `/model-insights`) |
| Product-relevant engine capabilities used | 1 of 3 (learn; reason and model-insights unused) | 3 of 3 (reason has a screen; its engine call waits for the contract) |
| Meridian screens backed by the engine | 2 (Administration, Aletheia engine; Insights, What moves the score) | 3 (adds Foresight at `/aletheia/foresight`) |

## Reason, the second surface

- Route: `GET /api/v1/aletheia/reason`, permission `view` (`api/routes/aletheia_engine.py`).
- Deterministic layer (`api/services/aletheia_reason.py`): an expanding-window z-score of the composite, dimension and module series flags anomalies; rule drivers are ranked by the fitted effect of a rule's failure count on the composite times its latest change, and dimension drivers by correlation with the composite. Answers with the engine off.
- Engine layer: gated like the others (too few runs, not configured, unreachable, no token, licence invalid, engine error), but the call itself is not made because the route's contract is not in the repo. Aggregates built for it hold numbers only.
- Screen: `design/v2/screens/AletheiaReason.tsx`, with evidence under each result and an empty state for a tenant with no runs. Needs a menu entry for `/aletheia/reason`.

## Foresight, the surface added here

- Route: `GET /api/v1/aletheia/foresight`, permission `view` (`api/routes/aletheia_engine.py`).
- Deterministic layer (`api/services/aletheia_foresight.py`): a structural break test (Chow F test, latest significant break restarts the fit window), then a damped-trend Holt forecast of the composite score with a 95% prediction interval; the go-live date is the first day the forecast reaches the tenant's target, and the earliest and latest dates are the first days the band edges reach it. It answers with the engine off.
- Engine layer: the composite's learned normal range (`/learn`) and the runs the world model did not expect (`/model-insights`), each with the measure that diverged, what the model expected and what was observed. Sent: the run-trend series only. Cached ten minutes; 30-second timeout.
- Screen: evidence panel (inputs, method, confidence) under each result, the Aletheia mark on the engine section, and an empty state naming the reason when the engine cannot be used (too few runs, not configured, unreachable, no token, licence invalid, engine error).
- Tests: `tests/test_aletheia_foresight.py` (5) and `frontend/design/v2/__tests__/AletheiaForesight.test.tsx` (3).

## The engine main line after v1.8.0 (2 January 2027)

Production runs the engine image `cortex0:1.8.0-fd10775`, which is the tag `v1.8.0`. The engine repository's `main` is 340 commits past it (head `c5e8b0c`, 26 December 2026) and reports version 1.8.1. No tag or release exists after `v1.8.0`, so the features below light up only once an image built from `main` (or a later tag) is installed. Nothing in Meridian needs to change then: it reads the engine's contract at run time.

How Meridian tells them apart: `/health` answers the same shape on both, and its version moved to 1.8.1 on 10 November 2026, before most of these routes landed. So `aletheia_engine.status()` asks the engine itself: `GET /api/{tenant}/open-questions`, a read-only route that `main` added, answers 200 on `main` and 404 `unknown action` on v1.8.0. The result is `contract` (`next`, `1.8.0` or unknown) and `features` on `GET /api/v1/aletheia/engine`, shown on Administration, Aletheia engine, Engine features. Any fact-graph call that reaches a route the engine lacks answers `engine_upgrade_needed`, never `engine_error`. On both versions a lapsed licence stops every data route with 503 `licence invalid` (checked per request since before v1.8.0); Meridian now reads that as `licence_invalid` instead of `engine_error`.

| Feature (engine main line) | Engine route or field | Meridian surface |
|---|---|---|
| Standing answers, re-checked on each extract | `GET /api/{tenant}/standing` | Fact graph, Standing answers (already called; empty on v1.8.0) |
| Answers likely to change | `GET /api/{tenant}/foresight?days=` | Fact graph, Answers at risk (already called) |
| Terms to teach | `GET /api/{tenant}/learn` | Fact graph, Terms to teach (already called) |
| Teaching a term | `POST /api/{tenant}/teach` (write role) | Teach form (already called) |
| The engine's record | `GET /api/{tenant}/record?days=` | New: `GET /api/v1/aletheia/fact-graph/record`, card The engine's record (ledger entries, head hash, what it took back) |
| Backtested confidence | chat proof `calibration`, `confidence_parts` | Ask the fact graph shows the track record ("right 18 of 20 times") and says when the engine declined |
| Surprises verified and kept as facts | `POST /model-insights` with `index`; answer `proposals`, `learned.promotion` | Foresight sends run ids as the index and shows how many surprises were kept or refused and the model's promotion verdict |

Not used, with the reason: `open-questions` is filled only by the engine's own ask and converse doors, which Meridian does not call (its chat gaps already show under Terms to teach); `analyst`, `forge`, `mutation-report` and `GET /ask` read the engine's own bridge extract, not Meridian's records; voice, edge (the on-device core) and the chart model (`frontend/src/chartModel.js`, a front-end module of the engine's own site) are not reachable from Meridian's stack. The full inventory with commits is in the programme note `aletheia-next.md`.


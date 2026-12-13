# User journeys and screen map

This page explains how people use Meridian, and which screen calls which part of the api. Use it to find the screen a user is talking about and the api call to check when that screen fails. The detailed, step-by-step journeys for testers are in [docs/journeys/](../journeys/).

## Conventions

- Every api path below is relative to `/api/v1` (set in `frontend/lib/api/client.ts`). For example, `landscape` means `GET /api/v1/landscape`.
- Each page in `frontend/app/(app)` is a thin wrapper around a screen in `frontend/ui/screens`.
- Most screens also call `landscape`, which lists the systems and objects the user may see.
- The shell (`Frame.tsx`) holds the Aletheia dock on every screen. The dock calls `POST assistant/ask/stream`.
- Add `?fixture=1` to any address to run the screen in demo mode, with sample data and no backend. Use it to tell a screen fault from a data or api fault.
- "To confirm" means the api call was not traced from the code.

## End-to-end journey

The main journey follows one object through the clean cycle.

| Step | Who | Where | What happens |
|---|---|---|---|
| 1. Connect a system | SAP Basis, administrator | Systems, New (`/s/new`) | Enter the connection, test it, choose the modules. The first-run wizard at `/setup` covers licence, systems, modules and the first extraction |
| 2. Extract | Administrator, SAP Basis | System page (`/s/[id]`) or Runs (`/runs`) | Start an extraction. Follow progress on Runs. See [troubleshooting.md](troubleshooting.md#read-the-extraction-log) |
| 3. Score | Automatic | Run page (`/run/[id]`) | The worker runs the rules and scores the object. The object page shows the score ruler with the 70 and 85 gates |
| 4. Review findings | Steward, analyst | Object page (`/o/[system]/[module]`), tab Analysis | Findings by rule, with the failing population, the owner and Aletheia's explanation |
| 5. Clean | Steward | Object tab Clean, or Clean (`/work`) | Accept suggested fixes, set values on screen, or export the failing rows to Excel |
| 6. Excel round-trip | Steward | Object tab Clean, and the agreement page (`/run/[id]/agreement`) | Download the workbook, fix it, upload it. Meridian validates the upload and shows what changed |
| 7. Re-score | Automatic | Object page, tab Trend | Each upload or fix produces a new score. The trend shows progress run after run |
| 8. Approve | Data owner | Clean (`/work?open=approvals`) | Approve or reject fixes that need approval |
| 9. Load or migrate | Programme lead | Load (`/load`), Waves, Go-live (`/load/go-live`) | Build load files, plan waves, check the wave gate, sign off |
| 10. Monitor | Steward, data owner | Monitor (`/monitor`) | Scheduled extractions keep scoring the data. Drift raises alerts |

Before step 4, a user who sees no objects needs an assignment. See [troubleshooting.md](troubleshooting.md#a-user-cannot-see-an-object).

## Navigation

- **Top tabs:** Home `/`, Objects `/o`, Clean `/work`, Load `/load`, Monitor `/monitor`, Insights `/insights`, Setup `/admin`.
- **More menu:** Runs, Rules, MDM, Systems, People, Requests, Approvals (only for users who can approve), Reports.
- **Account menu:** Me `/me`, Inbox, Status, View as role, Shortcuts, Sign out.
- **Command palette:** Cmd+K or Ctrl+K.
- **Keyboard:** `g` then a letter moves between areas (`g h`, `g o`, `g c`, `g l`, `g m`, `g r`, `g u`, `g k`, `g a`). `?` lists the shortcuts. `/` focuses the Aletheia dock.

## Screen map

### Home and objects

| Route | Screen | Main api calls |
|---|---|---|
| `/` | Flowboard: the objects as cards in clean-cycle columns | `attention`, `landscape`, `objects/portfolio` |
| `/o` | Objects list | `objects/portfolio`, `objects/portfolio/start` |
| `/o/[system]/[module]` | Object page | `receipt`, `versions`, `findings`, `work/groups`, `cleansing/modes`, `compare/pairs` |

Tabs of the object page:

| Tab | Main api calls |
|---|---|
| analysis | `findings`, `insights/findings`, `monitor`, `aletheia/sentinel`, `config-impact`, `remediation/batches`, `owners` |
| clean | `work/groups`, `accept-all`, `work/records`, `work/export` |
| records, records/[key] | `work/records`, `duplicates`, `links`, `as-of`, `dedup`, `supersession` |
| trend | `runs/timeline`, `versions/compare` |
| runs | the object's runs |
| fixes | `cleaning/queue`, `bulk-approve`, `aletheia/fix-drafts`, `exceptions`, `remediation/batches`, `dedup` |
| rules | the object's rules |
| golden | `master-records`, `match-scores/across-systems` |
| glossary | the object's glossary |
| lineage | `blast-radius` |
| profile | `versions/{id}/profile` |
| extensions | `objects/{module}/extensions` |
| readiness | `insights/readiness` |
| processes, processes/design | `business-process`, `process-designer` |
| source-config | source configuration |

### Systems and runs

| Route | Screen | Main api calls |
|---|---|---|
| `/s` | Systems | `systems`, `test`, `sync`, `migration-target`, `health-check`, `config-sync` |
| `/s/new` | New system | `test-connection`, `profiles`, `downloads` |
| `/s/[id]` | System page | `discover`, `design`, `config/*`, `config-pairing`, `connectivity/extract`, `sync-trigger/trigger` |
| `/runs` | Runs and jobs | `runs/timeline`, `jobs`, `jobs/active/progress`, `jobs/events`, `cancel`, `retry`, `schedules`, `versions/archive`, `versions/restore` |
| `/run/[id]` | Run page | `steps`, `analyse`, `profile`, `config-matches`, `baseline`, `reports/{v}/download`, `runs/predict` |
| `/run/[id]/agreement` | Excel upload agreement | `upload/roundtrip/{v}/agreement` |
| `/run/[id]/vs/[b]` | Compare two runs | `runs/compare`, `versions/compare/multi` |

### Clean (work)

| Route | Screen | Main api calls |
|---|---|---|
| `/work` | Work queue. `?open=` accepts `approvals`, `exceptions`, `triage` | `queue`, `drafts`, `exceptions`, `batches`, `aletheia/cleaning-plan`, `actions/undo` |
| `/work/analytics` | Work analytics | to confirm |
| `/work/findings` | All findings | `findings/aggregate`, `findings/export`, `set-value`, `saved-views`, `cause-clusters` |
| `/work/queues` | Queues and allocation | `cleansing/queue`, `allocate`, `auto-batches`, `modes`, `team`, `gaps` |
| `/work/requests` | Data requests | `data-requests` |
| `/work/exceptions`, `/work/triage` | Redirects to `/work?open=...` | none |

### MDM

| Route | Main api calls |
|---|---|
| `/mdm` | `mdm-metrics` |
| `/mdm/catalogue`, `/mdm/glossary`, `/mdm/issues`, `/mdm/lineage`, `/mdm/links`, `/mdm/mining`, `/mdm/reference` | one list call each |
| `/mdm/processes` | to confirm |
| `/mdm/golden`, `/mdm/golden/[id]` | golden records, `unmerge`, `revert` |
| `/mdm/match` | `match-scores`, `clusters`, `bulk-merge`, `calibration`, `pair-constraints`, `consolidation-pack` |
| `/mdm/match/[id]` | to confirm |
| `/mdm/match-rules`, `/mdm/survivorship` | match rules, survivorship rules |

### Load

| Route | Main api calls |
|---|---|
| `/load` | `migration/cycle`, `load-plan`, `load-order`, `load-history`, `runs`, `waves`, write-back approvals |
| `/load/compare`, `/load/compare/[pair]` | source and target comparison |
| `/load/go-live` | `waves/{id}/gate` |
| `/load/maps` | `field-map`, `value-map` |
| `/load/move` | `migration/move` plans |
| `/load/plan` | load plan |
| `/load/runs`, `/load/runs/[id]` | `load-simulation`, target workbook check |
| `/load/s4` | `findings/s4-readiness` |
| `/load/templates` | to confirm |
| `/load/waves`, `/load/waves/[id]` | `cockpit`, `run`, `signoff`, `blockers/fix-batch` |

### Monitor, Insights and Reports

| Route | Main api calls |
|---|---|
| `/monitor` | `objects/monitor`, `feed`, `aletheia/monitors`, `foresight`, `dq-firewall/summary`, `config/drift/alerts`, `analytics/mdm-health`, `audit/summary` |
| `/monitor/controls` | controls |
| `/insights` | `overview`, `findings`, `root-causes`, `proven-cost` |
| `/insights/analytics`, `/insights/forecast`, `/insights/money` | analytics, forecast, cost |
| `/insights/score` | `findings/config-aware-score` |
| `/insights/value` | `analytics/roi` |
| `/reports` | `exports`, `schedules`, `digests`, `share-links` |

### People, rules and requests

| Route | Main api calls |
|---|---|
| `/people`, `/people/contracts`, `/people/digests`, `/people/stewardship` | people, data contracts, digests, stewardship |
| `/people/assignments` | `admin/steward-assignments`, `assignment-template` |
| `/people/team` | `triage` |
| `/rules`, `/r/[id]` | rule catalogue, one rule |
| `/rules/dry-run`, `/rules/promotion` | dry run, promotion between stages |
| `/requests`, `/requests/new`, `/requests/analytics`, `/requests/workflows` | change requests and workflows |
| `/requests/[id]` | to confirm |
| `/approvals` | redirect only |

### Setup and administration

| Route | Main api calls |
|---|---|
| `/setup` | First-run wizard in four steps: licence, systems, modules, first extraction and its progress |
| `/setup/process` | process setup |
| `/setup/scoring` | `settings/scoring`, `quality-thresholds` |
| `/admin`, `/admin/[section]` | One section per entry in `frontend/ui/screens/admin/sections.ts` (below) |

Administration sections:

| Section | Purpose | Main api calls |
|---|---|---|
| users | Invite, import, grant roles by system and object, seats. Needs `manage_users` | users, invites, grants |
| adoption | Who signs in and which lessons they finished | to confirm |
| roles | Roles and permissions | roles |
| apikeys | API keys | API keys |
| signin | SSO and SCIM | SSO, SCIM settings |
| settings | DQS weights, cost model, sandbox, configuration bundle | `dqs-weights`, `cost-model`, `sandbox`, `config-bundle` |
| scoring | Score bands | scoring settings |
| licence | Licence status and upload | `licence`, `licence/validate` |
| notify, webhooks | Notifications and webhooks | notification and webhook settings |
| llm | Language model settings, including aggregates-only | `settings/llm` |
| data | Retention and tenant purge | `retention`, `purge-tenant` |
| mappings, schedules, external-db, triage | Mappings, schedules, external database, triage | one call each |
| engine | Aletheia engine and fact graph | `aletheia/engine`, `fact-graph` |
| system, billing, audit | System information, billing, audit log | to confirm |
| access, subject-requests, contact-verify | Access review, data-subject requests, contact verification | one call each |
| enterprise | Theme, compliance, maintenance | `theme`, `compliance`, `maintenance` |

### Account, help and public pages

| Route | Purpose | Main api calls |
|---|---|---|
| `/me`, `/me/notifications` | Profile and notifications | `auth/me`, notifications |
| `/help` | Help pages and videos | help videos |
| `/status` | Public status page | to confirm |
| `/sign-in`, `/forgot-password`, `/reset-password`, `/accept-invite` | Sign-in and password flows | auth calls |
| `/login`, `/sign-up` | Redirects | none |
| `/licence-error?reason=` | Shown when the licence check fails | none |
| `/share/[token]` | Public shared view | `share-links/resolve` |
| `/brand` | Brand page | none |
| `/kit` | Component kit, development builds only | none |

## Licence and access in the frontend

- `GET auth/me` returns `objects` for the user. `null` means all objects; an empty list means none assigned, and the screen shows "No objects are assigned to you."
- The object list is filtered by `useLandscape` from that list. Assignments are set in `/people/assignments` and in Administration, Users.
- `GET licence` feeds `/setup`, `/admin/users` and `/admin/licence`.
- The navigation is not filtered by licence: the licence helpers in the frontend are unused. An unlicensed area can show in the menu and then fail on the api. How a page shows the api answer `feature_not_licenced` is to confirm.
- An api answer 402 or 403 with `licence_invalid`, `licence_unverified` or `licence_server_cutoff` sends the whole app to `/licence-error`. `licence_unverified` and `licence_server_cutoff` mean the licence server could not be reached.

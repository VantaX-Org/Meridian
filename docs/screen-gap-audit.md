# Screen gap audit

Date: 2026-12-07. Baseline: origin/main 4a5db2c3d (prod v0.0.791).

## Why

Users reported that the frontend "is missing a lot of screens, the governance and workflow etc." This audit maps every API router to the frontend client and route that use it. Each router is marked covered, partial or no screen.

## Method

For each router in `api/`, every declared method and path was collected. The frontend clients in `frontend/lib/api/**` were then searched for each path. A router is **covered** when the frontend calls every endpoint, **partial** when it calls some of them, and **no screen** when it calls none.

## Result

| Status | Routers |
|---|---|
| Covered | 146 |
| Partial | 6 |
| No screen | 1 |
| Total | 153 |

The frontend calls 931 of 957 endpoints.

### No screen

| Router | Endpoints | Why |
|---|---|---|
| scim | 0 of 17 | SCIM 2.0 user provisioning for the identity provider. It is machine to machine, so it needs no screen. |

### Partial

| Router | Called | Endpoints with no caller |
|---|---|---|
| auth_oidc | 2 of 3 | `GET /auth/oidc/callback`. The identity provider redirects here, so it needs no screen. |
| health | 2 of 3 | `GET /health/live`. A container liveness probe, so it needs no screen. |
| data_collection | 5 of 6 | `GET /data-requests/{request_id}/status` |
| migration | 48 of 50 | `GET /migration/waves/{wave_id}/report.{fmt}` and `GET /migration/runs/{run_id}/realignment.{fmt}` |
| reports | 15 of 18 | `GET /reports/trend.pdf`, `GET /reports/rules.pdf` and `GET /reports/dictionary.pdf` |
| upload | 4 of 5 | `POST /upload/roundtrip/batch` |

## Governance and workflow

Every governance and workflow router has a client and a screen.

| Router | Screen |
|---|---|
| change requests, workflow tasks | `/approvals`, `/requests` |
| workflow definitions | `/requests/workflows` |
| request analytics | `/requests/analytics` |
| stewardship, steward queues | `/people/stewardship`, `/work/queues` |
| data collection | `/work/requests` |
| policy packs | `/rules?view=packs` |
| rule promotion | `/rules/promotion` |
| data contracts | `/people/contracts` |
| wave gates | `/load/waves` |
| ownership, delegations | `/people/assignments`, `/people` |
| escalation chain | `/admin/triage` |
| audit chain | `/admin/audit` |
| data subject requests | `/admin/subject-requests` |

The real gap was **discoverability**, not missing screens:

- The navigation had no Governance or Workflows entry.
- `/work/queues` and `/work/requests` were orphan routes. No link anywhere in the app pointed to them.
- `/requests/workflows` could only be reached through a tab inside Change requests.

## Built in this change

- `/governance`: a governance hub. It shows live counts, and each count reads its own endpoint:
  - waiting for you, open change requests, active workflows
  - steward backlog and overdue, SLA compliance
  - active contracts, policy packs applied, active delegations
  - audit chain status

  Below the counts, the hub links every governance and workflow screen in four groups: Workflow, Policy and rules, Ownership and stewardship, Audit and privacy. The two orphan routes are linked from here.
- Navigation: "Governance" (`/governance`) and "Workflows" (`/requests/workflows`) are added to the More menu.
- A help chapter mapping, a breadcrumb place, i18n in en, de and ja, and a vitest test (fixture mode).

## Not built

- The partial endpoints listed above:
  - data request status
  - wave report and realignment downloads
  - trend, rules and dictionary PDF reports
  - batch round-trip upload

  Each is a download or a status call on a screen that already exists. Each needs a button on that screen, not a new screen.
- SCIM, the OIDC callback and the liveness probe need no screen.

# Help recordings

The help panel (`?` or **Help** in the top bar) plays one recording per chapter of the guide (`frontend/docs/guide`),
inside the panel, with a poster frame and a captions track. Recordings are **scripted Playwright walks of the real
interface in fixture mode**: deterministic screens, demo data, no API. No webcams, no voice-overs, no customer data,
ever. The help centre and the recordings of the interface retired at the cut-over (Meridian 2, step 7) were removed
with it.

## How it fits together

| piece | where |
|---|---|
| chapter → video key | `frontend/docs/guide/index.json` (`video` per chapter, `guide2-<slug>`) |
| recording script | `frontend/docs/guide/tours.json`: per tour the persona (`params`), and per step a caption and one action (`go`, `click`, `point`, `check`, `select`, `fill`, `focus`, `press`, `scroll`) |
| runner | `frontend/e2e/guided-tours-v2.spec.ts`, fixture mode (`?fixture=1`, every `/api/v1` call answered 404), 1440 x 900, light theme, a drawn cursor that moves slowly to each target |
| capture | Playwright `recordVideo` under the `recording` project (enabled by `RECORD_HELP=1`) |
| conversion | `node scripts/help-videos.mjs`: H.264 mp4 (CRF 32, 15 fps, faststart, no audio), a poster `.jpg`, the captions as `.vtt` (the step captions with their real times), `manifest.json` with each length and size |
| index | `node scripts/help-index.mjs` reads the captions from `tours.json` (search finds words said only in a recording) and the lengths from `manifest.json` |
| distribution | committed files in `frontend/docs/help-videos/`, copied into the API image (`docker/Dockerfile.api.prod`) |
| serving | `GET /api/v1/docs/help-videos/<key>.mp4`, `.jpg` and `.vtt`: sign-in cookie auth, Range requests honoured (`api/routes/help_videos.py`) |
| player | the help panel (`frontend/design/v2/inspector/panels.tsx`): `<video poster>` with `<source>` and `<track kind="captions" default>`; "recording in preparation" when the file is missing |

## Recording locally

```bash
cd frontend
npm run build && PORT=3100 npm run start:standalone &           # or any running build
RECORD_HELP=1 PLAYWRIGHT_BASE_URL=http://localhost:3100 npx playwright test --project=recording e2e/guided-tours-v2.spec.ts
npm run help:videos                                                # convert, then rebuild the help index
TOUR_DRY=1 RECORD_HELP=1 PLAYWRIGHT_BASE_URL=http://localhost:3100 npx playwright test --project=recording e2e/guided-tours-v2.spec.ts   # check every step's target quickly
```

A tour step that cannot find its target fails the recording rather than filming an empty screen. Change a caption
and the next `npm run help:index` changes what help search finds; re-record so the `.vtt` matches.

## Recording in CI

Actions → **Record help videos** → Run workflow (optionally a comma-separated list of video keys such as
`guide2-work`). The artifact `help-videos` holds the converted files, the manifest and the rebuilt help index. A
maintainer **watches them**, then commits the ones that are right into `frontend/docs/help-videos/` in a normal PR.
Recordings are never auto-committed: a training video is a published claim about the product.

## Rules for recordings

1. **Demo data only.** Fixture mode is the data source; never record against a customer tenant.
2. **One chapter per recording, a few minutes at most.** Steps live in `tours.json`.
3. **Keep it current.** When a chapter's screens change materially, re-record its tour in the same PR: a stale
   recording is a lie with a play button. The chapter's markdown and its recording are reviewed together.
4. **Size discipline.** The API refuses to serve anything above 200 MB, and the whole set ships in the API image:
   megabytes there are megabytes on every customer's disk.
5. **Honest slots.** A chapter without a recording shows "recording in preparation"; do not fill the gap with
   silent placeholders or unrelated footage.

## The printable guide

The printable guide is generated from the same chapters: `npm run guide:pdf` writes
`frontend/docs/guide/meridian-guide.pdf` (headless Chromium print to PDF). The API renders the same chapters as the
PDF manual at `GET /api/v1/docs/user-guide.pdf` (`api/services/user_guide.py`).

## Phase 2 scripts to record

Updated 28 December 2026 (release v0.0.850). The recordings in `frontend/docs/help-videos/` were made before
Phase 2. Each chapter below now has text for its Phase 2 features (`frontend/docs/guide`) and is listed in the in-app
help, but its recording does not show them yet. Add the steps to the chapter's tour in `tours.json`, run the dry
check, record, watch and commit as above. Each step is a caption of one plain sentence and one action. The paths are
fixture-mode addresses; the persona is the one named. Say only what the screen shows.

| Recording | Persona | Steps to add (address, then what the caption says) |
|---|---|---|
| `guide2-work` | steward | `/work/queues`: **Records to judge** (why a row was chosen; **Real issue**, **Not an issue** with its reason, **Cannot judge**, **Fix it**). The record page: the chip **Open documents**, and the decisions under the history. |
| `guide2-monitoring` | owner | `/work/queues`: **Decisions to review** (**Values changed**, **Edited in SAP**; keep, take back, not relevant; the shadow mode line). |
| `guide2-rules` | steward | `/rules?view=precision`: measured precision, the floor, the **Advisory** chip. A draft: **Sample review**, then **Check what the rule does**. The rule's **Overview**: layers for a region or country. |
| `guide2-approvals` | owner | An approval batch: **Open documents these changes touch** and the gate sentence. **Merges waiting for approval** with **Approve** and **Reject**. |
| `guide2-run-compare` | lead | A run: **More actions**, **Replay this run**, the identical or differs badge. **Stored data** on the extract with its digest. |
| `guide2-schedules` | lead | `/reports`: **Rebuild and check** on a built file, and the identical result. |
| `guide2-migration` | lead | `/load/keys`: **New forecast**, collisions, **Mapping**, **Check mapping**, **Agree**. The wave's **Load simulation**: predicted errors, **Upload a load log**, the match rate. **Load files**: the **Evidence** column. |
| `guide2-waves` | lead | A wave: **Objects** card with **Readiness**, **Exit date** and **Status**; the **Stage plan** in **Load order**; **Cutover runbook** in **Go-live readiness**; the signed packs under the certificates. |
| `guide2-lineage` | steward | An object, **Field usage**: **Used**, **Written, not read**, **Proposed for exclusion**. |
| `guide2-processes` | process | **Field and document evidence** on Discovery health, **Read now**, then a step's **Field actions**. |
| `guide2-glossary` | steward | `/mdm/glossary`: **Words**, **Description standards**, **Units**. |
| `guide2-object` | steward | A material: **Found in text** with **Ready to accept** and **Disagrees with SAP**; the Fixes tab count. |
| `guide2-people` | owner | `/people/contracts`: records that changed and break a rule, **Waive**. |
| `guide2-administration` | admin | `/admin/signin`: **Signing key**, **Download public key**, **Rotate**. `/admin/settings`: **Rule packs**, export and import with the conflict choice. `/admin/engine`: **Sources**. |

The administrator training guide (`docs/admin-training`, module 12) and the Academy modules added in version 2 of
nine courses (`frontend/docs/academy`) cover the same features in text. The Academy transcripts can serve as the
wording for a recording.

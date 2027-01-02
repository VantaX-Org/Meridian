# Meridian design system

Source of truth for the visual layer. Values live in `frontend/ui/tokens.css`, the only file of the interface that may
hold raw colour, shadow and motion. Every other file reads `var(--mx-*)`; `npm run lint:tokens` rejects raw hex,
gradients, blur, ad hoc shadows and motion literals elsewhere, and `scripts/lint-tokens.allow.txt` stays empty.

## Direction

Flowboard (picked 2026-12-03) replaces "The line". The Home board shows every object as a card in one of six clean-cycle columns
(Pull, Export to Excel, Fix, Import, Re-score, Load). The object detail opens on the same six-step stepper, the DQS with the
70 and 85 gates, failing rules by severity, a table of the fields holding the object back with Export to Excel, an Aletheia
panel scoped to the object and one primary action (Continue: Fix) into the clean flow. The earlier overview lives at
`/o/{system}/{module}/analysis`. The mock's Inter and green map to IBM Plex Sans and the existing `--mx-*` accent tokens; no new
colours or fonts. What follows still holds for the shell: one score ruler with the 70 and 85 gates drawn on it, and the same few verbs on every screen. The shell is a
top bar with five sections (Home, Objects, Clean, Load, Monitor), a More menu and the palette for every other destination
(Insights, Runs, Rules, MDM, Systems, People, Requests, Approvals, Reports, Admin), and an Aletheia dock at the foot of
every screen that rises into the one chat sheet. On a phone the sections become a bottom tab bar. Light is the default;
dark applies when `html[data-theme="dark"]` or when the system is dark and the person chose nothing.

## Orientation, process and data movement

- **PageHeader** carries crumbs, title, context, a status badge, meta, actions and, where the page sits in a sequence, a
  stepper. Pages with no sequence (Home, Objects list, Monitor, Insights, Reports, Status, People) get no stepper.
- **Crumbs** come from `useCrumbs()` in `ui/screens/flow.tsx`: place, then page. The place label is a link once a page is
  named. Shared frames (admin `Frame` and `Sec`, MDM catalogue `Head`) set them once for every page they hold.
- **Steppers** use the kit `Stepper`; `Flow` and `Cycle` in `ui/screens/flow.tsx` fill it. Flows: the clean cycle (Pull,
  Clean, Upload, Score, Compare), the load journey, the master data journey, rule change, data request (`requestFlow`
  maps a real request status to a step), subject request and admin setup. A step state comes from real data, never
  from a guess; a blocked or failed step shows its reason as the hint.
- **Export** is `ExportMenu` calling a real API function. **Import** is `ImportSheet` (or `ImportDialog` in a sheet):
  choose, validate, review, apply. Nothing is written before the confirm; rejected rows are listed and counted. An
  endpoint with no check leaves `validate` out, and the file is checked when applied.
- **Saved views** on a `DataTable` with an `id` live in the browser only.

## Where things live

| Path | What |
| --- | --- |
| `ui/tokens.css` | every `--mx-*` token, scoped to `.mx-root`, light and dark |
| `ui/kit/` | the shared component kit (`@/ui/kit`): shell, tables, tabs, sheets, chips, charts, the Aletheia chat; its own `README.md` lists each part |
| `ui/screens/` | one folder per journey (home, work, load, runs, mdm, rules, insights, people, admin, systems, objects) |
| `ui/sheets.ts` | the sheet registry; `useSheet().open(id, arg)` opens one, `?open=kind:id` deep links to one |
| `ui/auth/`, `ui/testing/` | signed-out pages and the shared test helpers |
| `app/(app)/` | the routes of the signed-in interface, one thin `page.tsx` per screen; `Frame.tsx` is the shell wrapper |
| `app/(auth)/` | sign-in, invite, password and licence pages |
| `design/` | `tokens.css` (root base), `brand/` (the Aletheia attribution strip) and `global-error.css` |

## Rules

- **Tokens**: colour, border, ink, accent, status and Aletheia violet are `--mx-*` names; spacing is `--mx-s1` to
  `--mx-s6` on a 4px grid, radii are `--mx-r-control`, `--mx-r-card` and `--mx-r-pill`.
- **Type**: IBM Plex Sans for UI and numerals, IBM Plex Mono for SAP identifiers only, self-hosted from `app/_fonts`
  (`app/fonts.ts`). Sentence case. Never a middle dot (U+00B7) anywhere under `frontend/`; a test fails on it.
- **Localisation**: every user-visible string goes through `lib/v2/i18n` (`t`, `tn`, `lc`) with English, German and
  Japanese entries; `node scripts/i18n-extract.mjs` must report 0 untranslated, 0 missing, 0 gaps.
  Text the server sends from its registries (the move slices' pack titles, Migration Cockpit object names, written
  gaps, load order reasons and consistency findings) is shown by the stable id the API sends beside it, through
  `lib/v2/i18n/move` (`useMoveText`); a text whose English changed reads in English until it is translated again.
  A generated target rule's message (and the dry-run finding that carries it) comes with `message_key` and
  `message_params` (`sap/rule_text.py`) and is shown through `ruleText` (`lib/v2/rule-text.ts`) from the same catalogues;
  `tests/test_rule_text_catalogue.py` holds every key the server writes in English, German and Japanese. Server text
  names no citation inline and no internal id: the source sits in its own field and `CitedText` reads it out.
- **Citations**: a source token such as "[MO] p.70" is never shown bare; `CitedText` reads it out ("SAP Migration
  Objects guide, p. 70") with the full reference as its title.
- **Codes show their text**: in any table, every code (rule, field, value, record, plant) shows its description beside it.
- **Fixture mode**: `?fixture=1` answers every read from `lib/api/v2/fixtures`; tests, recordings and the e2e specs
  run on it.
- **Navigation**: every screen is reachable from the five sections or from a link on a screen that is. Old URLs
  redirect permanently (`next.config.ts`, table in `docs/guide/redirects.md`, checked by `__tests__/legacy-redirects.test.ts`).
- **Aletheia** is a chat scoped to the open object, with evidence and action chips, never a fixed screen. Violet
  (`--mx-aletheia*`) belongs to it alone.
- **Help**: chapters in `docs/guide`, index built by `npm run help:index`; every route under `app/(app)` must map to a
  chapter (`lib/v2/help.test.ts`).

## Token roles

Pick a token by its role, never by how it looks. Every role has a light value and a dark value, so a screen
that uses roles is correct in both themes.

| Role | Tokens | Use for |
| --- | --- | --- |
| Page and surfaces | `--mx-bg`, `--mx-surface`, `--mx-surface-2` | the page behind everything; cards, sheets and tables; a quiet inset such as a table header or a code block |
| Depth tiers | `--mx-recess`, `--mx-sheet`, `--mx-raised`, `--mx-hilite` | the fills of the five tiers in Elevation and overlays below |
| Lines | `--mx-border`, `--mx-border-strong` | hairlines between rows and around cards; the edge of an input or a selected row |
| Ink | `--mx-ink`, `--mx-ink-2`, `--mx-ink-3` | headings and values; body text; captions, axis labels and placeholders. All three pass 4.5:1 on every surface |
| Accent | `--mx-accent`, `--mx-accent-soft`, `--mx-focus` | the one primary action, links and the selected item; its soft fill behind a selected row; the focus ring |
| Status | `--mx-good`, `--mx-warn`, `--mx-bad` and their `-ink` pairs | the outcome of something: a run that passed, a check that needs attention, a failure. Use the `-ink` pair for text on a soft fill |
| Severity | `--mx-sev-critical`, `--mx-sev-high`, `--mx-sev-medium`, `--mx-sev-low` | rule severity only, always beside its word (Critical, High, Medium, Low), never colour alone |
| Data | `--mx-data`, `--mx-chart-1` to `--mx-chart-6` | a single measure in a chart; the series of a chart, in that order. Charts use no other colour |
| Aletheia | `--mx-aletheia`, `-ink`, `-on`, `-soft`, `-edge` | the Aletheia chat, its launcher and its evidence chips. Nothing else is violet |
| Overlay | `--mx-scrim`, `--mx-glass` | the dimmed page behind a sheet or dialog; the translucent top bar. Glass is for floating chrome only, content sits on solid surfaces |

Status and severity are different questions. Status says how something ended; severity says how much a rule matters.
Never colour a severity with a status token or the reverse.

## Type scale

One family, IBM Plex Sans, at eight sizes (matched to the D Fusion mock). Use the size for the job and do not invent sizes in between.

| Token | Size | Line | Use for |
| --- | --- | --- | --- |
| `--mx-fs-score` | 56px | | the one hero score on an object page |
| `--mx-fs-display` | 34px | | the one large number on a score or a home card |
| `--mx-fs-h1` | 30px | `--mx-lh-h1` (36px) | the page title in `PageHeader`, once per page |
| `--mx-fs-title` | 16px | `--mx-lh-title` (22px) | card, sheet and section titles; the score on an object card |
| `--mx-fs-secondary` | 13px | | secondary lines under a body line, dense table cells |
| `--mx-fs-body` | 14px | `--mx-lh-body` (20px) | body text, table cells, inputs and buttons |
| `--mx-fs-small` | 12px | `--mx-lh-small` (16px) | captions, hints, table headers, chip text and the card sub line |
| `--mx-fs-micro` | 11px | | every chart label (axis, gate, zone, value), gate tick labels and counts inside a badge |

Weights are `--mx-w-label` (500) for labels and buttons and `--mx-w-heading` (600) for headings. Numbers in tables
and tiles use tabular figures so columns line up. SAP identifiers (field names, table names, rule codes) use
IBM Plex Mono through `FieldChip`, always with their description beside them.

## Space, size and shape

Spacing is a 4px grid: `--mx-s1` 4px, `--mx-s2` 8px, `--mx-s3` 12px, `--mx-s4` 16px, `--mx-s5` 24px, `--mx-s6` 32px, `--mx-s7` 48px.
`--mx-s7` is the gap between page sections only. Grid rows are `--mx-row` (32px, compact) or `--mx-row-comfort` (40px).
Inside a component use `s1` to `s3`; between components in a card use `s4`; between cards and sections use `s5` or
`s6`. The page gutter is `--mx-page-gutter`: 24px on desktop, 16px (`--mx-gutter`) at 768px and below.

Every control (button, input, select, chip row) is `--mx-h-control` (44px) high, as in the mock, so controls line up in a row.
Corners are `--mx-r-chip` (4px) for chips, `--mx-r-control` (8px) for controls, `--mx-r-card` (10px) for cards,
`--mx-r-panel` (12px) for modals and sheets, and `--mx-r-pill` for pills, badges and the primary button.

Charts are `--mx-chart-h` (220px) high, `--mx-chart-h-phone` (160px) below 720px. Every chart draws in CSS pixels:
it measures its box with a ResizeObserver (`useBoxSize` in `PlotLayer.tsx`) and its viewBox equals that box, so text
stays 11px and lines 1.5px at every width. Gates are dashed lines with their label at the right end inside the plot.

## Elevation and overlays

Depth comes from five surface tiers. Each tier has one fill and one shadow token, defined for light, dark and
system dark in `tokens.css`. Never set a shadow or a fill outside these pairs.

| Tier | Name | Fill | Shadow | Used by |
| --- | --- | --- | --- | --- |
| 0r | Recess | `--mx-recess` | `--mx-elev-inset` | board columns, wells, the inset a card list sits in |
| 1 | Sheet | `--mx-sheet` | `--mx-elev-1` | panels and cards that sit flat on the page, the top bar once scrolled |
| 2 | Raised | `--mx-raised` | `--mx-elev-card`, `-hover`, `-press` | object cards, system cards, wave rows: anything you can open or press |
| 3 | Popover | `--mx-sheet` | `--mx-elev-2`, no border | menus, the command palette, toasts, the resting Aletheia dock (`--mx-elev-dock`) |
| 4 | Modal | `--mx-sheet` | `--mx-elev-3`, `--mx-r-panel` corners | dialogs and sheets, always over `--mx-scrim` |

In dark mode a higher tier is lighter: `--mx-raised` sits above `--mx-recess`, and `--mx-hilite` adds a top light edge.
The phone tab bar casts `--mx-elev-bar-up` and sits at z-index 16. A focused field adds `--mx-focus-halo` around its ring.
A floating layer has `--mx-scrim` behind it when it takes focus (sheet, dialog, palette) and none when it does not
(menu, toast).

## Motion

All durations and curves live in `tokens.css`. Hover, press, row focus and chip toggle use `--mx-dur-instant` (80ms).
Popovers, menus and toast entry use `--mx-dur` (120ms). A list entering on first paint uses `--mx-dur-enter` (180ms),
staggered by `--mx-stagger` (30ms) per item through `--i` (the component caps `--i` at 6). Side panels, sheets, the
bulk bar and dialogs use `--mx-dur-panel` (200ms). A card that moved between cycle columns rises over `--mx-dur-move`
(240ms). A changing value (the score marker travelling, a bar growing, a number counting) uses `--mx-dur-value`
(400ms). Skeletons shimmer over `--mx-dur-skel` (1400ms).

A tier 2 surface lifts by `--mx-lift` (-1px) on hover and scales to `--mx-press` (0.985) on press. Every button, card,
tab and phone tab has an `:active` state. Entering uses `--mx-ease`, leaving uses `--mx-ease-exit`, a changing value
uses `--mx-ease-value`. Motion explains a change of place or value. It never decorates, never loops and never delays
content. Under `prefers-reduced-motion: reduce`, `tokens.css` sets every duration and the stagger to zero and turns
off the lift and press, so a component that times its motion with these tokens needs no check of its own.

## Choosing a component

- A place the person goes to is a route with a `PageHeader`; a task the person does is a `Sheet`. If it has a
  Save or a Run button and ends, it is a sheet.
- A list of things to pick and inspect is `Split` with a `MasterList` or `DataTable` on the left and a `DetailPanel`
  on the right. A list to scan, sort or export with no detail is a full-width `DataTable`.
- A single headline number is a `StatTile`; a quality score is a `ScoreRing`; source against target quality is a
  `DqsPair`. A ranking is a `BarList`; a change over time is a `TrendArea`; a range with a band is a `BandChart`.
- Filters are `Chip` rows above the list, with the count on each chip. Up to five views of one thing are `Tabs`;
  more than five means the screen should split.
- One `primary` `Button` per view at most. Destructive actions go through `Confirm` with `danger`, and an action
  that can be undone uses `UndoToast` instead of a confirm.
- A code is never bare: use `FieldChip` with its description.
- Anything Aletheia says opens in the one shared chat through `useAletheia()`; never mount a second chat.

## States

Every screen that loads data handles four states with the kit parts, never with a bare spinner or blank space.

- **Loading**: `Skeleton` in the shape of what is coming.
- **Empty**: `EmptyState` with a heading that says what is missing and an action that fixes it (connect a system,
  start a run, upload a file).
- **Error**: `ErrorState` with what failed in plain words and a retry. Never show a raw status code or stack.
- **Done**: the content. A long job shows progress with `Hairline`, and its result arrives as a toast with a link.

Focus is always visible (`--mx-focus`), every control is reachable by keyboard, and every chart has a text label
so a screen reader can read the same numbers.

## Status vocabulary

A status is always an icon, a word and a tone together, never colour alone. `Badge` draws the icon; `statusBadge()`
in `lib/v2/status-vocab.ts` maps every status the API returns to its tone and word (`STATUS` holds
the full list). A value the API adds later shows as its plain label in the neutral tone until it is mapped.

| Tone | Icon | Ink on fill | Backend values |
|------|------|-------------|----------------|
| go | check | `--mx-good-ink` on `--mx-go-soft` | go, green, ok, healthy, passing, passed, approved, active, computed, completed, loaded, load_ready, ready, resolved, acknowledged, operational, up, fresh, improved, fixed |
| watch | triangle | `--mx-warn-ink` on `--mx-watch-soft` | amber, warn, conditional, degraded, partial, pending, pending_approval, submitted, open, stale, expected, snoozed, below_minimum, expired, retrying, in_approval, projected, not_converging, awaiting_load, insufficient, not_joinable |
| stop | octagon | `--mx-bad-ink` on `--mx-stop-soft` | red, no_go, fail, failed, rejected, declined, blocked, load_fail, newly_failing, regressed, worse, down |
| info | dot | `--mx-cobalt` on `--mx-cobalt-soft` | running, queued, scheduled, processing, creating, issued, newly_evaluated |
| neutral | dash | `--mx-ink-2` on `--mx-well` | draft, not_started, archived, inactive, idle, cancelled, unknown, not_checked, not_computed, not_applicable, unchanged, no_trend, not_configured, not_extracted, unavailable |
| aletheia | spark | `--mx-violet-ink` on `--mx-violet-soft` | suggested (Aletheia only) |

Every absolute time goes through `formatDate` in `lib/format`, which appends the zone it is shown in. Screens never
call `toLocaleString` (`ui/screens/no-tolocale.test.ts`). Every page header carries a trail and a meta row; the shell
adds the system scope and "Data as of" to that row (`ui/screens/pageHeader-routes.test.ts` walks the routes).

## Keyboard

`Cmd` or `Ctrl` plus `K` opens the command palette and `?` lists every shortcut. `g` then a letter jumps (the chord
lapses after 1.2 seconds): `h` Home, `o` Objects, `c` Clean, `l` Load, `m` Monitor, `r` Runs, `u` Rules, `k` Insights,
`a` Admin. The map is `CHORD_MAP` in `ui/shell/global`.

## D Fusion exact build, group B (objects, object detail, clean flow, paired run, journey map)

New kit components, each in its own file with its own CSS and only `--mx-*` tokens: `ScreenTabs` (sub-tabs across All objects, Object detail and Paired run; a tab with no target is disabled and its title says why), `PrevLatestMap` (one row per object, hollow dot at the previous run, solid dot at the latest, 70 and 85 gates, axis from 40), `AletheiaInline` (question, answer, evidence chips, actions, ask box; the screen supplies the text from real fields) and `GateCells` (`ScoreGateBar`, `TableSpark`, `CountryCell`).

Backend: the portfolio row and items carry `by_country`, the per-country composite from `dqs_summary[module].by_country`. A country with no records shows a dash. Test: `tests/test_batch_c_portfolio.py`.

New screen: `/map` Journey map (`ui/screens/map`). Every stop is a real link with a tooltip. It has no nav entry yet.

Depth views (added after the first build): the API now answers `GET /api/v1/depth/{module}/rule-heatmap?run_id=&by=plant|country`, `/country-stack?run_id=` and `/paired?run_id=`, computed from `dqs_summary`, run findings and the newest finished system comparison that read the run (`api/services/depth.py`, tests in `tests/test_depth_endpoints.py`). Object detail carries the Where rules fail heatmap, the Worst in column, cycle facts and the projection point; Clean flow carries Fixes by country, Proposed fixes with checkboxes and Where Version N would land; Paired run carries source, projected and actual scores, waterfall, cause clusters and a plant by dimension heatmap (`PairedDepth`). Empty states say why: the actual S/4 score is Not available until an S/4 load exists, and a view with no comparison or no plant in the keys shows the endpoint's reason. Deviations: the waterfall shows net steps only and the plant heatmap shows failing counts, not pass share by rule family, because the depth API returns no per-step causes and no rule-family pass share. Hold selected is saved through `POST /api/v1/work/decide` with action `hold` or `release` (a 30-day snooze on the record issues), so it persists. Country labels show the code with its name beside it. Workbook import is tracked through the child run's `imported_at` on the cycle line; per-country workbook return is not tracked, because workbooks are per object.

Token changes requested from group A: IBM Plex Sans as the UI font, accent `#1F4FD8`, 30px page H1, 10px card radius, a nav entry for `/map`.

## Direction D, group C (steward queues, findings, match, load, monitor)

- Shared kit: `ui/kit/DAsk.tsx` (Aletheia side card with suggestions from the active scope) and `DGrid` (1fr / 1.3fr / 398px, stacks under 64rem).
- No token changes needed. The new route `/work/queues` needs a Clean sub-nav link from the app shell owner.
- Sections the mock shows that have no backend data yet are left out, not faked: per-country finding bars, cluster compare table, load cycle steps, score-since-load line, audit trail.

- Depth sections (p17-p21): no token changes; all new CSS uses existing tokens (`.mx-ld-cycle`, `.mx-ld-actions`, cluster-compare.css).

## Setup area (D Fusion p26-p32)

`ui/kit/SetupHead` renders the Setup sub-tab strip, crumb, sentence headline and lead for the seven Setup screens (`su-*` classes in `SetupHead.css`, `--mx-*` tokens only). The routes `/setup/process` and `/setup/scoring` sit on the existing process-designer and scoring endpoints.

Token requests for the shell owner: the mock keeps the Setup tab strip in the app shell and uses a 15px body size where the screens use 13px. Neither is changed here.

## Direction D fusion: Insights, Analytics, Reports

- New kit component `ui/kit/ScoreLines.tsx`: multi-object score-by-run lines on the shared 70/85 ruler (PlotLayer based), end labels with the latest score.
- Screen-local `fx-*` classes live in `ui/screens/insights/fusion/fusion.css` (eyebrow, sentence headline, cards, bars, heat table, score tone). They use existing tokens only; no global token changed.
- Token requests for the app shell owner: h1 30px / 600 / -0.6px, lead 15px, card radius 10px, IBM Plex Sans.

## D Fusion exact build, group A (shell, auth, brand, first run, states, mobile)

- Sign in (p13): `ui/kit/AuthArt.tsx` is the decorative art panel; `ui/auth/AuthFrame.tsx` lays out the two-column frame. The SSO divider shows only when OIDC is configured. At 390px the art panel is hidden and the form fills the width.
- Logo and favicon (p14): `/brand` renders the mark at every size, its construction, the favicon, the colours and the files in `public/brand/d`. It is not linked from the nav.
- First run (p25): `/setup` is one page: a rail, five step cards and an objects table, ending in "Start the first pull". It renders inside the app shell.
- States (p33): `.mx-state` (empty, error, stale) and `.mx-progress` in `ui/kit/kit.css` follow the mock. The `/kit` gallery keeps the real components with no invented figures.
- Mobile (p34): at 720px and below the shell shows the bottom `.mx-tabbar`; Home stacks to one column and the primary action stays reachable. Aletheia opens as a sheet.
- Controls are 44px high, body text is 14px and the page gutter is 32px at desktop width.

## Two-step sign-in, step-up and sessions

- The second step of sign-in is a page, not a sheet: after a right password the sign-in page swaps its form for one
  code field in the same `AuthFrame` (title "Two-step sign-in"). The field is `CodeForm` from `ui/kit/mfa`:
  `autocomplete="one-time-code"` and a numeric keypad for the six digits, a link below to switch to a recovery code
  (ten letters and digits, a hyphen allowed), and "Use a different account" to go back. A challenge that ran out
  (five minutes) returns to the password form with a sentence saying so; a wrong code clears the field and keeps
  the person on the code.
- Setting it up is `MfaEnrol`, three numbered steps shown as a list with `aria-current="step"`: the password again;
  the QR code beside the key typed in groups of four with Copy; the ten recovery codes with Copy, Download and the
  checkbox "I have kept my recovery codes" that enables Done. The key and the codes are said to be shown only now,
  and the key leaves the page once the first code is accepted. On Me it opens in a `Sheet`; for an account that must
  have it and does not, it is the whole page in the same place the forced password change uses.
- The QR code (`QrCode`) is one SVG path, dark `--mx-stage` modules on `--mx-stage-text` with the four-module quiet
  zone, in both themes: authenticator apps read an inverted code badly, so this is the one drawing that does not
  follow the theme. It is `role="img"` with a label naming the account, and the key beside it is the text
  equivalent.
- Step-up is a `Sheet` titled "Confirm it is you", mounted once in the shell (`StepUpHost`). The API client opens it
  when an approval of a live write answers 401 with `X-Meridian-Step-Up: required`, then sends the same request once
  more after the person confirms; Cancel leaves the action failed in place with nothing sent. The sheet asks for the
  code when two-step sign-in is on, the password when it is off, and for a single sign-on session offers one button
  to the identity provider. It says the confirmation lasts five minutes. Loading is a `Skeleton`, a failed status
  read is an `ErrorState` with Try again.
- Admin, Sign in has a Sessions card: idle time (5 to 30 minutes), the absolute limit (1 to 12 hours) and the switch
  "Everyone with a password needs two-step sign-in". The copy under it says administrators always need it and single
  sign-on gets the step from the identity provider. Read-only roles see the values disabled with the reason in the
  title, and no Save.
- A session stays alive on the person's own activity (a click, a key, a scroll, a touch), renewed at most once a
  minute; background polling never renews it, so an unattended page signs out at the idle limit.

## Production writes (live-write gate)

- `ui/screens/systems/ProductionWrites.tsx` holds the three parts. `ProductionWrites` shows, on every production system
  (PRD, or any label the gate reads as production), the state as a `Badge` (watch "Open to writes", neutral "Closed to
  writes"), the last change as "Opened by {who} on {when}" (`formatDate`, with its zone) and, for `manage_systems`, the
  button. The card on `/s` shows the state and the last change; the canvas (`/s/{id}#production-writes`) adds the history
  as a `Timeline`. Quality and development systems show nothing: the gate does not apply to them.
- `ProductionWritesSheet` is a sheet (a task that ends), not a `Confirm`, registered in `ui/sheets.ts` as
  `production-writes` so it sits over the page (a card's hover lift would otherwise contain it) and a refusal links
  straight to it (`/s/{id}?open=production-writes:{id}`); it reads the system and its state itself. It states what opening allows, what stays
  refused, what is still checked and that earlier approvals become void (the banner in the bad tone), and the primary
  button stays off until the acknowledgement is ticked. Errors stay in the sheet with `role="alert"`.
- `ProductionRefusal` renders the gate's refusal code for a production target (`production_not_opened`,
  `production_refused`) as a `FieldChip` with its description, on the watch-soft fill, wherever a write shows its reason:
  the batch send refusal and run panel (Approvals), golden record write-back requests, a failed change request and the
  move load. It replaces **Send back** on a batch send refusal, because sending the batch back does not open the system.
  It reads the code from the gate's sentence (`productionRefusal` in `lib/api/v2/sys.ts`), the one carrier that both the
  HTTP detail and a worker's recorded reason share; `tests/test_production_writes_ui_contract.py` fails when the gate's
  words change.
- Data: `GET /api/v1/systems/{id}/production-writes` (view) answers the state and the last 20 changes from the audit log;
  `PATCH` (manage systems, audited) changes it. No token was added; the classes `sy-prod*`, `sy-ack` and `sy-refusal` in
  `systems.css` use existing tokens only.

# Design D finish spec: designer-perfect with depth

Author and decider: NXT Jidoku. Product: NXT Meridian. Date: 5 December 2026. Status: for build this afternoon, feature freeze 22:00 SAST.

This spec takes the approved and built direction D (Flowboard) to a designer-grade finish. It changes no direction. It adds a deliberate depth system, lists every finish defect per screen with an exact fix, and splits the work into build batches that do not collide.

"Depth" has two meanings here and both are in scope.

1. Visual depth. A surface and elevation system with five tiers, layered shadows and hairlines as tokens in light and dark, motion for enter, hover, press and sheet open with reduced-motion fallbacks, focus rings, type rhythm, and chart finish (axes, gridlines, tooltips, skeletons).
2. Content depth. Every screen leads with real data and a chart, every number has its evidence one click away, every code shows its description, every list drills to record level, and empty or error states say what to do next. Nothing may look like a placeholder.

## How the screens were reviewed

No integration pull request for the D batches exists (checked 10:10 SAST), so the review used a local merge that is not pushed: `origin/main` (8272a444b, which holds batch 7) plus `nxt/d-batch1-home`, `nxt/d-batch2-object`, `nxt/d-batch3`, `nxt/d-batch4`, `nxt/d-batch5`, `nxt/d-batch6`, `nxt/d-batch8` and `nxt/gap-design`. The app ran with `next dev` and fixture data (`?fixture=1`).

| Viewport | Theme | Routes rendered |
| --- | --- | --- |
| 1440 px | Light | `/`, `/o`, `/sign-in`, `/load`, `/monitor`, `/insights`, `/o/ecc-production/material-master`, `/people/stewardship`, `/work/findings`, `/mdm/match`, `/work/analytics`, `/reports`, `/setup`, `/s`, `/runs`, `/admin/scoring`, `/admin/audit`, `/people`, `/help`, `/rules`, `/rules/dry-run`, `/work` |
| 1440 px | Dark | `/`, `/o/ecc-production/material-master`, `/work/findings`, `/sign-in` |
| 390 px | Light | `/`, `/o`, `/o/ecc-production/material-master`, `/work`, `/work/findings`, `/load`, `/monitor`, `/s`, `/runs`, `/rules`, `/people`, `/setup` |

Limits of the review, stated plainly:

- 390 px dark was not rendered. Dark findings at 390 px come from the token and kit code.
- `/s/new`, `/admin/schedules`, `/o/{system}/{module}/processes/design` and `/kit` were not rendered. Their items come from code and are marked "(code)".
- The 1440 px captures were taken in a browser session and are not files. They are cited as `1440 light <route>` or `1440 dark <route>`; anyone can reproduce them with the local merge above. The 390 px captures are committed beside this spec in `docs/design/d-depth-shots/` and are cited by file name.
- The orange "1 Insight" pill at the bottom left of every capture is the Next.js development overlay, not product UI. Ignore it.

Computed-style facts quoted below (for example "box-shadow: none") were read from the running page, not inferred.

---

## A. Depth system

### A1. The five tiers

Every surface in the product belongs to exactly one tier. A screen may not invent a sixth.

| Tier | Name | Fill | Edge | Shadow token | Used for |
| --- | --- | --- | --- | --- | --- |
| 0 | Canvas | `--mx-paper` | none | none | Page background |
| 0r | Recess | `--mx-recess` (new) | none | `--mx-elev-inset` (new) | Wells that hold raised things: cycle columns, rule-builder rows, stat tiles, code views, table header band |
| 1 | Sheet | `--mx-sheet` | 1 px `--mx-line` | `--mx-elev-1` | Section cards, KPI strip, tables, top bar, sub bar |
| 2 | Raised card | `--mx-raised` (new) | 1 px `--mx-line` | `--mx-elev-card` (new), hover `--mx-elev-card-hover`, press `--mx-elev-card-press` | Anything that can be picked up, opened or moved: object cards, system cards, wave cards, board cards, pair-compare cards |
| 3 | Popover | `--mx-sheet` | ring inside the shadow | `--mx-elev-2` | Menus, popovers, toasts, chart tooltip, bell panel, context panel |
| 4 | Modal | `--mx-sheet` | ring inside the shadow | `--mx-elev-3` over `--mx-scrim` | Dialog, command palette, side sheet, evidence popover, proposal menu |
| A | Aletheia dock | `--mx-sheet` | 1.5 px `--mx-violet-edge` | `--mx-elev-dock` | The dock only. Violet stays reserved for Aletheia. |

Rules of use:

- A tier 2 card sits on tier 0, 0r or 1. It never sits on another tier 2 card.
- A recess never carries a border. Its edge is the inset shadow.
- Shadows state height, hairlines state edges. In light mode, tiers 1 and 2 use both. In dark mode shadows are weak, so each raised tier also takes a 1 px top inner highlight and a lighter fill.
- Today the dark theme inverts depth on the Home board: the card (`--mx-sheet` #15161D) is darker than the column it sits in (`--mx-well` #1D1F29). `--mx-recess` and `--mx-raised` fix that.

### A2. Token additions and changes

All tokens go in `frontend/ui/tokens.css`. Each new token is declared three times: in the light block, in `html[data-theme="dark"] .mx-root`, and in the `prefers-color-scheme: dark` block. `lint:tokens` allows raw colour, shadow literals, `transition`, `animation`, `@keyframes` and millisecond values only in that file, so everything below lives there and `kit.css` refers to it by `var()` only. `scripts/lint-tokens.allow.txt` stays empty.

**Surfaces (new)**

| Token | Light | Dark |
| --- | --- | --- |
| `--mx-recess` | `#EEF1F5` | `#101118` |
| `--mx-raised` | `#FFFFFF` | `#1B1D27` |
| `--mx-hilite` | `rgb(255 255 255 / 0%)` | `rgb(255 255 255 / 6%)` |

`--mx-well` keeps its value and its other uses (chip fill, row hover). Only the recess surfaces listed in A3 move to `--mx-recess`.

**Elevation (changed and new)**

| Token | Light | Dark |
| --- | --- | --- |
| `--mx-elev-1` (unchanged) | `0 1px 0 rgb(15 17 21 / 4%)` | `0 1px 0 rgb(0 0 0 / 40%)` |
| `--mx-elev-card` (new) | `0 1px 1px rgb(15 17 21 / 4%), 0 2px 6px -1px rgb(15 17 21 / 6%)` | `inset 0 1px 0 rgb(255 255 255 / 5%), 0 1px 2px rgb(0 0 0 / 40%), 0 4px 10px -2px rgb(0 0 0 / 45%)` |
| `--mx-elev-card-hover` (new) | `0 1px 1px rgb(15 17 21 / 5%), 0 6px 16px -2px rgb(15 17 21 / 12%)` | `inset 0 1px 0 rgb(255 255 255 / 7%), 0 2px 4px rgb(0 0 0 / 45%), 0 10px 24px -4px rgb(0 0 0 / 60%)` |
| `--mx-elev-card-press` (new) | `0 1px 1px rgb(15 17 21 / 6%)` | `inset 0 1px 0 rgb(255 255 255 / 4%), 0 1px 1px rgb(0 0 0 / 40%)` |
| `--mx-elev-2` (changed) | `0 0 0 1px rgb(15 17 21 / 6%), 0 2px 4px rgb(15 17 21 / 6%), 0 8px 24px -4px rgb(15 17 21 / 14%)` | `inset 0 1px 0 rgb(255 255 255 / 6%), 0 0 0 1px rgb(255 255 255 / 8%), 0 8px 24px -4px rgb(0 0 0 / 60%)` |
| `--mx-elev-3` (changed) | `0 0 0 1px rgb(15 17 21 / 8%), 0 8px 16px -4px rgb(15 17 21 / 10%), 0 24px 64px -8px rgb(15 17 21 / 22%)` | `inset 0 1px 0 rgb(255 255 255 / 6%), 0 0 0 1px rgb(255 255 255 / 10%), 0 24px 64px -8px rgb(0 0 0 / 70%)` |
| `--mx-elev-inset` (new) | `inset 0 1px 2px rgb(15 17 21 / 5%)` | `inset 0 1px 2px rgb(0 0 0 / 45%)` |
| `--mx-elev-bar-up` (new) | `0 -1px 0 rgb(15 17 21 / 4%), 0 -6px 16px -4px rgb(15 17 21 / 8%)` | `0 -1px 0 rgb(255 255 255 / 5%), 0 -8px 20px -4px rgb(0 0 0 / 55%)` |
| `--mx-elev-dock` (changed) | `0 0 0 1px rgb(106 75 216 / 10%), 0 2px 6px rgb(58 40 144 / 10%), 0 12px 32px -6px rgb(58 40 144 / 22%)` | `inset 0 1px 0 rgb(255 255 255 / 6%), 0 0 0 1px rgb(165 144 255 / 22%), 0 12px 32px -6px rgb(0 0 0 / 65%)` |
| `--mx-focus-halo` (new) | `0 0 0 4px rgb(31 79 216 / 16%)` | `0 0 0 4px rgb(125 156 255 / 24%)` |

Each stack is a contact shadow (tight, shows the edge touching the surface) plus an ambient shadow (wide, negative spread, shows height). Popover and modal add a ring so they hold an edge over any background.

**Radii (one addition)**

| Token | Value | Use |
| --- | --- | --- |
| `--mx-r-chip` | 4px (unchanged) | Chips, code tags |
| `--mx-r-control` | 6px (unchanged) | Buttons, inputs, tiles in a recess |
| `--mx-r-card` | 8px (unchanged) | Tier 1 and tier 2 |
| `--mx-r-panel` (new) | 12px | Tier 4 only: dialog, palette, side sheet, phone bottom sheet top corners |

Nested radii follow one rule: an element inside a padded container uses the next radius down, never the same one.

**Motion (additions)**

| Token | Value | Use |
| --- | --- | --- |
| `--mx-dur-instant` | 80ms (unchanged) | Press |
| `--mx-dur` | 120ms (unchanged) | Hover colour, border, shadow |
| `--mx-dur-enter` (new) | 180ms | Popover and menu enter, card stagger step |
| `--mx-dur-panel` | 200ms (unchanged) | Sheet and dialog open |
| `--mx-dur-move` | 240ms (unchanged) | Card moves column |
| `--mx-dur-value` | 400ms (unchanged) | Ruler marker and bar fill |
| `--mx-dur-skel` (new) | 1400ms | Skeleton pulse. Replaces the raw `1400ms` in the `.mx-skel` rule. |
| `--mx-stagger` (new) | 30ms | Delay step for the first paint of card lists, capped at six steps |
| `--mx-lift` (new) | -1px | Hover translate for tier 2 |
| `--mx-press` (new) | 0.985 | Press scale for tier 2 and buttons |

Easings do not change: `--mx-ease` for enter and hover, `--mx-ease-exit` for leave, `--mx-ease-value` for data.

**Motion rules to add to the motion block of `tokens.css`**

- Tier 2 (`.mx-ocard, .mx-syscard, .mx-wave, .mx-board-card, .mx-pc`): transition `transform`, `box-shadow`, `border-color` over `--mx-dur` with `--mx-ease`. Hover: `translateY(var(--mx-lift))` and `--mx-elev-card-hover`. Active: `scale(var(--mx-press))`, `--mx-elev-card-press`, duration `--mx-dur-instant`.
- Buttons (`.mx-btn, .mx-chip-btn, .mx-mode-b, .mx-tab, .mx-tabbar-i, .mx-dock-go, .mx-menuitem`): add `:active` with `scale(var(--mx-press))` over `--mx-dur-instant`. Kit has no `:active` rule today.
- Popover tier (`.mx-menu, .mx-pop-panel, .mx-plot-tip, .mx-bell-panel, .mx-ctx-panel`): new keyframes `mx-pop` from `opacity: 0; transform: translateY(calc(var(--mx-s1) * -1)) scale(0.98)` to rest, `--mx-dur-enter`, `--mx-ease`.
- Modal tier (`.mx-dialog, .mx-palette`): new keyframes `mx-modal` from `opacity: 0; transform: translateY(var(--mx-s2)) scale(0.98)`, `--mx-dur-panel`. `.mx-scrim`: new keyframes `mx-fade`, `--mx-dur-panel`.
- Card lists on first paint (`.mx-cycle-col > .mx-ocard`, `.mx-syscards > *`, `.mx-waves > *`): `mx-rise` with `animation-delay: calc(var(--mx-stagger) * var(--i, 0))`; the component sets `--i` to `min(index, 6)`.
- Reduced motion: add `.mx-ocard, .mx-syscard, .mx-wave, .mx-board-card, .mx-pc, .mx-ruler-mk, .mx-cg-fill, .mx-menu, .mx-pop-panel, .mx-dialog, .mx-palette, .mx-scrim, .mx-tabbar-i, .mx-mode-b` to the existing `prefers-reduced-motion` block, with `transition: none; animation: none; transform: none`. Hover and press still change the shadow and border, so the state stays visible without movement.

**Focus**

- Keep the global `:focus-visible` outline (2 px `--mx-focus`, offset 2 px). It survives forced-colours mode, a shadow ring does not.
- Text fields (`.mx-input, .mx-textarea, .mx-search, select`): on focus set `border-color: var(--mx-focus)` and `box-shadow: var(--mx-focus-halo)`, outline offset 0.
- Tier 2 cards with a stretched link: on `:has(:focus-visible)` show the outline at offset 2 px and take the hover elevation.
- Audit the `outline: none` overrides in `kit.css` (`.mx-kpi-link`, `.mx-dock-in`, `.mx-main:focus`). Each must have a visible replacement on its container. `.mx-dock:has(.mx-dock-in:focus-visible)` needs one: border `--mx-violet` plus the halo.

**Type rhythm (no new sizes)**

The scale in `tokens.css` is correct: micro 11, small 12, body 13, title 15, h1 22, display 28, score 56 px. The defects are in use, not in the scale.

- One page title per screen at `--mx-fs-h1`. Section card titles at `--mx-fs-title`, weight 600. Captions at `--mx-fs-small`, `--mx-ink-2`. Axis and code text at `--mx-fs-micro`, mono.
- All numerals in KPIs, tables, axes and chips use `font-variant-numeric: tabular-nums`. All counts of 1,000 or more use the locale thousands separator through the shared `fmt` helper.
- Vertical rhythm inside a card: title, `--mx-s1`, caption, `--mx-s4`, content. Between cards: `--mx-s4`. Between a page header and the first card: `--mx-s5`.
- `frontend/DESIGN.md` is out of date against `tokens.css` (it states body 15 px, h1 28 px, display 36 px, control height 36 px, control radius 8 px, card radius 14 px, "two elevation levels and no others", durations 80, 140, 220 and 600 ms). Rewrite its token tables from `tokens.css` and add section A1 of this spec.

**Chart tokens (new)**

| Token | Light | Dark | Use |
| --- | --- | --- | --- |
| `--mx-chart-grid` | `var(--mx-row-line)` | `var(--mx-row-line)` | Horizontal gridlines, 1 px |
| `--mx-chart-axis` | `var(--mx-ink-3)` | `var(--mx-ink-3)` | Axis text and baseline |
| `--mx-chart-band` | `rgb(31 79 216 / 10%)` | `rgb(125 156 255 / 16%)` | Forecast and usual-range bands |
| `--mx-chart-h` | `13.75rem` | same | Plot height at 720 px and wider |
| `--mx-chart-h-phone` | `10rem` | same | Plot height under 720 px |

Chart rules, all charts:

1. Charts draw in CSS pixels. Today every chart SVG has a fixed `viewBox` and `inline-size: 100%`, so text and strokes scale with the card: the "Score by run" chart at 1440 px shows a very thick line and oversized 70 and 85 labels, and the ruler labels at 390 px shrink to about 3 px (see `m-object.png`, `m-load.png`, `m-work.png`). Fix once in the kit: `PlotLayer` measures its width with a `ResizeObserver` and passes it down; `RunLines`, `ScoreRuler`, `WeeklyChart`, `ReadinessMap` and the insights charts set `viewBox="0 0 {width} {height}"` with height from `--mx-chart-h`. Text is always `--mx-fs-micro` (11 px), lines 1.5 px, dots radius 3 px, hover dot radius 4.5 px with a 2 px `--mx-sheet` ring.
2. Every time series shows a y axis with three to five labelled gridlines, an x axis with first, last and evenly spaced dates, and a legend when there is more than one series or a band.
3. Gates at 70 and 85 are dashed 1 px lines in `--mx-between-bar` and `--mx-good` with the label at the right end, inside the plot.
4. Tooltip is tier 3 (`.mx-plot-tip` takes `--mx-elev-2` and `mx-pop`). It shows the date, each series with its swatch, and the delta to the previous point. A crosshair line follows the pointer.
5. Loading shows `.mx-chart-skel` at the final plot height so nothing jumps. Empty shows an `.mx-state` inside the plot frame with one sentence and one action.
6. "Show as table" stays on every chart.

### A3. Which kit classes adopt which tier

| Class in `kit.css` | Today | Change |
| --- | --- | --- |
| `.mx-cycle-col`, `.mx-rb-r`, `.mx-stat`, `.mx-codeview`, `.mx-board-col` | `--mx-surface-2`, flat | Tier 0r: `background: var(--mx-recess); box-shadow: var(--mx-elev-inset);` no border |
| `.mx-card`, `.mx-kpis`, `.mx-table` wrapper, `.mx-panel`, `.mx-section`, `.mx-state` | Sheet, border, no shadow | Tier 1: add `box-shadow: var(--mx-elev-1)` |
| `.mx-ocard`, `.mx-syscard`, `.mx-wave`, `.mx-board-card`, `.mx-pc` | Sheet, border, computed `box-shadow: none`; hover changes border only | Tier 2: `background: var(--mx-raised); box-shadow: var(--mx-elev-card);` plus the hover and press rules in A2 |
| `.mx-menu`, `.mx-toast`, `.mx-pop-panel`, `.mx-plot-tip`, `.mx-bell-panel`, `.mx-ctx-panel` | `--mx-elev-2` (tooltip has a border and no shadow) | Tier 3: `--mx-elev-2`, drop the 1 px border where the ring now draws it, add `mx-pop` |
| `.mx-dialog`, `.mx-palette`, `.mx-detail[data-side]`, `.mx-sheet`, `.mx-evpop`, `.mx-proposal-menu` | `--mx-elev-3` | Tier 4: `--mx-elev-3`, `border-radius: var(--mx-r-panel)` on dialog and palette, top corners only on the phone bottom sheet |
| `.mx-topbar` | `--mx-elev-1`, `--mx-glass` | Unchanged. Add a `data-scrolled` state set by the shell that swaps to `--mx-elev-card` once the page scrolls, so content visibly passes under it. |
| `.mx-tabbar` | Fixed, no shadow, `z-index: auto`, no safe-area padding, 43 px tall | `box-shadow: var(--mx-elev-bar-up); z-index: 16; padding-block-end: env(safe-area-inset-bottom); min-block-size: var(--mx-nav-h);` items at least 48 px tall |
| `.mx-tabbar-i[aria-current="page"]` | `color: var(--mx-primary)`; that token has no definition, so the current tab renders in body ink (computed `rgb(14, 23, 38)`) | `color: var(--mx-accent)` plus a 2 px `--mx-accent` bar on the top edge of the item |
| `.mx-dock` | `--mx-elev-dock` | New stack from A2; focus state from A2; phone behaviour in defect G2 |
| `.mx-cycle` at 720 px and under | `repeat(6, 80%)`, free scroll | Add `scroll-snap-type: inline mandatory; scroll-padding-inline: var(--mx-gutter);` and `scroll-snap-align: start` on `.mx-cycle-col`; `align-items: start` so a short column does not stretch to the tallest one |
| `.mx-mode-b` | No hover, press or transition | Hover `--mx-row-hover`; selected segment is tier 2 inside a recess track (`--mx-raised`, `--mx-elev-card`) |
| `.mx-logo` | Padding with a raw px fallback | Use `--mx-s1` |
| `.mx-heat th`, `.mx-help-grid nav button[aria-current]` | Raw font weights | `var(--mx-w-label)` and `var(--mx-w-heading)` |

### A4. One KPI pattern

Two KPI patterns are live. Home, Objects, Load and Monitor use the white bordered strip (`.mx-kpis` and `.mx-kpi`). Stewardship, Findings, Systems, Admin audit and the object severity block use grey tiles (`.mx-tiles` and `.mx-stat`). Rule from now on:

- **Page-level KPIs** (the first block under the page header) always use `.mx-kpis`. One strip, tier 1, hairline dividers.
- **In-card breakdowns** (severity split inside a card, import tiles) use `.mx-stat` in the recess tier.
- Each `.mx-kpi` has four lines at most: label, value, delta against the previous run with tone, and a link line ("See the 30 rules"). A KPI with no drill target is a defect.
- No tile is tinted unless its value is in breach; then the tint is `--mx-stop-soft` with the stop ink, never cobalt.
- At 640 px and under the strip is two columns. Add row dividers (`border-block-start: 1px solid var(--mx-row-line)` from the third item) and make an odd last item span both columns.

---

## B. Defects per screen

Severity: **P1** breaks trust or looks broken, fix first. **P2** is a visible finish gap a buyer would notice. **P3** is polish. Items are ranked within each screen. "Ref" is the capture.

### B0. Global shell and kit (every screen)

| ID | Sev | Element | What is wrong | Exact fix | Ref |
| --- | --- | --- | --- | --- | --- |
| G1 | P1 | All cards | Every surface is flat. White cards on a near-white canvas with a 1 px border and computed `box-shadow: none`. In dark, cards are darker than the column that holds them. No hover lift, no press state anywhere (kit has zero `:active` rules). | Apply A1 to A3. | 1440 light `/`, 1440 dark `/` |
| G2 | P1 | Aletheia dock | The fixed dock sits over content at every scroll position and hides table rows, KPI tiles and primary buttons (Setup "Confirm licence", Rules ids, Fix rule list). At 390 px the dock plus tab bar take about 100 px of an 844 px screen, and the top bar already has an "Ask Aletheia" button, so the dock is a duplicate. | At 720 px and wider: the dock rests as a compact pill at the inline end (`inline-size: 15rem`, placeholder "Ask Aletheia"), and expands to the current centred 40 rem bar on focus, on `/`, and while it has text. At under 720 px: hide `.mx-dock`; the top-bar button opens the same chat as a bottom sheet (tier 4). Keep `--mx-dock-clear` padding for the desktop pill and drop the dock part of it on phone. | 1440 light `/setup`, `/rules`; `m-home.png`, `m-findings.png` |
| G3 | P1 | All charts | SVG charts scale text and stroke with card width: oversized at 1440 px, unreadable at 390 px. | Chart rule 1 in A2. | 1440 light and dark object detail; `m-object.png`, `m-load.png`, `m-work.png` |
| G4 | P1 | Phone tab bar | Current tab is not marked (undefined `--mx-primary`). No shadow, `z-index: auto`, no safe-area inset, 43 px tall. Routes under More (`/load`, `/s`, `/rules`, `/people`, `/runs`, `/setup`) mark no tab at all. Load, one of the five primary sections, is missing from the bar. | A3 rows for `.mx-tabbar`. Bar items: Home, Objects, Clean, Load, More; Monitor moves into More. More takes `aria-current` when the route is inside it. | `m-home.png`, `m-load.png` |
| G5 | P1 | Page KPIs | Two KPI patterns on sibling screens. | A4. | 1440 light `/` against `/people/stewardship` |
| G6 | P2 | Top bar status | Bare "Degraded" text with no dot, tone or explanation. | Use `Badge` with tone and a popover (tier 3) that lists which service is degraded and since when. In fixture mode show "Demo data" only. | 1440 light `/` |
| G7 | P2 | Steppers | Step labels are small and low contrast; the current step is hard to find. | Current step: label `--mx-fs-body`, weight 600, `--mx-ink`; done steps `--mx-ink-2` with a check mark; bar segments 4 px tall; the step line shows "Step 2 of 6: Export to Excel" at `--mx-fs-small`. | 1440 light `/load`, object detail |
| G8 | P2 | Touch targets at 390 px | Many links and buttons are under 32 px tall: Fix records 110, Runs 70, Objects 32, Load 24 (counted on the page). | At under 720 px: `.mx-btn`, `.mx-chip-btn`, `.mx-tab`, row links and `.mx-linkbtn` take `min-block-size: 2.75rem`; table rows `min-block-size: 2.75rem`. | `m-work.png`, `m-runs.png` |
| G9 | P2 | Text fields in light | Inputs use a grey fill that reads as disabled (sign-in password, Findings filters). | Enabled fields: `background: var(--mx-sheet); border: 1px solid var(--mx-line-strong); box-shadow: var(--mx-elev-inset)`. Only `:disabled` uses `--mx-well` with `--mx-ink-3`. | `m-findings.png`, 1440 light `/sign-in` |
| G10 | P2 | Numbers | Counts lack thousands separators in tables (3640, 2904) while KPIs have them (19,214). | Route every count through `fmt`. Add a unit test that scans fixtures for four-digit unformatted cells. | 1440 light `/work/findings`, `m-work.png` |
| G11 | P2 | Section navigation | Too many navigation rows before content: Monitor has a seven-button row, five tabs and object chips; People has five section buttons and four header actions; Rules has five equal header buttons. | One rule: a screen has at most one row of tabs (`.mx-tabs`) and one filter row. Sibling screens (Insights, Cost and owners, Score lens, Forecast, Value, Monitor, Controls) become the tab row; in-page views become a segmented control inside the first card. Header actions: one primary, one secondary, the rest in a "More" menu (`.mx-actionmenu`). | 1440 light `/monitor`, `/people`, `/rules`; `m-monitor.png` |
| G12 | P2 | Tables | Long text is cut with no way to read it; raw ids shown without description (Audit entity ids, Match `MATNR=000000000000005000`, Dry-run `material_master`). | Truncated cells get `title` plus the full text in the row detail. Every code renders as code plus description through the existing code-text helper: `MATNR 5000 · Hex bolt M12`, strip leading zeros for display, keep the full key in the tooltip and export. | 1440 light `/mdm/match`, `/admin/audit` |
| G13 | P3 | Top bar | No change of state when content scrolls under it. | `data-scrolled` state in A3. | 1440 light any |
| G14 | P3 | Footer line | Version footer is overlapped by the dock. | Solved by G2; footer sits inside `--mx-dock-clear`. | 1440 light `/` |
| G15 | P3 | `DESIGN.md` | Out of date against tokens. | Rewrite as in A2. | (code) |

### B1. Data consistency (fixture and derivation)

These are content-depth defects: one wrong number makes a buyer doubt every other number. Trace each to its source first (fixture value or derivation), then fix at the source.

| ID | Sev | Where | What is wrong | Exact fix |
| --- | --- | --- | --- | --- |
| D1 | P1 | Home and Objects | Home says "Objects 15" and "3 of 15 ready". Objects says "Objects 24, Ready 8, At risk 16", and its own subtitle says "3 of 15 objects are ready to load" and "15 objects, each at its newest run" above a card that says "24 objects by measured score". | Both screens read one summary. Decide the population (licensed objects with a run) and use it for the KPI strip, the subtitle and the spread card. Add a test that the three counts match. |
| D2 | P1 | Systems | "Healthy systems 0" beside two cards whose badge reads "Healthy, no sync in 7 days". | A system with no sync in 7 days is "Stale", tone warn, never "Healthy". KPI counts by the same status function as the badge. |
| D3 | P1 | Load, Monitor | Dates in the future against "Data as of 5 Dec 2026": Load "compared 26 Dec 2026"; Monitor "last 7 Dec 2026" and breach rows dated 7 Dec 2026. | Fixture dates derive from the fixture clock, never later than "data as of". Add a fixture test: no displayed date after the clock. |
| D4 | P1 | Object detail | Header "DQS 82" with badge "Held under 85", chart caption "Down 17 points in 30 runs" (29 at 390 px), Aletheia chip "Why is the score stuck at 70?", Fix records "Shown now 70". Four different stories for one object. | One score model per object: shown score, measured score and gate state come from one selector. Caption states first and last value ("From 87 to 70 over 30 runs"). Aletheia chips are built from the same selector. |
| D5 | P2 | Load | Ruler dots labelled 78, 86, 84 while tiles say 78.4, 86.1, 83.7. | One decimal everywhere on this screen. |
| D6 | P2 | Runs | "Shown" and "Measured" columns are identical on every row. | Hide "Measured" when equal on all rows and say so in the caption, or make the fixture carry a held object where they differ. |
| D7 | P2 | Home board | Every card in the Export column scores exactly 70. | Fixture: vary the scores so the board shows a real spread, and keep at least one card in each of the six columns (see H2). |
| D8 | P3 | Help | "Installed 0.1.1, latest 0.1.2" in the demo. | Fixture shows the current build as latest. |

### B2. Home (`/`), files `ui/screens/home/Flowboard.tsx`, `ui/kit/CycleBoard.tsx`, `ui/kit/ObjectCard.tsx`

| ID | Sev | Element | What is wrong | Exact fix | Ref |
| --- | --- | --- | --- | --- | --- |
| H1 | P1 | Object cards | Flat; thin ruler with a tiny sparkline and no gate marks; the only hover change is border colour. | Tier 2. Ruler 6 px tall with gate ticks at 70 and 85 and micro labels; score at `--mx-fs-title` weight 600 with tone; sparkline 64 by 20 px with an end dot; second line "Run 5 · +4 since last run" with tone; one action button full width. Whole card is the link (stretched), button stays its own target. | 1440 light `/`, `m-home.png` |
| H2 | P1 | Fix, Import, Re-score columns | Three of six columns show only "Nothing here". The board looks half empty. | Fixture per D7. For a truly empty column: recess stays, with a one-line reason and the next action ("No object is waiting for import. Import a workbook"), `--mx-ink-3`, no dashed box. | 1440 light `/` |
| H3 | P1 | Board at 390 px | The Pull column (one card) stretches to the height of the tallest column: a full screen of empty grey. Next column is cut mid-title, no snap, no sign of six steps. | `align-items: start` and scroll snap from A3. Add a six-dot step indicator under the board head (current column filled) that also jumps to a column. Column width `calc(100% - var(--mx-s6))` so the next column peeks by 32 px. | `m-home.png`, `m-home-2.png` |
| H4 | P2 | KPI strip | Tall tiles with dead space, no delta, no drill link. | A4: delta and link line on each; "Critical rules over limit 30" links to Findings filtered; "Held under 85" links to Objects filtered. | 1440 light `/` |
| H5 | P2 | Page head | Three caption lines of equal weight under the title. | One lead sentence at `--mx-fs-body` `--mx-ink`; the rest as a single meta row (`.mx-head-meta`) at `--mx-fs-small`. | `m-home.png` |
| H6 | P2 | Column heads | Step number, name and count have no hierarchy; no link between column and the stepper used elsewhere. | Head: step number in a 20 px circle (`.mx-step-n` style), name weight 600, count as a chip at the end. | 1440 light `/` |
| H7 | P3 | Card move | `data-moved` uses `mx-rise` only. | Keep, and add a 1 s `--mx-accent-soft` border fade on the moved card. | (code) |

### B3. Objects (`/o`), file `ui/screens/home/Objects.tsx`

| ID | Sev | Element | What is wrong | Exact fix | Ref |
| --- | --- | --- | --- | --- | --- |
| O1 | P1 | Counts | See D1. | D1. | 1440 light `/o`, `m-objects.png` |
| O2 | P2 | "How the scores spread" | Four full-width bars; zero categories take the same space as full ones; bands "90 or more / 70 to 90 / Under 70" do not match the product gates 70 and 85. | Replace with one histogram on the score ruler: x axis 0 to 100 in 5-point bins, gates at 70 and 85 drawn, bars toned by zone, click a bar to filter the table. Bands become "85 or more, 70 to 85, under 70, not scored". | 1440 light `/o` |
| O3 | P2 | Actions | Export is the only action. | Add search, filter chips by zone and by system, and a saved-view control in the table bar (`.mx-dt-bar`). | 1440 light `/o` |
| O4 | P3 | Table rows | Not obviously drillable. | Row hover `--mx-row-hover`, chevron at row end, whole row is the link. | 1440 light `/o` |

### B4. Sign-in (`/sign-in`), files `ui/auth/AuthFrame.tsx`, `ui/auth/auth.css`, `ui/kit/BrandArt.tsx`

| ID | Sev | Element | What is wrong | Exact fix | Ref |
| --- | --- | --- | --- | --- | --- |
| S1 | P1 | Brand art | A half disc and four dots on a line in a large empty dark panel. Reads as a placeholder. | Redraw `BrandArt` as the product's own picture: the score ruler with the 70 and 85 gates running the panel width, six cycle columns as recessed bands behind it, and three object cards (tier 2) at different points on the ruler, one crossing the 85 gate. Built from kit shapes and tokens, no gradients outside `tokens.css`, static under reduced motion, a slow one-time marker move otherwise. Under it, one line of proof copy and three figures from the product (rules, objects, clean-cycle steps). | 1440 light and dark `/sign-in` |
| S2 | P1 | Form card | No elevation; password field reads as disabled. | Card tier 2 with `--mx-r-panel`; fields per G9; primary button full width, 40 px tall. | 1440 light `/sign-in` |
| S3 | P2 | Dark primary button | Label contrast on `#7D9CFF` looks low. | Measure; the label must reach 4.5:1. If it fails, set `--mx-on-solid` in dark to `#0C0D12`. | 1440 dark `/sign-in` |
| S4 | P2 | 390 px | Card runs edge to edge with no gutter; brand art is dropped entirely. | 16 px gutter; show a 120 px tall crop of the art above the logo. | (code; not captured signed out at 390 px) |

### B5. Object detail (`/o/{system}/{module}`), files `ui/screens/object/ObjectFlowboard.tsx`, `ObjectModeSwitch.tsx`, `CleanFlow.tsx`, `ui/kit/RunLines.tsx`, `ScoreRuler.tsx`, `CountryGates.tsx`

| ID | Sev | Element | What is wrong | Exact fix | Ref |
| --- | --- | --- | --- | --- | --- |
| J1 | P1 | "Score by run" | At 1440 px a very thick zig-zag with large dots and oversized gate labels, no x axis in view; in dark it is a white scribble and the worst element in the product. At 390 px run numbers "471" and "500" collide with the dates. | G3, then: plot height `--mx-chart-h`; line 1.5 px `--mx-accent` (not ink); dots only on hover and on the last point; gate lines dashed with labels at the right; zone tint above 85 and below 70 at 6%; x axis dates only, run number moves to the tooltip. | 1440 light and dark object detail; `m-object-2.png` |
| J2 | P1 | Score story | See D4. | D4. | 1440 light object detail |
| J3 | P2 | Hero score | The ruler under the 82 has unreadable labels (about 3 px at 390 px). | G3. Ruler full card width, 8 px track, gate labels "70" and "85" at 11 px, marker with the score in a small tier 3 flag. | `m-object.png` |
| J4 | P2 | Severity tiles | Grey wells with no drill. | `.mx-stat` in recess per A4; each tile links to Findings filtered by severity; add a 4 px tone bar at the tile start. | `m-object-2.png` |
| J5 | P2 | "Fields holding this object back" | Rows do not look drillable. | Row hover, chevron, field code plus description, records count with separator, a 48 px inline bar of share. | 1440 light object detail |
| J6 | P2 | Tabs at 390 px | "More" wraps alone to a second row. | `.mx-objtabs` scrolls inline with a fade at the end; no wrap. | `m-object.png` |
| J7 | P3 | Mode switch | Manual and Auto have no hover or press. | A3 row for `.mx-mode-b`. | `m-object.png` |

### B6. Fix records (`/work`) and Findings (`/work/findings`), files `ui/screens/work/*`

| ID | Sev | Element | What is wrong | Exact fix | Ref |
| --- | --- | --- | --- | --- | --- |
| W1 | P1 | Findings filter row | "Save view" renders as a tall disabled-looking box; "Export" sits at another height and baseline; fields are grey. | One row, `align-items: end`, all controls `--mx-h-control`. "Save view" is a normal secondary button that is disabled until a name is typed. Move the row into the table bar (`.mx-dt-bar`), not its own card. | 1440 light and dark `/work/findings`, `m-findings.png` |
| W2 | P2 | Findings KPIs | Grey tiles; at 390 px two plus one orphan. | A4. | `m-findings.png` |
| W3 | P2 | Findings rule text | Cut with no tooltip. | G12. Rule id (mono) on line one, full rule text wraps to two lines, then cut with `title`. | 1440 light `/work/findings` |
| W4 | P2 | Fix records header | Mixes a text link, three buttons and a shortcuts control. | One primary ("Create load file"), "Export workbook" and "Import workbook" as secondary, the rest in More. | `m-work.png` |
| W5 | P2 | Fix records rule list | Counts without separators; items cut under the dock; "Value at risk" header wraps. | G10, G2; header `white-space: nowrap` with the unit in the caption. | 1440 light `/work` |
| W6 | P3 | Work analytics chart | Area chart with no axes. | Chart rules 2 to 5. | 1440 light `/work/analytics` |

### B7. Stewardship and People (`/people/*`), files `ui/screens/people/*`

| ID | Sev | Element | What is wrong | Exact fix | Ref |
| --- | --- | --- | --- | --- | --- |
| P1a | P1 | People table, objects column | Names run together: "Material masterMM purchasing 2 stewarded", "Business partnerAccounts payable 3 owned". | Render each object as a chip (`.mx-chips`), show two, then "+3" with a popover; the role count goes in its own column. | 1440 light `/people` |
| P2a | P2 | Navigation | Five section buttons plus four header actions. | G11. | 1440 light `/people` |
| P3a | P2 | Stewardship KPIs | Grey tiles without border. | A4. | 1440 light `/people/stewardship` |
| P4a | P2 | "By status" bars | All cobalt, full width. | Tone per status (open, in progress, overdue in stop tone, done in good tone), value labels at the bar end, click to filter. | 1440 light `/people/stewardship` |
| P5a | P3 | "Remind 31", "View" | Unstyled inline action; a lone control floating right. | `.mx-linkbtn` for the action; move "View" into the table bar. | 1440 light `/people` |

### B8. Match (`/mdm/match`), files `ui/screens/mdm/*`

| ID | Sev | Element | What is wrong | Exact fix | Ref |
| --- | --- | --- | --- | --- | --- |
| M1 | P1 | Record keys | Bare `MATNR=000000000000005000` with no description. | G12. Show both records side by side with `PairCompare`: description, key, the fields that differ highlighted, match score with its reasons. | 1440 light `/mdm/match` |
| M2 | P2 | Row actions | A primary "Merge" button on every row. | One primary per screen. Rows get a secondary "Review"; "Merge" lives in the review sheet and in the bulk bar for selected rows. | 1440 light `/mdm/match` |
| M3 | P2 | Object select | Native select at full width. | `--mx-h-control`, max 20 rem, in the table bar. | 1440 light `/mdm/match` |
| M4 | P3 | "Match rules" link | Unstyled. | `.mx-linkbtn` in the header actions. | 1440 light `/mdm/match` |

### B9. Load (`/load`), files `ui/screens/load/*`, `load/loadboard.css`

| ID | Sev | Element | What is wrong | Exact fix | Ref |
| --- | --- | --- | --- | --- | --- |
| L1 | P1 | "Three scores on one ruler" | Row labels at the far left, dots at the far right, a wide empty middle; zone labels "No-go, At risk, Go" collide with the "Source" row; at 390 px all labels are unreadable. | G3. Ruler domain starts at 50 (`data-compact` already exists) so the three marks spread. Each mark carries its own label and value in a flag beside the dot. Zone labels sit above the track, never in the row band. Draw the "lost in the load" span as a bracket between projected and actual with its value. | 1440 light `/load`, `m-load.png` |
| L2 | P1 | Date | See D3. | D3. | 1440 light `/load` |
| L3 | P2 | Values | See D5. | D5. | 1440 light `/load` |
| L4 | P2 | Stepper | Small, low contrast. | G7. | 1440 light `/load` |
| L5 | P2 | Wave list | Flat rows. | `.mx-wave` tier 2; each wave shows objects, records, gate state and blocker count; a blocked wave shows the reason and the fix link. | 1440 light `/load` |
| L6 | P3 | "Why they differ" | Text-heavy. | Lead with a diverging bar per rule (pass rate source against target), worst first; text moves to the row detail. | 1440 light `/load` |

### B10. Monitor and Insights (`/monitor`, `/insights/*`), files `ui/screens/insights/*`, `insights/monitorboard.css`

| ID | Sev | Element | What is wrong | Exact fix | Ref |
| --- | --- | --- | --- | --- | --- |
| N1 | P1 | Navigation | Three levels before content; at 390 px four rows. | G11: sibling screens become the one tab row (scrolling at 390 px); Feed, Objects, After a clean, Learned and Field shifts become a segmented control inside the first card; object chips become one select. | 1440 light `/monitor`, `m-monitor.png` |
| N2 | P1 | Dates | See D3. | D3. | 1440 light `/monitor` |
| N3 | P1 | Insights line chart | No y labels, no x dates, unlabelled forecast band. | Chart rules 2 to 4; band in `--mx-chart-band` with a legend entry "Forecast range". | 1440 light `/insights` |
| N4 | P2 | KPI strip | First tile tinted cobalt, others not. | A4: no tint unless in breach. | `m-monitor.png` |
| N5 | P2 | Table view controls | "View: Default", "Columns", "Comfortable rows" each styled differently. | All three are `.mx-chip-btn` in `.mx-dt-view`. | 1440 light `/monitor` |
| N6 | P2 | "Learned monitors" head at 390 px | "Acknowledge all low" wraps to two lines beside the title. | Card head stacks at under 720 px: title and caption, then actions in a row. | `m-monitor.png` |
| N7 | P3 | Learned monitor rows | Band and dot have no scale. | Min and max labels at the band ends at 11 px; tooltip with the usual range and this run. | 1440 light `/monitor` |

### B11. Reports (`/reports`), file `ui/screens/admin/ReportsD.tsx`

| ID | Sev | Element | What is wrong | Exact fix | Ref |
| --- | --- | --- | --- | --- | --- |
| R1 | P1 | Every card | All cards show a disabled "Needs a run first". The page has no header. It reads as an unfinished screen. | Add the page header and a KPI strip (reports built, last built, scheduled). Fixture carries a finished run, so cards are enabled. Each card shows a thumbnail of the first page (static SVG from kit shapes), last built date and by whom, format chips, and "Build" as secondary with "Open last" as link. When a run is really missing, one `.mx-state` at the top explains it once with a "Start a run" action; the cards stay readable. | 1440 light `/reports` |
| R2 | P3 | Chips | Redundant chips such as "board Board pack". | Show the label only. | 1440 light `/reports` |

### B12. Setup (`/setup`), file `ui/screens/setup/Setup.tsx`

| ID | Sev | Element | What is wrong | Exact fix | Ref |
| --- | --- | --- | --- | --- | --- |
| U1 | P1 | Licence modules | Ten full-width grey pill bars, one per row, mostly empty. Some rows show raw codes (`fi_gl FI general ledger`), others do not. | A table: Module, Objects, Rules, Status, with the module code in mono at `--mx-fs-micro` under the name on every row. Three or more columns of content, no pills. | 1440 light `/setup` |
| U2 | P1 | Primary button | "Confirm licence" sits under the dock. | G2, and put the primary action in a sticky footer bar (tier 1 with `--mx-elev-bar-up`) for each setup step. | 1440 light `/setup` |
| U3 | P2 | Stepper | Small. | G7. | 1440 light `/setup` |

### B13. Systems (`/s`, `/s/new`), files `ui/screens/systems/*`

| ID | Sev | Element | What is wrong | Exact fix | Ref |
| --- | --- | --- | --- | --- | --- |
| Y1 | P1 | Health | See D2. | D2. | 1440 light `/s` |
| Y2 | P2 | System cards | Flat; host URL wraps mid-string; action row mixes bordered and borderless buttons. | Tier 2. Host in mono, one line, middle-ellipsis, copy button. Actions: "Sync now" primary-secondary, "Test connection" secondary, the rest in More. Add a 14-day sync sparkline and the last sync result. | 1440 light `/s` |
| Y3 | P2 | KPIs | Grey tiles; "Latest sync 2 months ago". | A4; fixture sync within the last day. | 1440 light `/s` |
| Y4 | P3 | "Target of a paired move" | Unexplained checkbox. | Help text under the label and a link to the pair. | 1440 light `/s` |
| Y5 | P3 | Search | Full width, no icon. | Max 20 rem with the search icon, in a filter row. | 1440 light `/s` |
| Y6 | P2 | Connect form (code) | Field groups without containers. | Each group is a tier 1 card with a title; test result appears inline as a tone banner; primary action in the sticky footer bar. | (code) |

### B14. Runs (`/runs`), files `ui/screens/runs/*`

| ID | Sev | Element | What is wrong | Exact fix | Ref |
| --- | --- | --- | --- | --- | --- |
| X1 | P1 | Object chips | 24 chips wrap to three rows at 1440 px and fill the whole first screen (ten rows) at 390 px before any data. | One object select with search (`.mx-search` inside a popover), showing the chosen object and its last run. | 1440 light `/runs`, `m-runs.png` |
| X2 | P2 | Progress banner | Sits above the breadcrumb. | Move below the page header as the first card, or into the top bar as a compact progress chip that opens the run. | `m-runs.png` |
| X3 | P2 | Ruler column | Short bars, no gate marks. | Inline ruler 96 px wide with ticks at 70 and 85. | 1440 light `/runs` |
| X4 | P2 | Columns | See D6. | D6. | 1440 light `/runs` |
| X5 | P3 | A and B compare | Unlabelled buttons. | Label "Compare" with A and B as a segmented pick; `aria-label` on each. | 1440 light `/runs` |

### B15. Rules, Dry-run, Process design, files `ui/screens/rules/*`, `ui/kit/RuleBuilder.tsx`, `ui/screens/object-tabs/ProcessDesign.tsx`

| ID | Sev | Element | What is wrong | Exact fix | Ref |
| --- | --- | --- | --- | --- | --- |
| Q1 | P1 | Dry-run "Build a rule from fields" | The three selects render with no border or field chrome, only a label and a chevron. Looks broken. | Selects take the `.mx-input` field style (G9). `.mx-rb-r` is a recess row with the three fields on one line at 720 px and wider, stacked under it. | 1440 light `/rules/dry-run` |
| Q2 | P1 | Dry-run "Nothing tried yet" | Grey placeholder panel. | Show a worked example from the fixture: the rule in words, 5 sample records that fail with the failing value highlighted, the pass rate, and "Try it on your data". | 1440 light `/rules/dry-run` |
| Q3 | P2 | Rules header | Five actions of equal weight. | G11. | 1440 light `/rules` |
| Q4 | P2 | "Switched on 1,264 of 1,264" | The bar is nearly invisible. | 6 px bar in `--mx-good`, value label at the end; split by severity as a stacked bar with a legend. | 1440 light `/rules` |
| Q5 | P2 | Object name | Raw `material_master`. | G12: "Material master" with the code as a mono tag. | 1440 light `/rules/dry-run` |
| Q6 | P3 | Disabled primary | Very pale. | Disabled: `--mx-well` fill, `--mx-ink-3` label, no shadow. | 1440 light `/rules/dry-run` |
| Q7 | P2 | Process design (code) | Flow nodes drawn flat. | Nodes are tier 2; selected node takes the focus halo; edges 1.5 px `--mx-line-strong`. | (code) |

### B16. Admin and Help, files `ui/screens/admin/access/Scoring.tsx`, `admin/ops/Audit.tsx`, `Schedules.tsx`, `ui/screens/help/Help.tsx`, `admin/adminboard.css`

| ID | Sev | Element | What is wrong | Exact fix | Ref |
| --- | --- | --- | --- | --- | --- |
| A1x | P1 | Scoring threshold chart | Same layout fault as Load: labels left, dots far right. | Fix comes with L1 in the shared `ScoreRuler`. | 1440 light `/admin/scoring` |
| A2x | P2 | Scoring weights | Inputs stacked one per row in a narrow column. | Table: Dimension, Weight (input with a percent suffix), Share bar; a total row that turns to stop tone when it is not 100. | 1440 light `/admin/scoring` |
| A3x | P2 | Audit | Grey KPI tiles; loose filters; raw entity ids. | A4; filters in the table bar; G12 for ids. Keep the "chain intact" proof and make it a tone banner with the last verified time. | 1440 light `/admin/audit` |
| A4x | P2 | Help "What is new" | Dense paragraphs with bold dates. | A timeline (`.mx-timeline`): date, version chip, title, two-line summary, link to the release note. | 1440 light `/help` |
| A5x | P3 | Schedules (code) | Rows without next-run evidence. | Each row shows next run, last result with tone, and a 7-run strip. | (code) |

---

## C. Build batching

Six batches by file ownership. Batch 0 lands first; batches 1 to 5 then run in parallel and merge in number order.

**Before batch 0.** The eight open D branches all touch `ui/kit/kit.css`, `ui/tokens.css`, the i18n files and the fixtures. The finish work must start from a branch that already holds them (an integration branch, or main after they merge). Building on plain main would miss most of the screens listed here.

**Shared files.** `ui/tokens.css`, `ui/kit/**` and `DESIGN.md` belong to batch 0 only. `lib/api/v2/fixtures/index.ts` belongs to batch 5 only; a screen batch that needs a fixture change lists it in its pull request and batch 5 makes it. `lib/v2/i18n/{en,de,ja}.ts`: every batch may add keys, only at the end of its own section; conflicts there are additive, keep both sides. If a screen batch needs a kit class that batch 0 did not ship, it asks batch 0; it does not add screen-local CSS for a kit concern.

**Checks for every batch.** `npm run lint:tokens` passes with an empty allow list. `npm run lint`, `npm run typecheck` and the unit tests pass. The Playwright fixture suite with axe passes for the routes touched. Each touched screen is captured at 1440 px and 390 px in light and dark and attached to the pull request. Reduced motion is checked once per batch.

### Batch 0: tokens, kit, shell (first)

- Files: `frontend/ui/tokens.css`, `frontend/ui/kit/kit.css`, `frontend/ui/kit/{PlotLayer,ChartFrame,RunLines,ScoreRuler,WeeklyChart,ReadinessMap,ObjectCard,CycleBoard,Stepper,TabBar,ModeSwitch,PairCompare,WaveList,Kpi}*.tsx`, `frontend/app/(app)/Frame.tsx` (dock and tab bar behaviour), `frontend/DESIGN.md`, kit tests.
- Defects: all of A, G1 to G5, G7 to G9, G13 to G15, H1 (card), H3 (CSS part), J7, the shared part of L1 and A1x.
- Acceptance:
  1. `getComputedStyle` of `.mx-ocard` shows a box shadow in light and dark, and a different one on hover.
  2. At least one `:active` rule exists for each of `.mx-btn`, `.mx-ocard`, `.mx-tab`, `.mx-tabbar-i`.
  3. `grep -c -- "--mx-primary" ui/kit/kit.css` returns 0.
  4. "Score by run" text measures 11 px at 390, 768 and 1440 px; the line is 1.5 px at all three.
  5. At 390 px the current tab is cobalt, the bar has a shadow and `z-index: 16`, and no `.mx-dock` is displayed.
  6. At 1440 px the resting dock is at most 15 rem wide and expands on focus and on `/`.
  7. Dark Home: card fill is lighter than the column fill.
  8. `DESIGN.md` values equal `tokens.css` values.

### Batch 1: Home, Objects, sign-in, object detail

- Files: `ui/screens/home/*`, `ui/screens/object/*`, `ui/auth/AuthFrame.tsx`, `ui/auth/auth.css`, `ui/kit/BrandArt.tsx` (the one kit file this batch owns).
- Defects: H2, H3 (indicator), H4 to H7, O2 to O4, S1 to S4, J1 to J6.
- Acceptance: no "Nothing here" on Home in fixture mode; the 390 px board snaps per column and shows the step indicator; sign-in art shows ruler, gates and cards in both themes; dark sign-in button label contrast is 4.5:1 or more; every KPI on Home and Objects has a working link.

### Batch 2: Clean (Fix records, Findings, Stewardship, People, Match)

- Files: `ui/screens/work/*`, `ui/screens/people/*`, `ui/screens/mdm/*`, `app/(app)/work/findings/page.tsx`.
- Defects: W1 to W6, P1a to P5a, M1 to M4, G10 and G12 for these screens.
- Acceptance: Findings filter controls share one height and baseline at 1440 and 390 px; no count of 1,000 or more renders without a separator; People objects render as chips; Match shows description with key and exactly one primary button on the screen.

### Batch 3: Load, Monitor, Insights, Reports

- Files: `ui/screens/load/*`, `ui/screens/insights/*`, `ui/screens/admin/ReportsD.tsx`, `app/(app)/reports/page.tsx`. (`ui/screens/work/WorkAnalytics.tsx` stays in batch 2.)
- Defects: L1 (screen part) to L6, N1 and N3 to N7, R1, R2, G11 for Monitor.
- Acceptance: Monitor shows one tab row and one filter row before the first data; every time series has labelled y and x axes and a tooltip; Reports has a header and no disabled-only page in fixture mode; Load ruler marks do not overlap zone labels at 390 or 1440 px.

### Batch 4: Setup, Systems, Runs, Rules

- Files: `ui/screens/setup/*`, `ui/screens/systems/*`, `ui/screens/runs/*`, `ui/screens/rules/*`, `ui/screens/object-tabs/ProcessDesign.tsx`, `ui/kit/RuleBuilder.tsx` (the one kit file this batch owns), `app/(app)/setup/*`.
- Defects: U1 to U3, Y2 to Y6, X1 to X3, X5, Q1 to Q7, G11 for Rules.
- Acceptance: Dry-run selects have a visible field border and focus halo; Setup licence is a table with a code on every row; Runs shows data in the first 844 px at 390 px width; the Setup primary action is never covered.

### Batch 5: Admin, Help, fixtures and data consistency

- Files: `ui/screens/admin/access/*`, `ui/screens/admin/ops/*`, `ui/screens/help/*`, `ui/screens/people/AccessCard.tsx`, `lib/api/v2/fixtures/index.ts`, `lib/v2/help.ts`, fixture tests.
- Defects: D1 to D8, A2x to A5x, G6.
- Acceptance: new fixture tests pass: object counts equal on Home and Objects; no displayed date later than the fixture clock; system KPI equals the count of healthy badges; one score per object across header, chart caption, Fix records and Aletheia chips. Scoring weights show a total row.

### Order and time

| Step | Batch | Starts | Depends on |
| --- | --- | --- | --- |
| 1 | 0 | at once | integration branch |
| 2 | 1, 2, 3, 4, 5 | when batch 0 merges | batch 0 |
| 3 | One consistency pass: all routes at 1440 and 390 px, light and dark, against section B | when 1 to 5 merge | all |

If time runs short before the 22:00 freeze, the cut order is: all P1 items first across every batch, then P2, and P3 moves to the next release. Batch 0 and the D items are not cut.

## Top ten

1. G1: no raised tier; every card flat in light and dark.
2. G3 and J1: charts scale text and stroke with width; "Score by run" looks broken, worst in dark.
3. G2: the Aletheia dock covers content and primary actions, and duplicates the top-bar button on phone.
4. D1 to D4: numbers that contradict each other, and dates in the future.
5. G5: two KPI patterns on sibling screens.
6. Q1: Dry-run selects with no field chrome.
7. N3, L1, A1x, W6: charts without axes or with a broken ruler layout.
8. H2, R1, U1, Q2: placeholder-looking states.
9. G11, X1: navigation overload.
10. G4, H3: phone tab bar with no current mark, shadow or safe area; Home board without snap.

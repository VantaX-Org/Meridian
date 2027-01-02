# Meridian UI kit

Import everything from `@/ui/kit`. Builders use these instead of writing their own. Every component takes already-translated strings as props (no i18n inside the kit); translate with `t()` at the call site. See every component live at `/kit?fixture=1`. Style only with `--mx-*` tokens.

## Layout and shell
- `AppShell`: `{brand, sections, navLabel, user, userMenuLabel, menu, launcher?, aside?, children}`, the top bar, nav, user menu and Aletheia launcher.
- `PageHeader` (alias `Page`): `{title, context?, actions?}`, the one page h1.
- `Split`: `{left, right, leftLabel?, rightLabel?}`, two columns that stack on phone.
- `Card`: `{title, sub?, action?, children, className?, id?}`; with `id` the card is a jump target and takes the focus.
- `Tabs`: `{idBase, label, items: {id,label,badge?}[], value, onChange}`.
- `DetailPanel`: `{idBase, label, header, tabsLabel, tabs, value, onChange, children}`, header plus tabs plus body.
- `MasterList`: `{rows: MasterRow[], selectedId, onSelect, label}`, the rule list with severity and count.

## Overlays and feedback
- `Sheet`: `{open, onClose, label, closeLabel, children}`, side sheet on desktop, bottom sheet on phone.
- `SheetHost` and `useSheet()`: `SheetHost({sheets: Record<id,{label,render(arg)}>, closeLabel, children})`; `useSheet()` returns `{open(id, arg?), close, current}`. Register sheets in `ui/sheets.ts` (`SHEETS`).
- `ToastHost` and `useToast()`: `ToastHost({children, ms?})`; `useToast()` returns `push(message, tone?: "info"|"good"|"bad")`.
- `Confirm`: `{open, title, children?, confirmLabel, cancelLabel, onConfirm, onCancel, danger?}`, focus starts on Cancel, Escape cancels.
- `CommandPalette`: `{open, onClose, commands: {id,label,hint?,run}[], onAsk, label, placeholder, askLabel(q), emptyLabel}`. Mounted in `Frame` on Cmd or Ctrl+K; the last row asks Aletheia.
- `AletheiaProvider`, `useAletheia()`, `useAletheiaScope()`: the one shared chat. `useAletheia()` gives `{open, setOpen, scope, thread, ask, register}`.
- `AletheiaSheet`: `{labels: AletheiaLabels, ...}`, the chat view. Do not mount a second one; use `useAletheia()`.

## Data display
- `DataTable<T>`: `{columns: {key,label,render?,sort?,align?}[], rows, rowKey, label, selected?, onSelect?, height?, rowHeight?, expand?: {id,height,render}}`, virtualised, sortable, single select, sticky header, Up/Down/Home/End/Enter keys.
- `BarList`: `{items: {id,label,value,display?,sev?}[], label, max?}`.
- `SeverityPill`: `{sev, label}`.
- `FindingCard`: `{id, sev, sevLabel, title, reach?, flag?, facts?: {label,value}[], keys?: {label, shown, more?}, action?, intel?: FindingIntelView}`, one finding in the one shape every finding takes (severity, check id, what fails, reach, why it matters, fix, source, failing keys, and with `intel` the root cause, impact, predicted load failure and fix draft, each unknown with its reason when it cannot be filled; `useFindingIntel` in `ui/screens/work/findingIntel.tsx` builds it). Render a list in `<ul className="mx-findings">`.
- `SeverityStrip` (alias `SegBar`): `{tiles: {sev,label,rules,records}[], rulesLabel(n)}`.
- `StatTile` (alias `Tile`): `{label, value, note?, bar?, barTone?}`.
- `ScoreRing`: `{value, label, naLabel, size?}`.
- `ScoreRuler`: `{marks: {id, label, shown, measured?, tone?}[], labels, ariaLabel, from?: 0 | 50, width?}`. Gates at 70 and 85; a capped mark shows a hollow tethered mark at the measured score.
- `IntervalBar`: `{low, high, point?, floor?, target?, label}`, values 0 to 1. A measured interval drawn as a band on a 0 to 100 track with the point, the agreed floor and the target as rules; the band is green above the floor, red below it, amber across it. `label` carries the words.
- `AletheiaDock`: `{scope, placeholder, inputLabel, send, onAsk, onOpen}`. Pill at the foot of every screen; hands over to the one Aletheia sheet.
- `DimensionBars`: `{items: {key,label,value}[], naLabel}`.
- `DqsPair` (alias `PairBars`): `{rows: {key,label,value,note?}[], naLabel, reasons?}`, source, projected and actual DQS.
- `TrendArea` (alias `AreaSpark`): `{points: {axis,title,value}[], height?, label, emptyLabel}`.
- `FieldChip` (alias `Code`): `{code, description?}`, a code always shows its text beside it.
- `Stepper`: `{steps: {id,label}[], current, label, onStep?, jump?}`; with `jump` every step calls `onStep`, for a stepper that jumps to its cards on the page.
- `EmptyState` (alias `Empty`): `{heading, body?, action?}`. `ErrorState`: `{heading, body?, retryLabel?, onRetry?}`. `Skeleton`: `{lines?, label}`.

- `Badge`: `{children, tone?: "go"|"watch"|"stop"|"info"|"neutral"|"aletheia"}` (`good`/`bad` alias `go`/`stop`). Untoned it is a count beside a label (`Tabs` uses it); toned it is a status with its icon and word. `statusBadge(value)` in `lib/v2/status-vocab` gives the props for any backend status.
- `CodeView` (alias `YamlView`): `{text, label}`. `DiffView`: `{diff, label}`.
- `Timeline`: `{events: {id,at,title,note?}[], label}`, `at` already formatted.
- `Hairline`: `{items: {id,label,meta,pct|null,action?}[], label}`, one thin progress line per job.
- `Graph`: `{nodes, edges, layout: "columns"|"circle", label, onPick?}`.
- `CycleStepper`: `{step, labels, label}` over `CYCLE_STEPS` (pull, clean, upload, score, compare).
- `CommentsPanel`: `{items, listLabel, deleteLabel?, empty, composer?}`.
- `UndoToast`: `{message, actionLabel, onAction}`.

## Two-step sign-in and step-up (`ui/kit/mfa`)
Whole flows rather than parts, so they carry their own words through `t()` and call `lib/api/mfa.ts` themselves.
- `MfaEnrol`: `{onDone, onCancel?}`, set up two-step sign-in in three steps (password again; scan the QR code or type the key and type the first code; keep the ten recovery codes, with Copy and Download). The key and the codes are shown once; Done waits for "I have kept my recovery codes".
- `CodeForm`: `{onSubmit(code) => Promise<error | null>, submitLabel, allowRecovery?, busyLabel?, secondary?, autoFocus?}`, the code field (`autocomplete="one-time-code"`, numeric keypad) with a switch to a recovery code. The sign-in challenge, the step-up sheet and the enrolment use it.
- `QrCode`: `{rows, label}`, the module rows from the API drawn as one SVG path with its quiet zone, dark on light in both themes (`--mx-stage` on `--mx-stage-text`) so apps can read it.
- `StepUpHost`: mount once in the signed-in shell (`app/(app)/Frame.tsx`). It is the asker `lib/api/client.ts` calls when a request answers 401 with `X-Meridian-Step-Up: required`; the client repeats the request after a confirm. `StepUpBody` `{load, onRetry, onDone, onCancel}` is its body in each state (loading, error, code, password, single sign-on).

## Inputs
- `Textarea`: native textarea props plus `mono?`. `FileDrop`: `{accept, onFile, label, status?, file?}`; the browser's own control is hidden behind a localised "Choose a file" button that shows the focus, and `file` reads as its name and size.
- `CitedText`: `{text}`, text whose citation tokens ("[MO] p.70", "[CVI]", "[DDIC]") read as the source they name ("SAP Migration Objects guide, p. 70"), the full reference as the tooltip and, for [MO], a link to the PDF. `Cite`: `{doc, pages?}`, one of them.
- `Button`: `{variant?: "primary"|"secondary"|"ghost", tone?: "aletheia", href?, ...button props}`.
- `Chip`: `{selected, onClick, children, count?}`, a toggle filter chip.
- `Search`: `{value, onChange, label, clearLabel, placeholder?}`.
- `Field`: `{label, hint?, error?, children}`, wraps one control.
- `Input`: native input props. `Select`: `{options: {value,label}[], ...select props}`.
- `Toggle`: `{label, checked, onChange}`, a switch.

## Hooks
- `useTab(ids, fallback)`: the current tab kept in `?tab=`.
- `useStacked()`: true at 900px wide or less.

## D foundation (batch 0)

- Logo.tsx: Mark, Logo (token-coloured, follows light and dark).
- BrandArt.tsx: sign-in and empty-state artwork, pure SVG.
- ObjectCard.tsx, CycleBoard.tsx: six-step clean-cycle board and its cards.
- ReadinessMap.tsx, DqsTriple.tsx, Heatmap.tsx: score views.
- ModeSwitch.tsx: Manual/Auto per object, confirms Auto.
- PairCompare.tsx, WaveList.tsx, RuleBuilder.tsx.
- TabBar.tsx: bottom tab bar, used by AppShell via the `tabBar` prop below 720 points.
- DStates.tsx: nine states, one sentence and one action each.
- CountryGates.tsx: per-country gate bars.
Kit parts take translated strings as props; only DStates calls t().

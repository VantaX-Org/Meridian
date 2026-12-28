# Friction audit of v0.0.850

Author: NXT Meridian

Every journey of this folder and every Phase 2 screen walked through today's product, measured, and the friction
written down so each finding can be reproduced from its address and steps. Measured on 28 Dec 2026 against `main` at
v0.0.850, after the redesign of the interface and the six Phase 2 waves. The audit before this one measured v0.0.542;
what became of its findings is in [Since v0.0.542](#since-v00542).

## Method

- **Build**: the demo build of the frontend, `NEXT_PUBLIC_MERIDIAN_DEMO=1 npm run build`, served standalone
  (`npm run start:standalone`, port 3300). No backend: every read is answered from `lib/api/v2/fixtures` (`?fixture=1`),
  every `/api/v1` call is refused, as in the e2e specs.
- **People**: each role signs in as its own browser context with `?fixture=1&role=<key>` (the way
  `e2e/v2-roles.spec.ts` sets a role). Until this audit a client-side link dropped the role from the address, so the
  next page ran with the fixture's default permissions (F38). That is fixed, and every step below ran with the role's
  own permissions without a reload.
- **Sweep**: a Playwright script opened every page of `frontend/app/(app)` (121 addresses) at 1440 by 900 and 390 by
  844 as the platform administrator. For each it recorded the answer, the headings, every table with a sample row,
  controls without a name, fields without a label, sideways overflow, console errors, every link on the page (each
  link opened once), and at 1440 the serious and critical results of axe (WCAG 2.1 A and AA). Five addresses ran
  out of time in the sweep at 1440 (the lineage tab of an object, a rule page, process analytics, a system page and
  the exceptions sheet); each was opened and checked with axe on its own afterwards.
- **Walk**: a second script clicked each journey the way a person would, from the start screen, through visible
  controls only. It counted every click and list selection and the fields typed, and recorded the address after each
  step, the sheet that opened, and every control it could not find or found disabled, with the reason the control
  gave. The 36 journeys of [steps.json](steps.json) were walked at both widths, then one journey for each Phase 2
  feature (25 journeys, the table below). Chromium at 1440 by 900 and 390 by 844, light theme.
- **Keyboard**: on six pages the script pressed Tab from the top and recorded the first stop, the stops needed to
  reach the page content, and whether each stop showed a focus ring; it opened one sheet from the keyboard and
  recorded where the focus went, whether Tab stayed in the sheet, and whether Escape closed it.
- **Code**: where a control was refused or a hand-off was in doubt, the permission and the notice were read in the
  API as well as on screen. The file and line are in each finding.
- **What this audit did not measure**: server time (fixture mode answers at once); steps that need a state the
  fixtures cannot reach (an intent check on a drafted rule, a finished replay on real stored data, a load log
  compared after a mock load); the dark theme; a screen reader; and the narrative journeys end to end against a
  live system. The older findings that were not walked again are marked so in [Since v0.0.542](#since-v00542).
- **Screenshots**: `img/`, from the demo build, fixture data only.

## Measured clicks against targets

The journeys of [steps.json](steps.json) that carry a target, counted the way `e2e/journeys/budgets.spec.ts` counts
them (one click for each control the journey takes):

| Journey | Role | Target | 1440 measured | 390 | Meets target |
|---|---|---|---|---|---|
| `admin-setup` (users, roles) | Platform admin | 30 | 4 | 4 | Yes |
| `admin-connect-system` | Platform admin | 30 | 1 | 1 | Yes |
| `basis-fix-signin` | SAP Basis | 3 | 2 | 2 | Yes |
| `steward-accept-next-step` | Data steward | 5 | 3 | 2 | Yes |
| `owner-approve-batch` | Data owner | 4 | 3 | 3 | Yes |
| `lead-waves` | Programme lead | 12 | 2 | 2 | Yes |
| `lead-people` | Programme lead | 10 | 1 | 1 | Yes |
| `lead-reports` | Programme lead | 10 | 0 (opens on the address) | 0 | Yes |
| `auditor-rules` | Auditor | 12 | 3 | 2 | Yes |
| `auditor-audit-log` | Auditor | 12 | 1 | 1 | Yes |

The other 26 journeys of the file carry no target; all 36 reach their last step at both widths with no dead end.

One journey for each Phase 2 feature. The targets are proposed here (none existed); the count is from the start
screen to the last control named. At 390 every journey but Approvals costs one more click, because the destination
sits behind **More** in the phone bar (F74).

| Phase 2 feature (wave) | Role | Path | Proposed target | 1440 | 390 | Meets target |
|---|---|---|---|---|---|---|
| Decisions to review (W1) | Data steward | Clean, **Show the clean board**, **Decisions to review: n**, **Edited in SAP**, a row, **Keep the decision** | 5 | 6 | 7 | No: the chip sits behind **Show the clean board** (F55) |
| Records to judge (W1) | Data steward | Clean, **Show the clean board**, **To judge: n**, tick a record, **Real issue** | 4 | 5 | 6 | No (F55); **Real issue** shows only after a record is ticked (F59) |
| Replay a run (W1) | Auditor | Runs, the run, **More actions**, **Replay this run**, **Start the replay**, **See differences** | 5 | 6 | 7 | No, by one: the replay is under **More actions** |
| Stored data (W1) | Auditor | Runs, tab **Extract** | 2 | 2 | 3 | Yes |
| Precision floor (W2) | Platform admin | Rules, tab **Precision**, **Agree a floor**, **Agree the floor** | 4 | 4 | 5 | Yes |
| Key forecast (W2) | Programme lead | Load, **Key forecast**, the forecast, tab **Collisions**, **Decide**, **Close**, tab **Mapping**, **Check mapping** | 8 | 8 | 9 | Yes; **Agree** then waits for the unconfirmed groups, and says so |
| Description words, standards, units (W2) | Data steward | MDM, **Glossary**, tab **Description words**, **Description standards**, **Units** | 4 | 5 (3 to the first tab) | 6 | Yes for each tab |
| Open documents on a merge (W3) | Data owner | Approvals, the merge, **Approve** | 4 | 3 | 3 | Yes |
| Field usage (W3) | Programme lead | MDM, **Lineage**, tab **Field usage**, **Unused** | 5 | 4 | 5 | Yes; approving the exclusion is the owner's step |
| Process evidence (W3) | Programme lead | MDM, **Process**, tab **Health**, **Read now** | 4 | 4 | 5 | Yes |
| Dormant records (W3) | Data owner | Clean, **More tools**, **Cleaning queue**, tab **Plan**, **Open the list**, tick a record | 6 | 6 | 7 | Yes in clicks; five levels deep (F56) |
| Configuration values by behaviour (W3) | Data steward | Load, **Paired systems**, the pair, tab **Config** | 4 | 4 | 5 | Yes |
| Open documents on records with errors (W3) | Programme lead | Insights, **See the cost model**, **Cost and owners**, tab **Proven cost** | 3 | 4 | 5 | No: Insights has no link to Cost and owners (F58) |
| Load simulation (W4) | Programme lead | Load, **Migration runs**, the run, tab **Load simulation**, **Compare now** | 5 | 5 | 6 | Yes |
| Readiness forecast (W4) | Programme lead | Load, **Waves**, the wave, **Organisational unit**, **Object**, **Will miss** | 5 | 6 | 7 | No, by one (the count includes both groupings) |
| Stage plan (W4) | Programme lead | Load, **Review the load order** | 2 | 2 | 3 | Yes |
| Cutover runbook (W4) | Programme lead | Load, **Approve the move**, tab **Cutover runbook**, **Build from the load order** | 5 | Blocked at 3 | Blocked at 4 | No: the lead's role is refused (F57) |
| Evidence pack (W4) | Programme lead | Load, **Migration runs**, the run, tab **Load files**, the file, **Verify now** | 6 | 6 | 7 | Yes |
| Signing key (W4) | Platform admin | Setup, **Sign-in and SCIM**, **Rotate** | 3 | 3 | 4 | Yes |
| Sample review of a learned rule (W5) | Data steward | Rules, tab **Learned**, **Review a sample**, an answer for each record, **Finish review** | 5 | 4, then one click for each record | 5 | Yes to the sheet; **Finish review** names how many records still need an answer |
| Intent check (W5) | Data steward | Rules, **Write a rule**, describe it, **Draft the rule** | 4 | 3 and one field | 4 | Yes to the draft; the check itself needs a backend, not measured |
| Attributes found in text (W5) | Data steward | Objects, the object, tab **Fixes**, **Review** | 5 | 4 | 5 | Yes |
| Changed records of a contract (W5) | Data steward | People, **Contracts**, the contract, tick a record, **Waive** | 5 | 5 | 6 | Yes; **Waive** shows only after a record is ticked (F59) |
| Rule packs, layers, trusted keys (W5) | Platform admin | Setup, **Settings**, scroll to the three cards | 4 | 2 | 3 | Yes in clicks; the cards are at the foot of a long page (F61) |
| Rebuild and check a report (W6) | Platform admin | Reports, **Rebuild and check** | 3 | 2 | 3 | Yes |

Every Phase 2 feature is now a journey in [steps.json](steps.json) (25 added, F53), so `e2e/v2-journeys.spec.ts`
fails when one of them loses its way in.

**Keyboard**: on all six pages the first Tab stop is **Skip to content**, every stop shows a focus ring, and without
the skip link the content is 25 stops away (the rail). A sheet opened from the keyboard did not take the focus, and
closing it did not give the focus back; both are fixed (F75). Tab still leaves an open sheet for the page behind it
(F76).

**Sweep**: no control without a name, no field without a label, no console error on any of the 121 pages at either
width. Three links did not answer: one dead link (F36) and the two reference downloads of the process designer, which
need a backend. The axe results are F43, F44, F45, F65 and F66.

## Findings

Severity: **Blocks** the journey (it cannot be completed as intended, or completes wrongly), **Slows** it (extra
clicks, a detour, a wait, knowledge the person must bring), **Polish** (wording, consistency, layout). Fix size:
**S** a day or less, **M** up to a week, **L** more. **Status**: *Fixed* in the change that carries this audit, or
*Proposal* (a design or permission decision, listed for the owner of the screen).

All addresses take `?fixture=1&role=<key>` on the demo build; on a live tenant drop `fixture` and sign in as the role.
Paths under "Code" are relative to `frontend/` unless they start with `api/` or `docs/`.

| ID | Journey | Steps | Screen | What happens | What should happen | Severity | Fix | Code | Status |
|---|---|---|---|---|---|---|---|---|---|
| F36 | First live week | As `platform_admin` open `/setup`, **See an example object** | `/setup` | The link opens `/o/material_master`: "There is nothing at this address". | The link opens the object in the system that holds it. | Blocks | S | `ui/screens/setup/Setup.tsx:175` | Fixed |
| F37 | Every role, demo build | Open `/`, **Open system** or **Review changes** under **What to do next** | `/` | Both land on "System not found": the fixture's addresses named systems no fixture has. | The next step opens the system it names. | Slows | S | `lib/api/v2/fixtures/attention.ts:14` | Fixed |
| F38 | Every role, demo build | Open any page with `&role=<key>`, follow any link | every page | The link drops `role` from the address; the next page runs with the default permissions, so a control the role is refused looks allowed (the cutover runbook, F57, read as open to the lead). | A link keeps the role and persona it was opened with. | Slows | S | `lib/api/v2/fixture.ts:93` | Fixed |
| F39 | Monthly governance | Open `/mdm/glossary`, open a term | `/mdm/glossary/{id}` | The rules of the term show a pass rate of "9,411%" (a percentage multiplied by 100 again) and rule numbers without their text. | "94%", and each rule number with its text beside it. | Slows | S | `ui/screens/mdm/catalogue/TermDetail.tsx:40` | Fixed |
| F40 | All Phase 2 journeys | Open each table named under Code | several | A code stands alone in a table: rule numbers in the replay differences, the overrides of a rule layer and the decisions of a record; `TABLE.FIELD` in field usage, the changed records of a contract, the judged values of a record to judge, the changed fields of a decision and the records predicted to fail; the object of a glossary owner; "material_master" as the producer of a contract. | Every code has its text beside it. | Polish | S | `ui/screens/runs/Replays.tsx:99`, `ui/screens/rules/RuleW5Cards.tsx:118`, `ui/screens/work/sheets.tsx:45`, `ui/screens/mdm/catalogue/FieldUsage.tsx:88`, `ui/screens/people/ContractRecords.tsx:63`, `ui/screens/work/TeachQueue.tsx:86`, `ui/screens/work/decisionText.ts:23`, `ui/screens/load/ShadowLoad.tsx:39`, `ui/screens/mdm/catalogue/GlossaryScreen.tsx:80`, `ui/screens/people/Contracts.tsx:168` | Fixed |
| F41 | All Phase 2 journeys | Open **Agree a floor**, **New forecast**, **Decide**, **Change**, **Open the list** (dormant), a decision to review, **Add a word**, **Replay this run** | the sheet | The sheet opens with **Close** and fields, and no title: the person who arrives by a link cannot tell which sheet it is. | Each sheet starts with its name. | Polish | S | `ui/screens/rules/RuleSheet.tsx:92`, `ui/screens/load/KeySheets.tsx:54`, `ui/screens/work/Dormant.tsx:87`, `ui/screens/work/DecisionReviewSheet.tsx:36`, `ui/screens/mdm/catalogue/Wording.tsx:168`, `ui/screens/runs/sheets.tsx:208` | Fixed |
| F42 | Rule packs | As `platform_admin` open `/admin/settings`, scroll to **Regions and countries**, **Export a rule pack**, **Trusted keys** | `/admin/settings` | **Add the layer**, **Export and sign** and **Trust this key** are disabled with no reason. | A disabled button says what it waits for ("Fill in the fields above first."). | Polish | S | `ui/screens/admin/access/RulePackPanel.tsx:60` | Fixed |
| F43 | Monthly governance | Open `/monitor` or `/monitor/controls` | the dark page header | The section links (Insights, Cost and owners, Score lens, Forecast, Value, Controls) have a contrast of 3.0 to 1 on the dark header, and the reading line of the chart with **Show as table** 1.9 to 1: close to invisible. | The header's own light text colour, 4.5 to 1 or more. | Slows | S | `ui/kit/kit.css:949` | Fixed |
| F44 | New master data request | Open `/requests/new` or `/requests/workflows` | the tabs | Each tab names a panel (`aria-controls`) that is not on the page, so a screen reader cannot move from the tab to its content. | The content sits in the panel the tab names. | Polish | S | `ui/screens/requests/RequestNewScreen.tsx:85`, `ui/screens/requests/WorkflowsScreen.tsx:113` | Fixed |
| F45 | Find, fix, approve, send; Lineage | Open `/work/proposals`, the **Lineage** tab of an object, or the usage of a reference list | the figures at the top | The figure tiles are list terms outside a list, which a screen reader reads without their labels. | The tiles sit in a description list. | Polish | S | `ui/screens/clean/Remediation.tsx:144`, `ui/screens/object-tabs/Blast.tsx:35`, `ui/screens/mdm/catalogue/RefUsageView.tsx:25` | Fixed |
| F46 | Every role, demo build | Open any page at 901 wide or more | the "Demo data" bar | The start of the bar, with the words "Demo data", is hidden behind the rail. | The bar starts where the page does. | Polish | S | `ui/kit/demobar.css:5` | Fixed |
| F47 | Monthly governance | Open `/insights` at 1440 | **SAP settings behind the findings** | A long rule text does not wrap, so the page scrolls sideways by 127 pixels. | The rule text wraps in its column. | Polish | S | `ui/screens/insights/fusion/InsightsFusion.tsx:183` | Fixed |
| F48 | Monthly governance | Open `/insights/analytics` at 390 | **Score by quality dimension**, **Rule effectiveness** | Both tables are wider than the phone and the page cuts them off: four of the seven dimension columns cannot be reached. | A wide table scrolls inside its card. | Slows | S | `ui/screens/insights/fusion/fusion.css:65` | Fixed |
| F49 | Audit | Step 7.4: open `/o/{system}/{object}/records/{key}` | the record page | **Decisions on this record** shows only in the record sheet; the record page, where the journey sends the auditor, has no decisions. | The record page lists the decisions as the sheet does. | Slows | S | `ui/screens/object-tabs/Record.tsx:157` | Fixed |
| F50 | Find, fix, approve, send; Migration wave; Monthly governance | Follow steps 6.1, 5a.4, 5a.5, 5a.6, 6.4, 6.6 as written | the journey documents | Four addresses in the journeys do not exist (`/work/clean`, `/work/cleaning`, `/load/pair`) or do not show the card named (`/insights` for open documents on records with errors); one step gives the owner an action only the lead may take. | The journeys name the address and role that work. | Slows | S | `docs/journeys/find-fix-approve-send.md:124`, `docs/journeys/migration-wave.md:81`, `docs/journeys/monthly-governance.md:83` | Fixed |
| F51 | Find, fix, approve, send | Open `/work/queues` when no object has its own mode | **Clean mode by object** | The card shows a table header and no rows. | An empty state: every object follows the default mode. | Polish | S | `ui/screens/work/Queues.tsx:118` | Fixed |
| F52 | Migration wave; Find, fix, approve, send | Open `/load/runs/{id}`, tab **Load simulation**, with one check that could not run; open `/work/queues` with one rule waiting | **Not evaluated**; **My queue** | "1 checks could not run" and "1 rules wait for your sample review". | "1 check could not run", "1 rule waits for your sample review". | Polish | S | `ui/screens/load/ShadowLoad.tsx:82`, `ui/screens/work/Queues.tsx:164` | Fixed |
| F53 | All Phase 2 journeys | Read `docs/journeys/steps.json` | the walked journeys | None of the Phase 2 features is in a walked journey, so nothing fails when one loses its way in. | Each feature is in a journey the e2e suite walks. | Slows | S | `docs/journeys/steps.json` | Fixed (25 journeys) |
| F54 | Every role, at 390 | Open `/` at 390 | Home | The phone home shows the score, **Start load** and the object list. **What to do next** is not there, so no role sees its next step, and a steward is offered **Start load** ([screenshot](img/phone-01-home_390.png)). | The first of the role's next steps above the object list. | Slows | M | `ui/screens/home/Flowboard.tsx:98` | Proposal |
| F55 | Find, fix, approve, send | Steps 6.1 and 7.4: open `/work` | Fix records | **To judge: n** and **Decisions to review: n** are on the clean board, which is closed until **Show the clean board**. A steward who does not open the board never learns that records wait to be judged. | The two counts in the header of Fix records, or in **What to do next**. | Slows | S | `ui/screens/work/fix/FixScreen.tsx:178`, `ui/screens/work/CleanBoard.tsx:169` | Proposal |
| F56 | Migration wave; Monthly governance | Steps 5a.4 and 6.4: Clean, **More tools**, **Cleaning queue**, tab **Plan**, **Open the list** | the dormant records sheet | Dormant records are five levels deep, in a sheet opened from a tab of another sheet, with no address of their own. | A link from the load plan and from the wave, and an address (`?open=dormant-records`) the journeys can name. | Slows | S | `ui/screens/work/CleaningPlan.tsx:85` | Proposal |
| F57 | Migration wave | Step 7.6: as `programme_lead` open `/load/go-live`, tab **Cutover runbook** | **Build from the load order**, **Add a step** | Both are refused: "Your role cannot change settings." The runbook needs the manage settings permission, which the lead does not hold, and the journey gives the step to the lead ([screenshot](img/p2-cutover-01-lead-refused_1440.png)). | A decision: a narrower permission the lead holds for the runbook, or the journey names the administrator. The journey now names both. | Blocks | S | `ui/screens/load/Cutover.tsx:55`, `api/routes/cutover.py:141` | Proposal |
| F58 | Monthly governance | Step 6.6: open `/insights` | the tabs of Insights | Insights offers **Findings and causes**, **Analytics** and **Reports**. Cost and owners, Score lens and Forecast have no link there; the way in is **See the cost model** at the foot of a card, then the section links of that page. Open documents on records with errors is four clicks from the start screen. | The section links on Insights itself. | Slows | S | `ui/screens/insights/fusion/FusionShell.tsx:18` | Proposal |
| F59 | Find, fix, approve, send; Monthly governance | Open `/work/queues?teach=all`, the dormant records sheet, or the changed records of a contract | the table | **Real issue**, **Not an issue**, **Propose to leave out** and **Waive** appear only after a record is ticked. Nothing on the screen says so; the journeys said "**Real issue** on one record". | One line above a table with actions on ticked rows ("Tick records to act on them"), from the table component. | Slows | S | `ui/kit/DataTable.tsx:86` | Proposal |
| F60 | Every role, at 390 | At 390 touch a disabled button: **Draft the rule**, **Finish review**, **Raise exception**, **Make the batch**, **Sign off**, **Agree** | several | The reason a button is disabled is a tooltip. A phone has no hover, so the person sees a dead button. | The reason as a line under the button when it is disabled. | Slows | M | `ui/kit/Button.tsx` | Proposal |
| F61 | First live week; Rule packs | As `platform_admin` open `/admin/settings` | Settings | Eleven cards on one page; **Regions and countries**, **Export a rule pack**, **Import a rule pack** and **Trusted keys** are the last four and have no entry in Setup. Five buttons all read **Save** (was F05). | Rule packs on their own page under Setup; each save button names what it saves. | Slows | M | `ui/screens/admin/access/Settings.tsx:93` | Proposal |
| F62 | Migration wave | Step 5a.5: as `data_owner` tick a dormant record | **Propose to leave out** | Refused with "Your role cannot ask Aletheia for proposals.", the sentence of the analyse permission, for an action that asks Aletheia nothing. | A reason that names the action: "Your role cannot propose records to leave out." | Polish | S | `lib/permissions.tsx:161` | Proposal |
| F63 | All | Open any sheet | the sheet component | A sheet has a name for screen readers and none on screen; each sheet has to draw its own title, and eight Phase 2 sheets did not (F41). | The sheet component shows its name beside **Close**; the sheets that draw their own drop it. | Polish | M | `ui/kit/Sheet.tsx:24` | Proposal |
| F64 | Migration wave; Monthly governance | Open `/load/keys/{id}` tab **Mapping**; `/monitor`; `/load/runs/{id}` tab **Load simulation** | several | Codes still alone: material types `ROH` and `HAWA` and the raw "material:ROH" in the check of the mapping; the cadence `0 1 * * *` on Monitor; the SAP message "M3 190" without its text. | The field chip looks the text up itself when none is passed, a cadence reads "Every day at 01:00", a message number carries its text. | Polish | S | `ui/screens/load/KeyForecastTabs.tsx:166`, `ui/screens/insights/Monitor.tsx:123` | Proposal |
| F65 | Find, fix, approve, send | Select a row in `/work/findings`, `/mdm/match` or the Rules tab of an object | the severity word on the selected row | **High** and **Medium** have a contrast of 4.4 to 1 on the selected row's tint; 4.5 is the minimum. | Slightly darker severity colours, or a lighter tint. | Polish | S | `ui/tokens.css:27` | Proposal |
| F66 | By object | Open `/o`, `/mdm/match/{id}` | the previous-to-latest map, the match graph | A picture (`role="img"`) holds links that take the focus, which a screen reader does not announce. | The picture is a group, or the links sit beside it. | Polish | M | `ui/kit/PrevLatestMap.tsx:14`, `ui/kit/Graph.tsx:56` | Proposal |
| F67 | Find, fix, approve, send | Open `/work`, **Show the clean board** | Fix records | The page then has two main headings ("Fix records", "Clean cycle") and two breadcrumb trails. | The board without its own page header when it is shown inside Fix records. | Polish | S | `ui/screens/work/fix/FixScreen.tsx:192`, `ui/screens/work/CleanBoard.tsx:165` | Proposal |
| F68 | Monthly governance | Open `/runs/compare` (it moves to `/run/compare`) | Compare | "This could not be loaded" with **Try again**, because no runs were chosen. | Two lists to choose the runs from. | Slows | S | `ui/screens/runs/CompareBoard.tsx:43` | Proposal |
| F69 | All | Open `/load/keys/unknown`, `/work/findings/unknown` | the error | "The forecast could not be loaded" or "This could not be loaded", with no heading and no way back. Ten screens use the sentence "This could not be loaded" without saying what. | "This forecast does not exist" with a link to the list; an error names what it could not load. | Polish | S | `ui/screens/load/KeyForecast.tsx:40` | Proposal |
| F70 | Audit | Open `/runs?view=extract` by its address | the headline | "No run has started yet." above a tab that lists stored data of runs: the headline counts only after the **Runs** tab was shown. | The headline counts the runs on every tab. | Polish | S | `ui/screens/runs/Runs.tsx:246` | Proposal |
| F71 | Demo build | Open `/load`, `/load/move`, `/map/process`, `/work/findings`, `/work/queues` | several | The demo shows errors and raw values where fixtures are missing: "the move plans could not be loaded" twice on Load, the process models, "Generated rule BP-ADDR-004, its text is not in the rules library", people as `u-me` and `u-2`, and a comparison of a load log under "No load log yet". | Fixtures for these reads, so the demo and the help recordings show the screens filled. | Polish | S | `ui/screens/load/LoadTabs.tsx:58` | Proposal |
| F72 | All, at 1440 | Scroll a long table to the foot of the page | **Ask Aletheia** | The Ask Aletheia field floats over the last cells at the right of the page. | Room under the page content for the field. | Polish | S | `ui/kit/kit.css:349` | Proposal |
| F73 | All | Read `docs/journeys/README.md` and the seven journeys | the journey documents | They describe the previous interface: the Landscape, the map, the inspector, `?open=` addresses and a next-step button per role. The addresses still open (old links are moved on), and the controls named are gone. | The seven journeys rewritten against the rail, Home's **What to do next** and the pages of today; this audit corrects only the steps it walked (F50). | Slows | L | `docs/journeys/README.md:66` | Proposal |
| F74 | Every role, at 390 | Open any page at 390 | the phone bar | The bar holds Home, Findings, Approve, Aletheia and **More**; Clean, MDM, Load, Rules and the rest are in **More**, one more click on every journey ([screenshot](img/phone-03-more-menu_390.png)). | The bar follows the role: a steward gets Clean, a lead gets Load. | Polish | M | `ui/kit/MobileTabBar.tsx:21` | Proposal |
| F75 | All, keyboard | Focus **Agree a floor** on `/rules?view=precision`, press Enter, then Escape | any sheet | The sheet opens and the focus stays on the button behind it; after Escape the focus is not on the button that opened the sheet. | The focus moves into the sheet and comes back to the opener. | Slows | S | `ui/kit/Sheet.tsx:14` | Fixed |
| F76 | All, keyboard | Open a sheet, press Tab past its last control | any sheet | Tab walks into the page behind the open sheet. | The page behind is inert while a sheet is open. | Polish | S | `ui/kit/Sheet.tsx:24` | Proposal |

Counted: 41 findings in this audit. **Blocks** 2 (1 fixed), **Slows** 18 (9 fixed), **Polish** 21 (9 fixed).

## Top 15

Ranked by how often the journey runs, how many people it stops, and the severity. The fixed findings are left out.

| Rank | ID | Severity | Finding | Fix |
|---|---|---|---|---|
| 1 | F57 | Blocks | The programme lead cannot build or change the cutover runbook the journey gives them | Decide: a narrower permission for the lead, or the administrator's step (S) |
| 2 | F54 | Slows | The phone home shows no next step for any role | The first next step above the object list (M) |
| 3 | F55 | Slows | Records to judge and decisions to review are counted only on a board that is closed by default | The two counts in the header of Fix records (S) |
| 4 | F59 | Slows | Actions on ticked rows are invisible until a row is ticked | One line from the table component (S) |
| 5 | F58 | Slows | Insights has no link to Cost and owners, Score lens or Forecast | The section links on Insights (S) |
| 6 | F60 | Slows | On a phone a disabled button gives no reason | The reason as a line under the button (M) |
| 7 | F73 | Slows | The journey documents describe the previous interface | Rewrite the seven journeys (L) |
| 8 | F56 | Slows | Dormant records are five levels deep with no address | A link from the load plan and an address (S) |
| 9 | F61 | Slows | Rule packs sit at the foot of Settings; five buttons read **Save** | Their own page; named save buttons (M) |
| 10 | F68 | Slows | `/runs/compare` opens on an error | Offer the two runs to choose (S) |
| 11 | F63 | Polish | A sheet shows no name unless it draws one | The sheet component shows its name (M) |
| 12 | F74 | Polish | The phone bar is the same for every role | The bar follows the role (M) |
| 13 | F64 | Polish | Codes without text in the key mapping, Monitor and the load simulation | The field chip looks its text up (S) |
| 14 | F76 | Polish | Tab leaves an open sheet | The page behind is inert (S) |
| 15 | F62 | Polish | "Your role cannot ask Aletheia for proposals." on an action that asks Aletheia nothing | A reason that names the action (S) |

## Since v0.0.542

The interface was rebuilt between the two audits: the Landscape, the map and the inspector are gone; a rail, Home with
**What to do next**, and a page for each object, run, wave and system replaced them. The findings of the first audit
keep their numbers, because the journeys link to them. Each was checked on the screen or in the API where that took
one step; the rest are marked **Not walked again** and stay open until someone does.

| ID | Finding at v0.0.542 | At v0.0.850 | Evidence |
|---|---|---|---|
| F01 | SAP Basis and the SAP team were invited after their steps | Closed | `docs/live-deployment-checklist.md:49` invites both in section 3 |
| F02 | No visible **Connect a system** once a system exists | Closed | `/s` carries **Connect a system** in its header |
| F03 | Three rules to prove are found by reading each rule | Not walked again | |
| F04 | The reconciliation workbook holds the top ten rules, not the chosen ones | Not walked again | |
| F05 | Eight save buttons on Settings | Open | Five buttons, all labelled **Save**; carried as F61 |
| F06 | A batch waiting for approval notifies nobody | Closed in the API | `api/services/handoff_notices.py:186` (`batch_waiting`); not exercised without a backend |
| F07 | **Send back** and **Approve** do not tell the steward | Closed in the API | `api/services/handoff_notices.py:252` (`batch_decided`); not exercised |
| F08 | **Send to SAP** only downloads a file and marks the records sent | Closed in the API | `api/services/handoff_notices.py:291` and `:321` (waiting for the load, loaded, a named loader); the screen was not walked with a backend |
| F09 | The next run does not report back on a batch | Closed in the API | `api/routes/remediation.py:330` counts the records still failing per batch; the screen was not walked |
| F10 | No chip for approved, sent or fixed records | Closed | Approvals lists the batches by status: waiting for approval, approved, sent to SAP |
| F11 | Two wordings for the steward's next step | Superseded | Home's **What to do next** replaced the role button; `steward-accept-next-step` measures 3 against 5 |
| F12 | Changes with no new value can be approved and sent | Not walked again | |
| F13 | Two formats for record keys | Not walked again | |
| F14 | The lead's next step opens Work on every object | Not walked again | `lead-no-go` reaches its last step; the filter was not checked |
| F15 | **Edit** on one wave opens all three | Closed | Each wave has its own page, `/load/waves/{id}` |
| F16 | Two thresholds with two names | Not walked again | |
| F17 | The guides say the certificate is "not yet" | Closed | The sentence is no longer in `frontend/docs/guide` |
| F18 | The certificate refusal is a toast | Not walked again | |
| F19 | Readiness "—" and 0 records blocked for a no-go object | Not walked again | |
| F20 | Basis's next step extracts a system whose credentials are refused | Closed | Home offers **Open system** for the refused sign-in |
| F21 | Eight clicks from a refused credential to fixed and retried | Closed | `basis-fix-signin` measures 2 against 3 |
| F22 | The same refusal listed twice | Not walked again | |
| F23 | Schedule rows are text, with no add action | Closed | The Extractions tab of a system has **Add schedule**, disabled with its reason until the domain is typed |
| F24 | The Basis home tables are cut at 390 | Superseded | The Basis home is gone |
| F25 | No person filter in the audit log for the auditor | Changed | `ui/screens/admin/ops/Audit.tsx:66` has the filter; whether the auditor's role receives the names was not checked without a backend |
| F26 | The exceptions export holds 12 of 48 rows | Not walked again | |
| F27 | Administration hides Work, Runs and People | Superseded | The rail is on every page |
| F28 | The Work controls fill the first phone screen | Superseded | Fix records replaced the screen; no sideways overflow at 390 |
| F29 | The lead cannot set up a digest or ask for access | Closed | People links **Digests** for the lead; `api/services/handoff_notices.py:342` notifies on an access request |
| F30 | Overdue counts are not links; no **Remind** | Partly closed | People has **Remind**; the overdue links were not checked |
| F31 | No score trend month on month | Not walked again | |
| F32 | Two totals that are not reconciled | Not walked again | |
| F33 | The status strip covers the foot of the phone screen | Superseded | The strip is gone |
| F34 | The phone inspector costs a **Close** on every move | Superseded | No inspector; a sheet rises from the foot of the screen |
| F35 | No wave headings, **Edit** or gate at 390 | Closed | `/load/waves` at 390 lists the waves with **New wave** |

Of the 35: 14 closed (4 of them in the API only), 1 partly closed, 1 changed, 6 superseded by the redesign, 1 open,
12 not walked again.

New since v0.0.542 and walked here for the first time: the 21 Phase 2 features, the phone bar, the rail and every
sheet. Their findings are F36 to F76 above.

## Dead ends, back paths, URLs to know, silent hand-offs, waits and leaving Meridian

- **Dead ends** (a step with no forward action): F57 (the lead at the cutover runbook), F68 (`/runs/compare`), F69
  (an unknown forecast or finding), and until this change F36 (the example object).
- **Missing back paths**: F69 (an error with no link to the list); F56 (a sheet opened from a sheet: **Close**
  returns to Fix records, not to the plan).
- **A URL or control the person must know**: F55 (**Show the clean board** to see what waits), F58 (**See the cost
  model** to reach Cost and owners), F56 (the dormant records have no address), F59 (tick a row to see the actions).
- **Hand-offs with no notification**: none found on screen in this audit; F06 to F09 are closed in the API and were
  not exercised without a backend. The second approver of a merge, the owner of a field exclusion and the owner of
  dormant records each wait on a list (Approvals, Field usage, the dormant sheet); whether each is told was not
  checked.
- **Unclear labels**: F62 (a reason about Aletheia on another action), F61 (five buttons that read **Save**), F52
  (fixed), F40 and F64 (codes without text).
- **Waits** the product names: a replay ("Start the replay", then the row appears under **Replays**), a forecast
  (**Run forecast**), a field and document read (**Read now**), a rebuild and check of a report. None were measurable
  without a backend.
- **Leaving Meridian**: the load log of a mock load (uploaded under **After the mock**), the signed rule pack (a
  file, exported and imported), the evidence pack (downloaded), the cutover rehearsal times (measured in SAP).

## Reproduce

1. `cd frontend && NEXT_PUBLIC_MERIDIAN_DEMO=1 npm run build && PORT=3300 npm run start:standalone`.
2. Open `http://localhost:3300/?fixture=1&role=<key>` with the role of the finding, set the cookie `mn_session=1` if
   the gate sends you to sign in (the e2e specs do the same), and follow the steps in the finding's row.
3. The role now stays on the address from link to link (F38). At 390 wide, use the phone bar and **More**.
4. `PLAYWRIGHT_BASE_URL=http://localhost:3300 npx playwright test e2e/v2-journeys.spec.ts` walks every journey of
   [steps.json](steps.json), the 25 Phase 2 journeys included.

## Screenshots

1440 wide, named `<journey>-<nn>-<step>_1440.png`; 390 wide, the phone findings, named
`phone-<nn>-<screen>_390.png`. The screenshots of the v0.0.542 audit showed the previous interface and were removed.

- [p2-precision-01-floor-sheet_1440.png](img/p2-precision-01-floor-sheet_1440.png): Rules, Precision: the floor sheet with its title (F41).
- [p2-key-forecast-01-mapping_1440.png](img/p2-key-forecast-01-mapping_1440.png): New key forecast: the mapping tab (F64).
- [p2-load-simulation-01-predicted_1440.png](img/p2-load-simulation-01-predicted_1440.png): Load run: the load simulation with table and field descriptions (F40, F64).
- [p2-monitor-01-header_1440.png](img/p2-monitor-01-header_1440.png): Monitor: tabs and chart text readable on the dark header (F43).
- [p2-cutover-01-lead-refused_1440.png](img/p2-cutover-01-lead-refused_1440.png): Go-live readiness: the cutover runbook refused to the programme lead (F57).
- [p2-records-to-judge-01-ticked_1440.png](img/p2-records-to-judge-01-ticked_1440.png): Clean queues: one record ticked, the judging buttons, the judged values described (F40, F55).
- [p2-insights-01-tabs_1440.png](img/p2-insights-01-tabs_1440.png): Insights: the seven tabs.
- [p2-dormant-01-sheet_1440.png](img/p2-dormant-01-sheet_1440.png): Cleaning plan: the dormant records sheet with its title (F41, F56).
- [phone-01-home_390.png](img/phone-01-home_390.png): Home on a phone (F54).
- [phone-02-analytics_390.png](img/phone-02-analytics_390.png): Insights analytics on a phone: the table scrolls inside its card (F48).
- [phone-03-more-menu_390.png](img/phone-03-more-menu_390.png): The More menu of the phone bar (F74).
- [phone-04-records-to-judge_390.png](img/phone-04-records-to-judge_390.png): Records to judge on a phone.

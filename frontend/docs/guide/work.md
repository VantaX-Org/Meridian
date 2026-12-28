# The Work ledger

Work is the one list of everything that needs a person: every failing record and field, with its current value, the values the rule accepts, a suggested value, a New value cell and the decision, on one row. The row is the fix. Open it from **Work** at the top of the map, with `g` then `w`, or at `/work`. On an object, the **Records** tab is the same ledger scoped to that object.

## What is on it

- **Ledger and Monitor**: the two views of Work, as tabs at the top. **Ledger** is the list described here; **Monitor** (`/work/monitor`) shows whether records a batch fixed stay fixed: see the Post-clean monitoring chapter.
- **Exceptions** (`/work/exceptions`): what went wrong in a business process or an SAP transaction, raised by an exception rule or by hand and worked under an SLA set by severity (critical 8 hours, high 24, medium 72, low 168). The banner counts the open exceptions, how many are past their SLA, the share resolved within SLA, the average time to resolve and the SAP transactions raised in the last 24 hours. Under it, open exceptions by severity, the status tabs (Open, Investigating, Waiting for approval, Resolved and so on) and a filter by severity and source. Each row shows the title and description, what raised it (for example `MIGO 5000412233`), severity, status and tier, owner, SLA date and value at risk. Open a row to read the linked finding and the comments, assign it (moves it to Investigating), escalate it one tier with a reason (needs approve; the SLA halves at each tier, up to tier 4) or resolve it with what was done and the root cause (needs approve). **Rules that raise exceptions** lists each rule with its object and condition; a role that can manage rules switches a rule on or off. A new rule starts off. **Export sign-offs** downloads the signed-off records as an Excel workbook; pick a **Severity** first, or keep **Every severity**.
- **Triage** (`/work/triage`): the ranked queue of issues and stewardship items for one person, a team, the unassigned or everyone (pick it in **Show the work of**). The banner counts the items waiting and those past their SLA, with the share resolved within SLA over the last weeks, the average time to acknowledge and to resolve, and the breaches. Under it, the weekly backlog burn (resolved minus opened) and the open items by owner and by team. The queue splits into **Overdue**, **Due today** and **Due later**; each row shows the finding, severity, owner and team, priority, SLA state, due date and rank score (severity times affected records times the features the rule blocks, raised as the SLA runs down; hover it for the parts). A role that can assign ticks rows and changes them together: assign or reassign to a person or a team, release, set a priority from P1 to P5, acknowledge, snooze until a date with a reason, wake up, pause the SLA while waiting for SAP or the requester, or resume it. **Teams** share work by taking turns or by fewest open items; **Rules that route new work** assign new items by object, severity and other scope to a person or a team, first match wins. Teams and rules need manage triage, settings or rules.

- **The title and scope**: "Work" and the objects in scope, such as "All objects".
- **The banner**: the small line says "Open work", the headline counts it ("26,600 records open") and the work sentence follows. Two figures: **Critical** ("fix these first") and **With a suggested value** ("ready to accept"). The one button depends on your role and the list. A steward who can accept fixes sees **Accept 112 suggested values on MM142**, which accepts the suggested values of the rule with the most of them after you confirm. The button names the rule, so the count is that rule's, not the 3,418 suggested across all rules. An approver with rows waiting sees **Review the 12 waiting for approval**. Otherwise the button is **Start with the 2,904 records failing MM003**, which filters the ledger to the rule with the most open records.
- **Rules failing the most records**: under the banner, the eight rules with the most failing records, each with its description, the object, severity, failing count, the share of checked records that fail, a sparkline of failing records over the last runs, how many have a suggested value, and the object owner. Narrow Work to one object and the board shows that object's rules.
- **Fix pipeline**: records at each step from to fix to waiting for approval, approved, waiting for the SAP load, sent to SAP and fixed, then the same split per object.
- **The breakdown chart**: **Open records by object**, a horizontal bar per object (the eight with most open records), all on one scale from zero, with "1,420 open" at the end of each row. With an object in scope it becomes **Open records by rule** (the six worst rules, each rule id beside its message). Select a bar to filter the ledger to it. Beside it, **Cleaned and watched** shows the records fixed this week and how many failed again (see the Post-clean monitoring chapter).
- **Aletheia**, docked on the right: ask about the open work in plain words; every number in the answer is checked against the run's facts (see the Ask Meridian chapter).
- **The sentence**: what the current filter holds, for example "25,712 records to fix, ranked by value at risk." and, under it, "Rows are read from the latest run of each object. Value at risk is from cost model ZAR."
- **The state chips**: **To fix**, **Fix proposed**, **Waiting for approval** and **Exceptions**, each with its count. The chips are the filter.
- **The Policy chip**: narrows the ledger to the records failing a rule that evidences an applied policy pack or one of its classes, for example "Policy: Vendor bank data (SOX financial controls)" (`policy=sox:vendor_bank`).
- **The controls**: **Flat** or **By rule** grouping; **Sort** by value at risk, due, age or owner; **Compact** or **Standard** rows; **Views** (saved and shared views); the object filter; **Export fix sheet** (`e`) and **Import filled sheet**.
- **The rows**: by default the record key (for example Material number and Plant), name, rule, severity, **Current value**, **Suggested value**, **New value** and **Decision** beside the rule, then SAP field (`MARA-MEINS`, written TABLE-FIELD as in SAP), problem, owner and value at risk with its **est.** marker. The field description, possible values, first seen and days open are in **Columns**. Numeric record keys show as SAP shows them (`100` for `000000000000000100`), the full key on hover.
- **The fix-order hint**: where an upstream object still fails, a line says so first, for example "Fix Material master first: 3,640 upstream failures. Records there fail before this object can pass."

**As of run** reads the ledger as it stood when an earlier run finished: each object at its newest run up to then. A band says "As it stood at run 2 Oct 2026, 05:09; statuses are today's." with **Back to today**. Grouping by rule and the fix sheet read today's rows only, so they are off while a policy or a past run narrows the ledger.

The ledger loads 100 rows at a time ("Showing 100 of 25,712. Sorted by value at risk within the rows loaded.") with **Show 100 more**.

## Records to judge

Some flagged records are put in front of you because a judgement makes a rule's measured precision firmer: a rule not yet rated, a rule close to its floor, a part of the data with few reviews, or an advisory rule being rechecked. They sit under **Records to judge** on the Queues screen (`/work/queues`), and **To judge: n** on the clean board opens them. Each row says why it was chosen and shows the judged values.

- **Real issue** says the rule found a real problem. The record stays open to be fixed.
- **Not an issue** says the rule was wrong about the record. It asks for a reason, and the record is signed off as not an issue.
- **Cannot judge** leaves the record out of the rule's rating. It asks for a reason and the record stays in the queue.
- **Fix it** opens the record.

The **Mine** chip keeps the records assigned to you. A rule filter can be preset with `?teach=` followed by the rule id. Nobody judges more records in one go than the cap in the precision policy.


## Open documents on a record

On a record, the chip **Open documents: {n}** opens the list by kind, with the window start. In the duplicate view the record that would be merged away shows its open documents before you merge; a merge that needs a second person is **Sent for approval** and shows the request state. The Insights cost view adds **Open documents on records with errors**, and the blast radius of a rule gains the columns **Open documents** and **Amounts**.

## The numbers and where they come from

- **The chip counts** are distinct records in each state in the latest run of each object in scope, whatever the rows loaded.
- **Value at risk** is the cost-model estimate of what the failing value costs, in the tenant currency, marked **est.** (or **default estimate** while the shipped assumptions are in use).
- **Possible values** are the values the rule accepts; open the row for the full list with meanings.
- **Suggested value** is the value the rules propose. "Blank when no single value is right."
- **Days open** counts from the day the oldest failing issue of the row was first seen.

## Editing a row

Type in **New value** and press `Enter`; until you do the cell reads "Not saved yet: press Enter". Or choose a **Decision**: **fix** (accept the suggested or entered value), **not an issue** or **accept risk**. A record in the inspector shows every failing field with the same cells, plus its facts, feature impact, provenance and history. Its **History** tab lists every run that measured the record with the values of its failing fields in that run, then every decision on it in order, with who and when, each linked to its run. On a phone, editing happens in the inspector.

**Open full record** in the record inspector opens the record on its own page, `/o/{system}/{object}/records/{key}`, for example `/o/ecc-production/material-master/records/100`. The title is the record key with its name and status under it. **Findings** lists each failing rule with its severity, message, state and suggested value. **Facts** groups every field of the record by its SAP table, with the field description, the SAP field, the value ("blank" when empty) and the rules that reject it. **Change log** lists every run and decision on the record, and **Possible duplicate** links to open duplicates and the golden record when one is named. Decisions stay in the inspector.

## The cleaning queue

An object's **Fixes** tab opens the cleaning queue: "Proposed fixes wait for a second person to approve them." Its views are **Proposed fixes**, **Plan**, **Duplicates**, **Safety**, **Numbers**, **Audit** and **Export**.

Each proposed fix shows the record, the field, the **Proposed change**, the **Confidence** and the **Value checks** verdict (**Safe**, or **SAP would refuse** with the reason). The box **Value to approve** is filled in already with Meridian's suggestion ("Suggested by Meridian from the cleaning engine"): "Change it before you approve if it is wrong."

- **Approve** accepts the suggested value as it stands.
- Type a different value and **Approve edited value** approves what you typed instead. An edited value counts as a new decision; Meridian says "Edited values need a new approval" if it was approved before you changed it.
- **Reset to suggestion** puts Meridian's suggested value back in the box.
- **Reject** asks **Why is it rejected?** A reason is required. Tick **Teach Aletheia from this rejection** to send the reason to Aletheia, so it proposes better fixes next time (needs the AI feedback permission).
- **Approve the confident ones** approves every fix in a group above a confidence, and **Reject the group** rejects a whole group with one reason.
- **Apply** writes an approved change to the record. **Roll back** puts the value back as it was before the fix; **Roll back until** undoes every applied fix back to a point in time.

Four eyes holds here as well: "You proposed this change, so another user must approve it", and "A different user must write a change they approved". **Audit** shows the **Decision log**: each decision with **When**, **Action**, **By** and **Record**.

## On a phone

Under 1100 pixels wide the rail becomes seven tabs along the bottom of the screen (Home, Objects, Runs, Fix, Rules, Master data and Migration), and each opens its menu as a sheet; Work is under Fix, and the inbox stays in the top bar. At 760 pixels wide and narrower the ledger's chips, controls and filters in force move into a sheet: **Filters** (with the count of filters in force) opens it from the bottom, and **Done** or a tap outside closes it.

Every change shows a notice at the bottom of the screen, such as "Accepted 1 suggested value", with **Undo**. `⌘Z` takes the last change back while focus is not in a field: "Undone: accepted 1 suggested value". The chip counts move at once.

## Working in bulk

- **More than 25 rows at once**: a change of more than 25 rows, from a key (`a`, `n`, `r`) or an **Accept all** button, waits on a confirmation bar with the count, for example "Accept 112 suggested values for MM142? Enter confirms, Escape keeps the rows as they are."
- **Select rows** with the checkboxes, `x`, or `Shift+J` and `Shift+K` to extend. The bulk bar offers **Value for all selected rows**, accept the suggested values, not an issue, accept risk and **Assign…**.
- **Fill down**: select the rows, then press `⌘D` in the New value you want to copy: "Filled EA down 12 rows".
- **Paste a column** of values from Excel into a New value cell to fill the selected rows.
- **Accept all suggested** in a rule group, or the next-step button "Accept 112 suggested values on MM142".
- **By rule** groups the rows to fix under their rule, so you can decide a whole rule at once.

Accepted and entered values go into your draft fix batch. They wait there for a second person: see the Approvals and exceptions chapter.

## Export and import

**Export fix sheet** (`e`) saves the rows on screen as an Excel sheet with the same columns, in business words. Fill in New value and the decision offline, then use **Import filled sheet**: "Drop the filled fix sheet here, or choose a file (.xlsx). Meridian checks keys, SAP fields and values before anything changes." The result lists what was accepted and what was refused, row by row.

**Share and export**, above every grid, also offers **Export to Excel** (the visible columns, as a branded workbook), **Save these columns as a view** (shared with everyone if you choose) and **Share this page as a link** (read-only, for people of your tenant, until it expires).

## What you can do, by role

- **Data steward** (apply): edit values, accept suggestions, bulk actions, import, assign to yourself.
- **Data owner** (approve): sign records off as not an issue or accept risk, approve batches.
- **Programme lead** (assign): assign rows, balance work from People.
- **Everyone**: open the full record page and the Monitor view.
- **Auditor, viewer, analyst**: read and export; the ledger says "Read-only for your role".

## Keyboard

- `j` or `↓`, `k` or `↑` move; `Shift+J` and `Shift+K` extend the selection; `x` selects; `Enter` opens the row.
- `a` accepts the suggested value on the selected rows; `n` marks them not an issue; `r` accepts the risk.
- `e` exports the fix sheet of what is on screen; `f` moves to the filter chips.
- `⌘D` fills down; `⌘Z` undoes; `[` and `]` step through rows in the inspector.

## When something is wrong

- **"Sandbox mode is on: decisions apply to the sandbox run only."**: the tenant is in sandbox mode and the row belongs to the real run. Exit the sandbox under Administration, Settings, or decide on the sandbox copy.

- **"The work list of the latest run is not built yet, so no rows can be listed. It is built after each run finishes."** Wait for the analysis to finish, or ask whoever started it.
- **"No rows in this view."** The filters exclude everything. **Reset to the default view** from Views.
- **"Select rows first: x selects the highlighted row, Shift+J extends the selection."** A bulk key was pressed with nothing selected.
- **"The file could not be read as a fix sheet."** Export a fresh sheet and keep its columns and key fields unchanged.
- **A value you typed is refused**: it still fails the rule. Pick one of the possible values.
- **A record you fixed is back in To fix**: the next run still found it failing after it was sent to SAP. Check the load reached the right client, then decide again.

## Decisions to review

The Queues screen also lists **Decisions to review**: signed-off records whose values changed in a later run, or that were edited in SAP after the decision. Open one to see the values before and after, then keep the decision, take it back or mark the edit not relevant. The chapter **Post-clean monitoring** describes the queue in full.


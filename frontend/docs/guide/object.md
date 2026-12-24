# An object and its tabs

An object is one area of SAP data scored as a whole on one system, such as Material master on ECC production. The object canvas is where you read its score with the receipt that proves it, and where every view of the object lives as a tab: Overview, Rules, Records, Fixes, Trend, Readiness, Processes, Lineage, Profile, Glossary and Golden records. Open it from a cell on the landscape, from **Objects** on the rail (the board lists every object of every system with its score, or choose it from the Objects menu), or by typing its name in the command line. Its address is `/o/{system}/{object}`, for example `/o/ecc-production/material-master`.

## The header

On Overview and Rules, under the tabs, the **S/4 readiness** banner says where the object stands; the other tabs put their own content straight under the tabs. The small line names it ("Material master on ECC production: S/4 readiness"), the headline is its verdict (**Go**, **At risk** or **No-go**) and the line under it is the receipt sentence, such as "Capped at 70 by MM003 and MM035, two critical rules over tolerance." Two figures follow: **Records to fix**, "of 61,816 checked", and **Money at risk**, per month from the cost model ("estimate, default costs" while the shipped costs are in use, "no cost model" without one). The one button is **Fix 2 blockers** while critical rules are over tolerance (it opens Work on this object's critical rows), otherwise **Fix 25,712 records**, and **Review the runs** when nothing is left to fix.

Aletheia is docked on the right of the page, as on every screen: ask about this object in plain words and the answer is checked against the run's facts (see the Ask Meridian chapter). The four suggested prompts answer at once from the object's rule data; a question you type streams its answer from this object and run, with the facts it rests on listed under it. Aletheia sees only counts and rule numbers, never record values.

The tabs sit under the title: **Overview**, **Rules** (with its count), **Records** (with the records to fix), **Fixes**, **Trend**, **Readiness**, **Processes**, **Lineage**, **Profile** (the fields of each table, with type, how many are blank and the range or common values), **Glossary** and **Golden records**. The object opens on Overview: one sentence on what you are reading, the one next step with its reason, the dimension bars, the top failing rules and the score at each finished run. Rules carries the ruler and the receipt.


- **Watch**: "You hear about runs, score drops, new critical breaches and comments on Material master." Watching is per person; what reaches you is set under Preferences, What you hear about.
- **Data contracts**: the contracts that name this object.
- **Ownership**: "Who owns, looks after and approves changes to this object." Three rows. **Owner**: "Accountable for this object's data." **Steward**: "Looks after the records day to day." **Approver**: the first step of the active fix-batch workflow, such as "Anyone holding approve" with "Four-eyes: never the person who asked.", **Field stewards** ("The steward of each changed field approves.") or **Requester's manager**. An empty row reads "Not set". A person with the assign permission selects **Assign**, picks the person and saves; everyone else reads "Not set. Someone with the assign permission can assign one." With no approval step at all the card says "No approval step is set. An admin can add one in Workflows."
- **Related objects**: each related object with its relation, **upstream** or **downstream**. Fix the upstream object first: records there fail before this object can pass.
- **The facts line**: the run, records checked, rules measured, records to fix, value at risk, S/4 features blocked and the wave verdict, for example "Run 16 Oct 2026, 05:17, 61,816 records checked, 80 rules measured, 25,712 to fix, ZAR 4.2 m est. at risk, estimated from your cost model, 3 features blocked, No-go for wave 1". While the tenant has not saved its own cost model the amount reads **default estimate** and links to the cost model in Administration.

## The ruler and the receipt

The large ruler has the 0 to 100 axis with the 60 critical, 75 at risk and 90 go marks, and two cap lines, **cap 1 critical** (85) and **cap 2 or more** (70). Each of the six segments is filled to its dimension score, which is printed under it. The tick is the measured score; the number beside it is the score shown, with **capped** and the measured score when a cap applies: "70.0 capped, 71.8 measured". Each segment is named by the formula's letter (C, A, Cs, T, U, V), with the full name on hover.

Under it the receipt says it in words, exactly as the product states it: "Measured 71.8, the tick on the ruler. Capped at 70 by MM003 and MM035, two critical rules over tolerance."

The receipt table then adds the score up: one row per dimension with its weight, score, points, rules measured, records checked and coverage; then **Weighted**, **Measured**, **Cap, 2 critical rules over tolerance** and **Score shown**. The formula line under it is the full rule: the six weights, "severity weights critical 4, high 3, medium 2, low 1; tolerance 10% of rows or 25 rows, as set on each rule; cap rule: 85 at one critical rule over tolerance, 70 at two or more." Every row has an **i** that explains the figure from the run itself.

**Policy classes breached** follows when an applied policy pack's class has a failing critical rule of this object: the class, its authority and the rules. A filled shield beside the score says the same on the ruler and the landscape cell; the diamond beside it is a data contract.

The **run picker** beside the object's name chooses which of this object's runs you read. Each run is named by its number, such as "SAP ECC run 12", with its date beside it. An earlier run shows a band that says so, the ruler and the rules are that run's, and actions are off with the reason "Open the current run to act"; the band's button returns to the current run. A one-run object shows a note instead of a chart; the trend starts at the second run. The choice is written in the address as `?run=`; an old `?as_of=` address is redirected to it.

**Score by dimension**, on the Rules tab, is a bar chart of the six dimensions on one scale from 0 to 100: each bar is the dimension's score, with its share of the score beside the name ("25% of the score") and the value at the end of the row, or "not measured" when no rule of that dimension produced a result. The shortest bar is the dimension that costs the most.

**Top failing rules**, beside it, lists the five failing rules with the highest value at risk: each with its severity and name, the rule id, the SAP field with its description beside it (`MARA-MEINS` Base unit of measure), a small trend of its failing rows over its last runs ("Failing rows over the last 8 runs") and "2,904 failing", with a bar sized to the worst of the five. Select a rule to open it.

**Critical rules over tolerance** lists the rules behind the cap with their failing records and share, for example "MM003 Material type is mandatory - determines procurement and storage behaviour, 2,904 failing, 4.7%" and "MM035 Valuation class is mandatory for FI account determination, 1,420 failing, 2.3%".

## The tabs

- **Rules**: every rule of the object, ranked by value at risk, with field, dimension, severity, tolerance, over tolerance, failing rows, failing %, coverage and value at risk. Each rule says what goes wrong in SAP while it fails, for example "Goods movements and MRP cannot post for a material whose base unit is not an ISO unit." Where suggested values exist, **Accept all** accepts them for that rule. Pivot the list **By rule**, **By field**, **By dimension**, **By severity** or **By S/4 feature**; **Learned** and **Drafts** list rules waiting for review. The line under it reads "Ranked by value at risk; total ZAR 4.2 m across 80 rules measured. Failing % is of 61,816 records checked." Where the tab shows only part of the object's rules, the last cell ("and 905 more rules") opens the rules library filtered to the object.
- **Records**: the Work ledger scoped to this object. See the Work ledger chapter.
- **Fixes**: the cleaning queue and the fix batches of this object: **Proposed fixes**, **Plan**, **Duplicates**, **Safety**, **Numbers**, **Audit** and **Export**. Each proposed fix comes with its value already filled in; approve it, edit it and **Approve edited value**, or reject it with a reason. See the Work chapter, "The cleaning queue". "No fix batches for Material master yet. A batch starts when a steward accepts suggested values or imports a filled fix sheet."
- **Trend** (the old Runs tab; `/runs` still opens it): the measured score over the last eight runs with the cap line and the baseline, a table of measured and shown scores per run ("Scores are as stored with each run; the measured score is before the cap, the shown score after it."), **Compare with** to open two runs side by side, and **Why the score moved** against the baseline: rules newly failing, fixed, worse and better.
- **Readiness**: the migration waves this object belongs to with the verdict, blocking gaps, score, readiness and records blocked, and "What the failing rules do in S/4HANA": the features blocked and degraded, each with the rules behind it. **Blockers** turns that round: one row per rule of this object behind a blocked or degraded feature, with its severity, the features it holds back and its failing rows, most failing first. **Readiness by object** lists every object in the same waves with its ruler, verdict and blocking gaps, the most blocked first, with this object marked; select one to open it.
- **Lineage**: the drawing from source table to S/4 feature. Select a node to pin its facts, with its **Upstream** and **Downstream** nodes listed under them; select one of those to move to it. See the Lineage chapter.
- **Profile**: what the run found in each field the object reads, table by table: the field with its dictionary text, its type, the blank share, distinct values, length, and the commonest values or the range of a number or date. Values stay withheld for personal data and free text. **Mined dependencies** lists where one field decides another in almost every record, for example "MARA-MTART Material type decides MARA-MBRSH Industry sector, holds in 99.3%", with the rows breaking it. A person who manages rules picks a severity and selects **Make it a rule**; the rule runs from the next analysis.
- **Processes**, **Glossary**, **Golden records**: each has its own chapter.

## The cleaning cycle

**Cycle** walks one cleaning cycle in five steps. Pick the object, the version and the run in the bar at the top, then open **Cycle**. Each step shows a short list of checks; the one button at the bottom stays off until the checks for that step pass.

1. **Pull**: read the object from the connected system. The step is blocked until the object has a run.
2. **Clean**: download the cleaning workbook. It holds the template, the instructions and the failing records. Edit it in Excel. If you already hold the workbook, tick **I already have the workbook** to go on.
3. **Upload**: add the cleaned workbook. Meridian checks each file before it scores anything: the fingerprint, the run, the template, the columns, the rows, the keys, the values and the formulas. A failed check blocks the button. A warning lets you go on once you tick **Add it with these warnings**.
4. **Score**: Meridian scores the copy as a new run. The step waits while scoring runs and stops if it fails.
5. **Compare**: see the new score next to the previous one. **Start the next cycle** returns to the clean step.

Use **Back** to return to an earlier step. Every other tab of the object stays reachable at any time.

Press `d` or open **Downloads** in the bar. Each item says what it is for: the **cleaning workbook** for the cycle, the **fix workbook** for approved fixes, and **Export in load order** for the target load.

The fix workbook of one owner ("The fix workbook with the records held by Demo steward.") asks two things before it downloads. **Which records**: **Open records** (the default; "Open records are the ones not fixed or signed off yet."), **Only those still to fix**, or **All records, fixed ones too**. **Severity**: **Every severity**, **Critical and high**, or one severity.

## The next cycle: download, clean, upload, score again

Most objects need more than one pass. Each pass is one cycle, and you can run it for one object or for many at once from Home.

1. **Choose the objects**: on Home, tick the box on each card you want to clean. A bar appears at the bottom of the feed with the count and the actions for the whole selection. **Clear selection** empties it.
2. **Download**: select **Download workbooks**. You get one cleaning workbook per object, each for its newest run. The notice says how many were downloaded.
3. **Clean in Excel**: open each workbook, read its instructions sheet, and correct the failing records in place. Keep the sheet names, the columns and the marker that names the run; Meridian uses them to match the file to its run.
4. **Upload**: select **Upload cleaned workbooks** and drop all the files at once. Each row shows the file, the run it came from and its state: Ready, Needs a run, Uploading, Scoring, Done or Failed. A file that does not say which run it came from shows **Choose a run** so you can pick it.
5. **Score again**: each workbook becomes the next run of the run it came from and is scored at once. When a row says Done, select **Open the new run** to see it. **Score again** in the bar re-scores the selected objects without a new file, for example after a rule changed.
6. **Check what changed**: open **Monitor** to see what is new, resolved or regressed, run by run. The strip at the top charts new, resolved and regressed records per day.

Then start again from step 1 for the objects that still need work.

## The numbers and where they come from

- **Score by dimension** reads the dimension scores of the run in the top bar; the shares are the dimension weights under Administration, Settings.
- **Records to fix** in the banner is the open rows of this object in Work; **Money at risk** is the cost-model estimate for its failing rules.
- **Top failing rules** are ranked by value at risk among the rules with failing rows in the run; the trend is read from each rule's own history.
- **Blockers** comes from the feature impact of the run: the failing rows of each rule that blocks or degrades a feature.
- **Readiness by object** takes the verdict and blocking gaps from the waves' readiness and the ruler from the run in the top bar.

## What you can do, by role

- **Everyone**: watch the object, read every tab, export any grid with **Share and export**, comment on a rule in its inspector.
- **Data steward**: **Accept all** suggested values on a rule (needs apply), open the records to fix.
- **Data owner**: apply the steward template to objects you own, from the object's steward template action.
- **Programme lead**: share the page as a link, compare runs.
- **Process analyst**: the Processes tab and its what-if simulation.
- **Make it a rule**: turn a mined dependency on the Profile tab into a rule.

## Keyboard

- In every tab table, `j` and `k` move, `Enter` opens the row in the inspector, `x` selects.
- `[` and `]` step to the previous or next row while the inspector is open.
- `Esc` closes the inspector.
- On **Cycle**, `[` and `]` move to the previous or the next run, `u` opens the upload step and `d` opens the downloads menu.

## When something is wrong

- **"... has no object called ..."**: the address names an object Meridian does not know; the page says so instead of showing a real-looking page. Open **Objects** on the rail and choose an object. A record key that is not in the latest run says so the same way.
- **"No run yet"** and an empty ruler: this object has never been analysed on this system. Ask SAP Basis to extract and analyse it.
- **The measured and shown scores are the same, but the receipt names a critical rule**: "A critical rule is over tolerance, but the score is already below its cap."
- **The Records tab says the ledger could not be loaded**: open Work from the link under the message; the ledger reads the latest run of each object.
- **Low confidence**: fewer than 70% of the rules attempted produced a result. The receipt row **Coverage** shows which dimension is short. SAP Basis can widen the extraction.
- **A figure looks wrong**: open its **i**. If the arithmetic there does not match, copy the diagnostics from help and send them to your administrator.

## Found in text

Under **Admin**, **Engine**, **Sources** shows the text languages and class types that extraction reads for your tenant. An administrator (manage settings) can choose **Change**; a value that is not a language or class type is refused with the reason. The change takes effect at the next extraction. Accepting all ready values at once records one decision per value, and the confirmation says how many were recorded.

Material pages show **Found in text**: values the descriptions hold for characteristics and fields, with the marked place in the source text. Each value is **Ready to accept**, **Disagrees with SAP**, **Two values found** or **Unit not known**. Accept it, or correct it (the value and the unit are asked for). The Fixes tab shows how many are ready and opens the review. If the classification tables are not in the extraction, the page names the missing tables. The reader runs only on your own network; when Aletheia is off, only the built-in parser is used and no text leaves your network.

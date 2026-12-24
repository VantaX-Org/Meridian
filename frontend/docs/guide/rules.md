# The rule canvas and the rules library

Every number in Meridian comes from a rule: a fixed, deterministic check with an id such as `MM142`, a field, a dimension and a severity. The **rule canvas** shows one rule across every object and system it runs on. The **rules library** lists every rule of the tenant, with drafts and suppressions. Open a rule by typing its id in the command line, from any rule row, or at `/r/{id}`. Open the library from the command line ("Rules") or at `/rules`.

## The rule canvas

The title is the rule name, for example "Base unit of measure MEINS must reference a valid entry in T006", with the rule id (`MM142`) under it and **All rules** to go back to the library. The banner says "This rule" and counts the failures in its headline ("4,212 records fail this rule", or "No record fails this rule"); the line under it says what the rule checks, in words and with the SAP field ("It checks Base unit of measure `MARA-MEINS`"). Two figures: **Failing records**, with the share of records checked under it ("4.99% of records checked"), and **Objects affected**. The one button is **Show the failing records**. Aletheia is docked on the right.

The facts line under it reads like "High, Consistency, 4,212 failing across 2 objects, 4.99% of records checked, ZAR 1.18 m at risk, estimated, within tolerance, blocks 3 S/4 features".

Seven tabs follow. The rule opens on **Overview**:

- **Overview**: why the rule exists (its authority and what goes wrong in SAP), a chart of its failing records over the last runs, and **Failing records**. Where the failing records key on more than one field, such as material and plant, the newest run's failing records are counted by each part of the key, for example by **Plant**: one chip per value with its count, and **All**. Select a chip to narrow the ledger under it to those records; select it again, or **All**, to show every failing record.
- **Blast radius**: where the rule's bad data goes. Four columns: the fields the rule reads, the process steps those fields feed (with the transaction), the S/4HANA features the steps enable, and the KPIs they drive. Each step shows the open documents the failing records touch, joined in SAP on their keys; each blocked or degraded feature shows its cost a month. Select any field, step or feature to light its path end to end and dim the rest; select it again to clear. The figures above the map total failing records, documents in flight, steps touched, features blocked and the cost a month. A dash means Meridian has not measured that value, for example before the rule has run.
- **Definition**: the check class (such as "Exists in check table"), the field (`MARA-MEINS`), the expression (`MARA-MEINS in T006-MSEHI`), its parameters such as the check table `T006` and check field `MSEHI`, the source ("Shipped with Meridian" or a custom rule), the authority ("Best practice", or "SAP hard constraint") and what goes wrong in SAP. **Versions** lists every version with who changed it and why; the shipped definition names its file and content hash.
- **Failing records**: the scope, for example "Scope: 2 objects, 1 system", with each object, its run and its failing count. **Open failing records** opens the Work ledger filtered to this rule.
- **Prove in SAP**: how to reproduce the rule's count by hand in SE16 or SE16N (see below).
- **Impact**: the S/4 features this rule blocks or degrades and the lineage from field to rule to feature.
- **History**: each run's failing count next to the version changes, so a jump in failures can be read against a change to the rule.

**Contract** shows the data contracts that name this rule.

## Prove in SAP

Your SAP team can check any number Meridian shows without trusting Meridian. **Prove in SAP** gives, for the rule and the run of one object (choose the object when the rule runs on several):

- **Record grain**: the table the rule judges and its key, for example `MARA`, one record per `MATNR`.
- **SE16 selection**: one row per selection field, marked **Population** (the records the rule judges) or **Failing** (added to find the failing ones), with the SE16 option and values. **Initial value** means leave the value empty with the option "=", which selects blank, 0 and 00000000. The population always leaves out what SAP itself marks as dead, such as records flagged for deletion (`MARA-LVORM` is initial), and the facts say how many records that left out.
- **What SE16 cannot express**: a pattern, a lookup in a check table (for example "MARA.MEINS has no entry in check table T006: list T006 in SE16 and compare"), a duplicate, a join to another table, a check digit. The selection above is then the closest one, and this list says the rest in plain words. When one selection is enough, the section says "One SE16N selection on MARA gives the failing count".
- **Population** and **Failing**: the counts Meridian measured in that run, to compare with the number of entries SE16 shows.
- **Five failing records**: their keys as SE16 shows them (`MATNR 232`, without the leading zeros of the conversion exit), with the key as stored (`MATNR=000000000000000232`) beside it.

To prove a run in one go, **Download the reconciliation workbook** (needs the export permission): a summary sheet with one row per rule and empty **SE16 count** and **Match** columns for your team, and one sheet per rule with its selection, steps, counts and sample keys, for the ten rules with the most failing records in that run. The same pack is `GET /api/v1/rules/{id}/reconcile?run={run}` and the workbook `GET /api/v1/runs/{run}/reconciliation.xlsx?top=10`.

Cloud sources (SuccessFactors, Concur, Ariba) have no SE16: the section says so and the same selection applies in the source's own reporting.

## The rule inspector

Selecting a rule anywhere opens the inspector with the same facts: severity, dimension, field, **Tolerance** (for example "25 rows" on `MM003`; only critical rules carry a tolerance, so a high rule such as `MM142` reads within tolerance), **Over tolerance**, failing records by object, **Failing %** ("4.99% of 84,456 records checked") and **Value at risk**. Below come the definition, scope, the features it blocks, lineage, versions, contract, **Prove in SAP**, history, **Watch** and **Comments**.

## The rules library

The banner on top says "Rules library". Its headline counts the enabled rules that fail ("312 rules fail on live data", or "No enabled rule fails") and the line under it names the worst, the rule with most failing records, with its id beside its message ("The worst is MM003 Material type is mandatory, 2,904 failing records"). Three figures: **Rules** ("across 15 objects"), **Enabled** ("run on every analysis") and **Suppressed** ("kept out of the score"). The one button is **Open the worst failing rule**; with nothing failing a rule manager sees **New rule draft** instead. **Failing rules by object** under it is a horizontal bar per object, the eight with most failing rules, with "41 failing rules" at the end of the row. Aletheia is docked on the right.

The library title says what is there, for example "794 rules across 15 objects, 794 enabled". It reads every page of the rule list, opens filtered to an object from that object's Rules tab, and its **Share and export** offers Excel and a CSV of the columns and rows on screen. Three views: **All rules**, **Drafts** and **Suppressed**. Filter by object, dimension, severity, check class and state; the table shows rule, object, severity, dimension, class, failing records, pass rate, state and source. **New rule draft** starts a rule in authoring; a draft runs nowhere until it is reviewed and enabled.

**Migration scenarios** sit above the table: a card titled "Which rules matter for your S/4HANA path" with one row for each way to reach S/4HANA, each with a plain description: **New implementation** (a fresh system loaded through the migration cockpit), **System conversion** (the existing ECC system converted in place), **Selective data transition** (chosen objects and organisational units copied across) and **Carve-out** (one company code or business unit extracted). Each row counts the enabled shipped rules that are **Required**, **Recommended** or **Not applicable** for that path, and how many are migration blockers. Disabled rules are not counted. The **Migration scenario** filter, and the **Show rules** button on a row, limit the table to one path and add three columns: **Migration relevance**, **S/4 area** and **Why**, the reason in words. A second filter, **Relevance**, narrows the list to required, recommended or not applicable rules. The relevance comes from each rule's S/4HANA authority, its impact (blocking or warning) and its S/4HANA area, through one fixed mapping that is the same for every tenant. A rule that records no S/4HANA area is recommended for every path.

Rules can also be imported and exported in bulk under Administration, Rules import and export: imported rules are validated against the data dictionary and land as drafts for review, never live.

## Aletheia rule promotion

Meridian ships about 2,700 rules that were generated from the SAP data dictionary. They are all switched off, because a rule that is sound in general is not yet proved on your data. The Aletheia rule promotion page, under Rules, Aletheia rule promotion, or at `/rule-promotion`, switches them on for your tenant, and only on evidence. No AI is used and no record leaves Meridian.

The page lists each object with its generated rules, how many are promoted and how many fall in each bucket. Open an object and press **Preview**. Meridian runs each switched-off rule on the latest extraction, changes nothing, and sorts the rules into four buckets:

- **Ready to promote.** The field is filled in at least 20% of records, the rule fails at most 2% of them, and at least 100 records are checked.
- **Needs review.** The field is filled, but the rule fails more records than the threshold. The row shows the failing count, the rate and up to five sample record keys, never a field value.
- **Needs a value set.** The rule checks a value against a list, and your system's live configuration has no such list. It is never switched on automatically, because it would flag every value you added yourself.
- **Skipped, unused.** The field is empty, filled in too few records, or was not extracted.

Each row shows the rule with its description, the field with its description, the check, the failure rate, how much of the field is filled and how many records were checked. The thresholds can be set per tenant in the `rule_promotion.thresholds` setting.

Users who may manage rules also see three buttons. **Apply** promotes every rule in the Ready bucket. **Promote anyway** on a Needs review row asks for a reason of at least five characters and promotes that one rule. **Revert** puts a promoted rule, or all of them, back to the shipped state. Every promotion and every revert is written to the audit log with its evidence, and a promoted rule runs from the next extraction.

Promoting is not the end. A promoted rule is checked again each time you press Preview. When its failure rate has risen five points or more over the rate it was promoted at, the page shows it in a warning above the table, with the old rate, the new rate and the sample records.

## Learned rule review

On an object's Rules tab, **Learned** lists the rules Meridian mined from your data and that wait for a decision. Under the list, **Dictionary review** checks each proposal against the SAP data dictionary before you approve or reject it. Approve and Reject work as before.

- **Rows supporting and Confidence.** How many records the rule was mined from and the share of them that hold it.
- **Lift.** Confidence divided by the share of records that would hold an allowed value anyway, read from the field profiles of the same run. A lift near 1 means the determining field adds nothing and the rule only restates how common the values are. When the field profiles cannot support the figure, for example because a value sits past the ten listed top values or the field is masked, the cell says **Not derivable** with the reason. Meridian never estimates it. A lift from a sampled profile says so.
- **Dictionary anchor.** For the field and the determining field: the field text, the data element, the check table and its field, and how many domain fixed values exist. A field the dictionary does not know is named as such.
- **Values not in the dictionary.** Mined values that are not domain fixed values or not codes in the check table. Meridian checks the live configuration of your system first and the SAP standard baseline second, and names the source and how many codes it checked.
- **Redundant.** A proposal is redundant when SAP already enforces it: the check table of the field is keyed by the determining field too (for example the MRP controller table T024D is keyed by plant, so SAP accepts only MRP controllers set up for the plant), or a format rule sits on a field that already has a check table or fixed values. Approving a redundant rule adds no protection. The reason is shown either way.
- **Violating records.** Up to ten keys of records that break the proposal, never a field value.

## Rule dry run

Before you switch a rule on, edit it or add one, the Rule dry run page shows what it would do. Open it from Rules, Rule dry run, from the Dry run button on a rule, or at `/rule-dry-run`. It needs the manage rules permission.

Name the object and the rule, switched on or off. To test an edit, give the fields to change as JSON, for example a new pattern. To test a new rule, leave the rule id empty and give the whole draft. Meridian runs the rule on the latest stored extraction, on at most the number of rows per table that you choose. It never calls SAP and writes nothing to the findings.

The page shows how many records were checked and how many fail, the failure rate, the projected object score before and after with the same scoring a run uses, and the failing values grouped by shape, never as values. For an edit it also shows how many records start to fail and how many start to pass against the current rule. When the row cap cut a table, the page says so and the counts are scaled to the full table. A strict rule can leave the score unchanged when a critical breach already caps it.

## Rules from fixes made in SAP

A proposal marked **From fixes made in SAP after creation** is mined from change documents. Its review shows "{n} of {m} records created in the last {k} months had this field changed within {d} days", the old and new value when SAP stores them, the median days to the fix, who fixed it (by user group, never by name), the transactions used to create and to change, and how many records still hold the old value. It states when it was seen and the window of the evidence.

## Aletheia verified fixes

Many rules can tell you a value is wrong but cannot say how to correct it. A rule has an automatic fix only when it carries `auto_fix` steps. The Aletheia verified fixes page, under Fix, Aletheia verified fixes, or at `/fix-drafts`, closes that gap for one rule at a time and never applies anything by itself.

The top of the page charts, for each object, how many rules have a fix and how many do not. Below it, each drafted fix is a card with the rule and its description, the field and its description, and the aggregated shape of the failing values: the most common masks (letters as A or a, digits as 9), lengths, case, and how many values carry leading, trailing or inner spaces. The drafter sees this shape and nothing else. No field value ever reaches the model.

The drafter picks steps only from the fixed set of fix operations, such as trim, upper case, pad on the left or map values. Each operation is shown with its description. Meridian then proves the steps on your latest extraction and shows the result as a bar: how many failing values are fixed, how many the rule still rejects after the fix, and how many are still failing. It also counts passing values the steps would change, which should be none. When the model is switched off or fails, Meridian drafts from a short list of safe candidates instead and marks the draft as drafted by rule.

Every draft waits as pending. Users who may manage rules can press **Approve**, which makes the steps the rule's fix with low confidence, or **Reject**, which keeps the draft in the audit log and changes nothing. A rule that already has a fix, or has no extraction to prove against, cannot be drafted.

## Measured precision and advisory rules

A rule is only worth its noise if the records it flags are real. Every time a steward marks a flagged record as a real issue or as not an issue, Meridian counts it. The **Precision** view of the rules library (`/rules?view=precision`) lists each rule with how many records were judged, how many of them were not an issue, the measured precision and a bar that shows the range the true precision most likely sits in. A rule with few decisions has a wide bar and is shown as "Needs more reviews", never as good or bad.

- **Precision floor.** Nothing is ever demoted until a person agrees a floor. Until then the view says "No precision floor is agreed. Rules are measured and nothing is demoted." and shows no demotion state. **Agree a floor** opens a form that suggests 80% as a starting point, 30 decisions before a rule is rated, 95% confidence and two different people. The suggestion is only a prompt: it applies when you save, and an administrator saves it.
- **Shadow.** While the policy is in shadow mode the view says "Shadow mode: n rules would be advisory. Nothing was changed." Scores, queues and exports do not change.
- **Proposed.** A rule whose upper bound stays below the floor, with enough decisions from enough people, is proposed as advisory. A critical rule is always shown as "Proposal, needs approval". **Confirm as advisory** is the human decision; a person other than the one who made the decisions confirms.
- **Advisory.** The rule still runs and its findings still show, marked with an **Advisory** chip. They do not count in the score. **Restore** puts the rule back, with a reason. A rule that changes is measured again from the start and is restored automatically, with the reason "the rule changed".
- **Where it shows.** The rule canvas shows a banner for an advisory rule and a **Why** card with the measured precision and every demotion in words. **History** has a **Revision** column and says "Rule changed" where a new revision first ran. The findings board has an **Advisory** chip, off by default, to include these findings.


## The numbers and where they come from

- **Failing** is distinct records failing the rule in the latest run of each object in scope.
- **The Overview trend** plots the failing records of each run that measured the rule, up to the last 30.
- **The chip counts** are distinct failing records in the rule's newest run with that key value.
- **Failing %** divides by the records checked in those runs.
- **Over tolerance** applies to critical rules only: a critical rule is over tolerance when it fails at least the share or the count of records set as its tolerance. "Only critical rules count: when one is over tolerance it caps the score (85 for one rule, 70 for two or more); a critical rule within tolerance still lowers its dimension but never caps."
- **Value at risk** is from the cost model of the run, in the tenant currency.
- **Pass rate** is the share of checked records that pass.

## What you can do, by role

- **Everyone**: read, watch, comment, narrow the Overview ledger by a chip, export the library, read the SE16 selection of a rule.
- **Export permission**: download the reconciliation workbook of a run.
- **Data steward and rule maintainers** (manage rules): **New rule draft**, **Edit in authoring**, **Suppress** with a reason, **Hand to a steward**.
- **Process analyst** (handoff rule): hand a blocking rule to a steward from the step inspector.
- **Platform admin**: enable, disable and change severity; bulk import and export.
- **Auditor**: read the versions and the history; the rule's change trail across versions and runs is read side by side, there is no single joined trail yet.

## Keyboard

- `⌘K`, then a rule id, opens the rule.
- In the library table, `j` and `k` move, `Enter` opens the rule in the inspector.
- `Esc` closes the inspector.

## When something is wrong

- **A rule fails far more records than last run**: compare **History** with **Versions**. A version change on the same day usually explains it; otherwise the data changed.
- **Coverage below 100%**: the rule could not read some records because a table, field or value list was missing from the extraction.
- **A rule is wrong for your business**: suppress it with a reason, or mark the affected records not an issue in Work. Both are audited. Ask the rule's maintainer or your administrator to change its severity or tolerance.
- **Your edit buttons are missing**: authoring needs the manage rules permission.

## Sample review and the meaning check

A rule written in words or learned from decisions does not go live until a person has looked at a sample of the records it flags.

- **Sample review.** Open it from the **Sample review** column on the Learned and Drafts lists, or from the promotion page. Judge each record: **Right to flag**, **Should not be flagged** or **Cannot tell**. Each answer is saved when you click. **Finish review** gives the result: passed (with the lowest precision at 95% confidence), or not passed. After a fail you can **Review more** once.
- **On trial.** A rule with too few failing records to judge may go live **On trial**. It runs but does not count in the score. A rule that was live before sample reviews existed shows **Active before sample reviews**.
- **Check the meaning.** For a draft, **Check what the rule does** shows what you asked for beside what the rule does, in words, and tests it on real records in three groups: records it flags, records it passes, records it does not judge. Answer each. A "No" shows that the rule does not do what you asked: change the description or edit the rule. If part of the rule has no plain reading, confirm **I read the rule text** to go on.
- **Gate status.** The words are the same everywhere: enforce (a rule needs a passed review), warn (reviews are shown, nothing is blocked), off (no review needed).
- **Tests.** The Overview tab of a rule lists the records its author confirmed, with a note when a replay changed an answer or a record was purged.
- **Which tables can be layered.** A rule is layered through an organisational field of its own table: company code, plant, country, valuation area, sales organisation or purchasing organisation. A rule whose table has none of the six can only be set globally, and the Overview tab says so.
- **Regions and countries.** The Overview tab shows what a rule inherits and lets you set another severity or switch it off for a region or country. Layers are off by default.

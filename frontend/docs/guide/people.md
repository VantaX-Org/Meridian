# People and inbox

**People** lists the owners and stewards with their open work, approvals waiting, overdue records and SLA, and is where work is balanced, contracts are read and delegations are set. The **inbox** holds what Meridian tells you: approvals, SLA warnings, breaches, finished runs, mentions and digests. Open People from the map, with `g` then `p`, or at `/people`. Open the inbox from **Inbox** and its count in the top bar.

## People

The banner on top says "Overdue work" and answers it: "2 people have overdue work", or "Nobody has overdue work". The line under it names who holds the most, for example "Thandi Nkosi has the most, 21 records past the due date.", or says "Everything assigned is still inside its due date." Three figures: **Open records** ("held by 4 people"), **Overdue** ("past the due date") and **Unassigned** ("nobody holds them"). The one button, under the sentence at the top of the page, opens the work of the person with most overdue ("Open Thandi Nkosi's overdue work"), with who holds the most beside it; when nothing is overdue there is no button.

**Open work per person** is a horizontal bar chart of the ten people with most open work, each with name and role and "48 open, 21 overdue" at the end of the row. "Red bars belong to people with overdue work." People carries no run, so Aletheia is not docked here and the table takes the full width.

The sentence sums the team up, for example "4 of 6 people hold open work: 270 records, 34 overdue. 2 batches wait for your approval. 26,330 of the 26,600 open records are assigned to nobody." and "Counts are read from the work assigned in the latest state."

The table: person and role, objects (owned or stewarded), open work, approvals waiting, overdue, **SLA met**, breaches this month and last action. Your own row reads "you". The table ends with an **Unassigned** row ("Assign them on Work to give each an owner and an SLA.", linked to Work's unassigned filter) and a **Total** equal to the work list's open records.

The header holds **Invite a person**, **Balance the work** and **More**, which opens **Delegations** (and **Team roles** where team scopes exist). Under the table, **Delegations across the team** shows "Who covers whose approvals, and when."

### The person inspector

Open a person for their facts (role, objects, open work, approvals waiting, overdue, SLA met, the SLA, breaches this month, last action), **Their objects**, **Open work by object**, what waits for their approval, **Open their work**, **Reassign…** and **Activity**: their own audit trail. Your own activity is always visible to you; another person's needs view audit or manage users.

### Balance work

**Balance the work** opens the sheet: "Even out open work across people. Review the moves, then apply them." Choose **Balance by** **Owner**, **Object** or **Slice**, then **Plan the moves**. Each planned move reads like "40 items from Thandi Nkosi to Pieter Botha", with the object code beside it. **Apply {n} moves** applies them; **Undo the last move** puts them back. "Already balanced" means no move would make the load more even. Balancing needs the assign permission.

### Data contracts

"What each consumer is promised." Each contract names a producer object, a consumer and a promise, such as "Score at 85 or more", with its compliance (**Breached** or met), when it was last checked, its **Versions** and **Breaches**. Owners and rule maintainers create drafts with **New contract**; a data owner approves a contract, never their own; **Revise as a new version** starts the next version as a draft.

### Delegations

**More**, **Delegations** opens the sheet: "While you are away, someone covers your approvals." Choose **Covered by** (each person is shown with their role), the **From** and **Until** days and an optional **Reason**, then **Add delegation**. **You are away** lists your delegations with their state; **Revoke** ends one early. With none it says "No delegations". **You are covering** lists the people whose approvals come to you, or "Nobody".

A delegate decides on behalf of the person away. The decision is recorded under the delegate's name with "on behalf of" the person covered, so the audit trail shows both. Four eyes still holds: the delegate cannot decide a request they raised, and cannot decide a second step of a request they already approved.

**Delegations across the team** on People shows every current and coming delegation, so an owner sees who covers whom before approvals stall.

### Team roles

"Stewards add enhancers and capturers, enhancers add capturers, only on the objects they look after." **Team roles** shows on People when you hold a steward or enhancer role on at least one object. It lists the people on each of your objects with their role and any end date. Choose a person, an object and a role, then **Add to team**; the role list only offers what you may hand out on that object. **Remove** takes the role away again. Capturers do not see the button.

### Triage and SLA

SLA days to resolve by severity (by default critical 1 day, high 3, medium 7, low 14), when to escalate, and the **Escalation chain**: "After a breach the assignee and the team lead hear first. Each level below notifies once more when an item stays past due that long." Changing SLA days and the chain needs the manage triage permission; anyone can choose their own digest here.

## The numbers and where they come from

- **Open work** counts the records assigned to the person in the latest state of the work list.
- **Overdue** counts their open records past the due date their SLA gives them.
- **SLA met** is the share of their open work still within its SLA days; a dash means they hold no open work.
- **Breaches this month** counts the records that passed their SLA this calendar month.
- **Approvals waiting** counts the batches waiting for that person to approve.

## The inbox

The inbox panel says how many items are unread and how many mentions, groups items under **Today** and **Earlier**, and gives each one its kind, time, sentence and one action: **Approval** ("Batch B-241 waits for your approval. 328 records of Material master, ZAR 412,600 at risk."), **SLA at risk**, **SLA breached**, **Notice** (a finished run), **Data quality** (a rule that rose), **Exception**, **Digest**, **Report**, **Monitor**, **Cleaning**. **Mark read** and **Mark all read** clear them. **Notification settings** opens your preferences.

Comments with an `@` mention of you count as unread mentions until you open them.

## What you can do, by role

- **Everyone**: read the inbox, add a delegation, choose a digest, read People and contracts, see their own activity.
- **Steward and enhancer**: add and remove enhancers and capturers (stewards) or capturers (enhancers) on their own objects under **Team roles**.
- **Programme lead and steward with assign**: balance work, reassign a person's work.
- **Data owner**: approve contracts, receive escalations, set a deputy for approvals.
- **Administrator and triage managers**: SLA days and the escalation chain.
- **Auditor**: a person's activity trail.

## Keyboard

- `g` then `p` opens People.
- In the inbox and the People table, `j` and `k` move and `Enter` opens.
- `Esc` closes the panel.

## When something is wrong

- **SLA met shows a dash**: the person has no open work to measure.
- **"Reassigning needs the assign permission, which your role does not hold."** Ask your lead.
- **A deputy cannot approve**: the deputy needs the approve permission themselves, and cannot approve a batch they built.
- **You hear about too much or too little**: Preferences, What you hear about, and per object or rule the **Watch** button.

## Changed records on a contract

When a contract has record rules, the contract page lists the records that changed in the last delta extraction and break one of them. Each row names the record, the rule, and who changed it (user and transaction, or "Changed in SAP, no change document" when SAP has no change document). The tiles count what is open, what is new since the last extraction and what no longer breaks a rule. Select rows and choose **Waive** to set them aside; a reason is required and is kept with the record. Edit the rules under **Rules for each changed record**: a field must be filled, must be one of a list, or must match a format, with optional limits on the share of changed and deleted records and a switch for schema changes. The list hides when the server has no record contracts.

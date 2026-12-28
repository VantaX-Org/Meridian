# Journey: monthly governance

Once a month the programme lead prepares the steering committee: how the scores moved, which owners and stewards are
behind on their work, and the executive digest that goes out on its own every month after.

- **Roles**: programme lead; data owners (their overdue approvals); stewards (their overdue rows); the administrator,
  because only someone with manage settings can set up a digest.
- **Trigger**: month end, a week before the steering committee.
- **Done**: the lead knows the score movement since last month and its causes, every overdue owner or steward has been
  told, the board pack is scheduled for the committee, and an executive digest sends itself each month.
- **Target**: 20 minutes and 10 clicks (measured: see the
  [friction audit](friction-audit.md#measured-clicks-against-targets)).

## 1. Score trend

| # | Address | Control | Result |
|---|---|---|---|
| 1.1 | `/runs` | **Runs** in the map | The run timeline and the table; the baseline labelled |
| 1.2 | `/run/{id}` | The latest run's date | The run |
| 1.3 | same | **Compare with**: the run of a month ago; **Compare** | `/run/{a}/vs/{b}`: "12 of 15 objects scored higher and 3 lower. 14 rules started failing and 37 stopped." By object: measured, change, shown, New, Fixed, Worse, Better |
| 1.4 | `/o/{system}/{object}/runs` | An object, **Runs** tab | That object's trend run by run |

The run timeline in the top bar does the same: pick a run, **Compare with…**. For a document, Reports, **Create a
report**, **Trend report (PDF)** ([F31](friction-audit.md#findings)).

## 2. Owners' and stewards' overdue work

| # | Address | Control | Result |
|---|---|---|---|
| 2.1 | `/people` | **People** in the map | "4 of 6 people hold open work: 270 records, 34 overdue. 2 batches wait for your approval." Per person: open work, approvals waiting, **Overdue**, SLA met, breaches |
| 2.2 | `/people?open=person:{id}` | The person | Their objects, open work by object, the batches waiting for their approval |
| 2.3 | `/work?filter=open&assigned={id}` | **Open their work** | Their rows (all open, not only the overdue) ([F30](friction-audit.md#findings)) |
| 2.4 | same | **Assign…** to move rows, or People, **Balance work**, **Propose a plan**, apply with undo | Work spread |
| 2.5 | `/work?open=triage` | **Triage and SLA**, **Escalation chain** | Who is told after an SLA breach |
| 2.6 | `/people` | **Delegations across the team** | Who covers whose approvals, from when until when. An approver who is away and has no delegation is the usual cause of approvals waiting past their SLA |
| 2.7 | `/requests/workflows`, then a request at `/requests/{id}` | **Instances** and **My tasks**; on the request, the **History** card | Each workflow run with its current step, and on the request every decision with **When**, **Action**, **By** and **Status change** |

**Decision**: chase, rebalance or escalate. There is no "remind" action: the lead tells the person outside the
product or with a comment mention on a record or batch.

## 3. The steering committee pack

| # | Address | Control | Result |
|---|---|---|---|
| 3.1 | `/reports` | Account menu, **Reports** | Reports and schedules |
| 3.2 | `/reports?open=schedule:new` | **Schedule a report**: **Board pack (PDF)**, **Which run** "The latest finished run", cadence monthly, recipients; **Save the schedule** | The schedule with its next run |
| 3.3 | same | **Run it now** | Built on the worker and delivered; the next scheduled run is unchanged |

## 4. The executive digest

| # | Who | Address | Control | Result |
|---|---|---|---|---|
| 4.1 | Lead | `/admin/digests` | Not in the lead's Administration index; typed directly it reads "Managing digests needs the manage settings permission. Ask an administrator to grant it." ([F29](friction-audit.md#findings)) | Dead end |
| 4.2 | Administrator | `/admin/digests` | **Add a digest**: for the role Programme lead / CIO or a wave, cadence, channel (email, alert channel, webhook) | "Monday leadership digest, Role: Programme lead / CIO, Mondays at 07:00 UTC" |

**Hand-off lead to administrator**: outside Meridian.

## 5. Rule precision

Each month the lead checks that the rules still earn their place. The steps use the Precision view of the rules library.

| # | Role | Address | Control | Result |
|---|---|---|---|---|
| 5.1 | Lead | `/rules?view=precision` | **Precision** in the library views | Every rule with judged records, precision and the range it sits in. With no floor agreed: "No precision floor is agreed. Rules are measured and nothing is demoted." |
| 5.2 | Administrator | same | **Agree a floor**, accept or change the suggested 80%, 30 decisions, 95% and two people, **Agree the floor** | "The precision floor is agreed." In shadow mode the view says how many rules would be advisory and that nothing was changed |
| 5.3 | Lead | same | The **Proposed** chip | Rules whose measured precision stays below the floor; a critical rule reads "Proposal, needs approval" |
| 5.4 | Lead | same | **Confirm as advisory** on a rule, or **Open tuning proposal** | The rule keeps running and shows an Advisory chip; it leaves the score |
| 5.5 | Lead | same | **Restore** on an advisory rule, with a reason | "The rule is restored." The reason is kept in the rule's history |

**Decision**: whether a low precision means the rule is wrong or the data is. A rule with many "not an issue" decisions is tuned; a rule whose decisions are real stays as it is.

**Hand-off lead to steward**: the records that would make a rule's precision firmer sit in the steward's queue, see [find, fix, approve, send](find-fix-approve-send.md#6-records-to-judge).

## 6. Exclusions and dormancy sign-off (wave 3)

Each month the lead and an owner decide what SAP shows nobody uses.

| # | Role | Address | Control | Result |
|---|---|---|---|---|
| 6.1 | Lead | `/mdm/processes` | **Read now** if the evidence is old (the line carries the **Old** chip) | A new read; the window start is stated on every answer |
| 6.2 | Lead | `/mdm/lineage`, tab **Field usage** | Fields **Proposed for exclusion** | The list for the owner |
| 6.3 | Owner | same | **Approve exclusion** or **Keep the field**, note required | The sign-off is recorded with who and when |
| 6.4 | Lead | `/work` | **More tools**, **Cleaning queue**, tab **Plan**: **Dormant records**, **Open the list** | Eligible and blocked records by object |
| 6.5 | Owner | same | **Leave the proposed records out** or **Keep the proposed records in use** | Recorded; nothing is written to SAP |
| 6.6 | Lead | `/insights/money`, tab **Proven cost** | **Open documents on records with errors** | Documents behind the cost of the errors, per currency, with the window start |

**Decision**: leaving a field or record out is a statement for the load, not a change in SAP. Keep what a rule or a document still needs.

## Rules and packs each month

| Step | Who | Where | What happens |
|---|---|---|---|
| R.1 | Lead | Rules, start page | The line **Sample reviews waiting: {n}** counts rules that cannot go live yet. Queues shows the same count for the steward. |
| R.2 | Lead | Rules, **Overrides** | See every rule that differs in a region or country, and which imported pack set it. |
| R.3 | Administrator | Administration, access, **Rule packs** | Export the rules and settings as one signed file, or load a file from another tenant. The check shows the signature, the key fingerprint and every change before anything is applied. A file changed after signing cannot be applied. |
| R.4 | Administrator | same, **Keys** | Trust a key only after its key id is confirmed with the other tenant outside this system. |

## Hand-offs at a glance

| From | To | What | How they hear today |
|---|---|---|---|
| Lead | Overdue steward or owner | Catch up | SLA at risk and SLA breached notices go to them automatically; nothing from the lead in the product |
| Lead | Administrator | Set up a digest | Outside Meridian |
| Schedule | Steering committee | Board pack | Email or channel delivery |
| Administrator | Another tenant | A rule pack | The file and its key id, outside Meridian |

# Approvals and exceptions

Every value decided in Work waits in a fix batch until a second person approves it. That is the four-eyes rule, and it has no bypass: whoever drafted a batch cannot approve it. Exceptions are records signed off without a change, as **not an issue** or **accept risk**, with a reason. Both live in the Work ledger, under their own chips: **Waiting for approval** and **Exceptions**. Open approvals from the command line by typing "approve", or at `/work?filter=approvals`.

## Waiting for approval

The sentence reads, for example, "612 records wait for approval: the values are in a draft fix batch that a second person approves." The rows are grouped by batch. Each batch heading names the batch (for example **B-241**, "Unit of measure and material type"), who built it, the records, the value at risk, the due date and the state, with **Approve** and **Send back** on the heading.

Open a batch to read it in the batch inspector:

- **Facts**: batch, name, status, owner, steward, created, due, records and value at risk.
- **Records**: each change as the SAP field and the pair of values, for example "`MARA-MEINS` STK to EA". The first 50 show in the inspector; **Open all 328 in the ledger** opens the rest.
- **Approval trail**: who drafted it and who proposed the values, with times.
- **Actions**: **Approve**, **Send back** (with a reason the steward reads), **Download sheet** and **Reassign…**. "Approving acts on the whole batch. You can take it back from the notice that follows."
- **Watch** and **Comments**.

## After approval

Approval does not touch SAP. It is Meridian's record that the values are right. The approved batch is exported as a load file for your SAP process, and records then read **Sent to SAP**. Where live write-back is switched on for the deployment (`MERIDIAN_LIVE_WRITEBACK_ENABLED`, material master, customer, business partner and vendor on ECC, S/4HANA on premise and EWM), an approved change can go to SAP through standard BAPIs instead: each record is simulated first and committed only when SAP's RETURN messages hold no error, those messages are kept per record, and each request needs someone other than the requester. A vendor goes live only where SAP holds it as a business partner with the supplier role (always on S/4HANA, on ECC where customer/vendor integration is active): its name, search term, address and bank account holder go through the business partner, and Meridian asks the system per record before anything is sent. Vendor company code and purchasing data, every vendor on a release without that integration, and every other object go out as a load file, each with its reason. Either way the work is not finished until a run says so: the next finished run reads the records again, and those that pass become **Fixed**. A record that still fails returns to **To fix**.

With live write-back switched on, the inspector of an approved batch (open it from **Work** or the inbox) carries a **Live write-back** section, and its load file button reads **Export load file**. **Check with SAP** comes first and sends nothing: a table lists each field of the batch with the record, whether it goes by **BAPI** (and which BAPI) or by **Export**, and the reason a field cannot go by BAPI. For vendor fields the check asks SAP which vendors are business partners there, so a vendor field reads **Export** with the reason when the system cannot take it. Then **Send to SAP**, for an approver who did not build the batch, asks once with the number of records and starts a run. The request returns at once; a background worker writes the records in chunks and saves the result of each chunk before it starts the next, so a large batch does not time out and nothing SAP has committed is lost if the service restarts. A second **Send to SAP** while a run is open shows that run instead of starting another.

While the run is open the section refreshes by itself. It shows a progress bar and the counts of records committed, failed, to check in SAP and still pending, plus how many fields stay for the export. Each failed record is listed with its key and description, its state and the RETURN messages SAP gave, each with type, message class, number and text. When the run is done the batch reads **Sent to SAP** and the audit log holds one event with the counts; fields without a BAPI still go out with **Export load file**.

A run stops by itself with a readable reason when the connection to SAP fails several times in a row; it is then **Paused**. Fix the connection and press **Resume**. A run that shows no progress for a long time is marked stale and can be resumed the same way. **Resume**, **Cancel run** and **Retry failed** need the approve permission and, like the send, someone other than the requester. **Retry failed** queues only the records SAP refused. A record that was being sent when a worker died is never sent again on its own, because Meridian cannot know whether SAP committed it: it reads **To check in SAP**. Check the record in SAP, then press **Checked in SAP, send again**, which queues the refused records and the ones to check; a record already committed in an earlier run of the batch is never written twice.

The record statuses, in order: **To fix**, **Fix proposed**, **Waiting for approval**, **Approved**, **Sent to SAP**, **Fixed**. Exceptions are **Not an issue** and **Accept risk**.

## Open documents and the second approver

A draft batch shows **Open documents these changes touch**: the kinds (open payables, purchase orders, sales orders, invoices in process, stock), the count of each and the amounts per currency. Amounts are the stored values of the documents and are never converted or added. A kind that was not read shows **Not read**. The evidence line states when SAP was read and where the document window starts.

The gate has three modes. **Gate: off** only shows the list. **Gate: warn** adds "This would need a second approver once the gate is on." **Gate: enforce** requires a second person: "A second person must approve this because of open documents." If the send is refused, the sentence of the refusal shows with **Send back**, which returns the batch to its owner with that reason.

A merge that touches open documents is held as a request. **Merges waiting for approval** lists them; a second person uses **Approve** (the merge runs after you confirm) or **Reject** (a reason is required, both records stay).

## Exceptions

The sentence reads "48 records are signed off as not an issue or an accepted risk." The columns change to **Resolution**, **Reason**, **Signed off by** and **When**, for example "Accept risk: Replaced by the new plant in wave 2; the risk is accepted until then". **Reopen** "Puts the record back to rows to fix. Needs the apply permission."

## Act on exceptions, write-backs, change requests and contract breaches

1. **An exception**: open the exception, read the reason it was raised, then choose **Accept risk** with a reason, or **Not an issue**. An accepted risk keeps the record out of the failing count until the date you set; the decision is in the audit log.
2. **A write-back**: open the batch that is waiting to be sent to SAP and check the proposed values. Select **Send to SAP** to write them. If SAP refuses a row, the row stays in the batch with SAP's message; fix it and send again, or remove it.
3. **A change request**: open it from Requests, read the checks, then **Approve** or **Reject** with a reason. If a step has passed its due time, say so in a comment so the next approver is told.
4. **A contract breach**: open the contract on People. A breached promise shows which score or dimension fell short. Tell the owner, or open the failing records to start the fix. The contract is compliant again after a run that meets it.

## The numbers and where they come from

- **The chip counts** are distinct records in each state in the latest run of each object in scope: "612 records wait for approval" counts records, not batches.
- **Records** and **Value at risk** on a batch are the records in it and their cost-model estimate, in the tenant currency.
- **Due** comes from the SLA days for the batch's worst severity, set under Triage and SLA.
- **Fixed** is set only by a run: a value waiting for approval, approved or sent to SAP never counts as fixed.

## Change requests

**Requests**, under Fix on the rail, lists change requests: a request to create a material, customer, vendor or business partner in SAP, or to change one. The views are **Mine**, **To approve** and **All**, with filters by status, object and kind. Each row opens the request on the right (`?open=request:{id}`).

The banner on top says "Change requests". Its headline counts what waits ("3 requests wait for approval", or "No request waits for approval") and the line under it says whether any failed ("1 request failed to reach SAP and need a new look." or "Nothing has failed in this list."). Three figures: **Waiting** ("submitted or in approval"), **Failed** ("did not reach SAP") and **Drafts** ("not yet submitted"), all counted over the requests in the current view and filters. The one button is **New request**. Under the banner, **Requests per person** is a horizontal bar per requester, the eight with most requests, with "4 requests" at the end of the row. Aletheia is docked on the right.

- **New request**: choose the object and the kind, give the SAP key when you change a record, a title, and the fields, one `TABLE.FIELD=value` per line. **Check** saves a draft and runs the rule pre-checks and the duplicate search: failed rules link to the rule and likely duplicates to the golden record, with how alike they are. **Submit for approval** sends it into the approval workflow once the check shows no problem. Needs the master data write permission.
- **The request inspector** shows the proposed values, the checks, the approval steps with who decided each and when, the history, comments and attachments. The requester can cancel a request that is not finished; a request that failed in SAP can be retried once you have checked in SAP that the record does not exist; a request with a load file can be exported.
- **Your decision**: when a step waits for you, the inspector of the request shows **Approve**, and **Reject** with a reason the requester reads. The step, its due time and whether you decide on behalf of someone are stated.

### Data collection form

**Use the form**, beside **New request** on the Requests banner, opens the data collection form (`/requests/new`). Choose the object (material, customer, vendor or business partner) and whether you create a new record or change one; a change needs the SAP key of the record, and the label names its key field. The fields come from the SAP data dictionary and the object's rules, never from a free list: each shows its `TABLE.FIELD`, its description, and whether it is required to create. A field checked against an SAP check table offers its allowed values as a list, with the table it was checked against; the live values of the connected system appear when the address carries `?system=`, otherwise the values the rules and the data dictionary know.

To collect data with the form: 1. Open **Use the form**. 2. Choose the object and new or change. 3. Fill in the fields, starting with the ones marked required. 4. Select **Check against the rules** and fix what shows under each field. 5. Select **Submit for approval**.

**Check against the rules** saves a draft and runs the object's rules: a failing rule shows under the field it concerns, and a list says which required fields are still empty. **Submit for approval** sends the request into the same approval workflow as any other request and opens it. Nothing is written to SAP until the request is approved. The form needs the master data write permission; without it the screen says so.

### Ageing and due time

An open request shows how long it has waited. The list has **Age** and **Due** columns: the age in days or hours, and the due time of the approval step that waits. The banner adds an **Overdue** figure, and when a request is past the due time of its waiting step the banner turns to no-go and says "2 requests are past the due time of the waiting approval step." The inspector states **Waiting for** (the step), **Due** and **Age**. The due time comes from the hours set on the step in the approval workflow.

### Field history

The inspector has a **Field history** table. Every field that was set, changed, removed, defaulted or derived on the request is kept with the old value, the new value and the person who did it, with the field description beside each code. A request without a field change says "No field change is recorded for this request."

### Entry defaults

**Entry defaults** on the Requests screen lists values a new **create** request gets in the fields its requester leaves empty. A change request is never defaulted. Each default is a field as `TABLE.FIELD` and a value; the history shows them as **Defaulted**. Adding (**Save default**) or removing a default needs the manage workflows permission.

### Mass change

Choose the kind **Mass change** in **New request** to change the same field or fields on many records in one request, up to 10,000. Paste the record keys, one per line; a bare number takes the key field of the object (`?keys=` in the address fills them in). Give the field and the value. The **preview** shows, per record, the current value from Meridian's own data beside the proposed one, with the counts found, not found, would change and already hold the value; it shows the first rows only. The request then goes through the same approval steps and permissions as a single change. On approval the history holds one row per record and field that changes, and a load file is delivered. Nothing is written to SAP by Meridian, and no record data goes to an AI.

### Derivation rules and critical fields

The button **Derivations and critical fields**, beside Entry defaults, opens two lists; every code shows its description. Adding and removing needs manage workflows.

- **Derivation rules.** A rule says: when a field of the request holds one of the listed values ("Is one of", separated by commas), set another field. The new value is either a **constant value** or a **copy from field**: the request's proposed value of a source field, skipped when that source is empty. For example, when `MARA.MTART` is `ROH`, set `MARC.BESKZ` to `F`. Rules run in the order they were made when a request is created or updated, before the check, so a later rule sees what an earlier one set. A derived value is authoritative and shows as **Derived** in the field history.
- **Critical fields.** A list of fields per object. A request that touches one is flagged critical in the list and the inspector and gets an extra **Critical field** approval step after the usual steps, decided by a second person who is not the requester or an earlier approver. Administrators can also use the critical fields of a request in the conditions of their own workflow steps.

## Process analytics

Process analytics at /requests/analytics shows how change requests move through approval. Pick a window of 30, 90, 180 or 365 days and, if you like, one object.

Cycle time runs from submission until the record is created in SAP. Approval time runs from submission until the last decision. A step's dwell runs from the moment the step became active until its decision. A task breaches its SLA when it was decided after its due time, or is still pending past it. The bottleneck is the step with the longest median dwell; a tie goes to the step with the most breaches. Percentiles are nearest-rank, so each figure is a real request or task.

The open backlog is split by the time since submission, and the weekly flow compares requests submitted with records created. The objects table shows the outcome of the requests for each object and its cycle time.

### Forecast

The Forecast panel on process analytics, and the Forecast column of the change request list, say when the step each open request waits on is likely decided and how likely it is to miss its SLA. Both come from the dwell of the same step on requests decided in the last year: first the same object, kind and step when at least three such tasks exist, otherwise the same step on any object. Only tasks that waited longer than this one has already count, so a request that has waited two days is compared with tasks that also took more than two days. The likely decision is the median of those dwells, the late case is the 90th percentile, and the breach risk is the share of them that took longer than the step's SLA. A request already past its due time shows SLA missed. The steps still to come add their own median dwell, which gives the time the whole request is likely done. Open the Based on cell to see each decided task the forecast rests on, with its dwell and decision date. A step with no decided history shows No history rather than a guess.

## Approval workflows

`/requests/workflows` lists the workflows under **Definitions**, with **Instances** and **My tasks** beside them. **New workflow** opens a short wizard: **Workflow name**, an optional **Description** and **Approves** ("The kind of request this workflow handles"), then the steps. Each step has a **Step name**, an **Approver rule** (for a role, the **Permission** whose holders may decide), **Approvals needed** (**Any one approver** or **Every approver**) and **SLA hours** ("Blank for no limit"). **Add step** adds one; **Remove step** takes one away. **Review** lists the steps and any problem; tick **Make this the active version**, then **Create workflow**.

To change a workflow, open it and choose **New version**; the wizard ends with **Save new version**. **Activate this version** puts a saved version to work. "New approvals start on this version. Approvals already in progress keep the version they started on."

A request's page shows its steps with **Approve** and **Reject**, and a **History** card: the approval history with **When**, **Action**, **By** and **Status change**. When a request matches no step of the active workflow, Meridian says "No step of the active workflow applies to this request; nothing can approve it." Fix the workflow, not the request.

## Four eyes and segregation of duties

Meridian refuses a decision that breaks four eyes, and says why:

- "The requester cannot decide this step."
- "You approved another step of this request; a different person decides this one."
- "You are not an approver of this step."
- "You have already decided this step."

The cleaning queue applies the same rule to fixes: "You proposed this change, so another user must approve it", and "A different user must write a change they approved". An edited value needs a fresh approval: "Edited values need a new approval".

## Delegation and escalation

- When an approver is away, their approvals go to the person they named under People, **More**, **Delegations** (see People and inbox). The decision is recorded as the delegate's, on behalf of the person away. Four eyes still holds for the delegate.
- A batch past its due date is escalated by the escalation chain under **Triage and SLA** (see People and inbox).

## Blocked by policy

A policy pack with a submit gate stops a change request, or a batch on Approvals, whose findings reach the gate's severity. The card **Blocked by policy** names each blocking class with its authority, and lists the failing rules with **Rule**, **Field** and **Severity**: "Fix the failing rules, then submit again." On Approvals it reads "Fix the failing rules, then approve again." The gate is set per pack under Rules, policy packs: "Does not block" or "Blocks at {severity} and above". Setting, clearing and each block are written to the audit log as `policy_gate_set`, `policy_gate_cleared` and `policy_blocked`.

## What you can do, by role

- **Data owner** (approve): approve or send back batches you did not draft; sign records off as exceptions.
- **Data steward**: draft batches, read their state, reopen exceptions; a steward who also holds approve can approve other stewards' batches, never their own.
- **Programme lead**: approve, reassign batches.
- **Auditor**: read batches, trails and exceptions as four-eyes evidence; export them.

## Keyboard

- `⌘K`, then "approve", opens the approvals.
- `j` and `k` move, `Enter` opens the batch or the row; `n` and `r` sign the selected rows off.
- `⌘Z` undoes an approval or a sign-off from the notice.

## When something is wrong

- **"No value is waiting for approval. Accepted and entered values land here until a second person approves them."** Nothing is pending.
- **Approve is missing on a batch**: you drafted it, or your role does not hold approve. Ask another approver.
- **"Sent to SAP" records come back as To fix**: the load did not take. Check the file was loaded completely, into the right client, and that the run you read finished after the load.
- **A sign-off is missing its reason**: the reason is required when you sign off; older records may show "The API does not send the reason yet".

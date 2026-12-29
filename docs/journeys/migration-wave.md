# Journey: migration wave

A wave is a set of objects moved together in one cutover, with a target date, a stage and a gate. The programme lead
fixes a baseline, reads each object's readiness, simulates which fixes would release the wave, drives the work, and
on the day decides go or no-go with a readiness certificate.

- **Roles**: programme lead (analyse, approve), data owners (sign the certificate for their objects), stewards (do
  the fixing, see [find, fix, approve, send](find-fix-approve-send.md)), process analyst (what the blocked process
  steps are).
- **Trigger**: a wave's target date is set, or a mock load is planned.
- **Done**: the wave's verdict is **Go**, the gate is passed, the certificate is issued with its SHA-256 and every
  required signer has signed, and the wave is signed off in the Migration waves panel.
- **Target**: setup in 30 minutes and 12 clicks; the go/no-go decision on the day in 5 minutes and 4 clicks (measured:
  see the [friction audit](friction-audit.md#measured-clicks-against-targets)).

## 1. Baseline

| # | Address | Control | Result |
|---|---|---|---|
| 1.1 | `/runs` | **Runs** in the map; the run to measure against | `/run/{id}` |
| 1.2 | `/run/{id}` | **Pin as baseline** | "Pinned as the baseline. Later runs of this system compare with it by default." |

## 2. Plan the wave and its gate

| # | Address | Control | Result |
|---|---|---|---|
| 2.1 | `/` | **Waves** (the Coverage switch) | `/?view=waves`: each wave with its verdict counts and "Gate not passed, 2 of 3 not met" |
| 2.2 | `/?view=waves&open=waves` | **Edit** on the wave heading | The Migration waves panel, every wave in one form ([F15](friction-audit.md#findings)) |
| 2.3 | same | **Name**, **Target date**, **Stage** (Plan, Mock load 1, Mock load 2, Dress rehearsal, Cutover); **Add a wave**; **Objects** | **Save changes** |
| 2.4 | same | **Gate**: **Min score**, **Zero criticals**, **Contracts met**; **Save the gate** | Each condition with what fails it now ("below 85.0: Accounts payable, Asset accounting, Controlling") |

**Decision**: which conditions. "No gate yet: a wave without one moves on its verdict alone." Contracts met needs an
active data contract naming the objects (People, **Data contracts**).

## 3. Readiness of each object

| # | Address | Control | Result |
|---|---|---|---|
| 3.1 | `/?view=waves` | A no-go object of the wave | `/o/{system}/{object}` |
| 3.2 | `/o/{system}/{object}/readiness` | **Readiness** tab | The dimension chart, the verdict and cap in words, "Migration waves" with blocking gaps and the wave threshold ([F16](friction-audit.md#findings)) |
| 3.3 | `/o/{system}/{object}/processes` | **Processes** tab | Which process steps the data blocks (the process analyst's view) |

## 4. Simulate fixes

| # | Address | Control | Result |
|---|---|---|---|
| 4.1 | `/o/{system}/{object}` | **Simulate fixing…** on the Rules tab | "Simulation: nothing is changed in SAP or in Meridian." The failing rules, ticked |
| 4.2 | same | Untick what will not be fixed in time; **Simulate fixing 10 rules** | The score and verdict the object would have |
| 4.3 | `/o/{system}/{object}/processes` | **What if these rules were fixed**: tick rules | Which process steps would be ready; computed in the browser |

**Hand-off lead to stewards**: the next-step button **Clear the 3 no-go objects in Wave 1: finance foundations**
should open those objects' work ([F14](friction-audit.md#findings)); the lead assigns rows in Work (**Assign…**) or
uses People, **Balance work**. The assignee hears through the **assignment** notice and the weekly digest.

## 5. Go or no-go on the day

| # | Address | Control | Result |
|---|---|---|---|
| 5.1 | `/?view=waves` | **Waves** | The verdict counts and the gate state for the run in the top bar |
| 5.2 | `/?view=waves&open=certificate:{wave}` | **Certificate** on the wave heading | "Not issued", the required signers |
| 5.3 | same | **Issue the certificate** | Issued: each object's score at its latest run, the exceptions and contracts behind it, and a SHA-256; or the reasons it cannot be issued ([F18](friction-audit.md#findings)) |
| 5.4 | Each signer, same address | **Statement (optional)**, **Sign version 1** | "Signed. Waiting for 2 more owners." until every owner has signed; then **Download PDF** |
| 5.5 | `/?view=waves&open=waves` | **Sign off Wave 1: finance foundations** (needs approve; only when the verdict is go) | "Signed off by ... on ..."; any later change to the wave clears it |

**Decision**: go, or no-go with the named objects and rules. "A wave shows every object no-go but scores look close to
target: the cap holds them." Clear the critical rules first.

**Hand-off lead to signers and the steering committee**: the signers need to be told outside the product or by a
comment with `@` on the certificate; the committee gets **Share and export**, **Share this page as a link** (read-only,
expires), or the board pack from Reports.

## 5a. Field usage, dormant records and value mapping (wave 3)

Before the load the lead trims what is not worth moving, using what SAP itself recorded.

| # | Role | Address | Control | Result |
|---|---|---|---|---|
| 5a.1 | Lead | `/mdm/processes` | **Read now** on the card **Field and document evidence** | Coverage by table family, each with where its window starts; a table that could not be read says **Not read** |
| 5a.2 | Lead | `/mdm/lineage`, tab **Field usage** | The state chips: **Unused**, **Filled, never changed**, **Written, not read** | Fields proposed for exclusion; open one to see who writes and reads it |
| 5a.3 | Owner | same | **Approve exclusion** or **Keep the field**, with a note | The decision is recorded; no rule is switched off and no load changes |
| 5a.4 | Lead | `/work` | **More tools**, **Cleaning queue**, tab **Plan**: the card **Dormant records**, **Open the list** | Records with nothing happening for the agreed months; those held by open documents are listed as blocked |
| 5a.5 | Lead, then Owner | same sheet | Tick the records. The lead: **Propose to leave out**. The owner: **Leave the proposed records out** or **Keep...**, a note each | Left-out records are not loaded; nothing is written to SAP. **Draft a batch that sets the deletion flag** still needs approval |
| 5a.6 | Steward | `/load/compare`, the pair, tab **Config** | **Configuration values by behaviour** | Two codes that behave the same are paired (**Behaves the same**); the same name with another behaviour is flagged **Same name, different behaviour**. Without transactions in the target the card says "Compared by configuration only: the target has no transactions yet." |
| 5a.7 | Steward | `/load/maps` | Column **Origin** on the value map | **Behaviour**, same key, same name or a steward's own entry |

## 6. Key forecast before a merge

When the wave merges systems, company codes or plants, the numbers are checked first.

| # | Role | Address | Control | Result |
|---|---|---|---|---|
| 6.1 | Lead | `/load/keys` | **New forecast**: name, target, sources, objects | The forecast is created, `/load/keys/{id}` |
| 6.2 | Lead | `/load/keys/{id}` | **Run forecast** | Summary of keys compared, free, same object, different object and what needs a decision |
| 6.3 | Steward | same, **Collisions** | **Decide** on a key, a number in the target | "The decision was saved. Someone else confirms it." |
| 6.4 | Owner | same, **Mapping** | Confirm the proposed rules and decisions | A second person confirms what the first proposed |
| 6.5 | Lead | same | **Check mapping**, then **Agree** | "The mapping is complete and safe", then "The mapping is agreed." Agree is disabled with the first problem as its tip until the check passes |
| 6.6 | Lead | same | **Download mapping** | The agreed mapping per object, as a file |

## 7. Predicted load errors, forecast, cutover and evidence

Before and after each mock, four questions are answered where they are asked.

| # | Role | Address | Control | Result |
|---|---|---|---|---|
| 7.1 | Steward | `/load/runs/{id}`, tab **Load simulation** | **Predicted errors** | Each cause in words, the field, the records and the expected SAP message, or "Not learned yet" until a log has shown it. On the baseline a notice says the predictions are provisional |
| 7.2 | Lead | same tab, **After the mock** | **Upload a load log**, check the mapping, **Upload the log** | The match rate, precision and recall. With no reconciliation the card says the successes are inferred |
| 7.3 | Steward | same card | **Failures we did not predict**, **What was learned**, **Dismiss** | The misses by message with sample records; a learned rule can be dismissed by a person who may manage rules |
| 7.4 | Lead | `/load/waves/{id}` | **Objects** card, switch **Object**, **Organisational unit**, **Process**; select a **Status** | Readiness, open work, exit date and status; the forecast sheet gives the weekly rates and the reasons. Rates are per week, never per person |
| 7.5 | Lead | `/load/plan` | **Stage plan** | Planned start, end, posting date and parallel loads per stage; the next mock sets the deadline |
| 7.6 | Admin, then Lead | `/load/go-live`, tab **Cutover runbook** | **Build from the load order**, **Try a change** | The predicted duration against the window and a verdict; a trial replaces the strip until you go back. Building or changing the runbook needs the manage settings permission, which the lead does not hold ([F57](friction-audit.md#findings)) |
| 7.7 | Load lead | `/load/runs/{id}`, tab **Load files** | Column **Evidence**, **Verify now**, **Download** | Each check of the pack; a failed check is named and nothing else is shown as trusted |
| 7.8 | Admin | `/admin/signin` | **Signing key**, **Rotate** | The fingerprint to record outside the system; older packs still verify |

## 8. Live move to a new instance: second user's approval

A live "Move to new instance" run, and a live delta, write to the target. They need the live write-back flag on the
server, no sandbox mode, and a second user's approval of the plan as pre-flighted now.

| # | Address | Control | Result |
|---|---|---|---|
| 8.1 | `/load/move`, step **Load** | The preparer runs the dry run | "Dry run passed". The card **Second approval for the live load** shows "Waiting"; **Load into {name}** is off and says why |
| 8.2 | same | A second user with the approve permission opens the plan and writes a comment | **Approve live load**, or **Reject live load** (a rejection needs the comment) |
| 8.3 | same | The user who prepared the plan | Cannot decide: the card says a different user must |
| 8.4 | same | A user other than the approver starts the live run | **Load into {name}** is on. The approver cannot start it |

**Decision**: approve or reject. The approval holds for this plan and this pre-flight only: a new plan or a new
pre-flight voids it and the card returns to "Waiting". The same card shows on the delta step.

## Rules for the wave

| Step | Who | Where | What happens |
|---|---|---|---|
| W.1 | Lead | Administration, **Rule packs** | Load the rule pack of the earlier wave or of a sister tenant. Dry run first: the check lists what would be added, changed or left alone. Choose the sections to take. |
| W.2 | Lead | Rules, **Regions and countries** | Give a country its own severity or switch a rule off for it. Layers are off by default; the page says so. |
| W.3 | Steward | Object page, **Found in text** | Values found in descriptions show the marked place in the source text. Accept the ready ones, correct or refuse the rest. Aletheia reading is off by default and runs on your own network only. |

## Hand-offs at a glance

| From | To | What | How they hear today |
|---|---|---|---|
| Lead | Stewards | Objects to clear | Assignment notice and digest, once rows are assigned |
| Lead | Owners (signers) | Sign the certificate | Not notified by the product; a comment mention or an email |
| Lead | Steering committee | Go or no-go | Share link or board pack |
| Lead | Another tenant | A rule pack | The file and its key id, outside Meridian |

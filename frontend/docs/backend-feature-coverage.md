# Backend feature coverage

Every API route, the feature it serves and the screen a user reaches it from by clicking from the nav. D page is the D Fusion mock page (p09 to p34).

Generated on 2026-12-07 from origin/main plus this branch. The route-to-screen link comes from a static scan of the frontend API clients and the pages that import them, corrected by hand where a URL is built in a helper.

- Routes: 950
- Reachable from a screen before this change: 874
- Newly reachable with this change: 16
- Covered by an equivalent route already on a screen: 2
- Internal, not user-facing: 25
- Still missing a screen: 33

| route | feature | screen | D page |
|---|---|---|---|
| `POST /api/v1/assistant/ask` | ask | internal: no screen needed; the Aletheia chat uses /assistant/ask/stream, this non-streaming twin serves integrations | n/a |
| `GET /api/v1/auth/roles` | The permission matrix itself (api/services/rbac | MISSING: role catalogue; People screen uses its own role list, needs a picker refactor | - |
| `GET /api/v1/comments/mentions/unread` | unread_mentions | MISSING: unread mentions; needs a top-nav badge (group A shell) | - |
| `GET /api/v1/config-pairing/finding-context` | get_finding_context | NEW: Clean > Findings, finding drawer, Configuration behind this rule card | p18 |
| `GET /api/v1/config/alignment/{module}` | List alignment findings for a specific SAP module | MISSING: config alignment per module; needs a per-module drill on Systems (p26) | - |
| `POST /api/v1/config/discover` | Run full config intelligence analysis on SAP transactional data | MISSING: starts a configuration read; write action, needs role-gated confirm on Systems (p26) | - |
| `GET /api/v1/connectivity/config-load` | Configuration status of every active system (latest source load each): loaded, with_gaps,  | MISSING: connection config load; admin connection wizard, needs design | - |
| `GET /api/v1/data-requests/{request_id}/status` | Progress counts and the state of each item, read from its change request or cleaning queue | MISSING: request status poll; request detail reads the full request instead | - |
| `GET /api/v1/ddic/fields` | Standard ECC 6 | MISSING: DDIC field list; belongs in rule editor field picker (p28) | - |
| `GET /api/v1/field-mappings/module/{module_name}` | Return all field mappings for a specific SAP module | MISSING: field mapping per module; belongs in Load maps (p20) | - |
| `GET /api/v1/findings/rules/{check_id}/applicability` | Where a rule applies: one row per active system with the applicability judged from that sy | NEW: Clean > Findings, finding drawer, Where this rule applies card | p18 |
| `GET /api/v1/findings/{finding_id}/report-context` | Return report-level context for a single finding (cross-finding patterns, | NEW: Clean > Findings, finding drawer, Report context card | p18 |
| `POST /api/v1/glossary/batch-lookup` | Batch lookup glossary terms by TABLE | MISSING: bulk term lookup; used only by integrations, no screen use case yet | - |
| `GET /api/v1/lineage/impact/{version_id}` | get_impact | NEW: Object > Lineage, What this run's failures reach card | p10 |
| `POST /api/v1/master-records/{record_id}/writeback` | What a write-back of this golden record would do, per target system | NEW: MDM > golden record, Write-back check card (read only, role-gated button, writes nothing) | p19 |
| `GET /api/v1/migration/move/plans` | list_plans | MISSING: move plans list; Load > Move shows the current plan only | - |
| `POST /api/v1/owners/digests/send` | Write the weekly digest notification now, for one owner or all of this tenant's owners | MISSING: sends owner digests; outbound mail, needs role-gated confirm in People > Digests (p31) | - |
| `GET /api/v1/policy-packs/{pack_id}/evidence` | Per class of the pack: its authority, the rules that evidence it with their pass rate and  | MISSING: policy pack evidence; belongs in Scoring and gates (p30) | - |
| `PATCH /api/v1/process-designer/models/{model_id}` | patch_model | MISSING: process model edit (PATCH); belongs in Process designer (p29) | - |
| `GET /api/v1/process-designer/models/{model_id}/export/pptx` | export_model_pptx | MISSING: PPTX export; belongs in Process designer (p29) header | - |
| `GET /api/v1/process-designer/models/{model_id}/export/signavio` | export_model | MISSING: Signavio export; belongs in Process designer (p29) header | - |
| `GET /api/v1/process-designer/models/{model_id}/overlay/{version_id}` | DQ colouring per L5 and per L4 for an analysed dataset version, plus its discovered varian | MISSING: run overlay on a process model; belongs in Process designer (p29) | - |
| `GET /api/v1/process-designer/reference/export/pptx` | export_reference_pptx | MISSING: PPTX export; belongs in Process designer (p29) header | - |
| `GET /api/v1/process-designer/reference/export/signavio` | export_reference | MISSING: Signavio export; belongs in Process designer (p29) header | - |
| `POST /api/v1/remediation/batches/from-cleaning` | Draft batch from approved cleaning items | MISSING: creates a remediation batch; write action, needs role-gated confirm flow in Clean flow (p11) | - |
| `POST /api/v1/remediation/batches/from-simulation` | Draft batch from a finished simulation's record fixes (Redis, 24 h) | MISSING: creates a remediation batch; write action, needs role-gated confirm flow | - |
| `GET /api/v1/remediation/batches/{batch_id}/diff` | Before/after per record, grouped — what this batch actually changes | MISSING: batch diff view; belongs in the batch detail of the Clean flow (p11) | - |
| `PATCH /api/v1/remediation/batches/{batch_id}/items/{item_id}` | Steward enters (or clears) the proposed value | MISSING: edit one batch item; write action, needs batch-item editor | - |
| `GET /api/v1/rules/coverage` | Rules per module and DAMA dimension for this tenant, from the same rows as /rules | MISSING: rule coverage per object; belongs in Rules (p28), group E scope | - |
| `GET /api/v1/rules/export` | Every rule matching the same filters as GET /rules, as CSV or XLSX (no pagination) | MISSING: rule export csv/xlsx; belongs in Rules (p28) header | - |
| `GET /api/v1/rules/history` | Hit-rate history for every check in one module, newest-run-first: the last | MISSING: rule change history; belongs in Rules (p28) | - |
| `GET /api/v1/rules/names` | Plain rule names by check id for this tenant: | MISSING: rule name lookup; used by rule-text helpers, not a feature | - |
| `GET /api/v1/rules/{rule_id}/history/export` | Hit rate of one rule per analysis run, newest first, as CSV or XLSX | MISSING: rule history export; belongs in Rules (p28) | - |
| `GET /api/v1/systems/{system_id}/versions/{version_id}/profile` | version_profile | NEW: Runs > run > Profile tab, read through the run's system | p12 |
| `POST /api/v1/upload/match` | Detect SAP module and map CSV/Excel columns to expected TABLE | MISSING: column auto-match for uploads; needs to sit inside the upload wizard (group C clean flow) | - |
| `POST /api/v1/upload/roundtrip/batch` | Several edited files in one call (one per object) | MISSING: batch round-trip upload; single-file round-trip is on the clean flow, batch needs a multi-file upload design | - |
| `GET /api/v1/versions/compare/records` | Per check: records newly failing, no longer failing, and still failing between two runs | NEW: Runs > paired run, Record changes by rule card | p12 |
| `GET /api/v1/versions/compare/records/{check_id}` | compare_records_list | NEW: Runs > paired run, Record changes by rule, Show records (paged keys) | p12 |
| `GET /api/v1/versions/{version_id}/findings/{check_id}/records` | The SAP records this check found failing in this version (finding_records): key plus | NEW: Clean > Findings, finding drawer, failing records table (paged) | p18 |
| `GET /api/v1/versions/{version_id}/findings/{check_id}/records/export` | Every SAP record this check found failing in this version, as CSV or XLSX | NEW: Clean > Findings, finding drawer, failing records Export button | p18 |
| `POST /api/v1/work/build` | Queue a work-list build for a run that has none (runs from before the work list, or a fail | MISSING: work-item builder; action needs a confirm flow in Steward queues (p17) | - |
| `GET /api/v1/writeback/requests` | Every live write-back request, newest first, whatever its state (pending, approved, reject | MISSING: SAP write-back request log; write-back screen not in D, needs a design | - |
| `GET /api/v1/writeback/requests/{request_id}` | One request with each changed field before and after, who requested it, who can approve it | MISSING: SAP write-back request log; write-back screen not in D, needs a design | - |
| `POST /api/v1/z-objects/detect` | Run full Z-Object Intelligence analysis pipeline | MISSING: Z-object detection; write action, needs a confirm flow on Systems (p26) | - |
| `POST /api/v1/access-requests` | Ask the administrators for a permission (by name, as a refusal names it, or as a resource  | admin/[section]/page.tsx | p31 |
| `GET /api/v1/access-requests` | Admins (manage_users) see every request; everyone else only their own | admin/[section]/page.tsx | p31 |
| `POST /api/v1/access-requests/{request_id}/decide` | decide_access_request | admin/[section]/page.tsx | p31 |
| `POST /api/v1/actions/undo` | Invert one decision | admin/[section]/page.tsx | p31 |
| `GET /api/v1/admin/api-keys` | Every key, newest first | admin/[section]/page.tsx | p31 |
| `POST /api/v1/admin/api-keys` | Create a key (and, unless ``service_user_id`` is given, its service account with the chose | admin/[section]/page.tsx | p31 |
| `PATCH /api/v1/admin/api-keys/{key_id}` | Rename a key, change its scopes (the grants of its service account, under the same guards  | admin/[section]/page.tsx | p31 |
| `DELETE /api/v1/admin/api-keys/{key_id}` | Remove the key | admin/[section]/page.tsx | p31 |
| `POST /api/v1/admin/api-keys/{key_id}/revoke` | Stop the key working at once | admin/[section]/page.tsx | p31 |
| `GET /api/v1/admin/assignment-template` | get_template | admin/page.tsx | p31 |
| `PUT /api/v1/admin/assignment-template` | put_template | admin/[section]/page.tsx | p31 |
| `POST /api/v1/admin/assignment-template/apply` | apply_template | admin/[section]/page.tsx | p31 |
| `GET /api/v1/admin/assignment-template/gaps` | template_gaps | people/assignments/page.tsx | p31 |
| `GET /api/v1/admin/config-bundle` | export_bundle | admin/[section]/page.tsx | p31 |
| `POST /api/v1/admin/config-bundle/import` | import_bundle | admin/[section]/page.tsx | p31 |
| `GET /api/v1/admin/doctor` | Run every subsystem probe concurrently, return a single summary | admin/[section]/page.tsx | p31 |
| `POST /api/v1/admin/purge-tenant` | Step one (no token): returns ``{token, executes_after}`` 24 hours out | admin/[section]/page.tsx | p31 |
| `GET /api/v1/admin/sandbox` | get_sandbox | admin/[section]/page.tsx | p31 |
| `POST /api/v1/admin/sandbox/enter` | enter_sandbox | admin/[section]/page.tsx | p31 |
| `POST /api/v1/admin/sandbox/exit` | exit_sandbox | admin/[section]/page.tsx | p31 |
| `GET /api/v1/admin/scim/group-roles` | get_group_roles | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/admin/scim/group-roles` | Replace the map | admin/[section]/page.tsx | p31 |
| `GET /api/v1/admin/scim/token` | token_status | admin/[section]/page.tsx | p31 |
| `POST /api/v1/admin/scim/token` | token_action | admin/[section]/page.tsx | p31 |
| `GET /api/v1/admin/sso` | get_sso | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/admin/sso` | Save the sign-in configuration | admin/[section]/page.tsx | p31 |
| `DELETE /api/v1/admin/sso` | Turn single sign-on off | admin/[section]/page.tsx | p31 |
| `POST /api/v1/admin/sso/test` | Fetch the provider's discovery document (the entered issuer, else the saved one) and say w | admin/[section]/page.tsx | p31 |
| `GET /api/v1/admin/steward-assignments` | list_assignments | admin/page.tsx | p31 |
| `GET /api/v1/admin/subject-requests` | ledger | admin/[section]/page.tsx | p31 |
| `POST /api/v1/admin/subject-requests/erase` | erase | admin/[section]/page.tsx | p31 |
| `POST /api/v1/admin/subject-requests/export` | export | admin/[section]/page.tsx | p31 |
| `POST /api/v1/admin/subject-requests/search` | search | admin/[section]/page.tsx | p31 |
| `GET /api/v1/admin/subject-requests/suppressions` | suppression_list | admin/[section]/page.tsx | p31 |
| `POST /api/v1/admin/subject-requests/suppressions/{request_id}/lift` | suppression_lift | admin/[section]/page.tsx | p31 |
| `POST /api/v1/admin/view-as` | start_view_as | admin/[section]/page.tsx | p31 |
| `DELETE /api/v1/admin/view-as` | stop_view_as | admin/[section]/page.tsx | p31 |
| `POST /api/v1/ai/feedback` | Record a steward's correction of an AI recommendation | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/ai/proposed-rules` | List AI-proposed rules for review | mdm/match-rules/page.tsx | p19 |
| `POST /api/v1/ai/proposed-rules/{rule_id}/approve` | Approve a proposed rule — copies it to match_rules table | mdm/match-rules/page.tsx | p19 |
| `POST /api/v1/ai/proposed-rules/{rule_id}/reject` | Reject a proposed rule | mdm/match-rules/page.tsx | p19 |
| `GET /api/v1/alert-channels` | list_alert_channels | admin/[section]/page.tsx | p31 |
| `POST /api/v1/alert-channels` | create_alert_channel | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/alert-channels/{channel_id}` | Change a channel's digest, critical-alert, on/off or board pack setting | admin/[section]/page.tsx | p31 |
| `DELETE /api/v1/alert-channels/{channel_id}` | delete_alert_channel | admin/[section]/page.tsx | p31 |
| `POST /api/v1/alert-channels/{channel_id}/test` | Send a sample alert through the channel so an admin can confirm the target and secret | admin/[section]/page.tsx | p31 |
| `POST /api/v1/aletheia/anomaly-rules/propose` | Proposed rule YAML, its dry-run hit count against the module's latest extraction, and the  | mdm/mining/page.tsx | p19 |
| `GET /api/v1/aletheia/anomaly-rules/shifts` | Null spikes, unexpected codes and code-mix drift (PSI) found by comparing a run's field pr | monitor/controls/page.tsx | p21 |
| `POST /api/v1/aletheia/anomaly-rules/shifts/propose` | Draft rule for a detected shift, saved as a pending draft (ai_proposed_rules, status 'draf | monitor/controls/page.tsx | p21 |
| `GET /api/v1/aletheia/cleaning-plan` | Why each failing rule of one object fails, the fix Meridian can suggest with confidence an | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/aletheia/engine` | get_engine_status | admin/[section]/page.tsx | p31 |
| `GET /api/v1/aletheia/fact-graph/chat` | Ask the fact graph | admin/[section]/page.tsx | p31 |
| `GET /api/v1/aletheia/fact-graph/foresight` | Standing answers likely to move within `days`, from how often their facts moved before | admin/[section]/page.tsx | p31 |
| `GET /api/v1/aletheia/fact-graph/learn` | Terms people asked about that the engine could not answer, and how many questions teaching | admin/[section]/page.tsx | p31 |
| `GET /api/v1/aletheia/fact-graph/records` | What each object's latest run sent to the engine sidecar: run id, record count, run date ( | admin/[section]/page.tsx | p31 |
| `GET /api/v1/aletheia/fact-graph/search` | Search the engine's memory; results that name an object the caller may not read are left o | admin/[section]/page.tsx | p31 |
| `GET /api/v1/aletheia/fact-graph/standing` | Answers the engine gave before, re-checked against the latest extract: stands, revised or  | admin/[section]/page.tsx | p31 |
| `POST /api/v1/aletheia/fact-graph/teach` | Teach the engine what a word means (term to attribute), or forget it | admin/[section]/page.tsx | p31 |
| `GET /api/v1/aletheia/fix-drafts` | list_drafts | rules/dry-run/page.tsx | p28 |
| `POST /api/v1/aletheia/fix-drafts` | Draft and verify a fix for one rule | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/aletheia/fix-drafts/coverage` | Rules per module and how many carry an auto_fix: the fix-coverage chart | o/[system]/[module]/extensions/page.tsx | p10 |
| `POST /api/v1/aletheia/fix-drafts/{rule_id}/approve` | approve | rules/page.tsx | p28 |
| `POST /api/v1/aletheia/fix-drafts/{rule_id}/reject` | reject | rules/page.tsx | p28 |
| `GET /api/v1/aletheia/foresight` | Composite projection with a 95% band and a go-live date, plus what the Aletheia engine lea | insights/forecast/page.tsx | p22 |
| `GET /api/v1/aletheia/monitors` | The latest finished run's breaks (or ``version_id``'s), and per object the earlier runs it | monitor/controls/page.tsx | p21 |
| `POST /api/v1/aletheia/monitors/{break_id}/acknowledge` | acknowledge | monitor/controls/page.tsx | p21 |
| `GET /api/v1/aletheia/monitors/{break_id}/evidence` | Why this is a break: the robust z against the values of the baseline runs, the DDIC defini | monitor/controls/page.tsx | p21 |
| `POST /api/v1/aletheia/monitors/{break_id}/expected` | Mark the break expected | monitor/controls/page.tsx | p21 |
| `POST /api/v1/aletheia/monitors/{break_id}/explain` | Aletheia's wording of the break | monitor/controls/page.tsx | p21 |
| `POST /api/v1/aletheia/monitors/{break_id}/snooze` | Hide the break, and the same break in later runs, for ``days`` days | monitor/controls/page.tsx | p21 |
| `GET /api/v1/aletheia/reason` | Anomalies and causal risks over the run history: a z-score and driver ranking that answer  | insights/forecast/page.tsx | p22 |
| `GET /api/v1/aletheia/sentinel` | Whether the latest run of one object looks like its earlier runs | o/[system]/[module]/analysis/page.tsx | p10 |
| `GET /api/v1/aletheia/survivorship` | survivorship | mdm/survivorship/page.tsx | p19 |
| `GET /api/v1/aletheia/survivorship/accuracy` | Aletheia's proof of accuracy: how often stewards keep the AI pick | mdm/survivorship/page.tsx | p19 |
| `GET /api/v1/aletheia/survivorship/approval-setting` | Whether a proved AI pick waits for a steward's approval before it is applied (tenant setti | mdm/survivorship/page.tsx | p19 |
| `PUT /api/v1/aletheia/survivorship/approval-setting` | put_approval_setting | mdm/survivorship/page.tsx | p19 |
| `POST /api/v1/aletheia/survivorship/decision` | Approve (accept), override or reject one proposed AI pick; the approver must not be whoeve | mdm/survivorship/page.tsx | p19 |
| `POST /api/v1/aletheia/survivorship/decision/bulk` | Approve each listed pick | mdm/survivorship/page.tsx | p19 |
| `GET /api/v1/analysis/status/{version_id}` | Return live progress + terminal result for an analysis run | internal: polled by run progress internals | n/a |
| `GET /api/v1/analytics/bottlenecks` | Current queue bottleneck analysis | monitor/controls/page.tsx | p21 |
| `GET /api/v1/analytics/capacity` | Current capacity planning recommendation | monitor/controls/page.tsx | p21 |
| `GET /api/v1/analytics/forecast/{module_id}` | Single-module DQS forecast with detailed contributing factors | insights/forecast/page.tsx | p22 |
| `GET /api/v1/analytics/impact` | Business impact quantification across 8 categories, priced from the tenant cost model | insights/value/page.tsx | p22 |
| `GET /api/v1/analytics/impact/{finding_id}` | Single finding impact with detailed calculation method | insights/forecast/page.tsx | p22 |
| `GET /api/v1/analytics/mdm-health` | MDM health score history from mdm_metrics table | monitor/controls/page.tsx | p21 |
| `GET /api/v1/analytics/operational` | Team KPIs, bottlenecks, and capacity planning | work/analytics/page.tsx | p17 |
| `GET /api/v1/analytics/operational/team/{user_id}` | Steward-specific performance metrics: the caller's own, or anyone's for a holder of `assig | people/page.tsx | p31 |
| `GET /api/v1/analytics/predictive` | DQS forecasting with early warnings | insights/forecast/page.tsx | p22 |
| `GET /api/v1/analytics/prescriptive` | Next-best actions ranked by ROI per hour | insights/forecast/page.tsx | p22 |
| `GET /api/v1/analytics/roi` | ROI of the latest finished run, priced live, and the monthly cost avoidance history | insights/value/page.tsx | p22 |
| `GET /api/v1/analytics/sprints` | Next-best actions grouped into sprint plans | insights/forecast/page.tsx | p22 |
| `POST /api/v1/assistant/ask/stream` | SSE: ``evidence`` (facts, citations, figures, links), then ``token`` events of the answer  | Aletheia chat panel | p09 |
| `GET /api/v1/assistant/suggestions` | get_suggestions | app/(app)/Frame.tsx | p09 |
| `GET /api/v1/attention` | What needs attention for the caller, ranked (tier, severity, count, age) | admin/[section]/page.tsx | p31 |
| `GET /api/v1/attention/count` | The Rail badge and the home verdict button: counts by severity and the top item, for the c | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/audit` | List audit log entries for this tenant, newest first | admin/[section]/page.tsx | p31 |
| `GET /api/v1/audit/actors` | The people of this tenant who appear in its audit log, for the log's Who filter (``actor_u | admin/[section]/page.tsx | p31 |
| `GET /api/v1/audit/export` | Audit log as CSV or XLSX for auditors and SIEM import, oldest first, same filters as /audi | admin/[section]/page.tsx | p31 |
| `GET /api/v1/audit/llm` | LLM call audit (llm_audit_log, newest first, paged) plus a per-service | admin/[section]/page.tsx | p31 |
| `GET /api/v1/audit/summary` | Counts grouped by action + entity_type for the last 30 days | admin/[section]/page.tsx | p31 |
| `GET /api/v1/audit/verify` | Tamper check of this tenant's audit log: every remaining row's hash is recomputed and its  | admin/[section]/page.tsx | p31 |
| `POST /api/v1/auth/accept-invite` | Accept an invitation: set a new user's first password from an emailed token | app/(auth)/accept-invite/page.tsx | p09 |
| `POST /api/v1/auth/change-password` | Rotate the password for the currently-authenticated user | mdm/processes/page.tsx | p19 |
| `POST /api/v1/auth/forgot-password` | Send a password-reset email to the given address | app/(auth)/forgot-password/page.tsx | p09 |
| `POST /api/v1/auth/invite/preview` | What an invite grants, shown before the invitee sets a password | app/(auth)/accept-invite/page.tsx | p09 |
| `POST /api/v1/auth/login` | Authenticate with email/password and receive a JWT | admin/[section]/page.tsx | p31 |
| `POST /api/v1/auth/logout` | Sign out: clear the session cookie and write an ``auth | mdm/processes/page.tsx | p19 |
| `GET /api/v1/auth/me` | Return the current authenticated user from the JWT (bearer header or the session cookie) | mdm/processes/page.tsx | p19 |
| `GET /api/v1/auth/oidc/callback` | Finish sign-in: validate, map or provision the user, issue the session, land on /sign-in | internal: identity-provider redirect target | n/a |
| `GET /api/v1/auth/oidc/config` | What the sign-in page needs to know | app/(auth)/sign-in/[[...sign-in]]/page.tsx | p09 |
| `GET /api/v1/auth/oidc/start` | Send the browser to the identity provider | app/(auth)/sign-in/[[...sign-in]]/page.tsx | p09 |
| `POST /api/v1/auth/refresh` | Slide the browser's session: a fresh 24h cookie for the same user, while the page is in us | admin/[section]/page.tsx | p31 |
| `POST /api/v1/auth/reset-password` | Reset a user's password from an emailed reset token | app/(auth)/reset-password/page.tsx | p09 |
| `GET /api/v1/automation/chain` | automation_chain | admin/[section]/page.tsx | p31 |
| `GET /api/v1/business-process/{version_id}/{module}` | Generate L1-L5 business process document for a module and version | mdm/golden/[id]/page.tsx | p19 |
| `GET /api/v1/catalogue/fields` | search_fields | mdm/catalogue/page.tsx | p19 |
| `GET /api/v1/catalogue/tables` | list_tables | mdm/catalogue/page.tsx | p19 |
| `GET /api/v1/catalogue/tables/{table:path}` | get_table | mdm/catalogue/page.tsx | p19 |
| `POST /api/v1/change-requests` | A draft request | admin/[section]/page.tsx | p31 |
| `GET /api/v1/change-requests` | Mine (I requested), to approve (a step waits for me) or all, newest first, with filters | admin/[section]/page.tsx | p31 |
| `GET /api/v1/change-requests/critical-fields` | The fields whose change needs the extra critical field approval step | requests/[id]/page.tsx | p17 |
| `PUT /api/v1/change-requests/critical-fields` | Mark a field critical | requests/[id]/page.tsx | p17 |
| `DELETE /api/v1/change-requests/critical-fields/{field_id}` | delete_critical_field | requests/[id]/page.tsx | p17 |
| `GET /api/v1/change-requests/defaults` | The values filled into an empty field of a new create request | requests/[id]/page.tsx | p17 |
| `PUT /api/v1/change-requests/defaults` | Set the default of a field (an existing one is replaced) | requests/[id]/page.tsx | p17 |
| `DELETE /api/v1/change-requests/defaults/{default_id}` | delete_default | requests/[id]/page.tsx | p17 |
| `GET /api/v1/change-requests/derivations` | The rules that set a field of a request from other fields of it, applied in the order they | requests/[id]/page.tsx | p17 |
| `PUT /api/v1/change-requests/derivations` | Add a derivation (the same condition and target replaces the value) | requests/[id]/page.tsx | p17 |
| `DELETE /api/v1/change-requests/derivations/{derivation_id}` | delete_derivation | requests/[id]/page.tsx | p17 |
| `GET /api/v1/change-requests/form/{object}` | The data collection form for a new or changed record of ``object``: its fields from SAP's  | requests/[id]/page.tsx | p17 |
| `PATCH /api/v1/change-requests/{request_id}` | Edit a draft (its requester only) | requests/[id]/page.tsx | p17 |
| `GET /api/v1/change-requests/{request_id}` | The request with its approval (steps, votes), its history, comments and attachments | requests/[id]/page.tsx | p17 |
| `POST /api/v1/change-requests/{request_id}/attachments` | Record a file attached to the request (its metadata; the file itself is stored by the uplo | requests/[id]/page.tsx | p17 |
| `POST /api/v1/change-requests/{request_id}/cancel` | Withdraw a request not yet in SAP: its requester, or the administrator | requests/[id]/page.tsx | p17 |
| `POST /api/v1/change-requests/{request_id}/comments` | add_comment | requests/[id]/page.tsx | p17 |
| `POST /api/v1/change-requests/{request_id}/decide` | Approve or reject the step waiting (or ``task_id``) | requests/[id]/page.tsx | p17 |
| `POST /api/v1/change-requests/{request_id}/export` | The load file of a request that goes to SAP by file, with the reason it does | requests/[id]/page.tsx | p17 |
| `GET /api/v1/change-requests/{request_id}/field-history` | Every field of the request that was set, changed, removed or defaulted: old and new value, | requests/[id]/page.tsx | p17 |
| `GET /api/v1/change-requests/{request_id}/preview` | A mass change before it is submitted: per record the value now and after, from the master  | requests/[id]/page.tsx | p17 |
| `POST /api/v1/change-requests/{request_id}/retry` | Send a failed request (or one whose worker was never queued) to SAP again | requests/[id]/page.tsx | p17 |
| `POST /api/v1/change-requests/{request_id}/submit` | Validate once more and hand the request to the tenant's change request workflow | requests/[id]/page.tsx | p17 |
| `POST /api/v1/change-requests/{request_id}/validate` | Which of Meridian's rules the proposed record would fail, and which master records it may  | requests/[id]/page.tsx | p17 |
| `POST /api/v1/cleaning/apply/{item_id}` | apply_cleaning_item | o/[system]/[module]/extensions/page.tsx | p10 |
| `POST /api/v1/cleaning/approve/{item_id}` | approve_cleaning_item | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/cleaning/audit` | list_cleaning_audit | o/[system]/[module]/extensions/page.tsx | p10 |
| `POST /api/v1/cleaning/bulk-approve` | bulk_approve | o/[system]/[module]/extensions/page.tsx | p10 |
| `POST /api/v1/cleaning/bulk-reject` | Reject every waiting proposal in a group (or the named ids) with one reason, one audit row | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/cleaning/export-options` | Return the object types and statuses actually present in this tenant's | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/cleaning/export/{export_format}` | export_cleaning_data | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/cleaning/metrics` | get_cleaning_metrics | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/cleaning/queue` | list_cleaning_queue | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/cleaning/queue/groups` | Open proposals grouped by the run that found them, the object and what they do (KIND_SQL): | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/cleaning/queue/safety` | Would SAP accept each waiting proposal's new value? Every after-value is checked against t | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/cleaning/queue/{item_id}` | get_cleaning_item | o/[system]/[module]/extensions/page.tsx | p10 |
| `POST /api/v1/cleaning/reject/{item_id}` | reject_cleaning_item | o/[system]/[module]/extensions/page.tsx | p10 |
| `POST /api/v1/cleaning/rollback/{item_id}` | rollback_cleaning_item | o/[system]/[module]/extensions/page.tsx | p10 |
| `POST /api/v1/cleansing/allocate` | Give fixes I hold, or my team holds, to myself or someone reporting to me | people/stewardship/page.tsx | p31 |
| `GET /api/v1/cleansing/auto-batches` | Batches auto mode acted on, newest first: status, items, auto accepted, held and unrouted  | people/stewardship/page.tsx | p31 |
| `POST /api/v1/cleansing/batches/{batch_id}/undo-auto` | Take back what auto mode accepted in a draft batch; a person's own acceptances stay | people/stewardship/page.tsx | p31 |
| `GET /api/v1/cleansing/gaps` | Objects with no steward, and fixes waiting with nobody to route to | people/stewardship/page.tsx | p31 |
| `GET /api/v1/cleansing/modes` | Every mode set, object rows first | o/[system]/[module]/clean/page.tsx | p10 |
| `PUT /api/v1/cleansing/modes` | Set an object's mode, or one rule's mode inside it | o/[system]/[module]/clean/page.tsx | p10 |
| `GET /api/v1/cleansing/queue` | Held fixes in draft batches: mine, or held by anyone reporting to me, each with why auto m | people/stewardship/page.tsx | p31 |
| `GET /api/v1/cleansing/team` | Everyone reporting to me, directly or through others, with their open fixes | people/stewardship/page.tsx | p31 |
| `POST /api/v1/client-errors` | report_client_error | admin/[section]/page.tsx | p31 |
| `GET /api/v1/command` | Search records, rules, objects, runs, people and actions | admin/[section]/page.tsx | p31 |
| `GET /api/v1/command/nl` | A sentence to a ledger filter, by keyword and synonym tables (api/services/nl_query | app/(app)/Frame.tsx | p09 |
| `GET /api/v1/comments` | The live comments on one target, oldest first | admin/[section]/page.tsx | p31 |
| `POST /api/v1/comments` | add_comment | admin/[section]/page.tsx | p31 |
| `DELETE /api/v1/comments/{comment_id}` | delete_comment | admin/[section]/page.tsx | p31 |
| `GET /api/v1/compare/comparisons/{cid}` | comparison | load/compare/[pair]/page.tsx | p20 |
| `GET /api/v1/compare/comparisons/{cid}/differences` | Missing, extra and differing records, filtered | load/compare/[pair]/page.tsx | p20 |
| `GET /api/v1/compare/comparisons/{cid}/export` | The difference grid as xlsx (tables, fields, records, config) or csv (records), with descr | load/compare/[pair]/page.tsx | p20 |
| `GET /api/v1/compare/comparisons/{cid}/pair` | One record side by side: every field with its description, source value, target value and  | load/compare/[pair]/page.tsx | p20 |
| `GET /api/v1/compare/pairs` | Pairs with their latest comparison, and suggested pairs from each system's default target | load/compare/page.tsx | p20 |
| `POST /api/v1/compare/pairs` | Pair two of the tenant's systems for one module | load/compare/[pair]/page.tsx | p20 |
| `PATCH /api/v1/compare/pairs/{pair_id}` | Replace the pair's key overrides | load/compare/[pair]/page.tsx | p20 |
| `DELETE /api/v1/compare/pairs/{pair_id}` | Delete the pair and its comparisons | load/compare/[pair]/page.tsx | p20 |
| `GET /api/v1/compare/pairs/{pair_id}/latest` | The pair and its latest comparison (null before the first run) | load/compare/[pair]/page.tsx | p20 |
| `POST /api/v1/compare/pairs/{pair_id}/run` | Queue a comparison | load/compare/[pair]/page.tsx | p20 |
| `GET /api/v1/compare/pairs/{pair_id}/trend` | Source, projected and actual target DQS per completed comparison, oldest first | load/compare/[pair]/page.tsx | p20 |
| `GET /api/v1/config-impact/{version_id}` | Return config impact results for an analysis version | insights/money/page.tsx | p22 |
| `GET /api/v1/config-pairing/compare/{system_id}` | compare_config | insights/money/page.tsx | p22 |
| `POST /api/v1/config-pairing/propose/{system_id}` | propose_matches | s/[id]/page.tsx | p26 |
| `GET /api/v1/config/alignment` | List alignment findings with optional severity/category filters | s/[id]/page.tsx | p26 |
| `POST /api/v1/config/discover/latest` | Rerun config discovery (and Z-object profiling) on the latest stored data | s/[id]/page.tsx | p26 |
| `GET /api/v1/config/drift` | Config drift between the current and previous analysis runs | insights/money/page.tsx | p22 |
| `GET /api/v1/config/drift/alerts` | list_drift_alerts | monitor/controls/page.tsx | p21 |
| `GET /api/v1/config/ghost` | Ghost Config Register — config elements with no transactional activity | s/[id]/page.tsx | p26 |
| `GET /api/v1/config/health-score` | Config Health Scores per SAP module | NEW: Systems > system > Configuration, Configuration health card | p26 |
| `GET /api/v1/config/inventory` | List discovered config elements, optionally filtered by module | NEW: Systems > system > Configuration, Configuration elements card | p26 |
| `GET /api/v1/config/inventory/{module}` | List config elements for a specific SAP module | covered: same data as /config/inventory, filtered by module on the Configuration elements card | p26 |
| `GET /api/v1/config/licence-utilisation` | Per-module licence utilisation based on config element activity | NEW: Systems > system > Configuration, Configuration in use card | p26 |
| `GET /api/v1/config/processes` | List all 7 business process health summaries | s/[id]/page.tsx | p26 |
| `GET /api/v1/config/processes/{process_id}` | Get detailed health for a single business process (e | s/[id]/page.tsx | p26 |
| `GET /api/v1/config/root-cause/{finding_id}` | Root cause analysis bridging a DQ or alignment finding to config issues | run/[id]/page.tsx | p12 |
| `GET /api/v1/config/shadow` | Shadow Process Alerts — undocumented processes detected in data | s/[id]/page.tsx | p26 |
| `POST /api/v1/connect` | Extract data from SAP via RFC_READ_TABLE and run checks | admin/[section]/page.tsx | p31 |
| `POST /api/v1/connectivity/config-load` | Load all configuration of the system in one job (every module), then derive the process fl | admin/[section]/page.tsx | p31 |
| `GET /api/v1/connectivity/config-load/{system_id}` | Latest config load of the system: per-object state (loaded, empty, failed, not_available), | admin/[section]/page.tsx | p31 |
| `GET /api/v1/connectivity/config-load/{system_id}/items` | Config items (object + key + values) of the latest completed load for one config object | insights/money/page.tsx | p22 |
| `POST /api/v1/connectivity/config-sync` | Sync SPRO/FO configuration only (no transactional data) | s/[id]/page.tsx | p26 |
| `GET /api/v1/connectivity/config/{system_id}/{module}` | Return cached config snapshot for a system+module | s/[id]/page.tsx | p26 |
| `POST /api/v1/connectivity/extract` | Extract data and/or config for selected modules from a system | s/[id]/page.tsx | p26 |
| `POST /api/v1/connectivity/health-check/{system_id}` | Run a connection health check | s/[id]/page.tsx | p26 |
| `GET /api/v1/connectivity/systems/{system_id}/modules` | List available modules for a system with sync status | s/[id]/page.tsx | p26 |
| `GET /api/v1/consolidation-pack` | get_consolidation_pack | admin/[section]/page.tsx | p31 |
| `GET /api/v1/contact-verification` | get_contact_verification | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/contact-verification/settings` | put_contact_verification | admin/[section]/page.tsx | p31 |
| `GET /api/v1/contracts` | list_contracts | admin/[section]/page.tsx | p31 |
| `POST /api/v1/contracts` | create_contract | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/contracts/{contract_id}` | update_contract | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/contracts/{contract_id}/activate` | activate_contract | admin/[section]/page.tsx | p31 |
| `GET /api/v1/contracts/{contract_id}/breaches` | contract_breaches | admin/[section]/page.tsx | p31 |
| `GET /api/v1/contracts/{contract_id}/compliance` | get_contract_compliance | admin/[section]/page.tsx | p31 |
| `GET /api/v1/contracts/{contract_id}/detail` | The contract, its earlier versions (newest first) and the checks it failed (breaches, newe | people/contracts/page.tsx | p31 |
| `PUT /api/v1/contracts/{contract_id}/enforcement` | Turn enforcement on or off and set the per-object thresholds, in any status (audited) | admin/[section]/page.tsx | p31 |
| `POST /api/v1/contracts/{contract_id}/revise` | Keep the live version as history and reopen the contract as a draft of the next version | admin/[section]/page.tsx | p31 |
| `POST /api/v1/data-requests` | create_request | admin/[section]/page.tsx | p31 |
| `GET /api/v1/data-requests` | list_requests | admin/[section]/page.tsx | p31 |
| `GET /api/v1/data-requests/findings` | request_findings | work/requests/page.tsx | p17 |
| `GET /api/v1/data-requests/{request_id}` | get_request | work/requests/page.tsx | p17 |
| `POST /api/v1/data-requests/{request_id}/submit` | Each value is checked against the field, then the same rule runs again on the staged recor | work/requests/page.tsx | p17 |
| `GET /api/v1/dedup/candidates` | Candidate pairs across every object type (the matcher keys them by SAP module), one page a | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/dedup/candidates/{object_type}` | list_dedup_candidates | o/[system]/[module]/extensions/page.tsx | p10 |
| `POST /api/v1/dedup/dismiss` | Steward says the pair is not a duplicate | o/[system]/[module]/extensions/page.tsx | p10 |
| `POST /api/v1/dedup/merge` | dedup_merge | o/[system]/[module]/extensions/page.tsx | p10 |
| `POST /api/v1/dedup/preview` | dedup_preview | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/delegations` | all_delegations | admin/[section]/page.tsx | p31 |
| `POST /api/v1/delegations` | create | admin/[section]/page.tsx | p31 |
| `GET /api/v1/delegations/mine` | mine | app/(app)/Frame.tsx | p09 |
| `DELETE /api/v1/delegations/{delegation_id}` | revoke | admin/[section]/page.tsx | p31 |
| `GET /api/v1/digests` | list_digests | admin/[section]/page.tsx | p31 |
| `POST /api/v1/digests` | create_digest | admin/[section]/page.tsx | p31 |
| `GET /api/v1/digests/{digest_id}` | get_digest | admin/[section]/page.tsx | p31 |
| `PATCH /api/v1/digests/{digest_id}` | update_digest | admin/[section]/page.tsx | p31 |
| `DELETE /api/v1/digests/{digest_id}` | delete_digest | admin/[section]/page.tsx | p31 |
| `GET /api/v1/digests/{digest_id}/deliveries` | list_deliveries | people/digests/page.tsx | p31 |
| `GET /api/v1/digests/{digest_id}/preview` | The digest as its email would read now (HTML) | People, Digests | p31 |
| `GET /api/v1/digests/{digest_id}/preview.json` | The numbers the digest is rendered from | people/digests/page.tsx | p31 |
| `POST /api/v1/digests/{digest_id}/send-now` | Build and send the digest now (its schedule is not moved) | admin/[section]/page.tsx | p31 |
| `GET /api/v1/docs/help-videos/{name}` | help_video | Help, lesson videos | p32 |
| `GET /api/v1/docs/user-guide.pdf` | user_guide_pdf | NEW: Help > The guide, Download PDF | p32 |
| `GET /api/v1/dq-firewall/summary` | The modules the firewall judges, its limits and how many calls the audit holds for 24 hour | monitor/controls/page.tsx | p21 |
| `POST /api/v1/dq-firewall/validate` | Which enabled rules the candidate records fail, and whether to block them (any critical fa | monitor/controls/page.tsx | p21 |
| `GET /api/v1/events/{version_id}` | Server-Sent Events stream for analysis job progress | run/[id]/page.tsx | p12 |
| `GET /api/v1/exceptions` | list_exceptions | admin/[section]/page.tsx | p31 |
| `POST /api/v1/exceptions` | create_exception | admin/[section]/page.tsx | p31 |
| `GET /api/v1/exceptions/billing` | get_billing | admin/[section]/page.tsx | p31 |
| `GET /api/v1/exceptions/metrics` | get_metrics | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/exceptions/rules` | list_rules | o/[system]/[module]/extensions/page.tsx | p10 |
| `POST /api/v1/exceptions/rules` | create_rule | o/[system]/[module]/extensions/page.tsx | p10 |
| `PUT /api/v1/exceptions/rules/{rule_id}` | update_rule | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/exceptions/sap-monitor` | get_sap_monitor | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/exceptions/{exception_id:uuid}` | get_exception | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/exceptions/{exception_id}/assign` | assign_exception | o/[system]/[module]/extensions/page.tsx | p10 |
| `POST /api/v1/exceptions/{exception_id}/comment` | add_comment | o/[system]/[module]/extensions/page.tsx | p10 |
| `PUT /api/v1/exceptions/{exception_id}/escalate` | escalate_exception | o/[system]/[module]/extensions/page.tsx | p10 |
| `PUT /api/v1/exceptions/{exception_id}/resolve` | resolve_exception | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/explain/{metric}` | The title, a plain-language text and the arithmetic behind one number | o/[system]/[module]/analysis/page.tsx | p10 |
| `POST /api/v1/export/grid` | export_grid | admin/[section]/page.tsx | p31 |
| `GET /api/v1/external-db/connections` | list_connections | admin/[section]/page.tsx | p31 |
| `POST /api/v1/external-db/connections` | create_connection | admin/[section]/page.tsx | p31 |
| `DELETE /api/v1/external-db/connections/{conn_id}` | delete_connection | admin/[section]/page.tsx | p31 |
| `POST /api/v1/external-db/connections/{conn_id}/load` | Same path as a file upload: column mapping, parquet to storage, a version, then run_checks | admin/[section]/page.tsx | p31 |
| `POST /api/v1/external-db/connections/{conn_id}/preview` | Column names and the first rows of the chosen table or query (at most 20), to map columns  | admin/[section]/page.tsx | p31 |
| `GET /api/v1/external-db/connections/{conn_id}/tables` | tables | admin/[section]/page.tsx | p31 |
| `POST /api/v1/external-db/connections/{conn_id}/test` | test_connection | admin/[section]/page.tsx | p31 |
| `GET /api/v1/field-mappings` | List all SAP field mappings for this tenant | admin/[section]/page.tsx | p31 |
| `POST /api/v1/field-mappings` | Create a field mapping | admin/[section]/page.tsx | p31 |
| `POST /api/v1/field-mappings/reset` | Reset all field mappings to their standard defaults (customer_field = standard_field) | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/field-mappings/{mapping_id}` | Update a field mapping | admin/[section]/page.tsx | p31 |
| `DELETE /api/v1/field-mappings/{mapping_id}` | Delete a field mapping | admin/[section]/page.tsx | p31 |
| `GET /api/v1/findings` | list_findings | admin/[section]/page.tsx | p31 |
| `GET /api/v1/findings/aggregate` | Severity, module and dimension totals plus the composite DQS, computed server-side | work/findings/page.tsx | p18 |
| `GET /api/v1/findings/config-aware-score` | Config-aware DQ score next to the existing one | insights/score/page.tsx | p22 |
| `GET /api/v1/findings/export` | Every finding matching the same filters as GET /findings, as CSV or XLSX | work/findings/page.tsx | p18 |
| `GET /api/v1/findings/rules/{check_id}/records` | The failing records of one rule in one run, a page at a time: record key, the checked fiel | app/(app)/r/[id]/page.tsx | p09 |
| `GET /api/v1/findings/s4-readiness` | S/4HANA conversion readiness of one analysis (default: the latest), per | load/s4/page.tsx | p20 |
| `GET /api/v1/glossary` | list_glossary_terms | admin/[section]/page.tsx | p31 |
| `POST /api/v1/glossary/populate` | Draft terms for every object this tenant has analysed, from the rule library (no model) | mdm/glossary/page.tsx | p19 |
| `GET /api/v1/glossary/{term_id}` | get_glossary_term | mdm/glossary/page.tsx | p19 |
| `PUT /api/v1/glossary/{term_id}` | update_glossary_term | mdm/glossary/page.tsx | p19 |
| `POST /api/v1/glossary/{term_id}/ai-draft` | ai_draft | mdm/glossary/page.tsx | p19 |
| `POST /api/v1/glossary/{term_id}/review` | review_glossary_term | mdm/glossary/page.tsx | p19 |
| `GET /api/v1/governance/approval-forecast` | ETA and SLA-breach risk of every open change request's pending step, from decided tasks of | requests/analytics/page.tsx | p23 |
| `GET /api/v1/governance/process-analytics` | process_analytics | requests/analytics/page.tsx | p23 |
| `GET /api/v1/impact/money` | get_money | NEW: Insights > Impact, Cost of waiting card | p22 |
| `GET /api/v1/insights/cleansing` | get_cleansing | insights/money/page.tsx | p22 |
| `POST /api/v1/insights/duplicates/merge-proposals` | Queues steward review for picked match_scores pairs, same shape as the | mdm/match/page.tsx | p19 |
| `GET /api/v1/insights/duplicates/{object}/{record_id}` | Reuses merge_explain | mdm/match/page.tsx | p19 |
| `GET /api/v1/insights/engine-drivers` | get_engine_drivers | admin/[section]/page.tsx | p31 |
| `GET /api/v1/insights/exec` | Plan Task 15 Step 2 shape: {version_id, narrative, readiness_cells, waterfall, | insights/money/page.tsx | p22 |
| `POST /api/v1/insights/feedback` | submit_insight_feedback | insights/money/page.tsx | p22 |
| `GET /api/v1/insights/findings` | What Aletheia found over the current state: the highest-impact failing rules with their dr | insights/money/page.tsx | p22 |
| `POST /api/v1/insights/findings/acted` | Record that a person acted on a finding, with the baseline (run, score, failing records) t | admin/[section]/page.tsx | p31 |
| `GET /api/v1/insights/heatmap` | get_heatmap | insights/forecast/page.tsx | p22 |
| `GET /api/v1/insights/impact` | Priced SAP features a run blocks or degrades: blocked records times the tenant's value per | insights/money/page.tsx | p22 |
| `GET /api/v1/insights/overview` | Board overview for one run, or (``scope=current``) for the current state across objects | insights/money/page.tsx | p22 |
| `GET /api/v1/insights/owners` | get_owners | insights/money/page.tsx | p22 |
| `GET /api/v1/insights/proven-cost` | Money already lost in posted documents that break a rule, per metric and L1, and value at  | insights/money/page.tsx | p22 |
| `GET /api/v1/insights/readiness` | Go / at risk / no-go for every object in every migration wave | o/[system]/[module]/analysis/page.tsx | p10 |
| `GET /api/v1/insights/root-causes` | get_root_causes | insights/money/page.tsx | p22 |
| `GET /api/v1/insights/rules` | get_rule_ranking | work/analytics/page.tsx | p17 |
| `GET /api/v1/insights/trends` | get_trends | insights/money/page.tsx | p22 |
| `GET /api/v1/issues` | list_issues | admin/[section]/page.tsx | p31 |
| `POST /api/v1/issues/bulk` | Change status / assignee of many issues; every change is an audited event | mdm/issues/page.tsx | p19 |
| `GET /api/v1/issues/export` | The work list with SAP record keys — hand to the team correcting data in SAP | mdm/issues/page.tsx | p19 |
| `GET /api/v1/issues/{issue_id}` | get_issue | mdm/issues/page.tsx | p19 |
| `POST /api/v1/issues/{issue_id}/comments` | add_comment | mdm/issues/page.tsx | p19 |
| `GET /api/v1/jobs` | list_jobs | admin/[section]/page.tsx | p31 |
| `GET /api/v1/jobs/active/progress` | Every queued and running job of the tenant, plus those finished in the last two minutes, w | internal: progress feed used by the job tray internals | n/a |
| `GET /api/v1/jobs/events` | SSE: one ``job`` event per registry write (full job object) | admin/[section]/page.tsx | p31 |
| `GET /api/v1/jobs/{job_id}` | get_job | admin/[section]/page.tsx | p31 |
| `POST /api/v1/jobs/{job_id}/cancel` | Cancel a queued or running job: revoke its Celery tasks (terminating a running one), mark  | run/[id]/page.tsx | p12 |
| `GET /api/v1/jobs/{job_id}/progress` | One job's progress, also after it finished (completed, failed or cancelled) | internal: progress feed used by the job tray internals | n/a |
| `POST /api/v1/jobs/{job_id}/retry` | Start a failed job again through the endpoint that started it, with the permission that en | admin/[section]/page.tsx | p31 |
| `GET /api/v1/landscape` | Systems x objects | admin/[section]/page.tsx | p31 |
| `GET /api/v1/learned-rules` | list_learned | admin/[section]/page.tsx | p31 |
| `POST /api/v1/learned-rules/mine` | Queue house-rule mining over the version's own module datasets | rules/page.tsx | p28 |
| `GET /api/v1/learned-rules/review` | Each proposal with its lift, the DDIC anchor of both fields, the mined values the dictiona | rules/page.tsx | p28 |
| `POST /api/v1/learned-rules/{pid}/approve` | approve | rules/page.tsx | p28 |
| `POST /api/v1/learned-rules/{pid}/reject` | reject | rules/page.tsx | p28 |
| `GET /api/v1/licence` | Return the current licence manifest as cached from the last validation | admin/[section]/page.tsx | p31 |
| `POST /api/v1/licence/validate` | Check the licence with Meridian HQ now instead of waiting for the 6-hour refresh | admin/[section]/page.tsx | p31 |
| `GET /api/v1/lineage/blast-radius/{version_id}/{check_id}` | Transactional documents and processes touched by the failing records of one check | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/lineage/fields` | Every extracted field of one object with its DDIC text, data element, domain and | mdm/lineage/page.tsx | p19 |
| `GET /api/v1/lineage/graph` | get_lineage | mdm/lineage/page.tsx | p19 |
| `GET /api/v1/lineage/guards` | Rules guarding a KPI / step with their pass rates; steps with no rule are coverage gaps | mdm/lineage/page.tsx | p19 |
| `GET /api/v1/lineage/model` | get_model | mdm/lineage/page.tsx | p19 |
| `GET /api/v1/lineage/rule/{check_id}` | What a shipped rule reads (fields, lookup targets, tables, joins | app/(app)/r/[id]/page.tsx | p09 |
| `GET /api/v1/master-records` | list_master_records | admin/[section]/page.tsx | p31 |
| `GET /api/v1/master-records/{record_id}` | get_master_record | mdm/golden/[id]/page.tsx | p19 |
| `GET /api/v1/master-records/{record_id}/cluster-graph` | get_cluster_graph | mdm/match/[id]/page.tsx | p19 |
| `GET /api/v1/master-records/{record_id}/explain` | explain_record | mdm/golden/[id]/page.tsx | p19 |
| `GET /api/v1/master-records/{record_id}/history` | Get immutable audit trail for a master record | mdm/golden/[id]/page.tsx | p19 |
| `GET /api/v1/master-records/{record_id}/merge-events` | list_merge_events | mdm/golden/[id]/page.tsx | p19 |
| `POST /api/v1/master-records/{record_id}/overrides` | set_overrides | mdm/golden/[id]/page.tsx | p19 |
| `POST /api/v1/master-records/{record_id}/promote` | Promote a master record to golden status | mdm/golden/[id]/page.tsx | p19 |
| `POST /api/v1/master-records/{record_id}/undo-last-merge` | undo_last_merge | mdm/golden/[id]/page.tsx | p19 |
| `POST /api/v1/master-records/{record_id}/unmerge` | unmerge_records | mdm/golden/[id]/page.tsx | p19 |
| `POST /api/v1/master-records/{record_id}/writeback/approve` | Second person approves: the worker then writes the approved changes to SAP | mdm/golden/[id]/page.tsx | p19 |
| `GET /api/v1/master-records/{record_id}/writeback/preview` | Target systems (by source system), which fields each can take and how | mdm/golden/[id]/page.tsx | p19 |
| `POST /api/v1/master-records/{record_id}/writeback/reject` | reject_writeback_request | mdm/golden/[id]/page.tsx | p19 |
| `GET /api/v1/master-records/{record_id}/writeback/requests` | list_writeback_requests | mdm/golden/[id]/page.tsx | p19 |
| `POST /api/v1/master-records/{record_id}/writeback/requests` | Start a write-back: plan the targets now, simulate (read and diff) in the worker | mdm/golden/[id]/page.tsx | p19 |
| `POST /api/v1/master-records/{record_id}/writeback/requests/{request_id}/submit` | Send a simulated write-back for approval: an inbox task for a second person | mdm/golden/[id]/page.tsx | p19 |
| `GET /api/v1/match-calibration` | get_match_calibration | admin/[section]/page.tsx | p31 |
| `POST /api/v1/match-calibration/apply` | apply_match_calibration | mdm/match/page.tsx | p19 |
| `GET /api/v1/match-rules` | List match rules for the tenant, optionally filtered by domain and active status | admin/[section]/page.tsx | p31 |
| `POST /api/v1/match-rules` | Create a new match rule | admin/[section]/page.tsx | p31 |
| `POST /api/v1/match-rules/simulate` | Dry-run the match engine against recent dedup candidates | mdm/match-rules/page.tsx | p19 |
| `PUT /api/v1/match-rules/{rule_id}` | Update an existing match rule | mdm/match-rules/page.tsx | p19 |
| `DELETE /api/v1/match-rules/{rule_id}` | Delete a match rule | mdm/match-rules/page.tsx | p19 |
| `GET /api/v1/match-scores` | Pairs waiting on a steward: no verdict, no constraint, not already in one golden record | admin/[section]/page.tsx | p31 |
| `GET /api/v1/match-scores/across-systems` | Duplicates whose records sit in different connected SAP systems (run_cross_system_match),  | mdm/golden/[id]/page.tsx | p19 |
| `POST /api/v1/match-scores/bulk-merge` | Merge every undecided pair scoring at or above ``min_score`` (highest first), each in its  | mdm/match/page.tsx | p19 |
| `GET /api/v1/match-scores/clusters` | Open duplicate pairs of one object grouped into transitive clusters, so three records of o | mdm/golden/[id]/page.tsx | p19 |
| `GET /api/v1/match-scores/{score_id}` | get_match_pair | mdm/golden/[id]/page.tsx | p19 |
| `POST /api/v1/match-scores/{score_id}/decision` | pair_decision | mdm/match/page.tsx | p19 |
| `POST /api/v1/match-scores/{score_id}/merge` | Merge one pair into one golden record | mdm/match/page.tsx | p19 |
| `POST /api/v1/match-tuning/dry-run` | match_tuning_dry_run | mdm/match/page.tsx | p19 |
| `GET /api/v1/materials/{matnr}` | get_material | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/materials/{matnr}/duplicates` | get_duplicates | Material 360 record | p10 |
| `GET /api/v1/materials/{matnr}/findings` | get_findings | Material 360 record | p10 |
| `GET /api/v1/materials/{matnr}/supersession` | get_supersession | Material 360 record | p10 |
| `GET /api/v1/mdm-metrics` | Get MDM governance dashboard data — latest snapshot + 28-day trend | admin/[section]/page.tsx | p31 |
| `GET /api/v1/mdm-metrics/history` | Get MDM metrics history for trend charts | monitor/controls/page.tsx | p21 |
| `GET /api/v1/me/notifications/deliveries` | The caller's own delivery rows, newest first | admin/[section]/page.tsx | p31 |
| `POST /api/v1/me/notifications/test` | Writes an in-app notification addressed to the caller and, when an email backend is | admin/[section]/page.tsx | p31 |
| `GET /api/v1/me/permissions` | Resolved permissions of the signed-in user; ?system_id=&module= narrows to grants covering | admin/[section]/page.tsx | p31 |
| `GET /api/v1/me/preferences` | get_preferences | admin/[section]/page.tsx | p31 |
| `PATCH /api/v1/me/preferences` | patch_preferences | admin/[section]/page.tsx | p31 |
| `GET /api/v1/me/subscriptions` | my_subscriptions | me/page.tsx | p31 |
| `PUT /api/v1/me/subscriptions` | put_subscriptions | admin/[section]/page.tsx | p31 |
| `POST /api/v1/merge-events/{event_id}/revert` | revert_merge_event | mdm/golden/[id]/page.tsx | p19 |
| `POST /api/v1/migration/analyze` | start_migration | load/compare/[pair]/page.tsx | p20 |
| `GET /api/v1/migration/export/{run_id}/{export_format}` | Target load files (one sheet/CSV per target table) for records without blocking gaps | load/compare/[pair]/page.tsx | p20 |
| `GET /api/v1/migration/field-map` | Mappings with source and target field definitions side by side | load/maps/page.tsx | p20 |
| `POST /api/v1/migration/field-map` | create_field_map | load/compare/[pair]/page.tsx | p20 |
| `POST /api/v1/migration/field-map/seed` | Seed the map from the source data actually held: identity where the target | load/compare/[pair]/page.tsx | p20 |
| `PUT /api/v1/migration/field-map/{mapping_id}` | update_field_map | load/compare/[pair]/page.tsx | p20 |
| `DELETE /api/v1/migration/field-map/{mapping_id}` | delete_field_map | load/compare/[pair]/page.tsx | p20 |
| `GET /api/v1/migration/load-history` | Every load file Meridian handed over, newest first: who downloaded it, and the run, wave a | load/compare/[pair]/page.tsx | p20 |
| `GET /api/v1/migration/load-order` | The tables each object loads, in load order (Employee Central follows its foundation, pers | load/compare/[pair]/page.tsx | p20 |
| `GET /api/v1/migration/load-plan` | load_plan | load/maps/page.tsx | p20 |
| `POST /api/v1/migration/move/plans` | create_plan | load/move/page.tsx | p20 |
| `GET /api/v1/migration/move/plans/{plan_id}` | get_plan | load/move/page.tsx | p20 |
| `POST /api/v1/migration/move/plans/{plan_id}/delta` | start_delta | load/move/page.tsx | p20 |
| `POST /api/v1/migration/move/plans/{plan_id}/preflight` | Queues the pre-flight and returns the issues of the last one (empty until it has run once) | load/move/page.tsx | p20 |
| `POST /api/v1/migration/move/plans/{plan_id}/reconcile` | reconcile | load/move/page.tsx | p20 |
| `POST /api/v1/migration/move/plans/{plan_id}/runs` | start_run | load/move/page.tsx | p20 |
| `GET /api/v1/migration/move/reconciliations/{recon_id}` | get_reconciliation | load/move/page.tsx | p20 |
| `GET /api/v1/migration/move/runs/{run_id}` | get_run | load/move/page.tsx | p20 |
| `GET /api/v1/migration/move/runs/{run_id}/cleansing-log` | cleansing_log | load/move/page.tsx | p20 |
| `GET /api/v1/migration/move/runs/{run_id}/errors` | run_errors | load/move/page.tsx | p20 |
| `POST /api/v1/migration/move/runs/{run_id}/resume` | Re-queues a stopped or failed run; batches with a checkpoint are skipped | load/move/page.tsx | p20 |
| `POST /api/v1/migration/move/runs/{run_id}/retry-failed` | A new run (kind retry) that sends only the records that failed in this one | load/move/page.tsx | p20 |
| `POST /api/v1/migration/move/runs/{run_id}/stop` | The loader checks for 'stopping' before each batch and ends after the batch in flight | load/move/page.tsx | p20 |
| `GET /api/v1/migration/runs` | list_runs | load/compare/[pair]/page.tsx | p20 |
| `GET /api/v1/migration/runs/{run_id}` | Run header, per-module verdicts and gap counts by type/severity | load/compare/[pair]/page.tsx | p20 |
| `DELETE /api/v1/migration/runs/{run_id}` | Delete a run with its gaps, load files and reconciliations (database cascade) and its parq | load/compare/[pair]/page.tsx | p20 |
| `GET /api/v1/migration/runs/{run_id}/dry-run/{fmt}` | Summary + per-rule + failing-record export for one s4_dry_run run | load/compare/[pair]/page.tsx | p20 |
| `POST /api/v1/migration/runs/{run_id}/extract-target` | Extract and analyse the run's modules from its target system, so a reconciliation has some | load/compare/[pair]/page.tsx | p20 |
| `GET /api/v1/migration/runs/{run_id}/findings` | run_findings | load/compare/[pair]/page.tsx | p20 |
| `GET /api/v1/migration/runs/{run_id}/findings/export` | Every gap of a run (the remediation work list), as CSV or XLSX | load/compare/[pair]/page.tsx | p20 |
| `GET /api/v1/migration/runs/{run_id}/load-approval` | Who prepared the load and, when decided, who approved or rejected it | load/compare/[pair]/page.tsx | p20 |
| `POST /api/v1/migration/runs/{run_id}/load-approval` | Four-eyes decision on a load, held on the server | load/compare/[pair]/page.tsx | p20 |
| `GET /api/v1/migration/runs/{run_id}/load-simulation` | Simulated load of the run: per object, the records that would load and fail, the grouped | load/runs/[id]/page.tsx | p20 |
| `GET /api/v1/migration/runs/{run_id}/realignment.{fmt}` | realignment_report | Load run, realignment download | p20 |
| `POST /api/v1/migration/runs/{run_id}/reconcile` | Compare the records the load files carried with the target system's latest extraction | load/compare/[pair]/page.tsx | p20 |
| `GET /api/v1/migration/runs/{run_id}/reconciliation` | Latest reconciliation of the run: per-table counts, three DQS sides, and whether it is sta | load/runs/[id]/page.tsx | p20 |
| `POST /api/v1/migration/runs/{run_id}/reconciliation/accept` | Sign off the latest finished reconciliation | load/compare/[pair]/page.tsx | p20 |
| `GET /api/v1/migration/runs/{run_id}/reconciliation/export` | Per-table counts, per-field match counts and the capped record rows, as XLSX | load/compare/[pair]/page.tsx | p20 |
| `GET /api/v1/migration/runs/{run_id}/reconciliation/records` | Missing, differing and unexpected records of the latest reconciliation | load/compare/[pair]/page.tsx | p20 |
| `GET /api/v1/migration/runs/{run_id}/records` | run_records | load/page.tsx | p20 |
| `GET /api/v1/migration/runs/{run_id}/value-candidates` | Distinct source values that still need a target value mapping (with record counts) | load/compare/[pair]/page.tsx | p20 |
| `POST /api/v1/migration/target-workbook/{version_id}/check` | What this run can fill in the uploaded workbook, before anything is exported | load/compare/[pair]/page.tsx | p20 |
| `POST /api/v1/migration/target-workbook/{version_id}/export` | The run's data in the workbook's own columns, with every row held back named beside it and | load/compare/[pair]/page.tsx | p20 |
| `GET /api/v1/migration/templates/{module}` | Every uploaded template of a module, newest version first, with its coverage and last fill | load/compare/[pair]/page.tsx | p20 |
| `POST /api/v1/migration/templates/{module}` | Keep an uploaded target template | load/compare/[pair]/page.tsx | p20 |
| `GET /api/v1/migration/templates/{module}/blank` | A blank template for the module: every field its rules read, with description, required fl | Load, Templates | p20 |
| `GET /api/v1/migration/templates/{module}/fields` | The dictionary fields of the module's tables, which an unresolved column may be mapped to | Load, Templates | p20 |
| `POST /api/v1/migration/templates/{module}/{template_id}/check` | What a run (the module's latest finished one by default) fills in the template, with appro | Load, Templates | p20 |
| `POST /api/v1/migration/templates/{module}/{template_id}/export` | The template filled from a run, cleansed values applied where approved, failing rows on th | Load, Templates | p20 |
| `GET /api/v1/migration/templates/{module}/{template_id}/file` | The template exactly as it was uploaded | Load, Templates | p20 |
| `PUT /api/v1/migration/templates/{module}/{template_id}/mapping` | Save a person's corrections to unresolved columns | Load, Templates | p20 |
| `GET /api/v1/migration/value-map` | get_value_map | load/maps/page.tsx | p20 |
| `PUT /api/v1/migration/value-map` | upsert_value_map | load/compare/[pair]/page.tsx | p20 |
| `DELETE /api/v1/migration/value-map/{entry_id}` | delete_value_map | load/compare/[pair]/page.tsx | p20 |
| `POST /api/v1/migration/value-map/{entry_id}/decision` | decide_value_map | load/compare/[pair]/page.tsx | p20 |
| `GET /api/v1/migration/waves` | list_waves | load/waves/[id]/page.tsx | p20 |
| `POST /api/v1/migration/waves` | create_wave | admin/[section]/page.tsx | p31 |
| `GET /api/v1/migration/waves/gates` | list_gates | load/go-live/page.tsx | p20 |
| `PATCH /api/v1/migration/waves/{wave_id}` | update_wave | admin/[section]/page.tsx | p31 |
| `DELETE /api/v1/migration/waves/{wave_id}` | Deletes a wave that holds no signed evidence; a signed-off wave or one with a signed certi | admin/[section]/page.tsx | p31 |
| `POST /api/v1/migration/waves/{wave_id}/blockers/fix-batch` | Draft a cleaning batch for the open DQ issues on the records one blocker affects | admin/[section]/page.tsx | p31 |
| `POST /api/v1/migration/waves/{wave_id}/certificate` | Issue the wave's next readiness certificate: content, SHA-256, PDF in the report history | admin/[section]/page.tsx | p31 |
| `GET /api/v1/migration/waves/{wave_id}/certificate` | list_certificates | load/go-live/page.tsx | p20 |
| `GET /api/v1/migration/waves/{wave_id}/certificate/{cert_id}/pdf` | certificate_pdf | admin/[section]/page.tsx | p31 |
| `POST /api/v1/migration/waves/{wave_id}/certificate/{cert_id}/sign` | An owner of the wave's objects signs one version | admin/[section]/page.tsx | p31 |
| `GET /api/v1/migration/waves/{wave_id}/cockpit` | wave_cockpit | load/waves/[id]/page.tsx | p20 |
| `PUT /api/v1/migration/waves/{wave_id}/gate` | put_gate | admin/[section]/page.tsx | p31 |
| `GET /api/v1/migration/waves/{wave_id}/report.{fmt}` | wave_report | admin/[section]/page.tsx | p31 |
| `POST /api/v1/migration/waves/{wave_id}/run` | run_wave | admin/[section]/page.tsx | p31 |
| `POST /api/v1/migration/waves/{wave_id}/signoff` | signoff_wave | admin/[section]/page.tsx | p31 |
| `GET /api/v1/mining/anomalies` | list_anomalies | mdm/mining/page.tsx | p19 |
| `GET /api/v1/mining/duplicates` | list_duplicates | mdm/mining/page.tsx | p19 |
| `GET /api/v1/mining/patterns` | Unified pattern list for the /mining page — anomaly + duplicate groups | mdm/mining/page.tsx | p19 |
| `GET /api/v1/mining/relationships` | list_relationships | mdm/mining/page.tsx | p19 |
| `POST /api/v1/mining/run` | Fan out dedup / anomaly / relationship tasks for an analysis version | mdm/mining/page.tsx | p19 |
| `GET /api/v1/mining/summary` | Aggregate mining KPIs for the /mining dashboard | mdm/mining/page.tsx | p19 |
| `GET /api/v1/mining/summary/{version_id}` | mining_summary | mdm/mining/page.tsx | p19 |
| `GET /api/v1/notifications` | list_notifications | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/notifications/read-all` | mark_all_read | admin/[section]/page.tsx | p31 |
| `GET /api/v1/notifications/unread-count` | unread_count | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/notifications/{notification_id}/read` | mark_notification_read | admin/[section]/page.tsx | p31 |
| `GET /api/v1/objects` | list_objects | admin/[section]/page.tsx | p31 |
| `GET /api/v1/objects/export` | Every object (module) summary for one run, as CSV or XLSX — same rows as GET /objects | o/page.tsx | p10 |
| `GET /api/v1/objects/monitor` | Cadence, freshness, trigger, baseline and drift of every object of the current state, one  | monitor/controls/page.tsx | p21 |
| `GET /api/v1/objects/monitor/feed` | New and regressed issues across objects since each object's baseline, newest run first, mo | monitor/controls/page.tsx | p21 |
| `GET /api/v1/objects/portfolio` | Every object of the current state, each at its own newest run, with its cycle step | o/[system]/[module]/analysis/page.tsx | p10 |
| `POST /api/v1/objects/portfolio/start` | Re-run the checks of many objects at once: the sync trigger's rules, one call | o/page.tsx | p10 |
| `GET /api/v1/objects/{module}` | get_object | monitor/controls/page.tsx | p21 |
| `GET /api/v1/objects/{module}/as-of` | The object as it stood when ``run`` finished: its newest finished run of the same system ( | admin/[section]/page.tsx | p31 |
| `GET /api/v1/objects/{module}/contracts` | The active contracts covering the object and their breaches on run ``run`` (default: the o | monitor/controls/page.tsx | p21 |
| `GET /api/v1/objects/{module}/export` | Every rule result for one object (module) in one run, as CSV or XLSX | o/page.tsx | p10 |
| `GET /api/v1/objects/{module}/extensions` | Extension deltas of one run: fields where a record's plants, valuation areas, company code | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/objects/{module}/monitor` | One object's monitor: at run ``run``, else at its own latest run | monitor/controls/page.tsx | p21 |
| `GET /api/v1/objects/{module}/receipt` | How one object's score was reached in one run (default: the object's latest): per-dimensio | admin/[section]/page.tsx | p31 |
| `GET /api/v1/objects/{module}/related` | related_objects | o/[system]/[module]/analysis/page.tsx | p10 |
| `GET /api/v1/objects/{module}/source-config` | What the source system's own configuration says about the object's customer fields (checks | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/objects/{object}/records/{key}` | get_object_record | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/objects/{object}/records/{key}/findings` | The rules this record fails in the run: its open issues last seen there, with each rule's  | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/owners` | list_owners | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/owners` | put_owner | admin/[section]/page.tsx | p31 |
| `GET /api/v1/pair-constraints` | list_pair_constraints | admin/[section]/page.tsx | p31 |
| `DELETE /api/v1/pair-constraints/{constraint_id}` | delete_pair_constraint | mdm/match/page.tsx | p19 |
| `GET /api/v1/people` | list_people | admin/[section]/page.tsx | p31 |
| `POST /api/v1/people/balance/apply` | apply_plan | admin/[section]/page.tsx | p31 |
| `POST /api/v1/people/balance/plan` | make_plan | admin/[section]/page.tsx | p31 |
| `GET /api/v1/people/next` | next_steps | admin/[section]/page.tsx | p31 |
| `GET /api/v1/people/{user_id}/activity` | What one person changed, newest first, from audit_log | app/(app)/Frame.tsx | p09 |
| `POST /api/v1/people/{user_id}/remind` | Remind a person of their overdue work: one inbox notice (and email), at most once a day pe | people/page.tsx | p31 |
| `GET /api/v1/policy-packs` | Every pack with this tenant's coverage in the current state | admin/[section]/page.tsx | p31 |
| `POST /api/v1/policy-packs/{pack_id}/apply` | Apply the pack: its classes are materialised for the tenant and count as policy breaches f | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/policy-packs/{pack_id}/classes/{class_id}/gate` | The class blocks change requests at submit: a request touching one of its fields is refuse | admin/[section]/page.tsx | p31 |
| `DELETE /api/v1/policy-packs/{pack_id}/classes/{class_id}/gate` | clear_gate | admin/[section]/page.tsx | p31 |
| `POST /api/v1/policy-packs/{pack_id}/unapply` | unapply_pack | admin/[section]/page.tsx | p31 |
| `GET /api/v1/process-designer/models` | list_models | o/[system]/[module]/extensions/page.tsx | p10 |
| `POST /api/v1/process-designer/models` | create_model | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/process-designer/models/{model_id}` | get_model | o/[system]/[module]/extensions/page.tsx | p10 |
| `PUT /api/v1/process-designer/models/{model_id}` | New version | o/[system]/[module]/extensions/page.tsx | p10 |
| `DELETE /api/v1/process-designer/models/{model_id}` | delete_model | o/[system]/[module]/extensions/page.tsx | p10 |
| `POST /api/v1/process-designer/models/{model_id}/adopt-variant` | Attach a discovered variant to an L4 as a new model version and record the mapping on the  | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/process-designer/models/{model_id}/versions` | list_versions | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/process-designer/reference` | Derived model (source "config", per-node evidence) when config was extracted, else the tem | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/process-designer/variants/{version_id}` | list_variants | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/process-discovery/runs/{run_id}` | get_run | mdm/processes/page.tsx | p19 |
| `GET /api/v1/process-discovery/runs/{run_id}/cases` | cases | mdm/processes/page.tsx | p19 |
| `GET /api/v1/process-discovery/runs/{run_id}/cases/{case_id:path}` | case_events | mdm/processes/page.tsx | p19 |
| `GET /api/v1/process-discovery/runs/{run_id}/conformance` | conformance | mdm/processes/page.tsx | p19 |
| `GET /api/v1/process-discovery/runs/{run_id}/dfg` | Nodes and as-is edges between the children of ``node_id`` (default: the L1), pruned as in  | mdm/processes/page.tsx | p19 |
| `GET /api/v1/process-discovery/runs/{run_id}/export/bpmn/{node_id}` | export_bpmn | mdm/processes/page.tsx | p19 |
| `GET /api/v1/process-discovery/runs/{run_id}/export/signavio` | export_signavio | mdm/processes/page.tsx | p19 |
| `GET /api/v1/process-discovery/runs/{run_id}/model` | get_model | mdm/processes/page.tsx | p19 |
| `GET /api/v1/process-discovery/runs/{run_id}/variants` | variants | mdm/processes/page.tsx | p19 |
| `GET /api/v1/process-discovery/systems/{system_id}/catalogue` | catalogue | mdm/processes/page.tsx | p19 |
| `GET /api/v1/process-discovery/systems/{system_id}/health` | Per L1: the last finished run, fitness and its change since the run before, the schedule a | mdm/processes/page.tsx | p19 |
| `POST /api/v1/process-discovery/systems/{system_id}/runs` | start_runs | mdm/processes/page.tsx | p19 |
| `GET /api/v1/process-discovery/systems/{system_id}/runs` | list_runs | mdm/processes/page.tsx | p19 |
| `GET /api/v1/process-discovery/systems/{system_id}/schedules` | list_schedules | mdm/processes/page.tsx | p19 |
| `POST /api/v1/process-discovery/systems/{system_id}/schedules` | create_schedule | mdm/processes/page.tsx | p19 |
| `PATCH /api/v1/process-discovery/systems/{system_id}/schedules/{schedule_id}` | update_schedule | mdm/processes/page.tsx | p19 |
| `DELETE /api/v1/process-discovery/systems/{system_id}/schedules/{schedule_id}` | delete_schedule | mdm/processes/page.tsx | p19 |
| `GET /api/v1/process/mining/graph/{version_id}/{module}` | Build the activity-level process graph for a version + module | mdm/mining/page.tsx | p19 |
| `GET /api/v1/records/{module}/{record_key:path}/links` | record_links | o/[system]/[module]/clean/page.tsx | p10 |
| `GET /api/v1/reference-data/lists` | get_lists | mdm/reference/page.tsx | p19 |
| `GET /api/v1/reference-data/lists/{list_id}` | get_list | mdm/reference/page.tsx | p19 |
| `GET /api/v1/reference-data/lists/{list_id}/usage` | Which of the list's codes the records hold, read from the field profiles of the newest ana | mdm/reference/page.tsx | p19 |
| `POST /api/v1/reference-data/mappings` | propose_mapping | mdm/reference/page.tsx | p19 |
| `POST /api/v1/reference-data/mappings/{mapping_id}/decision` | decide_mapping | mdm/reference/page.tsx | p19 |
| `POST /api/v1/reference-data/suggest` | suggest_mapping | mdm/reference/page.tsx | p19 |
| `GET /api/v1/relationship-types` | Return all known SAP cross-domain relationship types (shared reference data) | admin/[section]/page.tsx | p31 |
| `GET /api/v1/relationships` | Return all related objects across domains for a given domain/key | admin/[section]/page.tsx | p31 |
| `POST /api/v1/remediation/batches` | Batch from a filtered set of open record issues (same filters as the work list) | admin/[section]/page.tsx | p31 |
| `GET /api/v1/remediation/batches` | list_batches | admin/[section]/page.tsx | p31 |
| `GET /api/v1/remediation/batches/{batch_id}` | get_batch | o/[system]/[module]/extensions/page.tsx | p10 |
| `POST /api/v1/remediation/batches/{batch_id}/accept-high-confidence` | Accept every high-confidence rule proposal in a draft batch | load/page.tsx | p20 |
| `POST /api/v1/remediation/batches/{batch_id}/approve` | Four eyes: the approver must not be the person who built the batch | app/(app)/Frame.tsx | p09 |
| `GET /api/v1/remediation/batches/{batch_id}/events` | Per-record audit trail (all items, or one) | admin/[section]/page.tsx | p31 |
| `POST /api/v1/remediation/batches/{batch_id}/export` | Approved batch as a load file | app/(app)/Frame.tsx | p09 |
| `POST /api/v1/remediation/batches/{batch_id}/loaded` | The batch's load file was loaded in SAP: an approver or SAP Basis confirms it, and the bat | app/(app)/Frame.tsx | p09 |
| `GET /api/v1/remediation/batches/{batch_id}/packages` | Audit trail of every file exported for this batch: format, sha256, who, when | load/page.tsx | p20 |
| `POST /api/v1/remediation/batches/{batch_id}/reassign` | Give every record in the batch to one person: what /work/decide's assign does to a record  | o/[system]/[module]/extensions/page.tsx | p10 |
| `POST /api/v1/remediation/batches/{batch_id}/send-back` | An approver returns a batch to its author with a reason | app/(app)/Frame.tsx | p09 |
| `GET /api/v1/remediation/monitor` | Per system with a pinned baseline: its newest run compared with that baseline | monitor/controls/page.tsx | p21 |
| `GET /api/v1/reports/analysis/{version_id}.pdf` | Analysis run report: scores, readiness, what to fix first, failing checks | Reports catalogue (admin/ReportsD) | p24 |
| `GET /api/v1/reports/board/{version_id}.pdf` | Board pack | Reports catalogue (admin/ReportsD) | p24 |
| `GET /api/v1/reports/catalogue` | Every report with its sections and download URL for the chosen run | reports/page.tsx | p24 |
| `GET /api/v1/reports/cleaning.pdf` | Cleaning and fixes report for one run, or for the whole organisation without ``version_id` | Reports catalogue (admin/ReportsD) | p24 |
| `GET /api/v1/reports/cleaning.zip` | Several cleaning workbooks in one ZIP, one per run and object, for a bulk download from th | o/page.tsx | p10 |
| `GET /api/v1/reports/compare.pdf` | Run comparison report | Reports catalogue (admin/ReportsD) | p24 |
| `GET /api/v1/reports/dictionary.pdf` | Data dictionary: the SAP tables and fields Meridian reads, by table and the objects that r | Reports catalogue (admin/ReportsD) | p24 |
| `GET /api/v1/reports/executive/{version_id}.pdf` | Executive report: ai summary, scores, readiness, management overview | Reports catalogue (admin/ReportsD) | p24 |
| `POST /api/v1/reports/exports` | Queue one export on the worker | admin/[section]/page.tsx | p31 |
| `GET /api/v1/reports/exports/options` | The datasets the export centre can write, with their columns and which filters apply | reports/page.tsx | p24 |
| `GET /api/v1/reports/extraction/{version_id}.pdf` | Extraction run report: tables read, row counts, timings and issues | Reports catalogue (admin/ReportsD) | p24 |
| `GET /api/v1/reports/history` | Stored report files, newest first | reports/page.tsx | p24 |
| `DELETE /api/v1/reports/history/{file_id}` | delete_history | admin/[section]/page.tsx | p31 |
| `GET /api/v1/reports/history/{file_id}/download` | download_history | admin/[section]/page.tsx | p31 |
| `GET /api/v1/reports/object/{version_id}/{module}.pdf` | Object (module) report: composite score and readiness for one module, every rule run, | Reports catalogue (admin/ReportsD) | p24 |
| `GET /api/v1/reports/owners/{version_id}.pdf` | Owner workload: each owner's score, open items and objects with their blocking rule, lowes | Reports catalogue (admin/ReportsD) | p24 |
| `GET /api/v1/reports/record/{version_id}/{matnr}.pdf` | Material 360 fix sheet for one material: failing rules by view, with actual values | Reports catalogue (admin/ReportsD) | p24 |
| `GET /api/v1/reports/rules.pdf` | Rule catalogue: one object's rules, with severity, dimension, description and SAP field | Reports catalogue (admin/ReportsD) | p24 |
| `GET /api/v1/reports/schedules` | list_schedules | reports/page.tsx | p24 |
| `POST /api/v1/reports/schedules` | create_schedule | admin/[section]/page.tsx | p31 |
| `GET /api/v1/reports/schedules/options` | What a schedule can be: report types, active users and alert channels to send to, systems | reports/page.tsx | p24 |
| `PUT /api/v1/reports/schedules/{schedule_id}` | update_schedule | admin/[section]/page.tsx | p31 |
| `DELETE /api/v1/reports/schedules/{schedule_id}` | delete_schedule | admin/[section]/page.tsx | p31 |
| `POST /api/v1/reports/schedules/{schedule_id}/run` | Generate and deliver the schedule's report now, on the worker | admin/[section]/page.tsx | p31 |
| `GET /api/v1/reports/trend.pdf` | Trend report: the score over the last ``runs`` finished runs of this run's lineage, dimens | Reports catalogue (admin/ReportsD) | p24 |
| `GET /api/v1/reports/{version_id}/cleaning/{module}.xlsx` | Cleaning workbook for one object: every failing record with its value, suggestion and inst | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/reports/{version_id}/download` | Stream the PDF report from MinIO | run/[id]/page.tsx | p12 |
| `GET /api/v1/reports/{version_id}/export.json` | Download the assembled report payload as JSON | Reports catalogue (admin/ReportsD) | p24 |
| `GET /api/v1/reports/{version_id}/workbook.xlsx` | Analyst workbook: summary, modules, rules, findings, record samples, readiness and trend | Reports catalogue (admin/ReportsD) | p24 |
| `GET /api/v1/roles` | list_roles | admin/[section]/page.tsx | p31 |
| `POST /api/v1/roles` | clone_role | admin/[section]/page.tsx | p31 |
| `GET /api/v1/roles/matrix` | Every built-in and custom role against RESOURCES x ACTIONS, plus the legacy action strings | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/roles/{key}` | update_role | admin/[section]/page.tsx | p31 |
| `DELETE /api/v1/roles/{key}` | delete_role | admin/[section]/page.tsx | p31 |
| `GET /api/v1/roles/{key}/permissions` | get_role_permissions | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/roles/{key}/permissions` | Replace a custom role's matrix | admin/[section]/page.tsx | p31 |
| `POST /api/v1/rule-authoring/drafts` | save_draft | mdm/mining/page.tsx | p19 |
| `GET /api/v1/rule-authoring/drafts` | list_drafts | insights/money/page.tsx | p22 |
| `PUT /api/v1/rule-authoring/drafts/{draft_id}` | Replace a draft's rule (and optionally its module and rationale) | rules/page.tsx | p28 |
| `DELETE /api/v1/rule-authoring/drafts/{draft_id}` | delete_draft | rules/page.tsx | p28 |
| `POST /api/v1/rule-authoring/drafts/{draft_id}/publish` | Validate the draft again, create the tenant rule and remove the draft | rules/dry-run/page.tsx | p28 |
| `POST /api/v1/rule-authoring/dry-run` | Run the rule against the module's latest extraction | rules/dry-run/page.tsx | p28 |
| `POST /api/v1/rule-authoring/generate` | Plain English to rule YAML | rules/dry-run/page.tsx | p28 |
| `GET /api/v1/rule-feedback` | Steward verdicts per rule (record_issues | admin/[section]/page.tsx | p31 |
| `POST /api/v1/rule-promotion/apply` | Enable the promote bucket (or the named subset of it) | rules/promotion/page.tsx | p28 |
| `GET /api/v1/rule-promotion/modules` | Modules with generated rules: pack size, promoted count and the last evaluation's bucket c | rules/dry-run/page.tsx | p28 |
| `GET /api/v1/rule-promotion/preview` | Classify every generated rule of the module (no writes except the cached bucket counts), | rules/promotion/page.tsx | p28 |
| `POST /api/v1/rule-promotion/promote-anyway` | Manually enable review-bucket rules | rules/promotion/page.tsx | p28 |
| `POST /api/v1/rule-promotion/revert` | Revert this promotion: the rules go back to their shipped (disabled) state | rules/promotion/page.tsx | p28 |
| `GET /api/v1/rule-promotion/thresholds` | get_thresholds | rules/promotion/page.tsx | p28 |
| `PUT /api/v1/rule-promotion/thresholds` | put_thresholds | rules/promotion/page.tsx | p28 |
| `GET /api/v1/rule-suppressions` | list_suppressions | admin/[section]/page.tsx | p31 |
| `POST /api/v1/rule-suppressions` | Keep a rule (or one record of it) out of the score until expires_at | admin/[section]/page.tsx | p31 |
| `DELETE /api/v1/rule-suppressions/{suppression_id}` | End a suppression now (kept for audit with expires_at = now) | app/(app)/r/[id]/page.tsx | p09 |
| `GET /api/v1/rule-tuning` | Rules whose steward-judged precision is below target, each with a deterministic tuned vers | admin/[section]/page.tsx | p31 |
| `POST /api/v1/rule-tuning/{rule_id}/draft` | Draft the rule's proposal as a version by 'self-tune'; a person submits and approves it as | admin/[section]/page.tsx | p31 |
| `GET /api/v1/rules` | List all rules for this tenant | admin/[section]/page.tsx | p31 |
| `GET /api/v1/rules/accuracy` | Per-rule precision and recall on synthetic injected defects (scripts/bench_precision_recal | rules/page.tsx | p28 |
| `GET /api/v1/rules/bulk/export` | export_rules_bulk | admin/[section]/page.tsx | p31 |
| `POST /api/v1/rules/bulk/import` | import_rules_bulk | admin/[section]/page.tsx | p31 |
| `GET /api/v1/rules/by-code/{check_id}` | The full YAML rule for a SAP-facing code | o/[system]/[module]/analysis/page.tsx | p10 |
| `GET /api/v1/rules/coverage/{module}` | One module: its matrix row and, where a view map ships, rules per view and table | insights/money/page.tsx | p22 |
| `POST /api/v1/rules/custom` | A steward's own check, built from an existing check type | rules/dry-run/page.tsx | p28 |
| `POST /api/v1/rules/dry-run` | Evaluate a draft rule against a version's stored extract | rules/dry-run/page.tsx | p28 |
| `POST /api/v1/rules/impact-dry-run` | Read-only impact of a rule on the object's latest extraction | rules/dry-run/page.tsx | p28 |
| `GET /api/v1/rules/migration-scenarios` | Which enabled shipped rules matter for each S/4HANA transition path | insights/money/page.tsx | p22 |
| `POST /api/v1/rules/mined` | Turn a mined dependency into a check run on every later analysis | run/[id]/page.tsx | p12 |
| `GET /api/v1/rules/summary` | Return rule counts grouped by category and severity | rules/dry-run/page.tsx | p28 |
| `GET /api/v1/rules/{check_id}/reconcile` | reconcile_rule | insights/money/page.tsx | p22 |
| `GET /api/v1/rules/{check_id}/scope` | rule_scope | insights/money/page.tsx | p22 |
| `GET /api/v1/rules/{rule_id}` | Return a single rule by ID | insights/money/page.tsx | p22 |
| `PATCH /api/v1/rules/{rule_id}` | Tenant-level rule override: toggle `enabled` only | rules/dry-run/page.tsx | p28 |
| `GET /api/v1/rules/{rule_id}/failures-by` | Failing records of one rule in one run (default: the newest run that stored any), counted  | insights/money/page.tsx | p22 |
| `GET /api/v1/rules/{rule_id}/history` | Hit rate of one rule per analysis run, newest first | insights/money/page.tsx | p22 |
| `GET /api/v1/rules/{rule_id}/versions` | Shipped identity (git-versioned YAML: source file, content hash, app version) + tenant ver | insights/money/page.tsx | p22 |
| `POST /api/v1/rules/{rule_id}/versions` | New draft | app/(app)/r/[id]/page.tsx | p09 |
| `GET /api/v1/rules/{rule_id}/versions/{version}/diff` | Unified diff of the effective rule against the previous version (or the shipped rule) | rules/dry-run/page.tsx | p28 |
| `POST /api/v1/rules/{rule_id}/versions/{version}/transition` | draft → in_review → active (approver recorded, previous active retired) → retired; | app/(app)/r/[id]/page.tsx | p09 |
| `GET /api/v1/runs/compare` | Two to six runs of one object side by side, oldest first | run/[id]/vs/[b]/page.tsx | p12 |
| `GET /api/v1/runs/export` | Every run matching the same filters as GET /versions, as CSV or XLSX | run/[id]/page.tsx | p12 |
| `GET /api/v1/runs/predict` | predict | run/[id]/page.tsx | p12 |
| `GET /api/v1/runs/rule-trend` | Every rule's failing records across the last ``limit`` finished runs of one system, oldest | admin/[section]/page.tsx | p31 |
| `GET /api/v1/runs/timeline` | The last ``limit`` finished runs of one system (or of every system), oldest first | admin/[section]/page.tsx | p31 |
| `GET /api/v1/runs/{a}/vs/{b}/score-delta` | Run ``b`` against run ``a`` for one object: the composite score change as points per rule, | admin/[section]/page.tsx | p31 |
| `GET /api/v1/runs/{a}/vs/{b}/summary` | Run ``b`` (after) against run ``a`` (before): per object the score, raw score, records che | admin/[section]/page.tsx | p31 |
| `GET /api/v1/runs/{run_id}/reconciliation.xlsx` | The rules the person proved first (`rules`, comma separated, in their order), then the top | run/[id]/page.tsx | p12 |
| `GET /api/v1/runs/{version_id}/cause-clusters` | Rules whose failing records overlap (checks/cause_clusters | work/findings/page.tsx | p18 |
| `GET /api/v1/runs/{version_id}/steps` | get_run_steps | run/[id]/page.tsx | p12 |
| `GET /api/v1/runs/{version_id}/steps/export` | The step-by-step history of one run, as CSV or XLSX; empty for a scoped caller whose grant | run/[id]/page.tsx | p12 |
| `GET /api/v1/saved-views` | The current user's saved views for one page, by name | admin/[section]/page.tsx | p31 |
| `POST /api/v1/saved-views` | Create, or overwrite by name, one of the current user's views | admin/[section]/page.tsx | p31 |
| `DELETE /api/v1/saved-views/{view_id}` | Delete one of the current user's views (another user's view is a 404) | work/findings/page.tsx | p18 |
| `GET /api/v1/schedules` | ``{"schedules": [ | admin/[section]/page.tsx | p31 |
| `POST /api/v1/schedules` | Schedule a download of ``modules`` from one system | admin/[section]/page.tsx | p31 |
| `GET /api/v1/schedules/{schedule_id}` | get_schedule | admin/[section]/page.tsx | p31 |
| `PATCH /api/v1/schedules/{schedule_id}` | update_schedule | admin/[section]/page.tsx | p31 |
| `DELETE /api/v1/schedules/{schedule_id}` | delete_schedule | admin/[section]/page.tsx | p31 |
| `POST /api/v1/schedules/{schedule_id}/pause` | Stop the schedule starting runs | admin/[section]/page.tsx | p31 |
| `POST /api/v1/schedules/{schedule_id}/resume` | Start the schedule again from its next occurrence (a missed slot is not run) | admin/[section]/page.tsx | p31 |
| `GET /api/v1/scores/history` | Composite DQS per complete run, newest first, twice: under the scoring config in | insights/score/page.tsx | p22 |
| `GET /api/v1/settings` | get_settings | admin/[section]/page.tsx | p31 |
| `PATCH /api/v1/settings/alert-thresholds` | update_alert_thresholds | admin/[section]/page.tsx | p31 |
| `GET /api/v1/settings/automation` | get_automation | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/settings/automation` | put_automation | admin/[section]/page.tsx | p31 |
| `GET /api/v1/settings/chat-alerts` | Whether each chat channel is configured (the URL itself is an environment secret and never | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/settings/chat-alerts` | put_chat_alerts | admin/[section]/page.tsx | p31 |
| `POST /api/v1/settings/chat-alerts/test` | Send one test message to each configured channel now and say, per channel, whether it was  | admin/[section]/page.tsx | p31 |
| `GET /api/v1/settings/compliance` | get_compliance | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/settings/compliance` | Set retention days; a field left out keeps its value, null keeps that data for ever | admin/[section]/page.tsx | p31 |
| `GET /api/v1/settings/cost-model` | get_cost_model | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/settings/cost-model` | Replace the tenant's cost model | admin/[section]/page.tsx | p31 |
| `GET /api/v1/settings/cost-model/features` | The SAP features a value per blocked record can be set for (``features`` of the cost | admin/[section]/page.tsx | p31 |
| `PATCH /api/v1/settings/dqs-weights` | update_dqs_weights | admin/[section]/page.tsx | p31 |
| `GET /api/v1/settings/llm` | Return current LLM config | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/settings/llm` | Save LLM provider config | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/settings/llm/aggregates-only` | Turn "aggregates only to the model" on or off for this tenant | admin/[section]/page.tsx | p31 |
| `GET /api/v1/settings/llm/providers` | Return the list of supported LLM providers and their metadata | admin/[section]/page.tsx | p31 |
| `POST /api/v1/settings/llm/test` | Test an LLM provider connection without saving | admin/[section]/page.tsx | p31 |
| `GET /api/v1/settings/maintenance` | get_maintenance | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/settings/maintenance` | Replace the scheduled maintenance windows | admin/[section]/page.tsx | p31 |
| `POST /api/v1/settings/notifications` | save_notifications | admin/[section]/page.tsx | p31 |
| `POST /api/v1/settings/planner` | Planner assumptions live beside the alert thresholds (no new column) | admin/[section]/page.tsx | p31 |
| `GET /api/v1/settings/purge-log` | purge_log | admin/[section]/page.tsx | p31 |
| `GET /api/v1/settings/quality-thresholds` | fallback: the tenant composite bands | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/settings/quality-thresholds` | Set one (module, dimension) band | admin/[section]/page.tsx | p31 |
| `DELETE /api/v1/settings/quality-thresholds` | Drop one override, so the module (or the tenant default) falls back a level | admin/[section]/page.tsx | p31 |
| `GET /api/v1/settings/retention` | get_retention | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/settings/retention` | put_retention | admin/[section]/page.tsx | p31 |
| `GET /api/v1/settings/retention/preview` | Dry run of the policy as it stands: each version it would purge now, with the | admin/[section]/page.tsx | p31 |
| `POST /api/v1/settings/retention/preview` | Dry run of a draft policy (the body), before it is saved: what saving it would let | admin/[section]/page.tsx | p31 |
| `GET /api/v1/settings/scoring` | The effective scoring config: dimension weights normalised to 1, module weights | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/settings/scoring` | Replace the scoring config | admin/[section]/page.tsx | p31 |
| `PATCH /api/v1/settings/tenant` | Change tenant-wide settings in one validated, audited call and return the settings documen | admin/[section]/page.tsx | p31 |
| `GET /api/v1/settings/theme` | get_theme | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/settings/theme` | Replace the theme's name and colours | admin/[section]/page.tsx | p31 |
| `POST /api/v1/settings/theme/logo` | Store a PNG or SVG logo (at most 512 KB) | admin/[section]/page.tsx | p31 |
| `POST /api/v1/share-links` | create_link | admin/[section]/page.tsx | p31 |
| `GET /api/v1/share-links` | list_links | admin/[section]/page.tsx | p31 |
| `GET /api/v1/share-links/resolve/{token}` | resolve_link | admin/[section]/page.tsx | p31 |
| `DELETE /api/v1/share-links/{link_id}` | revoke_link | admin/[section]/page.tsx | p31 |
| `GET /api/v1/shell/counts` | Fix = records still to fix in the current state's work lists, each object from its own lat | admin/[section]/page.tsx | p31 |
| `POST /api/v1/simulate/fix` | The object's receipt before and after the chosen rules, records and fix batches are treate | o/[system]/[module]/clean/page.tsx | p10 |
| `GET /api/v1/simulate/fix/top` | The five failing rules whose fix moves the shown score most, each with its simulated after | NEW: Object > Readiness, Fixes that lift the score most | p10 |
| `POST /api/v1/simulations` | create_simulation | admin/[section]/page.tsx | p31 |
| `GET /api/v1/simulations/{simulation_id}` | The stored result; while running, the job's progress; 404 once expired | app/(app)/Frame.tsx | p09 |
| `GET /api/v1/spro/config/{module}` | Read SPRO config for a module | insights/money/page.tsx | p22 |
| `GET /api/v1/status` | The status strip (latest run, records and rules checked, time to score, cost model, licenc | admin/[section]/page.tsx | p31 |
| `GET /api/v1/status/page` | {status, generated_at, components[], degraded[], incidents[], maintenance[], uptime{}} | admin/[section]/page.tsx | p31 |
| `GET /api/v1/stewardship` | List stewardship queue items with optional filters | admin/[section]/page.tsx | p31 |
| `POST /api/v1/stewardship/bulk-approve` | Bulk approve items above a confidence threshold | people/stewardship/page.tsx | p31 |
| `POST /api/v1/stewardship/handoff` | Hand one blocking rule to a steward: an exception on the rule plus its inbox task, both as | app/(app)/r/[id]/page.tsx | p09 |
| `GET /api/v1/stewardship/handoff/stewards` | Active users a blocking rule can be handed to: those who can fix (no admin rights needed t | o/[system]/[module]/analysis/page.tsx | p10 |
| `GET /api/v1/stewardship/metrics` | Steward productivity dashboard metrics | people/stewardship/page.tsx | p31 |
| `GET /api/v1/stewardship/{item_id}` | get_queue_item | people/stewardship/page.tsx | p31 |
| `PUT /api/v1/stewardship/{item_id}/assign` | assign_queue_item | people/stewardship/page.tsx | p31 |
| `PUT /api/v1/stewardship/{item_id}/escalate` | escalate_queue_item | people/stewardship/page.tsx | p31 |
| `PUT /api/v1/stewardship/{item_id}/resolve` | Resolve a queue item — approve or reject | people/stewardship/page.tsx | p31 |
| `GET /api/v1/support/diagnostics` | diagnostics | covered: same content as diagnostics.zip, downloadable in Admin > Operations > System | p31 |
| `GET /api/v1/support/diagnostics.zip` | diagnostics_zip | admin/[section]/page.tsx | p31 |
| `GET /api/v1/survivorship-rules` | list_survivorship_rules | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/survivorship-rules` | Replace the survivorship rules of one domain with the posted set | admin/[section]/page.tsx | p31 |
| `POST /api/v1/survivorship-rules/preview` | Re-run survivorship with the posted rules over the stored clusters and diff the golden val | mdm/survivorship/page.tsx | p19 |
| `GET /api/v1/sync-trigger/modules` | Return every triggerable module with its latest analysis status | admin/[section]/page.tsx | p31 |
| `POST /api/v1/sync-trigger/trigger` | Enqueue re-analysis Celery tasks for the selected modules | s/[id]/page.tsx | p26 |
| `GET /api/v1/system/update-status` | get_update_status_route | admin/[section]/page.tsx | p31 |
| `GET /api/v1/system/update/progress` | get_update_progress_route | admin/[section]/page.tsx | p31 |
| `POST /api/v1/system/update/trigger` | trigger_update_route | admin/[section]/page.tsx | p31 |
| `POST /api/v1/systems` | Register a new SAP system | admin/[section]/page.tsx | p31 |
| `GET /api/v1/systems` | List all SAP systems for the tenant with last sync status | admin/[section]/page.tsx | p31 |
| `POST /api/v1/systems/test-connection` | Test connection parameters before the system is registered (no system_id yet) | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/systems/{system_id}` | Update an SAP system | admin/[section]/page.tsx | p31 |
| `DELETE /api/v1/systems/{system_id}` | Delete an SAP system and its credentials | admin/[section]/page.tsx | p31 |
| `GET /api/v1/systems/{system_id}/design` | design_summary | s/[id]/page.tsx | p26 |
| `GET /api/v1/systems/{system_id}/design/config-deviation` | Live check-table values against the SAP-standard lists the rules fall back to: | s/[id]/page.tsx | p26 |
| `GET /api/v1/systems/{system_id}/design/config/{table}` | Live configuration values read from the system (check tables, org structure) | s/[id]/page.tsx | p26 |
| `GET /api/v1/systems/{system_id}/design/coverage` | design_coverage | s/[id]/page.tsx | p26 |
| `GET /api/v1/systems/{system_id}/design/diff` | Design drift between two discovery snapshots: tables/fields added, removed, changed | s/[id]/page.tsx | p26 |
| `GET /api/v1/systems/{system_id}/design/snapshots` | design_snapshots | s/[id]/page.tsx | p26 |
| `GET /api/v1/systems/{system_id}/design/tables` | design_tables | s/[id]/page.tsx | p26 |
| `GET /api/v1/systems/{system_id}/design/tables/{table}` | Live definition of one table, field by field, compared with the SAP standard | s/[id]/page.tsx | p26 |
| `POST /api/v1/systems/{system_id}/discover` | (Re)discover the system's design: DDIC, customer objects, configuration | s/[id]/page.tsx | p26 |
| `POST /api/v1/systems/{system_id}/downloads` | Download the chosen objects into a new version | admin/[section]/page.tsx | p31 |
| `PATCH /api/v1/systems/{system_id}/migration-target` | Flag or unflag a system as a migration target | load/move/page.tsx | p20 |
| `GET /api/v1/systems/{system_id}/objects` | list_objects | admin/[section]/page.tsx | p31 |
| `POST /api/v1/systems/{system_id}/pilot/known-issues` | Records the stewards know are wrong, as CSV: object,record[,note] | admin/[section]/page.tsx | p31 |
| `GET /api/v1/systems/{system_id}/pilot/scorecard` | scorecard | s/[id]/page.tsx | p26 |
| `POST /api/v1/systems/{system_id}/profiles` | Create a sync profile for an SAP system | admin/[section]/page.tsx | p31 |
| `GET /api/v1/systems/{system_id}/profiles` | List sync profiles for a system | admin/[section]/page.tsx | p31 |
| `DELETE /api/v1/systems/{system_id}/profiles/{profile_id}` | Delete one extraction schedule (sync profile) | admin/[section]/page.tsx | p31 |
| `PATCH /api/v1/systems/{system_id}/profiles/{profile_id}` | Change a profile's re-evaluation schedule or pause it | admin/[section]/page.tsx | p31 |
| `GET /api/v1/systems/{system_id}/reference` | reference_lists | s/[id]/page.tsx | p26 |
| `POST /api/v1/systems/{system_id}/reference/bic` | The customer's licensed SWIFT BIC directory as CSV (first column: BIC; BIC8 is read as | admin/[section]/page.tsx | p31 |
| `POST /api/v1/systems/{system_id}/reference/postal-codes` | Official postal codes as CSV (country,postcode[,city[,region]] — SAP country key, SAP regi | admin/[section]/page.tsx | p31 |
| `DELETE /api/v1/systems/{system_id}/reference/{name}` | Remove an uploaded reference list (``postal-codes`` or ``bic``, as GET lists them) | admin/[section]/page.tsx | p31 |
| `GET /api/v1/systems/{system_id}/runs` | List sync run history for a system | admin/[section]/page.tsx | p31 |
| `POST /api/v1/systems/{system_id}/sync` | Trigger a manual sync for all active profiles on this system | admin/[section]/page.tsx | p31 |
| `POST /api/v1/systems/{system_id}/test` | Test the connection to an SAP system, for any system_type | admin/page.tsx | p31 |
| `POST /api/v1/systems/{system_id}/test-connection` | Test an existing system's edited, unsaved connection fields | s/[id]/page.tsx | p26 |
| `GET /api/v1/systems/{system_id}/trends` | Each analysed version is a point | admin/[section]/page.tsx | p31 |
| `GET /api/v1/systems/{system_id}/versions` | system_versions | admin/[section]/page.tsx | p31 |
| `GET /api/v1/systems/{system_id}/versions/{version_id}/profile/export` | One sheet per table (field stats) plus a Dependencies sheet, as CSV or XLSX | run/[id]/page.tsx | p12 |
| `POST /api/v1/systems/{system_id}/versions/{version_id}/split-scope` | A run whose read hit the row cap scored only part of its tables | run/[id]/page.tsx | p12 |
| `GET /api/v1/team` | Enhancer and capturer grants on objects the caller may delegate on | admin/[section]/page.tsx | p31 |
| `POST /api/v1/team/grants` | add_team_grant | admin/[section]/page.tsx | p31 |
| `DELETE /api/v1/team/grants/{grant_id}` | delete_team_grant | admin/[section]/page.tsx | p31 |
| `GET /api/v1/team/options` | What the My team form offers: the caller's delegable scopes and the people they may add | admin/[section]/page.tsx | p31 |
| `GET /api/v1/theme` | No sign-in needed: product name, accents and the logo URL, or the product defaults | admin/[section]/page.tsx | p31 |
| `GET /api/v1/theme/logo` | public_logo | admin/[section]/page.tsx | p31 |
| `POST /api/v1/triage/bulk` | Assign (unassigned items only), reassign, release (back to unassigned), snooze (reason + e | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/triage/escalation-chain` | get_chain | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/triage/escalation-chain` | put_chain | admin/[section]/page.tsx | p31 |
| `GET /api/v1/triage/metrics` | Backlog by owner / team, SLA attainment, MTTA / MTTR (hours from SLA start), breaches, wee | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/triage/queue` | Open work, ranked (priority, then impact × SLA urgency), grouped overdue / due today / lat | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/triage/rules` | list_rules | admin/[section]/page.tsx | p31 |
| `POST /api/v1/triage/rules` | create_rule | admin/[section]/page.tsx | p31 |
| `POST /api/v1/triage/rules/reorder` | `ids` must list every rule of the tenant exactly once, in the new evaluation order | admin/[section]/page.tsx | p31 |
| `PATCH /api/v1/triage/rules/{rule_id}` | Full replace of name / match / target / enabled; position changes go through /rules/reorde | admin/[section]/page.tsx | p31 |
| `DELETE /api/v1/triage/rules/{rule_id}` | delete_rule | admin/[section]/page.tsx | p31 |
| `GET /api/v1/triage/settings` | get_settings | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/triage/settings` | put_settings | admin/[section]/page.tsx | p31 |
| `GET /api/v1/triage/sla-policies` | Configured policies, plus the built-in default for any severity without one | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/triage/sla-policies` | Create or replace the policy for (severity, module) | admin/[section]/page.tsx | p31 |
| `DELETE /api/v1/triage/sla-policies/{policy_id}` | delete_policy | admin/[section]/page.tsx | p31 |
| `GET /api/v1/triage/teams` | list_teams | admin/[section]/page.tsx | p31 |
| `POST /api/v1/triage/teams` | An administrator names any lead; anyone else creating a team leads it themselves | admin/[section]/page.tsx | p31 |
| `PATCH /api/v1/triage/teams/{team_id}` | update_team | admin/[section]/page.tsx | p31 |
| `DELETE /api/v1/triage/teams/{team_id}` | delete_team | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/triage/teams/{team_id}/members` | set_team_members | admin/[section]/page.tsx | p31 |
| `GET /api/v1/triage/teams/{team_id}/workload` | Per person on the team (lead first, then members by name): open items, overdue (due date p | people/team/page.tsx | p31 |
| `POST /api/v1/upload` | Upload a CSV or Excel file for analysis | admin/[section]/page.tsx | p31 |
| `POST /api/v1/upload/roundtrip` | An edited export (filled template or cleaning workbook) comes back as the next run of the  | o/[system]/[module]/analysis/page.tsx | p10 |
| `POST /api/v1/upload/roundtrip/check` | Run every check on an edited file and change nothing: fingerprint, run, template version,  | o/[system]/[module]/analysis/page.tsx | p10 |
| `GET /api/v1/upload/roundtrip/{version_id}/agreement` | How far a later extraction agrees with an uploaded cleaned file: each corrected cell match | o/[system]/[module]/analysis/page.tsx | p10 |
| `GET /api/v1/users` | Users with their derived `status` and grants | admin/[section]/page.tsx | p31 |
| `GET /api/v1/users/adoption` | Per user: last sign-in, sign-ins in the last 30 days, and the lessons done and not done | admin/[section]/page.tsx | p31 |
| `GET /api/v1/users/assignable` | Active users work can be assigned to (id, name, email, role) — no admin rights needed | admin/[section]/page.tsx | p31 |
| `POST /api/v1/users/bulk` | suspend / reactivate / resend / reset over many users, each under the guards of its single | admin/[section]/page.tsx | p31 |
| `POST /api/v1/users/import` | Invite every row the preview accepts (the CSV is validated again here, never trusted from  | admin/[section]/page.tsx | p31 |
| `POST /api/v1/users/import/preview` | Per-line verdicts for a CSV (email,name,role,system,module) and the seat check; writes not | admin/[section]/page.tsx | p31 |
| `POST /api/v1/users/invite` | invite_user | admin/[section]/page.tsx | p31 |
| `GET /api/v1/users/{user_id}` | One user with the derived `status`, the invite and lockout fields, and grants | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/users/{user_id}` | update_user | admin/[section]/page.tsx | p31 |
| `DELETE /api/v1/users/{user_id}` | Hard-delete a user from this tenant | admin/[section]/page.tsx | p31 |
| `GET /api/v1/users/{user_id}/effective` | Same shape as /me/permissions | admin/[section]/page.tsx | p31 |
| `GET /api/v1/users/{user_id}/grants` | list_grants | admin/[section]/page.tsx | p31 |
| `POST /api/v1/users/{user_id}/grants` | add_grant | admin/[section]/page.tsx | p31 |
| `DELETE /api/v1/users/{user_id}/grants/{grant_id}` | delete_grant | admin/[section]/page.tsx | p31 |
| `POST /api/v1/users/{user_id}/invite/link` | The accept-invite URL, for an admin to hand over | admin/[section]/page.tsx | p31 |
| `POST /api/v1/users/{user_id}/invite/resend` | resend_user_invite | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/users/{user_id}/manager` | Who the user reports to: the approver of a workflow step whose assignee rule is the reques | admin/[section]/page.tsx | p31 |
| `POST /api/v1/users/{user_id}/object-approvals/convert` | Legacy users | admin/[section]/page.tsx | p31 |
| `POST /api/v1/users/{user_id}/reset-password` | reset_password_route | admin/[section]/page.tsx | p31 |
| `POST /api/v1/users/{user_id}/set-password` | set_password_route | admin/[section]/page.tsx | p31 |
| `GET /api/v1/versions` | list_versions | admin/[section]/page.tsx | p31 |
| `POST /api/v1/versions/archive` | Hide finished runs from every list, keeping the newest ``keep_latest`` | run/[id]/page.tsx | p12 |
| `GET /api/v1/versions/compare` | Per-object DQS and dimension deltas (v2 − v1), and the checks that started | admin/[section]/page.tsx | p31 |
| `GET /api/v1/versions/compare/multi` | Totals of each consecutive pair of the runs, so a trend over several cycles reads in one c | run/[id]/vs/[b]/page.tsx | p12 |
| `GET /api/v1/versions/compare/sets` | Failing records of v2 against v1 as new, regressed, resolved or persisting, each with a re | run/[id]/page.tsx | p12 |
| `GET /api/v1/versions/compare/sets/summary` | Counts per change, in total and per check, each check with its reason | run/[id]/vs/[b]/page.tsx | p12 |
| `POST /api/v1/versions/restore` | restore_versions | run/[id]/page.tsx | p12 |
| `GET /api/v1/versions/{version_id}` | get_version | admin/[section]/page.tsx | p31 |
| `PATCH /api/v1/versions/{version_id}` | patch_version | o/[system]/[module]/analysis/page.tsx | p10 |
| `DELETE /api/v1/versions/{version_id}` | Purge one archived version for good | admin/[section]/page.tsx | p31 |
| `POST /api/v1/versions/{version_id}/analyse` | Run (or re-run, e | admin/[section]/page.tsx | p31 |
| `POST /api/v1/versions/{version_id}/baseline` | Pin (or unpin) a run as the comparison baseline for its lineage; one baseline per lineage | run/[id]/page.tsx | p12 |
| `GET /api/v1/versions/{version_id}/changes` | version_changes | run/[id]/page.tsx | p12 |
| `GET /api/v1/versions/{version_id}/config-matches` | list_config_matches | run/[id]/page.tsx | p12 |
| `GET /api/v1/versions/{version_id}/config-matches/export` | export_config_matches | run/[id]/page.tsx | p12 |
| `GET /api/v1/versions/{version_id}/config-matches/summary` | get_config_matches_summary | run/[id]/page.tsx | p12 |
| `GET /api/v1/versions/{version_id}/extract-target` | The target system and templates this run was started with, and each template's auto-fill s | app/(app)/Frame.tsx | p09 |
| `GET /api/v1/versions/{version_id}/extract-target/{module}/file` | The template filled automatically from this run for ``module`` | app/(app)/Frame.tsx | p09 |
| `POST /api/v1/versions/{version_id}/extract-target/{module}/refill` | Fill this run's template for ``module`` again, from the newest full extraction of the run' | app/(app)/Frame.tsx | p09 |
| `GET /api/v1/versions/{version_id}/findings/{check_id}/root-cause` | Who set this check's failing values, grouped by origin: an interface or batch user, | o/[system]/[module]/analysis/page.tsx | p10 |
| `GET /api/v1/versions/{version_id}/profile` | Same profile as the system-keyed route, found by version alone — works for | o/[system]/[module]/extensions/page.tsx | p10 |
| `POST /api/v1/versions/{version_id}/run-agents` | Manually trigger the LangGraph agent pipeline for a version | run/[id]/page.tsx | p12 |
| `GET /api/v1/versions/{version_id}/semantic-types` | get_semantic_types | run/[id]/page.tsx | p12 |
| `PUT /api/v1/versions/{version_id}/semantic-types/{column}` | put_semantic_type | admin/[section]/page.tsx | p31 |
| `GET /api/v1/versions/{version_id}/status` | get_version_status | internal: polled by run progress internals | n/a |
| `GET /api/v1/views` | The route's built-in views first, then the current user's own, by name | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/views` | Create the view, or replace the one with the same route and name (filters, columns and den | admin/[section]/page.tsx | p31 |
| `DELETE /api/v1/views/{view_id}` | Delete one of the user's views | o/[system]/[module]/clean/page.tsx | p10 |
| `GET /api/v1/watches` | get_watch | admin/[section]/page.tsx | p31 |
| `PUT /api/v1/watches` | put_watch | admin/[section]/page.tsx | p31 |
| `DELETE /api/v1/watches` | delete_watch | admin/[section]/page.tsx | p31 |
| `GET /api/v1/watches/mine` | my_watches | people/contracts/page.tsx | p31 |
| `GET /api/v1/webhooks` | list_webhooks | admin/[section]/page.tsx | p31 |
| `POST /api/v1/webhooks` | create_webhook | admin/[section]/page.tsx | p31 |
| `GET /api/v1/webhooks/events` | list_events | admin/[section]/page.tsx | p31 |
| `PATCH /api/v1/webhooks/{webhook_id}` | update_webhook | admin/[section]/page.tsx | p31 |
| `DELETE /api/v1/webhooks/{webhook_id}` | delete_webhook | admin/[section]/page.tsx | p31 |
| `GET /api/v1/webhooks/{webhook_id}/deliveries` | list_deliveries | admin/[section]/page.tsx | p31 |
| `POST /api/v1/webhooks/{webhook_id}/test` | Queue a signed webhook | admin/[section]/page.tsx | p31 |
| `GET /api/v1/work/analytics/burndown` | burndown | work/analytics/page.tsx | p17 |
| `GET /api/v1/work/analytics/proposal-quality` | proposal_quality | work/analytics/page.tsx | p17 |
| `GET /api/v1/work/analytics/recurrence` | recurrence | work/analytics/page.tsx | p17 |
| `GET /api/v1/work/analytics/root-causes` | root_causes | work/analytics/page.tsx | p17 |
| `GET /api/v1/work/analytics/run-change` | run_change | work/analytics/page.tsx | p17 |
| `GET /api/v1/work/analytics/throughput` | throughput | work/analytics/page.tsx | p17 |
| `GET /api/v1/work/analytics/time-to-fix` | time_to_fix | work/analytics/page.tsx | p17 |
| `GET /api/v1/work/back-after-clean` | Post-clean monitoring from the issue lifecycle: per ISO week the records that failed again | monitor/controls/page.tsx | p21 |
| `POST /api/v1/work/decide` | Apply decisions to failing records | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/work/exceptions/export` | Every record signed off as not an issue or an accepted risk under the filter of /work/reco | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/work/export` | The filtered work list (one run, or ``scope=current``) as a fix sheet: one row per record  | o/[system]/[module]/clean/page.tsx | p10 |
| `GET /api/v1/work/export/per-object` | One workbook, a sheet per object: the records to fix and what each is worth | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/work/groups` | What fails in the run (or the current state), worst first: one row per check, with its rec | o/[system]/[module]/analysis/page.tsx | p10 |
| `POST /api/v1/work/groups/{check_id}/accept-all` | Every machine-proposed value of one group (still to fix) into the user's draft batch, set- | o/[system]/[module]/clean/page.tsx | p10 |
| `POST /api/v1/work/groups/{check_id}/set-value` | One value for every open record of a group (mass edit), into the user's draft batch, set-b | o/[system]/[module]/extensions/page.tsx | p10 |
| `POST /api/v1/work/import` | Read a filled-in fix sheet (from /work/export) back as decisions: a New value is an edit,  | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/work/records` | Failing records of the run (or the current state), worst first unless ``sort`` says otherw | admin/[section]/page.tsx | p31 |
| `GET /api/v1/work/records/{module}/{record_key:path}` | One record: every check it fails in the run, the field, its current value, the suggested v | o/[system]/[module]/clean/page.tsx | p10 |
| `GET /api/v1/work/records/{module}/{record_key:path}/history` | Every run's values for the record's failing fields, and every decision on it, in order | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/work/search` | A failing record by key or name across every object of the run or the current state (the t | work/findings/page.tsx | p18 |
| `GET /api/v1/work/summary` | Per object of the run (or, ``scope=current``, of the current state, each object from its o | o/[system]/[module]/clean/page.tsx | p10 |
| `GET /api/v1/workflows/definitions` | Every version of every definition, newest first; the active one per object kind is marked | o/[system]/[module]/analysis/page.tsx | p10 |
| `POST /api/v1/workflows/definitions` | Version 1 of a new workflow | requests/workflows/page.tsx | p17 |
| `POST /api/v1/workflows/definitions/validate` | Dry run: the problems of a definition, and for a sample which steps would apply and to who | requests/workflows/page.tsx | p17 |
| `GET /api/v1/workflows/definitions/{definition_id}` | get_definition | requests/workflows/page.tsx | p17 |
| `POST /api/v1/workflows/definitions/{definition_id}/activate` | Make this version the one new approvals of its object kind start on | requests/workflows/page.tsx | p17 |
| `POST /api/v1/workflows/definitions/{definition_id}/versions` | The next version of the workflow the definition belongs to (inactive unless ``activate``) | requests/workflows/page.tsx | p17 |
| `GET /api/v1/workflows/facts` | What a condition may test, its operators and the assignee rules (for the definition editor | requests/workflows/page.tsx | p17 |
| `GET /api/v1/workflows/instances/{instance_id}` | An approval with its steps and its trail | requests/workflows/page.tsx | p17 |
| `GET /api/v1/workflows/tasks` | Approval steps waiting for a decision: those the caller may decide (mine), or every one (a | requests/workflows/page.tsx | p17 |
| `POST /api/v1/workflows/tasks/{task_id}/decide` | Approve or reject a waiting step | requests/workflows/page.tsx | p17 |
| `POST /api/v1/writeback` | Create a pending write-back request | admin/[section]/page.tsx | p31 |
| `GET /api/v1/writeback/approvals` | Live write-back requests still waiting for a second user (newest first) | admin/[section]/page.tsx | p31 |
| `POST /api/v1/writeback/approve/{approval_id}` | Second user approves a pending write-back and it runs | app/(app)/Frame.tsx | p09 |
| `POST /api/v1/writeback/batches/{batch_id}/check` | Check with SAP: per field of the approved batch, whether a BAPI carries it, which, and why | o/[system]/[module]/extensions/page.tsx | p10 |
| `GET /api/v1/writeback/batches/{batch_id}/run` | The latest send of this batch: status, counts, the pause reason | app/(app)/Frame.tsx | p09 |
| `POST /api/v1/writeback/batches/{batch_id}/run/cancel` | Stop the run after the chunk in progress | app/(app)/Frame.tsx | p09 |
| `GET /api/v1/writeback/batches/{batch_id}/run/records` | Records of the latest send, a page at a time, failed and needs_check by default, with SAP' | app/(app)/Frame.tsx | p09 |
| `POST /api/v1/writeback/batches/{batch_id}/run/resume` | Continue a paused run, or take over a run whose worker stopped reporting (stale) | app/(app)/Frame.tsx | p09 |
| `POST /api/v1/writeback/batches/{batch_id}/run/retry-failed` | Send the failed records of the run again (and the needs_check ones only when asked) | app/(app)/Frame.tsx | p09 |
| `POST /api/v1/writeback/batches/{batch_id}/send` | Send an approved batch to SAP | app/(app)/Frame.tsx | p09 |
| `POST /api/v1/writeback/reject/{approval_id}` | Second user declines a pending write-back | load/page.tsx | p20 |
| `GET /api/v1/z-objects/anomalies` | List Z-object anomalies, optionally filtered by run_id and status | insights/money/page.tsx | p22 |
| `POST /api/v1/z-objects/anomalies/{anomaly_id}/feedback` | Update anomaly status to 'confirmed' or 'dismissed' | s/[id]/page.tsx | p26 |
| `POST /api/v1/z-objects/detect/latest` | Rerun Z-object detection on the latest stored data (records are read server side) | s/[id]/page.tsx | p26 |
| `GET /api/v1/z-objects/dormant` | Dormant Z objects — no activity for N months | insights/money/page.tsx | p22 |
| `GET /api/v1/z-objects/drift` | New Z objects appearing since the last analysis run | insights/money/page.tsx | p22 |
| `GET /api/v1/z-objects/ghost` | Ghost Z objects — detected in config but zero or minimal transactions | insights/money/page.tsx | p22 |
| `GET /api/v1/z-objects/mapping` | All Z objects with standard_equivalent mappings | insights/money/page.tsx | p22 |
| `GET /api/v1/z-objects/profile/{z_id}` | Get the latest Z-Profiler output for a Z object | insights/money/page.tsx | p22 |
| `GET /api/v1/z-objects/registry` | List Z-Object Registry entries, optionally filtered by module and/or status | insights/money/page.tsx | p22 |
| `GET /api/v1/z-objects/registry/{z_id}` | Get a single Z-Object Registry entry with full profile and baseline | insights/money/page.tsx | p22 |
| `PUT /api/v1/z-objects/registry/{z_id}` | Update description, owner, standard_equivalent, status, or notes | s/[id]/page.tsx | p26 |
| `GET /api/v1/z-objects/report` | Comprehensive Z-Object governance report | insights/money/page.tsx | p22 |
| `GET /api/v1/z-objects/rules` | List the Z-rule templates and any custom rules | insights/money/page.tsx | p22 |
| `POST /api/v1/z-objects/rules` | Create a custom Z rule | insights/money/page.tsx | p22 |
| `GET /health` | Readiness: 200 with ``status: ok`` only when Postgres and Redis answer; otherwise 503 with | admin/[section]/page.tsx | p31 |
| `GET /health/live` | Liveness: the process answers | internal: liveness probe for the load balancer | n/a |
| `GET /health/llm` | Check LLM connectivity on demand | internal: engine probe for ops tooling | n/a |
| `GET /metrics` | Expose the Prometheus text format for scraping | admin/[section]/page.tsx | p31 |
| `GET /scim/v2/Groups` | list_groups | internal: SCIM provisioning for the identity provider | n/a |
| `POST /scim/v2/Groups` | create_group | internal: SCIM provisioning for the identity provider | n/a |
| `GET /scim/v2/Groups/{group_id}` | get_group | internal: SCIM provisioning for the identity provider | n/a |
| `PUT /scim/v2/Groups/{group_id}` | replace_group | internal: SCIM provisioning for the identity provider | n/a |
| `PATCH /scim/v2/Groups/{group_id}` | patch_group | internal: SCIM provisioning for the identity provider | n/a |
| `DELETE /scim/v2/Groups/{group_id}` | delete_group | internal: SCIM provisioning for the identity provider | n/a |
| `GET /scim/v2/ResourceTypes` | resource_types | internal: SCIM provisioning for the identity provider | n/a |
| `GET /scim/v2/ResourceTypes/{name}` | resource_type | internal: SCIM provisioning for the identity provider | n/a |
| `GET /scim/v2/Schemas` | schemas | internal: SCIM provisioning for the identity provider | n/a |
| `GET /scim/v2/Schemas/{schema_id}` | schema | internal: SCIM provisioning for the identity provider | n/a |
| `GET /scim/v2/ServiceProviderConfig` | service_provider_config | internal: SCIM provisioning for the identity provider | n/a |
| `GET /scim/v2/Users` | list_users | internal: SCIM provisioning for the identity provider | n/a |
| `POST /scim/v2/Users` | create_user | internal: SCIM provisioning for the identity provider | n/a |
| `GET /scim/v2/Users/{user_id}` | get_user | internal: SCIM provisioning for the identity provider | n/a |
| `PUT /scim/v2/Users/{user_id}` | replace_user | internal: SCIM provisioning for the identity provider | n/a |
| `PATCH /scim/v2/Users/{user_id}` | patch_user | internal: SCIM provisioning for the identity provider | n/a |
| `DELETE /scim/v2/Users/{user_id}` | Deactivates: the user can no longer sign in and every session ends; history and audit stay | internal: SCIM provisioning for the identity provider | n/a |

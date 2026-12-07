# Governance and workflow gap audit

Author: NXT Meridian. Date: 2026-12-06. Branch: `feat/governance-workflow`.

This audit compares the change request (CR) workflow and governance features of NXT Meridian with SAP MDG, Syniti, Informatica MDM/Axon and Ataccama ONE. "Competitors" lists the products that ship the capability as standard.

## Capability table

| Capability | Competitors have it | NXT Meridian status | Where |
|---|---|---|---|
| Multi-step CR approval with configurable steps per object | MDG (rule-based workflow, BRFplus), Informatica (BPM workflows), Syniti, Ataccama | Present | `api/services/workflow.py` (definitions per object kind, steps, conditions, quorum); migration `119_workflows.py`; screens `frontend/ui/screens/requests/WorkflowsScreen.tsx`, `WorkflowEditor.tsx` |
| Status per step (pending, approved, rejected, skipped with reason) | MDG, Informatica, Ataccama | Present | `workflow_events` and step status in `api/services/workflow.py`; test `tests/test_workflow_engine_pg.py::test_conditions_decide_which_steps_run_and_each_transition_is_recorded` |
| Four-eyes: the requester never approves their own CR | MDG, Informatica, Syniti, Ataccama | Present, enforced in the engine | `requester_may_approve=False` default (`api/services/workflow.py` line 127, filter at line 335); tests `tests/test_workflow_engine_pg.py::test_requester_is_excluded_unless_the_step_allows_it`, `tests/test_change_requests_pg.py` |
| SoD: one person decides at most one step; approvers need the `approve` permission | MDG (via GRC), Informatica, Ataccama | Present | `distinct_approvers` in `api/services/workflow.py`; `require_permission("approve")` on the decide route (`api/routes/change_requests.py`); tests `test_distinct_approvers_across_steps`, `tests/test_change_requests_pg.py::test_who_may_propose_read_and_decide` |
| Delegation (out of office) | MDG (substitution), Informatica, Syniti | Present | `api/services/delegation.py` (migration 104); screen `frontend/ui/screens/people/People.tsx`; test `test_delegate_of_an_assignee_away_decides_for_them` |
| SLA escalation to the next role | MDG (deadline monitoring), Informatica, Ataccama | Present | `sla_hours` + `escalate` per step, `api/services/escalation.py` on the scheduler, inbox notifications; tests `test_sla_escalation_climbs_the_chain_once_per_level`, `test_without_a_chain_an_overdue_step_is_told_to_its_deciders_once` |
| Audit trail: who, what, when, before and after | MDG (change documents), Informatica, Axon, Ataccama, Syniti | Present (screen deepened in this branch) | `api/routes/audit.py` (`/audit`, `/audit/export`, `/audit/verify` hash chain); screen `frontend/ui/screens/admin/ops/Audit.tsx` |
| Audit trail filters by entity id and date range, export with the same filter | MDG, Ataccama, Axon | Present (added in this branch) | `Audit.tsx`: Entity id, From, To fields; export reuses the filter |
| Audit before/after detail per entry | MDG, Informatica | Present (added in this branch) | `AuditChange` in `Audit.tsx`: select a row to see actor, time, action, entity, before and after JSON |
| Data ownership per object or domain (owner, steward) | Axon, Informatica, Ataccama, MDG (partial) | Present | `data_owners` (migration `074_data_owners.py`), `GET/PUT /owners` in `api/routes/glossary.py`; screens `people/Assignments.tsx`, `mdm/catalogue/GlossaryScreen.tsx`, `rules/RuleTabs.tsx` |
| Owner, steward and approver shown on the object screen itself | Axon, Ataccama | Present (added in this branch) | Ownership card `frontend/ui/screens/object/Ownership.tsx` on the object overview: owner and steward from `GET /owners?kind=object`, approver from the first step of the active fix-batch workflow (data owner, field stewards, named users, manager or the four-eyes role); empty slots say who can assign, and a user with `assign` picks a person (`PUT /owners`); test `frontend/ui/screens/object/Ownership.test.tsx` |
| Approver resolved from ownership (data owner, field steward, manager) | Informatica, Ataccama | Present | Assignee rules in `api/services/workflow.py`; test `test_assignee_rules_data_owner_field_steward_and_manager` |
| Policy enforcement: a policy rule blocks a CR at submit, with the reason | MDG (BRFplus validation), Informatica (validation rules), Ataccama (DQ firewall) | Present (added in this branch) | Migration `192_policy_submit_gates.py`; `api/services/policy_packs.py` (`blocking`, `submit_blocks`); 422 with `policy_blocks` from `start_approval` in `api/routes/change_requests.py`; `PUT/DELETE /policy-packs/{pack}/classes/{class}/gate` in `api/routes/policy_packs.py`; screens: gate per class in `rules/RulesViews.tsx` (PacksView), "Blocked by policy" card in `requests/RequestScreen.tsx` |
| Policy gates also apply to fix batches | MDG, Ataccama | Present (added in this branch) | `policy_gate` in `api/routes/remediation.py` runs the batch's proposed values through the rules (`rule_failures` in `api/services/remediation.py`) and `submit_blocks` before approve; same 422 shape with `policy_blocks`, the batch stays a draft, `policy_blocked` audit entry; "Blocked by policy" card on the batch in `work/Approvals.tsx`; tests `tests/test_policy_gate_batch_pg.py`, `frontend/ui/screens/work/audit.test.tsx` |
| Policy gate changes audited | MDG, Ataccama | Present (added in this branch) | `policy_gate_set`, `policy_gate_cleared` audit entries; test `tests/test_policy_submit_gate_pg.py` |
| DQ firewall on inbound loads | Ataccama, Syniti | Present | `api/routes/dq_firewall.py` (does not apply submit gates; it has its own thresholds) |

## Built in this branch

1. **Policy submit gates (item 6).** An admin with `manage_rules` sets a class of an applied policy pack to block at a minimum severity. At submit, a CR whose proposal touches a field of that class and fails one of its rules at or above that severity is refused with HTTP 422. The response names the class, its authority and each failing rule. The CR stays a draft. Removing the gate lets it through. The gate only counts while the pack is applied.
2. **Audit trail screen (item 4).** New filters for entity id and date range, the export follows the filter, and selecting a row opens a before and after panel.
3. **Policy gates for fix batches.** Approving a fix batch runs its proposed values through the rules of the changed fields. When a gated class fails at or above its severity, approve is refused with the same 422 and `policy_blocks` as a change request. The batch stays a draft, a `policy_blocked` audit entry is written, and the batch screen shows the "Blocked by policy" card.
4. **Ownership on the object screen (item 5).** The object overview has an Ownership card with owner, steward and approver, each with a name and role. The approver comes from the first step of the active fix-batch workflow. Empty slots say who can assign them, and a user with the `assign` permission can pick a person there.
5. Items 1 to 3 (multi-step approval, four-eyes and SoD, delegation and SLA escalation) were already built and tested. This audit records the evidence above. No change was needed.

## Tests

- `tests/test_policy_submit_gate_pg.py`: pure matcher test and an API test (403 without permission, 404 unknown class, pack not applied does not block, applied pack blocks with the reason, draft kept, clear unblocks, audit entries).
- Regression: `tests/test_change_requests_pg.py`, `tests/test_m2_policy_packs_pg.py`, `tests/test_workflow_engine_pg.py`.
- `tests/test_policy_gate_batch_pg.py`: a bad proposed value is refused with 422 and the failing rule, the batch stays a draft and the audit entry exists; a good value passes; clearing the gate lets the bad batch through.
- Vitest: `frontend/ui/screens/governance.test.tsx` (gate select per class, disabled when the pack is not applied, blocked card, audit change detail), `frontend/ui/screens/work/audit.test.tsx` (blocked card on a fix batch), `frontend/ui/screens/object/Ownership.test.tsx` (owner, steward and approver together; empty slots; assign keeps the other slot).

## Not done

None. Both items left open in the first pass (ownership on the object screen, policy gates for fix batches) are built and tested above. The DQ firewall keeps its own thresholds by design.

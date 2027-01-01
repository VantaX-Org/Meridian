/**
 * Fixture answers for the instance move (`?fixture=1`), in the shapes of api/routes/instance_move.py:
 *   GET /migration/move/plans, GET /migration/move/plans/{plan_id}, GET /migration/move/plans/{plan_id}/live-approval,
 *   GET /migration/move/plans/{plan_id}/templates, GET /migration/move/reconciliations/{recon_id}
 * Every other path answers NONE_MOVE and falls through.
 */
import type { MovePlan, Reconciliation, TemplateCheck, TemplateUpload } from "../../next/move";

export const NONE_MOVE = Symbol("no-move-fixture");

const PLAN: MovePlan = {
  id: "mp-1",
  source: "sys-sf-old",
  target: "sys-sf-new",
  modules: ["employee_central"],
  mode: "cleansed",
  status: "ready",
  unplaced: [],
  mapping: { templates: { inserted: 2, filled: 5, replaced: 0, kept: 1, conflicts_total: 1, conflicts: [
    { entity: "EmpJob", key: "seqNumber=1|startDate=2021-07-01|userId=u1", property: "company", policy: "fill_blanks", kept: "source", upload: "tu-1" },
  ] } },
  waves: [
    { wave: 0, label: "Picklists, MDF config and Foundation", steps: [
      { module: "employee_central", entity: "FOCOMPANY", method: "upsert", rows: 4, history_rows: 9, purge_type: null, depends_on: [] },
      { module: "employee_central", entity: "FODEPARTMENT", method: "upsert", rows: 38, history_rows: 71, purge_type: null, depends_on: ["FOCOMPANY"] },
    ] },
    { wave: 2, label: "User", steps: [{ module: "employee_central", entity: "USERACCOUNT", method: "upsert", rows: 412, history_rows: 0, purge_type: null, depends_on: [] }] },
    { wave: 4, label: "Employment", steps: [{ module: "employee_central", entity: "EMPEMPLOYMENT", method: "upsert", rows: 412, history_rows: 57, purge_type: "incremental", depends_on: ["USERACCOUNT"] }] },
  ],
};

const RECON: Reconciliation & { plan_id: string } = {
  id: "mr-1",
  plan_id: PLAN.id,
  status: "completed",
  entities: [{ entity: "FOCOMPANY", source_rows: 13, target_rows: 13, missing_in_target: [], extra_in_target: [], field_diffs: {}, sample: [] }],
  dqs: { source: 81.4, projected_target: 88.2, actual_target: 87.9, reasons: [] },
  reason: null,
};

/** Prepared by someone else and waiting, so the demo shows Approve and Reject. */
const APPROVAL = {
  plan_id: PLAN.id, preflight_hash: "fixture-hash", decision: null, decided_by: null, decided_by_label: null, decided_at: null,
  comment: null, prepared_by: "fixture-preparer", prepared_by_label: "Priya Nair",
};

const UPLOADS: TemplateUpload[] = [{
  id: "tu-1", file_name: "collection_employee_central.xlsx", sha256: "f".repeat(64), uploaded_by: "fixture-preparer",
  uploaded_at: "2027-01-01T09:00:00+00:00", report: { verdict: "warn", rows: 3, refused_total: 0, warnings_total: 1, files: 0 },
}];

export function moveRead(path: string): unknown {
  if (path === "/migration/move/plans") return [structuredClone(PLAN)];
  if (path === `/migration/move/plans/${PLAN.id}`) return structuredClone(PLAN);
  if (path === `/migration/move/plans/${PLAN.id}/live-approval`) return structuredClone(APPROVAL);
  if (path === `/migration/move/plans/${PLAN.id}/templates`) return structuredClone(UPLOADS);
  if (path === `/migration/move/reconciliations/${RECON.id}`) return structuredClone(RECON);
  return NONE_MOVE;
}

/** The answer of POST /migration/move/plans/{plan_id}/templates in fixture mode: one refused cell, one to fill. */
const TEMPLATE_CHECK: TemplateCheck = {
  verdict: "fail", rows: 3, files: 1, refused_total: 1, warnings_total: 1, notes: [], skipped: {},
  refused: [{ sheet: "EmpJob", row: 4, field: "emplStatus", reason: "SFT-PICK-EmpJob-emplStatus: not an active value of employee-status" }],
  warnings: [{ sheet: "EmpJob", row: 3, field: "standardHours", reason: "to fill: SFT-REQ-EmpJob-standardHours: required by the destination and blank" }],
};
export const fixtureTemplateCheck = (): TemplateCheck => structuredClone(TEMPLATE_CHECK);

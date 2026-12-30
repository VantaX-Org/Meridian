/**
 * SuccessFactors configuration no OData set serves (Recruit-to-Hire mapping, business rules, their Business
 * Configuration triggers, Position to Requisition mapping): GET /upload/sf-config/kinds lists each export and its
 * columns, POST /upload/sf-config checks every file against its columns and analyses them as one run.
 */
import apiClient from "@/lib/api/client";
import { fixtureActive } from "./fixture";

export interface SfConfigKind {
  kind: string;
  table: string;
  module: string;
  label: string;
  columns: string[];
}

/** One file whose columns do not match its kind (422 detail.files). */
export interface SfConfigProblem {
  kind: string;
  file: string;
  missing?: string[];
  unknown?: string[];
  empty?: boolean;
}

const FIXTURE: SfConfigKind[] = [
  { kind: "r2h_mapping", table: "R2H_MAPPING", module: "recruiting_onboarding", label: "Recruit-to-Hire or Onboarding data mapping", columns: ["TARGET_ELEMENT", "TARGET_FIELD", "SOURCE_OBJECT", "SOURCE_FIELD"] },
  { kind: "rules", table: "SF_RULE", module: "employee_central", label: "Business rules", columns: ["RULE_ID", "BASE_OBJECT", "SCENARIO", "BODY"] },
  { kind: "rule_conditions", table: "SF_RULE_CONDITION", module: "employee_central", label: "Business rule If lines", columns: ["RULE_ID", "LINE", "LEFT_OPERAND", "OPERATOR", "RIGHT_OPERAND"] },
  { kind: "event_triggers", table: "SF_EVENT_TRIGGER", module: "employee_central", label: "Business Configuration rule triggers", columns: ["HRIS_ELEMENT", "SEQ", "BASE_OBJECT", "EVENT_TYPE", "RULE_ID"] },
  { kind: "position_requisition_mapping", table: "POS_REQ_MAPPING", module: "recruiting_onboarding", label: "Position to Requisition mapping", columns: ["POSITION_FIELD", "REQUISITION_FIELD"] },
];

export async function getSfConfigKinds(): Promise<SfConfigKind[]> {
  if (fixtureActive()) return FIXTURE;
  return (await apiClient.get<SfConfigKind[]>("/api/v1/upload/sf-config/kinds")).data;
}

export async function uploadSfConfig(systemId: string, files: Record<string, File>): Promise<{ version_id: string; job_id: string; status: string }> {
  if (fixtureActive()) return { version_id: "v-sf-config", job_id: "j-sf-config", status: "queued" };
  const form = new FormData();
  for (const [kind, file] of Object.entries(files)) {
    form.append("files", file);
    form.append("kinds", kind);
  }
  form.append("system_id", systemId);
  return (await apiClient.post("/api/v1/upload/sf-config", form, { headers: { "Content-Type": "multipart/form-data" }, timeout: 300_000 })).data;
}

/** The files a refused upload named, with what is wrong with each; empty for any other error. */
export function layoutProblems(err: unknown): SfConfigProblem[] {
  const files = (err as { response?: { data?: { detail?: { files?: unknown } } } } | null)?.response?.data?.detail?.files;
  return Array.isArray(files) ? (files as SfConfigProblem[]) : [];
}

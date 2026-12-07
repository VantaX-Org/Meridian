/**
 * Fixture answers for the rules and setup screens of Direction D: the rule coverage matrix, hit-rate history, rule
 * names, dictionary lookups, the role matrix, the landscape configuration status and the owner digest send. Shapes as
 * api/routes/rule_depth.py, rules.py, auth.py, connectivity config-load and owner_digests.py answer them.
 */
import { LIBRARY } from "./library";
import runsJson from "./runs.json";
import { DIMENSIONS } from "../types";
import { describeField } from "@/lib/v2/sap-fields";

export const NONE_SETUP_D = Symbol("none-setup-d");
type Params = Record<string, unknown>;

const THIN = 5; // api/services/rule_coverage.py: a module x dimension cell with 1..4 rules
const RUNS = (runsJson as { versions: { id: string; run_at: string }[] }).versions;

function coverage(): unknown {
  const by = new Map<string, typeof LIBRARY>();
  for (const r of LIBRARY) by.set(r.module, [...(by.get(r.module) ?? []), r]);
  const objects = [...by.entries()]
    .map(([module, rules]) => ({
      module,
      by_dimension: Object.fromEntries(DIMENSIONS.map((d) => [d.key, rules.filter((r) => r.dimension === d.key).length])),
      total: rules.length,
      never_run: rules.filter((r) => r.total === 0).length,
    }))
    .sort((a, b) => b.total - a.total || a.module.localeCompare(b.module));
  const classes = new Map<string, number>();
  for (const r of LIBRARY) classes.set(r.check_class, (classes.get(r.check_class) ?? 0) + 1);
  return {
    objects,
    dimensions: DIMENSIONS.map((d) => d.key),
    check_classes: [...classes.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).map(([check_class, count]) => ({ check_class, count })),
    totals: {
      shipped: LIBRARY.length, rules: LIBRARY.length, enabled: LIBRARY.length, customer: 0, objects: objects.length,
      thin_cells: objects.reduce((n, o) => n + Object.values(o.by_dimension).filter((c) => c > 0 && c < THIN).length, 0),
      never_run: objects.reduce((n, o) => n + o.never_run, 0),
    },
  };
}

/** The pass rate of each failing rule of the module over the last runs, newest first; older runs failed a little more. */
function history(versionId: string, module: string, limit: number): unknown {
  const start = Math.max(0, RUNS.findIndex((r) => r.id === versionId));
  const runs = RUNS.slice(start, start + limit);
  const rules = LIBRARY.filter((r) => r.module === module && r.failing > 0 && r.total > 0).slice(0, 12);
  return {
    version_id: versionId,
    module,
    history: Object.fromEntries(rules.map((r) => [r.check_id, runs.map((run, i) => {
      const affected = Math.min(r.total, Math.round(r.failing * (1 + i * 0.12)));
      const pass = Math.round((1 - affected / r.total) * 10000) / 10000;
      return { version_id: run.id, run_at: run.run_at, severity: r.severity, affected_count: affected, total_count: r.total, pass_rate: pass, suppressed: false, hit_rate: Math.round((1 - pass) * 10000) / 10000 };
    })])),
  };
}

const name = (n: string) => (n.includes(":") ? n.split(":").slice(1).join(":").trim() : n);

function ddic(fields: string): unknown {
  return {
    fields: fields.split(",").map((s) => s.trim()).filter(Boolean).slice(0, 100).map((f) => {
      const [table, field = ""] = f.toUpperCase().split(".");
      const text = describeField(`${table}.${field}`);
      return {
        table, field, description: text, data_element: text ? field : null, domain: null, type: text ? "CHAR" : null, length: null,
        check_table: null, check_field: null, check_table_description: null, fixed_values: [], missing: !text,
      };
    }),
  };
}

const ALL = ["ai_feedback", "analyse", "apply", "approve", "assign", "export", "export_process", "handoff_rule", "manage_digests", "manage_field_mappings", "manage_llm", "manage_rules", "manage_settings", "manage_system", "manage_systems", "manage_triage", "manage_users", "manage_workflows", "mdm.read", "mdm.write", "propose", "review_ai_rules", "run_process_discovery", "trigger_ai", "trigger_sync", "upload", "view", "view_ai_confidence", "view_audit"];
const STEWARD = ["ai_feedback", "analyse", "apply", "approve", "assign", "export", "handoff_rule", "manage_rules", "mdm.read", "mdm.write", "propose", "review_ai_rules", "trigger_ai", "trigger_sync", "upload", "view", "view_ai_confidence"];
/** api/auth/rbac.py ROLE_PERMISSIONS as GET /auth/roles answers it. */
const ROLES: Record<string, string[]> = {
  admin: ALL,
  platform_admin: ALL,
  manager: ["ai_feedback", "analyse", "apply", "approve", "assign", "export", "export_process", "handoff_rule", "manage_systems", "mdm.read", "mdm.write", "propose", "trigger_ai", "trigger_sync", "upload", "view", "view_ai_confidence", "view_audit"],
  steward: STEWARD,
  analyst: ["analyse", "export", "mdm.read", "trigger_ai", "trigger_sync", "upload", "view", "view_ai_confidence"],
  approver: ["approve", "export", "mdm.read", "view", "view_ai_confidence"],
  auditor: ["export", "mdm.read", "view", "view_ai_confidence", "view_audit"],
  ai_reviewer: ["ai_feedback", "mdm.read", "review_ai_rules", "view", "view_ai_confidence"],
  viewer: ["mdm.read", "view", "view_ai_confidence"],
  programme_lead: ["ai_feedback", "analyse", "apply", "approve", "assign", "export", "export_process", "handoff_rule", "manage_digests", "manage_rules", "manage_systems", "manage_triage", "mdm.read", "mdm.write", "propose", "run_process_discovery", "trigger_ai", "trigger_sync", "upload", "view", "view_ai_confidence", "view_audit"],
  data_steward: [...STEWARD, "manage_triage", "run_process_discovery"].sort(),
  data_owner: ["ai_feedback", "approve", "export", "mdm.read", "view", "view_ai_confidence"],
  sap_basis: ["analyse", "export", "manage_field_mappings", "manage_systems", "mdm.read", "run_process_discovery", "trigger_ai", "trigger_sync", "upload", "view", "view_ai_confidence"],
  process_analyst: ["export_process", "handoff_rule", "mdm.read", "run_process_discovery", "view", "view_ai_confidence"],
  data_enhancer: ["ai_feedback", "analyse", "export", "mdm.read", "propose", "upload", "view", "view_ai_confidence"],
  data_capturer: ["mdm.read", "mdm.write", "upload", "view", "view_ai_confidence"],
};

const SYSTEMS = [
  { system_id: "sys-ecc-prd", name: "Demo ECC production", system_type: "sap_ecc", status: "loaded", load_id: "cl-0001", job_id: "job-cl-0001", loaded_at: "2026-07-30T22:10:00Z", areas_loaded: 14, areas_total: 14, current_area: null, error: null },
  { system_id: "sys-ecc-qas", name: "Demo ECC quality", system_type: "sap_ecc", status: "with_gaps", load_id: "cl-0002", job_id: "job-cl-0002", loaded_at: "2026-07-29T21:40:00Z", areas_loaded: 11, areas_total: 14, current_area: null, error: "3 areas could not be read: the user lacks S_TABU_DIS for T001W, T024E and TVKO." },
  { system_id: "sys-s4-sbx", name: "Demo S/4HANA sandbox", system_type: "sap_s4hana", status: "loading", load_id: "cl-0003", job_id: "job-cl-0003", loaded_at: null, areas_loaded: 6, areas_total: 14, current_area: "Sales organisation", error: null },
  { system_id: "sys-sf", name: "Demo SuccessFactors", system_type: "successfactors", status: "not_available", load_id: null, job_id: null, loaded_at: null, areas_loaded: 0, areas_total: 0, current_area: null, error: null },
];

function configLoad(): unknown {
  const counts: Record<string, number> = {};
  for (const s of SYSTEMS) counts[s.status] = (counts[s.status] ?? 0) + 1;
  const readable = SYSTEMS.filter((s) => s.status !== "not_available");
  return { systems: SYSTEMS, counts, loaded: readable.filter((s) => s.status === "loaded").length, total: readable.length };
}

export function setupDRead(path: string, params: Params): unknown {
  if (path === "/rules/coverage") return coverage();
  if (path === "/rules/history") return history(String(params.version_id ?? RUNS[0].id), String(params.module ?? ""), Number(params.limit_runs ?? 8));
  if (path === "/rules/names") {
    const ids = String(params.check_ids ?? "").split(",").map((s) => s.trim()).filter(Boolean);
    const names: Record<string, string> = {};
    for (const r of LIBRARY.filter((x) => ids.includes(x.check_id))) names[r.check_id] ??= name(r.name);
    return { names, generated: {} };
  }
  if (path === "/ddic/fields") return ddic(String(params.fields ?? ""));
  if (path === "/auth/roles") return ROLES;
  if (path === "/connectivity/config-load") return configLoad();
  return NONE_SETUP_D;
}

/** Owners with open items in the fixture, as owner_digests.py counts them. */
export const DIGEST_OWNERS = ["Demo Steward", "Demo Approver"];

export function setupDWrite(method: string, path: string, body: unknown): unknown {
  if (method === "POST" && path === "/owners/digests/send") {
    const owner = (body as { owner?: string } | null)?.owner?.trim() || null;
    if (owner && !DIGEST_OWNERS.includes(owner)) throw new Error("No open items are assigned to that owner");
    return { sent: owner ? 1 : DIGEST_OWNERS.length, owner };
  }
  return NONE_SETUP_D;
}

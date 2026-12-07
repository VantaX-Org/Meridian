/** Steward queue fixture, shaped like api/routes/cleansing_mode.py. Allocating moves items to the chosen person; undo takes back a batch's auto acceptances. */
import type { AutoBatch, GapObject, HeldReason, QueueItem, TeamMember } from "../steward-queue";

export const NONE_STEWARDQ = Symbol("not a steward queue path");

const ME = "u-me";
const MEMBERS: TeamMember[] = [
  { id: ME, name: "Thandi Mokoena", email: "thandi@example.test", manager_id: null, is_active: true, open_fixes: 0 },
  { id: "u-2", name: "Pieter Naidoo", email: "pieter@example.test", manager_id: ME, is_active: true, open_fixes: 0 },
  { id: "u-3", name: "Aisha Dlamini", email: "aisha@example.test", manager_id: ME, is_active: true, open_fixes: 0 },
];
const seed = (): QueueItem[] =>
  Array.from({ length: 9 }, (_, i) => ({
    id: `qi-${i + 1}`,
    batch_id: i < 6 ? "b-1" : null,
    batch_name: i < 6 ? "Weekly base unit sweep" : null,
    module: i % 3 === 0 ? "business_partner" : "material_master",
    check_id: i % 2 ? "MM-BUOM-001" : "BP-ADDR-004",
    record_key: `${100200 + i}`,
    field: i % 2 ? "MARA-MEINS" : "ADRC-REGION",
    current_value: i % 2 ? "PCE" : "",
    proposed_value: i % 2 ? "EA" : "GP",
    proposal_source: "rule",
    confidence: 0.8 + (i % 3) / 20,
    basis: i % 2 ? "Seen on 41 of 43 sibling materials" : "Postal code maps to one region",
    assigned_to: i < 5 ? ME : i < 8 ? "u-2" : null,
    assignee_email: null,
    assigned_at: new Date(Date.now() - (i + 1) * 86_400_000).toISOString(),
    assigned_by: null,
    mode: i % 3 === 0 ? "auto" : "manual",
    held_reason: (i % 3 === 0 ? "low_confidence" : "manual_mode") as HeldReason,
  }));
let items = seed();
let undone = new Set<string>();
export const resetStewardQueueFixture = () => { items = seed(); undone = new Set(); };

/** b-1 auto-accepted 14 fixes and held the 6 queued ones; undo puts the 14 back with the held. */
const batches = (): AutoBatch[] => [{
  id: "b-1", name: "Weekly base unit sweep", status: "draft", created_at: new Date(Date.now() - 2 * 86_400_000).toISOString(), version_id: null,
  modules: ["business_partner", "material_master"], items: 20, auto_accepted: undone.has("b-1") ? 0 : 14, held: undone.has("b-1") ? 20 : 6,
  unrouted: undone.has("b-1") ? 14 : 0,
}];

const team = () => MEMBERS.map((m) => ({ ...m, open_fixes: items.filter((i) => i.assigned_to === m.id).length }));

export function stewardQueueRead(path: string, params: Record<string, unknown> = {}): unknown {
  if (path === "/cleansing/queue") return { scope: params.scope ?? "mine", items: params.scope === "team" ? items : items.filter((i) => i.assigned_to === ME) };
  if (path === "/cleansing/auto-batches") return { batches: batches().filter((b) => !params.module || b.modules.includes(String(params.module))) };
  if (path === "/cleansing/team") return { members: team() };
  if (path === "/cleansing/gaps") {
    const objects: GapObject[] = [
      { module: "material_master", mode: "manual", has_steward: true, unrouted: items.filter((i) => i.module === "material_master" && !i.assigned_to).length },
      { module: "business_partner", mode: "auto", has_steward: false, unrouted: items.filter((i) => i.module === "business_partner" && !i.assigned_to).length },
      { module: "sd_customer_master", mode: "manual", has_steward: false, unrouted: 0 },
    ];
    return { objects };
  }
  return NONE_STEWARDQ;
}

export function stewardQueueWrite(method: string, path: string, body: Record<string, unknown>): unknown {
  if (method !== "POST") return NONE_STEWARDQ;
  if (path === "/cleansing/allocate") {
    const ids = new Set((body.item_ids as string[]) ?? []);
    let n = 0;
    items = items.map((i) => (ids.has(i.id) ? (n++, { ...i, assigned_to: String(body.to_user) }) : i));
    return { allocated: n, skipped: ids.size - n, to_user: body.to_user };
  }
  const m = /^\/cleansing\/batches\/([^/]+)\/undo-auto$/.exec(path);
  if (m) {
    const id = decodeURIComponent(m[1]);
    const n = undone.has(id) ? 0 : (batches().find((b) => b.id === id)?.auto_accepted ?? 0);
    undone.add(id);
    return { id, undone: n };
  }
  return NONE_STEWARDQ;
}

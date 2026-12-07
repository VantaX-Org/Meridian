import { describe, expect, it } from "vitest";
import type { LoadObject } from "@/lib/api/v2/load-plan";
import { loadLanes } from "./lanes";

const obj = (module: string, step: number, status: LoadObject["status"], extra: Partial<LoadObject> = {}): LoadObject => ({
  module, label: "", anchor: "KNA1", anchor_text: "General data in customer master", step, group: [module], status, blocking: 0, blocked_by: [], prerequisites: [], ...extra,
});

describe("loadLanes", () => {
  it("puts blocked first, then not checked, then ready, keeping load order inside each lane", () => {
    const lanes = loadLanes([obj("b", 3, "no_go"), obj("a", 1, "go"), obj("c", 2, "no_go"), obj("d", 4, "not_run")], (p) => p);
    expect(lanes.map((l) => l.id)).toEqual(["no_go", "not_run", "go"]);
    expect(lanes[0].cards.map((c) => c.id)).toEqual(["c", "b"]);
    expect(lanes[2].cards.map((c) => c.id)).toEqual(["a"]);
  });
  it("says what a card waits for by name and links its run", () => {
    const lanes = loadLanes([
      obj("sd_customer_master", 1, "go", { label: "Customer" }),
      obj("sd_sales_orders", 2, "no_go", { label: "Sales orders", blocking: 4, blocked_by: ["sd_customer_master"], run_id: "r1", prerequisites: [{ table: "TVAK", text: "Sales document types", kind: "configuration", fields: ["AUART"] }] }),
    ], (p) => `/x${p}`);
    const card = lanes[0].cards[0];
    expect(card.code).toEqual({ code: "KNA1", description: "General data in customer master" });
    expect(card.facts).toEqual(["Blocking findings: 4", "Waits for: Customer", "Configuration tables: 1"]);
    expect(card.action).toEqual({ label: "Open the run", href: "/x/load/runs/r1" });
    expect(lanes[2].cards[0].action).toBeUndefined();
  });
});

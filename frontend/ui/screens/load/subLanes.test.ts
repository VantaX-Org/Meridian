import { describe, expect, it, vi } from "vitest";
import type { ComparePair } from "@/lib/api/v2/compare";
import type { FieldMapping, MigrationRun, TargetTemplate } from "@/lib/api/v2/migration";
import type { MigrationWave } from "@/lib/api/v2/reports";
import { fieldMapLanes, pairLanes, runsLanes, templateLanes, wavesLanes } from "./subLanes";

const ids = (lanes: { id: string; cards: { id: string }[] }[]) => lanes.map((l) => [l.id, l.cards.map((c) => c.id)]);
const href = (p: string) => p;

describe("load subLanes", () => {
  it("wavesLanes: verdict lanes, object code described, wave link", () => {
    const w = (id: string, v: string | null, s: number | null) =>
      ({ id, name: id, stage: "build", target_date: null, last_verdict: v, last_score: s, trend: [], signed_off_at: null, modules: ["material_master"] }) as unknown as MigrationWave;
    const lanes = wavesLanes([w("a", "no_go", 60), w("b", "conditional", 75), w("c", "go", 90), w("d", null, null)], href);
    expect(ids(lanes)).toEqual([["nogo", ["a"]], ["risk", ["b"]], ["go", ["c"]], ["none", ["d"]]]);
    expect(lanes[0].cards[0].code).toEqual({ code: "material_master", description: "Material master" });
    expect(lanes[0].cards[0].value?.band).toBe("critical");
    expect(lanes[2].cards[0].value?.band).toBe("target");
    expect(lanes[0].cards[0].href).toBe("/load/waves/a");
  });

  it("runsLanes: readiness lanes, title from caller, run link", () => {
    const r = (id: string, v: string | null) =>
      ({ id, mode: "s4_dry_run", modules: ["fi_gl"], readiness_verdict: v, readiness_score: 80, records_blocked: 5, created_at: "2026-12-01T00:00:00Z" }) as unknown as MigrationRun;
    const lanes = runsLanes([r("1", "no-go"), r("2", "go"), r("3", null)], href, (x) => `run ${x.id}`);
    expect(ids(lanes)).toEqual([["nogo", ["1"]], ["risk", []], ["go", ["2"]], ["none", ["3"]]]);
    expect(lanes[0].cards[0].title).toBe("run 1");
    expect(lanes[0].cards[0].href).toBe("/load/runs/1");
  });

  it("templateLanes: coverage lanes, picking a card calls back", () => {
    const tp = (id: string, matched: number | null) =>
      ({ id, name: id, version: 1, filename: `${id}.xlsx`, coverage: matched === null ? null : { columns: 10, matched, sheets: [] }, column_map: {}, last_fill_at: null }) as unknown as TargetTemplate;
    const pick = vi.fn();
    const lanes = templateLanes([tp("a", 7), tp("b", 10), tp("c", null)], pick, "b");
    expect(ids(lanes)).toEqual([["open", ["a"]], ["full", ["b"]], ["none", ["c"]]]);
    expect(lanes[1].cards[0].selected).toBe(true);
    lanes[0].cards[0].onSelect?.();
    expect(pick).toHaveBeenCalledWith(expect.objectContaining({ id: "a" }));
  });

  it("fieldMapLanes: waiting, not migrated, confirmed; source field described", () => {
    const m = (id: string, dest: string | null, ok: boolean) =>
      ({ id, source_field: "MARA.MTART", dest_table: dest ? "MARA" : null, dest_field: dest, is_confirmed: ok, source_def: { description: "Material type" }, target_def: null, transform_note: null }) as unknown as FieldMapping;
    const lanes = fieldMapLanes([m("1", "MTART", false), m("2", null, false), m("3", "MTART", true)]);
    expect(ids(lanes)).toEqual([["open", ["1"]], ["skip", ["2"]], ["done", ["3"]]]);
    expect(lanes[0].cards[0].code).toEqual({ code: "MARA.MTART", description: "Material type" });
    expect(lanes[0].cards[0].title).toBe("MARA.MTART");
  });

  it("pairLanes: widest gap first below the projection", () => {
    const p = (id: string, projected: number | null, actual: number | null) =>
      ({ id, module: "sd_customer_master", source: { name: "ECC" }, target: { name: "S4" }, last: projected === null ? null : { at: "2026-12-01T00:00:00Z", scores: { source: 70, projected, actual } } }) as unknown as ComparePair;
    const lanes = pairLanes([p("a", 90, 88), p("b", 90, 70), p("c", 80, 85), p("d", null, null)], href);
    expect(ids(lanes)).toEqual([["below", ["b", "a"]], ["on", ["c"]], ["none", ["d"]]]);
    expect(lanes[0].cards[0].href).toBe("/load/compare/b");
  });
});

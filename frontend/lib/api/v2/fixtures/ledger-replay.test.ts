import { beforeEach, describe, expect, it } from "vitest";
import { fixtureResponse, fixtureWrite, resetWorkFixture } from "./index";
import type { CarryForward, LedgerRow, ReviewList, ReviewSummary, ResolveResult } from "../ledger";
import type { Replay, SnapshotManifest, SourceGuardRun } from "../replay";

const V = "b0600000-0000-4000-8000-000000000006";
beforeEach(() => resetWorkFixture());

describe("ledger and decision review fixtures", () => {
  it("answer the trail, the carry-forward (404 for an old run) and the summary", () => {
    const trail = fixtureResponse<{ items: LedgerRow[] }>("/ledger/records/material_master/MATNR%3D100200", {});
    expect(trail.items.map((r) => r.decision)).toContain("fix_value");
    expect(trail.items.some((r) => !r.anchored)).toBe(true);
    expect(fixtureResponse<{ items: LedgerRow[] }>("/ledger/records/material_master/MATNR%3D1", {}).items).toEqual([]);
    expect(fixtureResponse<CarryForward>(`/ledger/carry-forward/${V}`, {}).mode).toBe("shadow");
    expect(() => fixtureResponse(`/ledger/carry-forward/b0100000-0000-4000-8000-000000000001`, {})).toThrow();
    expect(fixtureResponse<ReviewSummary>("/decision-reviews/summary", {}).open).toEqual({ input_changed: 2, source_edit: 2 });
  });

  it("resolving a review removes it from the open list, and a value change cannot be dismissed", () => {
    const open = () => fixtureResponse<ReviewList>("/decision-reviews", { status: "open" });
    expect(open().total).toBe(4);
    expect(open().items.filter((r) => r.kind === "source_edit").every((r) => r.changed_by === null || r.changed_tcode !== null)).toBe(true);
    const r = fixtureWrite<ResolveResult>("POST", "/decision-reviews/resolve", { ids: ["rv-1", "rv-3"], action: "dismiss", note: "" }, {});
    expect(r.updated).toBe(1);
    expect(r.skipped).toEqual([{ id: "rv-1", reason: "not_open" }]);
    expect(open().total).toBe(3);
  });
});

describe("replay fixtures", () => {
  it("answer the manifest, the replays, a diff and the source guard; a started replay is listed", () => {
    expect(fixtureResponse<SnapshotManifest>(`/snapshots/${V}/manifest`, {}).manifest_sha256).toHaveLength(64);
    expect(() => fixtureResponse(`/snapshots/b0100000-0000-4000-8000-000000000001/manifest`, {})).toThrow();
    const list = () => fixtureResponse<{ items: Replay[] }>("/replays", { version_id: V }).items;
    expect(list().map((r) => r.matches_original)).toEqual([false, true]);
    const started = fixtureWrite<{ id: string }>("POST", "/replays", { version_id: V, rules: "as_run", ledger_seq: null, modules: null }, {});
    expect(list()[0].id).toBe(started.id);
    expect(fixtureResponse<{ items: unknown[] }>("/replays/rp-1/diff", { kind: "records", change: "new" }).items).toHaveLength(1);
    expect(fixtureResponse<{ items: SourceGuardRun[] }>("/source-guard/runs", {}).items[0].tables_not_compared).toEqual(["EKPO"]);
  });
});

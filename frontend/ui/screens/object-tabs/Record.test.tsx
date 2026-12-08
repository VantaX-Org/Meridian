import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { stubLayout } from "@/ui/testing/layout-stub";
import { MODULE, fakeRun, q, renderTab } from "./testkit";
import { Record, cameBack, groupByTable } from "./Record";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const s = vi.hoisted(() => ({ rec: {} as Record<string, unknown>, hist: {} as Record<string, unknown> }));
vi.mock("@/lib/v2/work-queries", async (orig) => ({ ...(await orig<object>()), useWorkRecord: () => s.rec, useRecordLinks: () => ({ data: undefined }) }));
vi.mock("@/lib/v2/step10-queries", async (orig) => ({ ...(await orig<object>()), useRecordHistory: () => s.hist }));
vi.mock("@/lib/v2/sys-queries", async (orig) => ({ ...(await orig<object>()), useRuleList: () => ({ data: { rules: [] } }), useRuleText: () => (id: string) => id }));
vi.mock("@/lib/api/v2/object-records", () => ({
  getRecordSheet: () => Promise.resolve({ mara: {}, labels: {}, description: null }),
  getRecordFindings: () => Promise.resolve({ failing: [{ check_id: "MAT_009", severity: "high", field: "MATKL", message: "Group missing from fallback" }] }),
}));
vi.mock("./hooks", async (orig) => ({ ...(await orig<object>()), useAsOf: () => ({ data: undefined }), useBackAfterClean: () => ({ data: undefined, isLoading: false, isError: false }) }));
vi.mock("./Material360", () => ({ Material360: () => <p>material 360</p> }));
vi.mock("@/ui/screens/work/Dedup", () => ({ Dedup: () => null }));

const issue = { check_id: "MAT_001", severity: "high", field: "MARA.MATKL", message: "Material group blank", current_value: null, suggestion: { value: "001" }, why_it_matters: "Pricing fails" };
const work = (issues: unknown[]) => ({ name: "Pump housing", status: "open", issues, values: { "MARA.MATKL": null, "MARA.MTART": "FERT" }, field_descriptions: null });

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); s.hist = q({ runs: [], events: [] }); });
afterEach(() => undo());

describe("Record tab", () => {
  it("shows the findings, values and a way back to records", () => {
    s.rec = q(work([issue]));
    renderTab(<Record o={fakeRun()} system="s1" module={MODULE} recordKey="MATNR=42" />);
    expect(screen.getAllByText("Pump housing").length).toBeGreaterThan(0);
    expect(screen.getByText("Pricing fails")).toBeTruthy();
    expect(screen.getByText("material 360")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Back to records" }).getAttribute("href")).toBe("/o/s1/material-master/records");
  });

  it("says when the record has no open finding or history", () => {
    s.rec = q(work([]));
    renderTab(<Record o={fakeRun()} system="s1" module={MODULE} recordKey="MATNR=42" />);
    expect(screen.getByText("No open findings on this record.")).toBeTruthy();
    expect(screen.getByText("This record has no history yet.")).toBeTruthy();
  });

  it("shows loading, and falls back to the run findings when the work record fails", async () => {
    s.rec = q(undefined, { isLoading: true });
    const { unmount } = renderTab(<Record o={fakeRun()} system="s1" module={MODULE} recordKey="MATNR=42" />);
    expect(screen.getByLabelText("Loading record")).toBeTruthy();
    unmount();
    s.rec = q(undefined, { isError: true });
    renderTab(<Record o={fakeRun()} system="s1" module={MODULE} recordKey="MATNR=42" />);
    expect((await screen.findAllByText("Group missing from fallback")).length).toBeGreaterThan(0);
  });
});

describe("Record helpers", () => {
  it("groups TABLE.FIELD values by table", () => {
    expect(groupByTable({ "MARA.MATKL": "A", "MARC.WERKS": "1000", "MARA.MTART": null })).toEqual([
      { table: "MARA", fields: [{ field: "MATKL", value: "A" }, { field: "MTART", value: null }] },
      { table: "MARC", fields: [{ field: "WERKS", value: "1000" }] },
    ]);
  });

  it("counts failing runs after the first fix as came back", () => {
    const runs = [{ run_id: "a", run_at: "2026-01-01", failing: true }, { run_id: "b", run_at: "2026-03-01", failing: true }, { run_id: "c", run_at: "2026-04-01", failing: false }];
    expect([...cameBack(runs, [{ at: "2026-02-01", kind: "fix_sent" }])]).toEqual(["b"]);
    expect(cameBack(runs, []).size).toBe(0);
  });
});

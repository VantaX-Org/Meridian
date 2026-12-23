import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, SheetHost, ToastHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import type { Scenario } from "@/lib/api/v2/key-forecast";
import { CollisionsTab, MappingTab, RangesTab, SegmentsTab, SummaryTab } from "./KeyForecastTabs";
import { collision, rule, run, scenario } from "./keyTestData";

const m = vi.hoisted(() => ({ run: vi.fn(), coll: vi.fn(), rules: vi.fn(), ovr: vi.fn(), decideR: vi.fn(), decideO: vi.fn(), putO: vi.fn(), seg: vi.fn() }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));
vi.mock("@/lib/api/v2/key-forecast", async (orig) => ({
  ...(await orig<typeof import("@/lib/api/v2/key-forecast")>()),
  getForecastRun: m.run, getCollisions: m.coll, getMappingRules: m.rules, getOverrides: m.ovr, decideMappingRules: m.decideR, decideOverrides: m.decideO, putOverride: m.putO, getSegments: m.seg,
}));

const sc = scenario() as unknown as Scenario;
let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.history.replaceState(null, "", "/?fixture=1");
  m.run.mockResolvedValue(run());
  m.coll.mockResolvedValue({ items: [collision("100201"), collision("100203", { needs_decision: true, evidence: "none", fields_compared: 1, proposed_target_key: null, strategy: null }), collision("100200", { class: "same_object", evidence: "golden_cluster" })], next: null });
  m.rules.mockResolvedValue({ items: [rule("mr-1"), rule("mr-2", { strategy: "keep", params: {}, status: "confirmed", decided_by_label: "Aisha Dlamini" })] });
  m.ovr.mockResolvedValue({ items: [{ id: "mo-1", object: "material", source_system_id: "s", source_key: "100205", action: "map_to_existing", target_key: "100999", origin: "forecast", status: "proposed", note: null, decided_by_label: null }], next: null });
  m.decideR.mockResolvedValue({ updated: 1, skipped: [] }); m.decideO.mockResolvedValue({ updated: 1, skipped: [] }); m.putO.mockResolvedValue({}); m.seg.mockResolvedValue({ tables: [{ table: "MARC", both: 10, source_only: 2, target_only: 3, fields: [{ field: "MARC.DISMM", differing: 4 }], comparable: true, reason: null }, { table: "MBEW", both: 0, source_only: 0, target_only: 0, fields: [], comparable: false, reason: "The plants are valued in different company codes, so valuation data is not compared." }], items: [{ source_system_id: "s", key: ["100200"], side: "both", fields_differing: 0 }], next: null });
});
afterEach(() => { undo(); vi.clearAllMocks(); });
const mount = (ui: React.ReactElement) => renderWithQuery(<AletheiaProvider><ToastHost><SheetHost sheets={SHEETS} closeLabel="Close">{ui}</SheetHost></ToastHost></AletheiaProvider>);

describe("SummaryTab", () => {
  it("says Not forecast yet before the first run, with Run forecast", () => {
    const onRun = vi.fn();
    mount(<SummaryTab onRun={onRun} />);
    fireEvent.click(screen.getByRole("button", { name: "Run forecast" }));
    expect(screen.getByText("Not forecast yet")).toBeTruthy();
    expect(onRun).toHaveBeenCalled();
  });
  it("loads, then shows the tiles, the unit note and what was not read", async () => {
    m.run.mockReturnValueOnce(new Promise(() => undefined));
    const a = mount(<SummaryTab runId="kr-1" onRun={vi.fn()} />);
    expect(screen.getByRole("status", { name: "Loading the forecast" })).toBeTruthy();
    a.unmount();
    mount(<SummaryTab runId="kr-1" onRun={vi.fn()} />);
    expect(await screen.findByText("Base unit differs on 7 materials held in both")).toBeTruthy();
    expect(screen.getByText("Not read: MARD")).toBeTruthy();
    expect(screen.getByText("Number ranges not resolved for material:ZRAW")).toBeTruthy();
    expect(screen.getByText("Reached by the target counter later")).toBeTruthy();
  });
  it("offers a retry after an error", async () => {
    m.run.mockRejectedValueOnce(new Error("down"));
    mount(<SummaryTab runId="kr-1" onRun={vi.fn()} />);
    expect(await screen.findByText("This part of the forecast could not be loaded")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Keys compared")).toBeTruthy();
  });
});

describe("CollisionsTab", () => {
  it("loads, then shows the class and the reason in words and the range state", async () => {
    mount(<CollisionsTab scenario={sc} runId="kr-1" onRun={vi.fn()} />);
    expect((await screen.findAllByText("100201")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("Different object under one number").length).toBeGreaterThan(0);
    expect(screen.getByText("1 of 4 identity fields equal")).toBeTruthy();
    expect(screen.getByText("Not enough fields to compare")).toBeTruthy();
    expect(screen.getByText("Same golden record")).toBeTruthy();
    expect(screen.getAllByText("Already issued by the target").length).toBeGreaterThan(0);
  });
  it("says no collision of this kind when empty and filters by Needs a decision", async () => {
    m.coll.mockResolvedValue({ items: [], next: null });
    mount(<CollisionsTab scenario={sc} runId="kr-1" onRun={vi.fn()} />);
    expect(await screen.findByText("No collision of this kind")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Needs a decision" }));
    await waitFor(() => expect(m.coll).toHaveBeenLastCalledWith("kr-1", expect.objectContaining({ object: "material", needs_decision: true })));
  });
  it("offers a retry after an error", async () => {
    m.coll.mockRejectedValueOnce(new Error("down"));
    mount(<CollisionsTab scenario={sc} runId="kr-1" onRun={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect((await screen.findAllByText("100201")).length).toBeGreaterThan(0);
  });
  it("opens the decision sheet and saves a decision", async () => {
    mount(<CollisionsTab scenario={sc} runId="kr-1" onRun={vi.fn()} />);
    await screen.findAllByText("100203");
    fireEvent.click(screen.getAllByRole("button", { name: "Decide" })[1]);
    expect(await screen.findByLabelText("Number in the target")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Number in the target"), { target: { value: "555555" } });
    fireEvent.click(screen.getByRole("button", { name: "Save the decision" }));
    await waitFor(() => expect(m.putO).toHaveBeenCalledWith("ks-1", expect.objectContaining({ source_key: "100203", target_key: "555555" })));
  });
  it("needs a run first", () => {
    mount(<CollisionsTab scenario={sc} onRun={vi.fn()} />);
    expect(screen.getByText("Not forecast yet")).toBeTruthy();
  });
});

describe("RangesTab", () => {
  it("shows the months left with a tone and says when a rate has no date", async () => {
    mount(<RangesTab runId="kr-1" onRun={vi.fn()} configHref="/systems" />);
    expect(await screen.findByText("8 months")).toBeTruthy();
    expect(screen.getByText("20 months")).toBeTruthy();
    expect(screen.getAllByText("No date to forecast from").length).toBeGreaterThan(0);
    expect(screen.getByText("Ranges both sides draw from")).toBeTruthy();
  });
  it("says no range was read, with a link to the configuration sync", async () => {
    m.run.mockResolvedValue(run({ ranges: [] }));
    mount(<RangesTab runId="kr-1" onRun={vi.fn()} configHref="/systems" />);
    expect(await screen.findByText("No number range was read for this system. Read its configuration first.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Open the configuration sync" }).getAttribute("href")).toBe("/systems");
  });
  it("offers a retry after an error", async () => {
    m.run.mockRejectedValueOnce(new Error("down"));
    mount(<RangesTab runId="kr-1" onRun={vi.fn()} configHref="/systems" />);
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("8 months")).toBeTruthy();
  });
});

describe("MappingTab", () => {
  it("shows strategies in words, confirms a rule and an override", async () => {
    mount(<MappingTab scenario={sc} validation={null} onRun={vi.fn()} hasRun />);
    expect(await screen.findByText("Shift by 1000000")).toBeTruthy();
    expect(screen.getByText("Keep the numbers")).toBeTruthy();
    expect(screen.getByText("Map to an existing number: 100999")).toBeTruthy();
    fireEvent.click(screen.getAllByRole("button", { name: "Confirm" }).at(-1)!);
    await waitFor(() => expect(m.decideO).toHaveBeenCalledWith(["mo-1"], "confirm"));
    fireEvent.click(screen.getAllByRole("checkbox", { name: "Select row" })[0]);
    fireEvent.click((await screen.findAllByRole("button", { name: "Reject" }))[0]);
    await waitFor(() => expect(m.decideR).toHaveBeenCalledWith(["mr-1"], "reject"));
  });
  it("lists violations with counts, or says the mapping is complete and safe", async () => {
    const a = mount(<MappingTab scenario={sc} validation={{ ok: false, violations: [{ code: "key_too_long", count: 3, examples: ["12345"] }] }} onRun={vi.fn()} hasRun />);
    expect(await screen.findByText(/3 new numbers are longer than the field/)).toBeTruthy();
    a.unmount();
    mount(<MappingTab scenario={sc} validation={{ ok: true, violations: [] }} onRun={vi.fn()} hasRun />);
    expect(await screen.findByText("The mapping is complete and safe")).toBeTruthy();
  });
  it("says so when no rule or decision exists, and offers a retry on error", async () => {
    m.rules.mockResolvedValue({ items: [] }); m.ovr.mockResolvedValue({ items: [], next: null });
    const a = mount(<MappingTab scenario={sc} validation={null} onRun={vi.fn()} hasRun />);
    expect(await screen.findByText("No rule proposed")).toBeTruthy();
    expect(screen.getByText("No decision on a single number")).toBeTruthy();
    a.unmount();
    m.rules.mockRejectedValueOnce(new Error("down"));
    mount(<MappingTab scenario={sc} validation={null} onRun={vi.fn()} hasRun />);
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Strategy per group")).toBeTruthy();
  });
  it("opens the rule sheet to change a strategy", async () => {
    mount(<MappingTab scenario={sc} validation={null} onRun={vi.fn()} hasRun />);
    await screen.findByText("Shift by 1000000");
    fireEvent.click(screen.getAllByRole("button", { name: "Change" })[0]);
    expect(await screen.findByLabelText("Strategy")).toBeTruthy();
  });
});

describe("SegmentsTab", () => {
  it("shows why valuation is not compared, the counts, and lists keys of a picked table", async () => {
    mount(<SegmentsTab runId="kr-1" onRun={vi.fn()} />);
    expect(await screen.findByText("The plants are valued in different company codes, so valuation data is not compared.")).toBeTruthy();
    expect(screen.getByText("MARC.DISMM (4)")).toBeTruthy();
    fireEvent.click(screen.getByText("MARC"));
    expect(await screen.findByText("100200")).toBeTruthy();
  });
  it("says no segment was compared when empty, and retries on error", async () => {
    m.seg.mockResolvedValueOnce({ tables: [], items: [], next: null });
    const a = mount(<SegmentsTab runId="kr-1" onRun={vi.fn()} />);
    expect(await screen.findByText("No segment was compared")).toBeTruthy();
    a.unmount();
    m.seg.mockRejectedValueOnce(new Error("down"));
    mount(<SegmentsTab runId="kr-1" onRun={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("MARC")).toBeTruthy();
  });
});

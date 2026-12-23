import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { stubLayout } from "@/ui/testing/layout-stub";
import { ToastHost } from "@/ui/kit";
import { renderScreen } from "./test-utils";
import { Cutover } from "./Cutover";
import { span } from "./cutoverText";
import type { SimStep, Simulation, Step } from "@/lib/api/v2/cutover";

const m = vi.hoisted(() => ({ steps: vi.fn(), sim: vi.fn(), seed: vi.fn(), create: vi.fn(), patch: vi.fn(), remove: vi.fn(), timing: vi.fn(), simulate: vi.fn(), dl: vi.fn() }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/lib/api/v2/cutover", async (orig) => ({
  ...(await orig<typeof import("@/lib/api/v2/cutover")>()),
  getSteps: m.steps, getSimulation: m.sim, seedSteps: m.seed, createStep: m.create, patchStep: m.patch, removeStep: m.remove, addTiming: m.timing, simulate: m.simulate, downloadRunbook: m.dl,
}));

const step = (n: number, o: Partial<Step> = {}): Step => ({ id: `s${n}`, seq: n, name: `Step ${n}`, kind: "load", module: "material_master", owner_label: null, depends_on: [], auto: true, fixed_minutes: null, scales_with: "records", in_window: true, timings: [], ...o });
const ss = (n: number, o: Partial<SimStep> = {}): SimStep => ({ step_id: `s${n}`, name: `Step ${n}`, kind: "load", module: null, p50: 3600, low: 3000, high: 4200, basis: "rehearsal median and band", confidence: "medium", start_offset: 0, end_offset: 3600, slack: 0, critical: true, ...o });
const sim = (o: Partial<Simulation> = {}): Simulation => ({ id: null, verdict: "fits", window_seconds: 36_000, duration_p50: 7200, duration_low: 6000, duration_high: 8400, gap_p50: -28_800, gap_high: -27_600, basis_stage: "mock2", critical_path: ["s1", "s2"], steps: [ss(1), ss(2, { start_offset: 3600, end_offset: 7200 })], preparation: [], biggest: [{ step_id: "s1", name: "Step 1", p50: 3600, share: 0.5 }], missing: [], volume: {}, created_at: null, ...o });
const stages = [{ stage: "mock1" as const, actual_start: null, actual_end: null, steps_timed: 2 }];

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.history.replaceState(null, "", "/load/go-live?fixture=1");
  m.steps.mockResolvedValue({ items: [step(1, { timings: [{ id: "t1", note: null, stage: "mock1", started_at: "a", finished_at: "b", seconds: 3600, records: 10, ok: true, source: "auto" }] }), step(2, { depends_on: ["s1"] })], stages });
  m.sim.mockResolvedValue(sim());
  m.seed.mockResolvedValue({ added: 5 });
  m.create.mockResolvedValue(step(3)); m.patch.mockResolvedValue(step(1)); m.remove.mockResolvedValue(undefined); m.timing.mockResolvedValue({}); m.dl.mockResolvedValue("x");
  m.simulate.mockResolvedValue(sim({ verdict: "over", duration_p50: 50_000, gap_p50: 14_000 }));
});
afterEach(() => { undo(); vi.clearAllMocks(); });
const mount = () => renderScreen(<ToastHost><Cutover waveId="w1" /></ToastHost>);

describe("Cutover", () => {
  it("formats durations and a missing figure", () => {
    expect(span(5400)).toBe("1 h 30 min");
    expect(span(120)).toBe("2 min");
    expect(span(null)).toBe("Not rehearsed");
  });

  it("shows a skeleton, then the verdict strip, runbook, timeline and biggest steps", async () => {
    m.steps.mockReturnValueOnce(new Promise(() => undefined));
    const a = mount();
    expect(screen.getByRole("status", { name: "Loading the cutover runbook" })).toBeTruthy();
    a.unmount();
    mount();
    expect(await screen.findByText("Predicted duration")).toBeTruthy();
    expect(screen.getByText("Fits")).toBeTruthy();
    expect(screen.getByRole("list", { name: "Timeline of the cutover" })).toBeTruthy();
    expect(screen.getByText("Where an hour could be won")).toBeTruthy();
    expect(screen.getAllByText("Measured in Mock load 2").length).toBeGreaterThan(0);
  });

  it("offers Try again after an error", async () => {
    m.steps.mockRejectedValueOnce(new Error("down"));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Predicted duration")).toBeTruthy();
  });

  it("builds the runbook from the load order when there are no steps", async () => {
    m.steps.mockResolvedValue({ items: [], stages: [] });
    mount();
    expect(await screen.findByText("No runbook yet")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Build from the load order" }));
    await waitFor(() => expect(m.seed).toHaveBeenCalledWith("w1"));
  });

  it("reads Not rehearsed and Incomplete, listing the missing steps", async () => {
    m.sim.mockResolvedValue(sim({ verdict: "incomplete", duration_p50: 3600, steps: [ss(1), ss(2, { p50: null, low: null, high: null, basis: "unknown", start_offset: null, end_offset: null, critical: false })], missing: [{ step_id: "s2", name: "Step 2" }] }));
    mount();
    expect(await screen.findByText("Incomplete")).toBeTruthy();
    expect(screen.getByText(/These steps have no duration yet: Step 2\./)).toBeTruthy();
    expect(screen.getAllByText("Not rehearsed").length).toBeGreaterThan(0);
  });

  it("says no window is planned and links to the stage plan", async () => {
    m.sim.mockResolvedValue(sim({ verdict: "no_window", window_seconds: null, gap_p50: null, gap_high: null }));
    mount();
    expect((await screen.findAllByText("No window planned")).length).toBeGreaterThan(0);
    expect(screen.getByRole("link", { name: "Plan the cutover stage" })).toBeTruthy();
  });

  it("tries a change, shows it as a trial and returns to the saved simulation", async () => {
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Try a change" }));
    const sheet = await screen.findByRole("dialog", { name: "Try a change" });
    fireEvent.change(within(sheet).getByLabelText(/Loads at the same time/), { target: { value: "2" } });
    fireEvent.click(within(sheet).getByRole("button", { name: "Try it" }));
    await waitFor(() => expect(m.simulate).toHaveBeenCalledWith("w1", { parallel_loads: 2 }, false));
    expect(await screen.findByText("Over")).toBeTruthy();
    expect(screen.getByText("Trial, not saved")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Back to the saved simulation" }));
    expect(await screen.findByText("Fits")).toBeTruthy();
  });

  it("names the steps of a dependency loop on save", async () => {
    m.create.mockRejectedValue(Object.assign(new Error("x"), { response: { data: { detail: "cycle", cycle: ["Step 1", "Step 2", "Step 1"] } } }));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Add a step" }));
    const sheet = await screen.findByRole("dialog", { name: "Add a step" });
    fireEvent.change(within(sheet).getByLabelText("Step name"), { target: { value: "New step" } });
    fireEvent.click(within(sheet).getByRole("button", { name: "Save step" }));
    expect(await within(sheet).findByText("These steps depend on each other: Step 1, Step 2, Step 1.")).toBeTruthy();
  });

  it("enters a timing and refuses a finish before the start", async () => {
    mount();
    fireEvent.click((await screen.findAllByRole("button", { name: "Enter a timing" }))[0]);
    const sheet = await screen.findByRole("dialog", { name: "Enter a timing" });
    fireEvent.change(within(sheet).getByLabelText("Started"), { target: { value: "2026-12-02T10:00" } });
    fireEvent.change(within(sheet).getByLabelText(/Finished/), { target: { value: "2026-12-02T09:00" } });
    expect(within(sheet).getByText("The finish is before the start.")).toBeTruthy();
    fireEvent.change(within(sheet).getByLabelText(/Finished/), { target: { value: "2026-12-02T11:00" } });
    fireEvent.click(within(sheet).getByRole("button", { name: "Save timing" }));
    await waitFor(() => expect(m.timing).toHaveBeenCalled());
  });

  it("removes a step after confirming, and reports a refusal", async () => {
    m.remove.mockRejectedValueOnce(Object.assign(new Error("x"), { response: { data: { detail: "Another step depends on this one." } } }));
    mount();
    fireEvent.click((await screen.findAllByRole("button", { name: "Remove" }))[0]);
    fireEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Remove" }));
    expect(await screen.findByText("Another step depends on this one.")).toBeTruthy();
  });

  it("disables editing for a role that cannot change settings", async () => {
    window.history.replaceState(null, "", "/load/go-live?fixture=1&role=viewer");
    mount();
    expect(((await screen.findByRole("button", { name: "Add a step" })) as HTMLButtonElement).disabled).toBe(true);
  });
});

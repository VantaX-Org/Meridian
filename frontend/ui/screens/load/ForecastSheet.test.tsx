import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { stubLayout } from "@/ui/testing/layout-stub";
import { ToastHost } from "@/ui/kit";
import { renderScreen } from "./test-utils";
import { ForecastSheet } from "./ForecastSheet";
import { DimSwitch, ExitTrend, ReadinessRows } from "./Readiness";
import type { Forecast, Readiness as R, ReadinessItem } from "@/lib/api/v2/readiness-forecast";

const m = vi.hoisted(() => ({ get: vi.fn(), hist: vi.fn(), refresh: vi.fn() }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/lib/api/v2/readiness-forecast", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/readiness-forecast")>()), getReadiness: m.get, getReadinessHistory: m.hist, refreshReadiness: m.refresh }));

const rate = (r: number) => ({ remaining: r, closed_per_week: 38, arrived_per_week: 51, net_per_week: -13, weeks: 4 });
const fc = (o: Partial<Forecast> = {}): Forecast => ({ status: "will_miss", exit_p50: "2027-02-01", exit_early: "2027-01-20", exit_late: "2027-02-20", deadline: "2027-01-10", deadline_stage: "mock2", required_per_week: 96, confidence: "medium", by_class: { rule: rate(412), decision: rate(120), load: rate(60) }, reasons: ["412 records with an open rule result; 38 closed and 51 arrived per week over 4 weeks."], ...o });
const item = (o: Partial<ReadinessItem> = {}): ReadinessItem => ({ ref: "material_master", label: "Material master", module: "material_master", records: 1000, ready: 900, score: 90, open_rule: 70, open_decision: 20, open_load: 10, forecast: fc(), ...o });
const readiness = (items: ReadinessItem[], deadline: R["deadline"] = { stage: "mock2", date: "2027-01-10" }): R => ({ taken_on: "2026-12-20", wave: { id: "w1", name: "Wave 1", stage: "mock1", min_readiness: 95 }, deadline, items, total: { records: 1000, ready: 900, score: 90, open_rule: 70, open_decision: 20, open_load: 10 } });

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/load/waves/w1?fixture=1"); m.get.mockResolvedValue(readiness([item()])); m.hist.mockResolvedValue({ items: [{ taken_on: "2026-12-01", score: 80, open_rule: 1, open_decision: 1, open_load: 1, exit_p50: "2027-01-20" }, { taken_on: "2026-12-08", score: 85, open_rule: 1, open_decision: 1, open_load: 1, exit_p50: "2027-02-01" }] }); m.refresh.mockResolvedValue({ job_id: "j" }); });
afterEach(() => { undo(); vi.clearAllMocks(); });

describe("ForecastSheet", () => {
  it("shows the rates per class, the rate needed and the reasons in words", () => {
    renderScreen(<ForecastSheet item={item()} onClose={() => undefined} />);
    expect(screen.getByText("Will miss Mock load 2")).toBeTruthy();
    expect(screen.getByText("Needed per week")).toBeTruthy();
    expect(screen.getByText("Arrived per week")).toBeTruthy();
    expect(screen.getByText(/412 records with an open rule result/)).toBeTruthy();
    expect(screen.getByText(/not measured per person/)).toBeTruthy();
  });

  it("says no throughput was measured, with the hint", () => {
    renderScreen(<ForecastSheet item={item({ forecast: fc({ status: "no_history", exit_p50: null, confidence: null }) })} onClose={() => undefined} />);
    expect(screen.getAllByText("No throughput measured yet").length).toBeGreaterThan(0);
    expect(screen.getByText("Appears after the first week of decisions")).toBeTruthy();
  });

  it("links to the stage plan when there is no deadline", () => {
    renderScreen(<ForecastSheet item={item({ forecast: fc({ status: "no_deadline", deadline: null, deadline_stage: null }) })} onClose={() => undefined} planHref="/load/plan" />);
    expect(screen.getByRole("link", { name: "Plan the next mock to see who will miss it" }).getAttribute("href")).toBe("/load/plan");
  });

  it("shows not converging as a bad status in words", () => {
    renderScreen(<ForecastSheet item={item({ forecast: fc({ status: "not_converging", exit_p50: null }) })} onClose={() => undefined} />);
    expect(screen.getAllByText("More work is arriving than is being closed").length).toBeGreaterThan(0);
    expect(screen.getByText("No date")).toBeTruthy();
  });

  it("renders nothing without an item", () => {
    renderScreen(<ForecastSheet item={null} onClose={() => undefined} />);
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

describe("Readiness", () => {
  it("shows rows with open work, exit date and status, and opens the forecast", async () => {
    renderScreen(<ToastHost><ReadinessRows waveId="w1" dim="object" onOpen={vi.fn()} /></ToastHost>);
    expect(await screen.findByText("70 rule, 20 decision, 10 load")).toBeTruthy();
    expect(screen.getByRole("button", { name: /Will miss Mock load 2/ })).toBeTruthy();
  });

  it("switches the dimension", () => {
    const on = vi.fn();
    renderScreen(<DimSwitch value="object" onChange={on} />);
    fireEvent.click(screen.getByRole("button", { name: "Organisational unit" }));
    expect(on).toHaveBeenCalledWith("org_unit");
    expect(screen.getByRole("button", { name: "Process" })).toBeTruthy();
  });

  it("shows loading, then a retry after an error", async () => {
    m.get.mockRejectedValueOnce(new Error("down"));
    renderScreen(<ToastHost><ReadinessRows waveId="w1" dim="object" onOpen={vi.fn()} /></ToastHost>);
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("70 rule, 20 decision, 10 load")).toBeTruthy();
  });

  it("offers Refresh when there is no snapshot yet", async () => {
    m.get.mockResolvedValue(null);
    renderScreen(<ToastHost><ReadinessRows waveId="w1" dim="object" onOpen={vi.fn()} /></ToastHost>);
    fireEvent.click(await screen.findByRole("button", { name: "Refresh" }));
    await waitFor(() => expect(m.refresh).toHaveBeenCalledWith("w1"));
  });

  it("hints at the stage plan when no mock is planned", async () => {
    m.get.mockResolvedValue(readiness([item({ forecast: fc({ status: "no_deadline", deadline: null }) })], null));
    renderScreen(<ToastHost><ReadinessRows waveId="w1" dim="object" onOpen={vi.fn()} /></ToastHost>);
    expect(await screen.findByText("No mock is planned yet.")).toBeTruthy();
  });

  it("says no exit date was forecast when the history has none", async () => {
    m.hist.mockResolvedValue({ items: [] });
    renderScreen(<ExitTrend waveId="w1" deadline={null} />);
    expect(await screen.findByText("No exit date has been forecast yet.")).toBeTruthy();
  });

  it("draws the exit date by day against the deadline", async () => {
    renderScreen(<ExitTrend waveId="w1" deadline="2027-01-10" />);
    expect(await screen.findByRole("list", { name: "Forecast exit date by day" })).toBeTruthy();
    expect(screen.getByText(/The red line is the deadline/)).toBeTruthy();
  });
});

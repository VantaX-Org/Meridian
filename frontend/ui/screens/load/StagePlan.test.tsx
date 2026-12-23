import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { stubLayout } from "@/ui/testing/layout-stub";
import { ToastHost } from "@/ui/kit";
import { renderScreen } from "./test-utils";
import { StagePlan } from "./StagePlan";

const m = vi.hoisted(() => ({ plan: vi.fn(), put: vi.fn(), waves: vi.fn() }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/lib/api/v2/readiness-forecast", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/readiness-forecast")>()), getStagePlan: m.plan, putStagePlan: m.put }));
vi.mock("@/lib/api/v2/reports", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/reports")>()), getWaves: m.waves }));

const rows = [
  { stage: "mock1", planned_start: "2026-12-01T08:00:00Z", planned_end: "2026-12-05T18:00:00Z", posting_date: "2026-12-01", parallel_loads: 2, note: null, actual_start: "2026-12-01T09:00:00Z", actual_end: null },
  { stage: "mock2", planned_start: null, planned_end: null, posting_date: null, parallel_loads: 0, note: null, actual_start: null, actual_end: null },
];
let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/load/plan?fixture=1"); m.waves.mockResolvedValue([{ id: "w1", name: "Wave 1", signed_off_at: null }]); m.plan.mockResolvedValue({ items: rows }); m.put.mockResolvedValue(rows[0]); });
afterEach(() => { undo(); vi.clearAllMocks(); });
const mount = () => renderScreen(<ToastHost><StagePlan /></ToastHost>);

describe("StagePlan", () => {
  it("shows one row per stage with the actual dates once entered", async () => {
    mount();
    expect(await screen.findByRole("group", { name: "Mock load 1" })).toBeTruthy();
    expect(screen.getByRole("group", { name: "Mock load 2" })).toBeTruthy();
    expect(screen.getByText(/^Entered /)).toBeTruthy();
    expect(screen.getByText("Not entered yet")).toBeTruthy();
  });

  it("saves a stage", async () => {
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Save Mock load 1" }));
    await waitFor(() => expect(m.put).toHaveBeenCalledWith("w1", "mock1", expect.objectContaining({ parallel_loads: 2, posting_date: "2026-12-01" })));
  });

  it("blocks an end before the start and names the problem", async () => {
    mount();
    const start = (await screen.findAllByLabelText("Planned start"))[0];
    fireEvent.change(start, { target: { value: "2026-12-09T08:00" } });
    expect(screen.getByText("The end must be after the start.")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Save Mock load 1" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("shows the server's refusal", async () => {
    m.put.mockRejectedValueOnce(Object.assign(new Error("x"), { response: { data: { detail: "Refused by the server." } } }));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Save Mock load 1" }));
    expect(await screen.findByText("Refused by the server.")).toBeTruthy();
  });

  it("says there is no wave to plan", async () => {
    m.waves.mockResolvedValue([]);
    mount();
    expect(await screen.findByText("No wave to plan")).toBeTruthy();
  });

  it("offers Try again after an error", async () => {
    m.waves.mockRejectedValueOnce(new Error("down"));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("group", { name: "Mock load 1" })).toBeTruthy();
  });

  it("disables saving for a role that cannot change settings", async () => {
    window.history.replaceState(null, "", "/load/plan?fixture=1&role=viewer");
    mount();
    expect((await screen.findByRole("button", { name: "Save Mock load 1" }) as HTMLButtonElement).disabled).toBe(true);
  });
});

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { MonitorDepth } from "./MonitorDepth";

const m = vi.hoisted(() => ({
  verify: vi.fn(), exp: vi.fn(), pause: vi.fn(), resume: vi.fn(), patch: vi.fn(),
}));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/lib/api/v2/automation", () => ({
  getAutomationChain: async () => ({
    generated_at: "2026-12-01T00:00:00Z",
    stages: [{ stage: "extract", task_count: 1, next_run_at: null, last_at: "2026-12-01T00:00:00Z", last_status: "ok", runs_7d: 7, failed_7d: 1 }],
    tasks: [],
    schedules: [{ id: "s1", name: "Nightly", system_name: null, domain: "d", modules: [], schedule_cron: "0 2 * * *", active: true, status: "ok", last_run_at: null, next_run_at: null }],
  }),
  CHAIN_STAGES: ["extract", "checks", "agents", "report", "monitoring"],
}));
vi.mock("@/lib/api/v2/admin", () => ({
  getAuditSummary: async () => ({ summary: [{ action: "update", entity_type: "finding", count: 4 }], total: 4 }),
  verifyAudit: m.verify, exportAudit: m.exp, pauseRunSchedule: m.pause, resumeRunSchedule: m.resume, patchRunSchedule: m.patch,
}));
vi.mock("@/lib/api/v2/migration", () => ({ getLoadEvents: async () => ({ items: [], total: 0, limit: 50, offset: 0, next_offset: null }) }));
vi.mock("@/lib/api/v2/score", () => ({ getScoreHistory: async () => ({ history: [], modules: {} }) }));

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/monitor?fixture=1"); Object.values(m).forEach((f) => f.mockReset()); });
afterEach(() => undo());

const view = () => renderWithQuery(<AletheiaProvider><MonitorDepth /></AletheiaProvider>);

describe("monitor depth", () => {
  it("says honestly that no load exists yet", async () => {
    view();
    expect(await screen.findByText("Nothing is loaded yet")).toBeTruthy();
  });

  it("shows the chain and pauses a schedule", async () => {
    m.pause.mockResolvedValue({});
    view();
    expect(await screen.findByText("Nightly")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Pause schedule" }));
    await waitFor(() => expect(m.pause).toHaveBeenCalledWith("s1"));
  });

  it("verifies and exports the audit trail", async () => {
    m.verify.mockResolvedValue({ ok: true, rows_checked: 12, first_seq: 1, last_seq: 12, errors: [], payloads_erased: 0 });
    m.exp.mockResolvedValue("audit_log.xlsx");
    view();
    fireEvent.click(await screen.findByRole("button", { name: "Verify now" }));
    expect(await screen.findByText("The trail is intact. 12 rows checked.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Export the trail" }));
    await waitFor(() => expect(m.exp).toHaveBeenCalledWith("xlsx"));
  });
});

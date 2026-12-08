import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, SheetHost, ToastHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import { Queues } from "./Queues";

const m = vi.hoisted(() => ({
  getStewardQueue: vi.fn(), getStewardTeam: vi.fn(), getStewardGaps: vi.fn(), getAutoBatches: vi.fn(), getCleanModes: vi.fn(), acceptQueue: vi.fn(),
}));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));
vi.mock("@/lib/api/v2/steward-queue", async (orig) => ({
  ...(await orig<typeof import("@/lib/api/v2/steward-queue")>()),
  getStewardQueue: m.getStewardQueue, getStewardTeam: m.getStewardTeam, getStewardGaps: m.getStewardGaps, getAutoBatches: m.getAutoBatches,
}));
vi.mock("@/lib/api/v2/cleaning", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/cleaning")>()), getCleanModes: m.getCleanModes }));
vi.mock("@/lib/api/v2/depth-d", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/depth-d")>()), acceptQueue: m.acceptQueue }));

const item = (id: string, extra: Record<string, unknown> = {}) => ({
  id, record_key: `MATNR=${id}`, check_id: "MM142", field: "MEINS", current_value: "XX", proposed_value: "EA", basis: "rule",
  mode: "manual", assigned_to: "u1", assignee_email: "steward@demo.example", assigned_at: null, ...extra,
});

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.history.replaceState(null, "", "/work/queues?fixture=1");
  m.getStewardQueue.mockImplementation((scope: string) => Promise.resolve({ items: scope === "mine" ? [item("A1"), item("B2")] : [item("A1"), item("C3", { assigned_to: null, assignee_email: null })] }));
  m.getStewardTeam.mockResolvedValue({ members: [{ id: "u1", name: "Demo Steward", email: "steward@demo.example", manager_id: null, is_active: true, open_fixes: 2 }] });
  m.getStewardGaps.mockResolvedValue({ objects: [] });
  m.getAutoBatches.mockResolvedValue({ batches: [] });
  m.getCleanModes.mockResolvedValue({ modes: [] });
});
afterEach(() => { undo(); vi.clearAllMocks(); });

const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><SheetHost sheets={SHEETS} closeLabel="Close"><Queues /></SheetHost></ToastHost></AletheiaProvider>);

describe("Queues", () => {
  it("names what each person holds", async () => {
    mount();
    expect(await screen.findByRole("heading", { level: 1, name: "You hold 2. The team holds 1, and 1 have no steward yet." })).toBeTruthy();
  });

  it("says when nothing is held", async () => {
    m.getStewardQueue.mockResolvedValue({ items: [] });
    mount();
    expect((await screen.findAllByText("Nothing held")).length).toBeGreaterThan(0);
  });

  it("retries after an error", async () => {
    m.getStewardQueue.mockRejectedValue(new Error("down"));
    mount();
    fireEvent.click((await screen.findAllByRole("button", { name: "Try again" }))[0]);
    await waitFor(() => expect(m.getStewardQueue.mock.calls.length).toBeGreaterThan(2));
  });

  it("accepts every suggested value held for me", async () => {
    m.acceptQueue.mockResolvedValue({ accepted: 2 });
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Accept 2 suggested values" }));
    await waitFor(() => expect(m.acceptQueue).toHaveBeenCalledWith(undefined));
  });
});

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, SheetHost, ToastHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import { WorkAnalytics } from "./WorkAnalytics";

const m = vi.hoisted(() => ({ getOperational: vi.fn(), getRunChange: vi.fn() }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));
vi.mock("@/lib/api/v2/analytics", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/analytics")>()), getOperational: m.getOperational }));
vi.mock("@/lib/api/v2/work-analytics", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/work-analytics")>()), getRunChange: m.getRunChange }));

const kpis = { throughput: 42.5, total_processed: 900, total_detected: 1200, items_in_flight: 7, mttr_hours: 3.2, automation_rate: 60, rejection_rate: 5, rollback_rate: 1, top_object_type: null };

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.history.replaceState(null, "", "/work/analytics?fixture=1");
  m.getOperational.mockResolvedValue({ kpis });
  m.getRunChange.mockResolvedValue({ objects: [] });
});
afterEach(() => { undo(); vi.clearAllMocks(); });

const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><SheetHost sheets={SHEETS} closeLabel="Close"><WorkAnalytics /></SheetHost></ToastHost></AletheiaProvider>);

describe("WorkAnalytics", () => {
  it("shows the cleaning engine pace", async () => {
    mount();
    expect(screen.getByRole("heading", { level: 1, name: "Work analytics" })).toBeTruthy();
    expect(await screen.findByTestId("cleaning-pace")).toBeTruthy();
  });

  it("says when there is no run to compare", async () => {
    mount();
    expect(await screen.findByText("No run to compare yet")).toBeTruthy();
  });

  it("says a card is not available when its read fails", async () => {
    m.getOperational.mockRejectedValue(new Error("down"));
    mount();
    expect(await screen.findByText("Not available yet")).toBeTruthy();
    expect(screen.queryByTestId("cleaning-pace")).toBeNull();
  });
});

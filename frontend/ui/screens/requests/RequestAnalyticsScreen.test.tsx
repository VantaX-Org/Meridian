import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { RequestAnalyticsScreen } from "./RequestAnalyticsScreen";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const s = vi.hoisted(() => ({ mode: "real" as "real" | "empty" | "fail", calls: 0, days: [] as number[] }));
vi.mock("@/lib/api/v2/process-analytics", async (orig) => {
  const real = await orig<typeof import("@/lib/api/v2/process-analytics")>();
  return {
    ...real,
    getProcessAnalytics: vi.fn(async (...a: Parameters<typeof real.getProcessAnalytics>) => {
      s.calls += 1;
      s.days.push(a[0] ?? 0);
      if (s.mode === "fail") throw new Error("boom");
      const r = await real.getProcessAnalytics(...a);
      return s.mode === "empty" ? { ...r, total: 0 } : r;
    }),
    getApprovalForecast: vi.fn(async (...a: Parameters<typeof real.getApprovalForecast>) => {
      const r = await real.getApprovalForecast(...a);
      return s.mode === "empty" ? { ...r, open: 0, requests: [] } : r;
    }),
  };
});

let undo: () => void = () => undefined;
const wrap = () => renderWithQuery(<AletheiaProvider><RequestAnalyticsScreen /></AletheiaProvider>);
beforeEach(() => { undo = stubLayout(); s.calls = 0; s.days = []; window.history.replaceState(null, "", "/requests/analytics?fixture=1"); });
afterEach(() => undo());

describe("RequestAnalyticsScreen", () => {
  it("shows the cycle tiles and reads again when the period changes", async () => {
    s.mode = "real";
    wrap();
    expect((await screen.findAllByText("Median cycle time", {}, { timeout: 4000 })).length).toBeGreaterThan(0);
    expect(screen.getAllByText("Rejection rate").length).toBeGreaterThan(0);
    fireEvent.change(screen.getByLabelText("Period"), { target: { value: "365" } });
    await waitFor(() => expect(s.days).toContain(365));
  });

  it("says when the period has no requests and nothing is open to forecast", async () => {
    s.mode = "empty";
    wrap();
    expect(await screen.findByText("No requests in this period")).toBeTruthy();
    expect(await screen.findByText("No open requests to forecast")).toBeTruthy();
  });

  it("shows an error whose retry reads again", async () => {
    s.mode = "fail";
    wrap();
    expect((await screen.findAllByText("This could not be loaded")).length).toBeGreaterThan(0);
    const before = s.calls;
    fireEvent.click(screen.getAllByRole("button", { name: "Try again" })[0]);
    await waitFor(() => expect(s.calls).toBeGreaterThan(before));
  });
});

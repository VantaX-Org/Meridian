import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import * as s9 from "@/lib/api/v2/step9";
import { TopFixesCard } from "./TopFixes";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, role: "viewer", can: () => false, logout: () => undefined }) }));
vi.mock("@/lib/api/v2/step9", async (orig) => ({ ...(await orig<typeof s9>()), getTopFixes: vi.fn() }));

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/x?fixture=1"); vi.mocked(s9.getTopFixes).mockReset(); });
afterEach(() => undo());

describe("top fixes", () => {
  it("lists the fixes with the score after each", async () => {
    vi.mocked(s9.getTopFixes).mockResolvedValue({ module: "material", run_id: "r", score: 71, rules: [{ check_id: "MAT_001", severity: "high", failing: 12, after_score: 78.5, delta: 7.5, after_verdict: "at-risk", breach_cleared: true }] });
    renderWithQuery(<TopFixesCard module="material" systemId="s" runId="r" />);
    expect(await screen.findByText("MAT_001", undefined, { timeout: 5000 })).toBeTruthy();
    expect(screen.getByText("At risk")).toBeTruthy();
    expect(vi.mocked(s9.getTopFixes)).toHaveBeenCalledWith("material", "s", "r");
  });

  it("empty says so", async () => {
    vi.mocked(s9.getTopFixes).mockResolvedValue({ module: "material", run_id: "r", score: 100, rules: [] });
    renderWithQuery(<TopFixesCard module="material" systemId="s" runId="r" />);
    expect(await screen.findByText("No failing rules to fix.", undefined, { timeout: 5000 })).toBeTruthy();
  });

  it("error offers retry", async () => {
    vi.mocked(s9.getTopFixes).mockRejectedValue(new Error("boom"));
    renderWithQuery(<TopFixesCard module="material" systemId="s" runId="r" />);
    expect(await screen.findByRole("button", { name: /Try again/ }, { timeout: 5000 })).toBeTruthy();
  });
});

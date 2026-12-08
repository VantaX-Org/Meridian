import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { AletheiaProvider } from "@/ui/kit";
import { MobileFindings } from "./MobileFindings";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const s = vi.hoisted(() => ({ mode: "ok" as "ok" | "empty" | "fail" | "slow", calls: 0 }));
vi.mock("@/lib/api/v2/findings", async (orig) => ({
  ...(await orig<object>()),
  getFindings: vi.fn(async () => {
    s.calls += 1;
    if (s.mode === "slow") return new Promise(() => undefined);
    if (s.mode === "fail") throw new Error("boom");
    if (s.mode === "empty") return { total: 0, findings: [] };
    return { total: 1, findings: [{ id: "f1", version_id: "v1", module: "MARA", check_id: "c1", severity: "high", dimension: "completeness", affected_count: 40, total_count: 100, pass_rate: 0.6, remediation_text: "", business_name: "Base unit missing" }] };
  }),
}));

const wrap = () => renderWithQuery(<AletheiaProvider><MobileFindings /></AletheiaProvider>);
beforeEach(() => { s.calls = 0; window.history.replaceState(null, "", "/work/findings"); });

describe("MobileFindings", () => {
  it("lists each failing rule as a link to its finding", async () => {
    s.mode = "ok";
    wrap();
    const a = (await screen.findByText("Base unit missing")).closest("a") as HTMLAnchorElement;
    expect(a.getAttribute("href")).toBe("/work/findings/f1");
    expect(a.textContent).toContain("40 failing");
  });

  it("shows loading, then says when nothing fails", async () => {
    s.mode = "slow";
    const { unmount } = wrap();
    expect(screen.getByLabelText("Loading the findings")).toBeTruthy();
    unmount();
    s.mode = "empty";
    wrap();
    expect(await screen.findByText("No failing rules")).toBeTruthy();
  });

  it("shows an error whose retry reads again", async () => {
    s.mode = "fail";
    wrap();
    expect(await screen.findByText("The findings could not be loaded")).toBeTruthy();
    const before = s.calls;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(s.calls).toBeGreaterThan(before));
  });
});

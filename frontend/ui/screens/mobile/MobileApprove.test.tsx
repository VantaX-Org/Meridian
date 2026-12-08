import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { MobileApprove } from "./MobileApprove";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const s = vi.hoisted(() => ({
  mode: "ok" as "ok" | "fail" | "slow" | "empty" | "missing", can: true, calls: 0,
  approve: vi.fn(async () => ({})),
}));
const row = { id: "bt1", label: "B-1", name: "Units", status: "draft", owner: "Demo Steward", ownerId: "u1", records: 1, modules: ["MARA"], createdAt: "2026-12-01" };
vi.mock("@/lib/api/remediation", async (orig) => ({
  ...(await orig<object>()),
  getBatchDiff: vi.fn(async () => {
    s.calls += 1;
    if (s.mode === "slow") return new Promise(() => undefined);
    if (s.mode === "fail") throw new Error("boom");
    return { records: s.mode === "ok" ? [{ record_key: "M1", table: "MARA", changes: [{ field: "MARA.MEINS", before: null, after: "EA", rule: "Base unit rule" }] }] : [] };
  }),
  patchItem: vi.fn(async () => ({})),
}));
vi.mock("@/lib/api/v2/batches", async (orig) => ({
  ...(await orig<object>()),
  getBatch: vi.fn(async () => ({ batch: {}, items: s.mode === "ok" ? [{ id: "i1", record_key: "M1", field: "MARA.MEINS", current_value: null, proposed_value: "EA" }] : [] })),
}));
vi.mock("@/lib/api/v2/work", async (orig) => ({ ...(await orig<object>()), postApproveBatch: (...a: unknown[]) => s.approve(...(a as [])), postSendBack: vi.fn(async () => ({})) }));
vi.mock("@/lib/v2/approvals-queries", async (orig) => ({ ...(await orig<object>()), useBatches: () => ({ isLoading: false, rows: s.mode === "missing" ? [] : [row] }) }));
vi.mock("@/lib/permissions", async (orig) => ({ ...(await orig<object>()), useCan: () => () => s.can }));

const wrap = () => renderWithQuery(<AletheiaProvider><ToastHost><MobileApprove batch="bt1" /></ToastHost></AletheiaProvider>);
beforeEach(() => { s.calls = 0; s.can = true; s.approve.mockClear(); window.history.replaceState(null, "", "/approvals/bt1"); });

describe("MobileApprove", () => {
  it("shows the batch and approves through Confirm", async () => {
    s.mode = "ok";
    wrap();
    expect(await screen.findByText("B-1 Units")).toBeTruthy();
    expect(screen.getByDisplayValue("EA")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    fireEvent.click(screen.getByRole("alertdialog").querySelector('[data-variant="primary"]') as HTMLElement);
    await waitFor(() => expect(s.approve).toHaveBeenCalledWith("bt1", false));
  });

  it("disables Approve and Send back for a role that cannot approve, and says why", async () => {
    s.mode = "ok";
    s.can = false;
    wrap();
    const approve = await screen.findByRole("button", { name: "Approve" });
    expect(approve.hasAttribute("disabled")).toBe(true);
    expect(approve.getAttribute("title")).toBe("Your role cannot approve.");
    expect(screen.getByText("Your role cannot approve.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Send back" }).getAttribute("title")).toBe("Your role cannot approve.");
  });

  it("says when the batch has no changes or is not found", async () => {
    s.mode = "empty";
    const { unmount } = wrap();
    expect(await screen.findByText("No changes in this batch")).toBeTruthy();
    unmount();
    s.mode = "missing";
    wrap();
    expect(await screen.findByText("This batch was not found")).toBeTruthy();
  });

  it("shows loading, and an error whose retry reads again", async () => {
    s.mode = "slow";
    const { unmount } = wrap();
    expect(screen.getByLabelText("Loading the batch")).toBeTruthy();
    unmount();
    s.mode = "fail";
    wrap();
    expect(await screen.findByText("The batch could not be loaded")).toBeTruthy();
    const before = s.calls;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(s.calls).toBeGreaterThan(before));
  });
});

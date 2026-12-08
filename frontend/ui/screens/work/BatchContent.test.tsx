import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import type { BatchRow } from "@/lib/v2/batches";
import { resetWorkFixture } from "@/lib/api/v2/fixtures";
import { batchDiffFixture, batchFixtureDetail, patchBatchItemFixture, setFixtureBatchStatus } from "@/lib/api/v2/fixtures/work-fixture";
import { BatchDetail } from "./Approvals";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }), useCurrentUser: () => null }));
const can = vi.hoisted(() => ({ allow: true }));
vi.mock("@/ui/screens/admin/common", async (orig) => ({ ...(await orig<Record<string, unknown>>()), useCan: () => () => can.allow }));

let undo: () => void = () => undefined;
beforeEach(() => { can.allow = true; resetWorkFixture(); undo = stubLayout(); window.history.replaceState(null, "", "/approvals?fixture=1"); });
afterEach(() => undo());

const row = (status: BatchRow["status"]): BatchRow => ({
  id: "B-244", label: "B-244", name: "Fixes by Demo user", status, owner: "Demo user", ownerId: "u-me", steward: null, records: 12, valueAtRisk: null,
  dueAt: null, createdAt: "2026-07-31T08:02:00Z", approvedBy: null, approvedAt: null, sentAt: null, returned: null, verification: null, modules: [],
});
const mount = (b: BatchRow) => renderWithQuery(<AletheiaProvider><ToastHost><BatchDetail b={b} /></ToastHost></AletheiaProvider>);

describe("Batch content", () => {
  it("edits a draft item's proposed value in place and saves it", async () => {
    mount(row("draft"));
    const inputs = await screen.findAllByRole("textbox", { name: "Proposed value" });
    const save = screen.getAllByRole("button", { name: "Save" })[0] as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    fireEvent.change(inputs[0], { target: { value: "KG" } });
    expect(save.disabled).toBe(false);
    fireEvent.click(save);
    await waitFor(() => expect(batchFixtureDetail("B-244").items[0].proposed_value).toBe("KG"));
  });

  it("shows values read only once the batch left draft, or without the apply right", async () => {
    can.allow = false;
    mount(row("draft"));
    expect(await screen.findAllByRole("row")).toBeTruthy();
    expect(screen.queryByRole("textbox", { name: "Proposed value" })).toBeNull();
  });

  it("shows each change before and after on its own tab", async () => {
    mount(row("draft"));
    fireEvent.click(await screen.findByRole("tab", { name: "Before and after" }));
    const panel = await screen.findByRole("tabpanel");
    await waitFor(() => expect(within(panel).getAllByText("Before").length).toBeGreaterThan(0));
    expect(within(panel).getAllByText("After").length).toBeGreaterThan(0);
  });
});

describe("Batch item fixture", () => {
  it("refuses an edit once the batch is not a draft, and the diff skips items with no value", () => {
    const n = batchDiffFixture("B-244").records.flatMap((r) => r.changes).length;
    patchBatchItemFixture("B-244", "B-244-item-1", null);
    expect(batchDiffFixture("B-244").records.flatMap((r) => r.changes).length).toBe(n - 1);
    setFixtureBatchStatus("B-244", "approved");
    expect(() => patchBatchItemFixture("B-244", "B-244-item-1", "EA")).toThrow(/draft/);
  });
});

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { SheetHost, ToastHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import { CleaningQueue } from "./CleaningQueue";

const m = vi.hoisted(() => ({ getCleaningGroups: vi.fn(), getProposals: vi.fn(), approveGroup: vi.fn() }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));
vi.mock("@/lib/api/v2/cleaning", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/cleaning")>()), ...m }));

beforeEach(() => { window.history.replaceState(null, "", "/work?fixture=1"); m.getProposals.mockResolvedValue({ items: [] }); });
afterEach(() => vi.clearAllMocks());

const group = { version_id: "v1", object_type: "material_master", kind: "unit_fix", rule_name: "Fix the base unit", records: 12, confident: 9, avg_confidence: 0.9 };
const mount = () => renderWithQuery(<ToastHost><SheetHost sheets={SHEETS} closeLabel="Close"><CleaningQueue /></SheetHost></ToastHost>);

describe("CleaningQueue", () => {
  it("lists the groups of proposed fixes", async () => {
    m.getCleaningGroups.mockResolvedValue({ groups: [group], records: 12, confident: 9, runs: 1 });
    mount();
    expect(await screen.findByText("Fix the base unit")).toBeTruthy();
  });

  it("says when nothing is waiting", async () => {
    m.getCleaningGroups.mockResolvedValue({ groups: [], records: 0, confident: 0, runs: 0 });
    mount();
    expect(await screen.findByText("No proposed fixes are waiting")).toBeTruthy();
  });

  it("retries after an error", async () => {
    m.getCleaningGroups.mockRejectedValue(new Error("down"));
    mount();
    expect(await screen.findByText("The queue could not be loaded")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(m.getCleaningGroups).toHaveBeenCalledTimes(2));
  });

  it("approves the confident fixes of a group", async () => {
    m.getCleaningGroups.mockResolvedValue({ groups: [group], records: 12, confident: 9, runs: 1 });
    m.approveGroup.mockResolvedValue({ approved_count: 9 });
    mount();
    fireEvent.click(await screen.findByText("Fix the base unit"));
    fireEvent.click(await screen.findByRole("button", { name: "Approve the confident ones" }));
    await waitFor(() => expect(m.approveGroup).toHaveBeenCalledWith(group, 0.85));
  });
});

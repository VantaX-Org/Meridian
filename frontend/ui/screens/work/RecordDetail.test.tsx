import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { SheetHost, ToastHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import { RecordDetail } from "./RecordDetail";

const m = vi.hoisted(() => ({ getRecord: vi.fn(), postDecide: vi.fn(), getComments: vi.fn(), trail: vi.fn(), reviews: vi.fn() }));
vi.mock("@/lib/api/v2/ledger", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/ledger")>()), getLedgerTrail: m.trail, getDecisionReviews: m.reviews }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));
vi.mock("@/lib/api/v2/work", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/work")>()), getRecord: m.getRecord, postDecide: m.postDecide }));
vi.mock("@/lib/api/v2/roles", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/roles")>()), getComments: m.getComments }));

beforeEach(() => { window.history.replaceState(null, "", "/work"); m.getComments.mockResolvedValue([]); m.trail.mockResolvedValue({ items: [] }); m.reviews.mockResolvedValue({ items: [], next: null, total: 0 }); });
afterEach(() => vi.clearAllMocks());

const issue = { check_id: "MM142", severity: "critical", field: "MEINS", message: "Base unit is not allowed", current_value: "XX", suggestion: { value: "EA" }, why_it_matters: "Orders fail on a wrong unit" };
const record = (extra: Record<string, unknown> = {}) => ({
  name: "Demo bolt", status: "to_fix", assignee_email: "steward@demo.example", issues: [issue], events: [], can: { fix: true }, ...extra,
});

const mount = () => renderWithQuery(<ToastHost><SheetHost sheets={SHEETS} closeLabel="Close"><RecordDetail module="material_master" recordKey="MATNR=100" /></SheetHost></ToastHost>);
const tab = (name: string) => fireEvent.click(screen.getByRole("tab", { name: new RegExp(`^${name}`) }));

describe("RecordDetail", () => {
  it("shows the record overview", async () => {
    m.getRecord.mockResolvedValue(record());
    mount();
    expect(await screen.findByText("Demo bolt")).toBeTruthy();
    expect(screen.getByText("steward@demo.example")).toBeTruthy();
    tab("Why");
    expect(screen.getByText("Orders fail on a wrong unit")).toBeTruthy();
  });

  it("accepts the suggested value from the Fix tab", async () => {
    m.getRecord.mockResolvedValue(record());
    m.postDecide.mockResolvedValue({ updated: 1, action_id: "act-1" });
    mount();
    await screen.findByText("Demo bolt");
    tab("Fix");
    fireEvent.click(screen.getByTestId("fix-primary"));
    await waitFor(() => expect(m.postDecide).toHaveBeenCalledWith([{ module: "material_master", record_key: "MATNR=100", check_id: "MM142", action: "accept", value: undefined }], undefined));
  });

  it("confirms a saved decision even while the refetch after it is still running", async () => {
    m.getRecord.mockResolvedValueOnce(record()).mockReturnValue(new Promise(() => undefined));
    m.postDecide.mockResolvedValue({ updated: 1, action_id: "act-1" });
    mount();
    await screen.findByText("Demo bolt");
    tab("Fix");
    fireEvent.click(screen.getByTestId("fix-primary"));
    expect(await screen.findByText("Your decision is saved.")).toBeTruthy();
  });

  it("asks for the reason before it signs a finding off as not an issue", async () => {
    m.getRecord.mockResolvedValue(record());
    m.postDecide.mockResolvedValue({ updated: 1, action_id: "act-2" });
    mount();
    await screen.findByText("Demo bolt");
    tab("Fix");
    fireEvent.click(screen.getByRole("button", { name: "Not an issue" }));
    const dlg = await screen.findByRole("alertdialog");
    fireEvent.click(within(dlg).getByRole("button", { name: "Not an issue" }));
    expect(m.postDecide).not.toHaveBeenCalled();
    fireEvent.change(within(dlg).getByLabelText("Reason"), { target: { value: "Unit is agreed with the plant" } });
    fireEvent.click(within(dlg).getByRole("button", { name: "Not an issue" }));
    await waitFor(() => expect(m.postDecide).toHaveBeenCalledWith([expect.objectContaining({ check_id: "MM142", action: "not_an_issue", note: "Unit is agreed with the plant" })], undefined));
  });

  it("blocks fixing for a role that cannot fix and says why", async () => {
    m.getRecord.mockResolvedValue(record({ can: { fix: false } }));
    mount();
    await screen.findByText("Demo bolt");
    tab("Fix");
    const b = screen.getByTestId("fix-primary") as HTMLButtonElement;
    expect(b.disabled).toBe(true);
    expect(b.title).toBe("Your role cannot fix records.");
  });

  it("says nothing is left to fix", async () => {
    m.getRecord.mockResolvedValue(record({ issues: [] }));
    mount();
    await screen.findByText("Demo bolt");
    tab("Fix");
    expect(screen.getByText("Nothing to fix here")).toBeTruthy();
  });

  it("retries after an error", async () => {
    m.getRecord.mockRejectedValue(new Error("down"));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    await waitFor(() => expect(m.getRecord).toHaveBeenCalledTimes(2));
  });

  it("shows the decisions on the record and the review banner when a decision needs a second look", async () => {
    m.getRecord.mockResolvedValue(record());
    m.trail.mockResolvedValue({ items: [{ seq: 1, decision: "waive", origin: "steward", actor_label: "Demo steward", approver_label: null, note: null, anchored: true, field: null, value_before: null, value_after: null, decided_at: "2026-12-01T10:00:00Z", snapshot_version_id: null }] });
    m.reviews.mockResolvedValue({ items: [{ id: "r1", kind: "source_edit", status: "open", module: "material_master", record_key: "MATNR=100", check_id: "MM142", changed_fields: [], changed_by: "SAPUSER42", changed_tcode: "MM02", changed_at: "2026-12-03T10:00:00Z", decision: "waive", decided_at: "2026-12-01T10:00:00Z", timing: "after_decision" }], next: null, total: 1 });
    mount();
    expect(await screen.findByText("Accepted the risk")).toBeTruthy();
    expect(await screen.findByText(/Changed by SAPUSER42 with MM02 on/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Review" })).toBeTruthy();
  });
});

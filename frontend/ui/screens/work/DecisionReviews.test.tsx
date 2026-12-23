import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, SheetHost, ToastHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import { DecisionReviews } from "./DecisionReviews";

const m = vi.hoisted(() => ({ list: vi.fn(), summary: vi.fn(), resolve: vi.fn(), trail: vi.fn() }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));
vi.mock("@/lib/api/v2/ledger", async (orig) => ({
  ...(await orig<typeof import("@/lib/api/v2/ledger")>()),
  getDecisionReviews: m.list, getDecisionReviewSummary: m.summary, postResolveReviews: m.resolve, getLedgerTrail: m.trail,
}));

const review = (id: string, extra: Record<string, unknown> = {}) => ({
  id, kind: "input_changed", status: "open", module: "material_master", check_id: "MM-BUOM-001", rule_message: "Base unit is not allowed", grain: "MARA", record_key: `MATNR=${id}`,
  decision: "reject", decided_at: "2026-12-01T10:00:00Z", decided_by: "Demo steward", before_values: { "MARA.MEINS": "EA" }, after_values: { "MARA.MEINS": "KGM" }, changed_fields: ["MARA.MEINS"],
  timing: null, match: null, changed_by: null, changed_tcode: null, changed_at: null, change_count: null, version_id: "b0600000-0000-4000-8000-000000000006", issue_id: null, created_at: "2026-12-02T10:00:00Z", ...extra,
});
const edit = review("E1", { kind: "source_edit", before_values: null, after_values: null, changed_fields: ["MARA.MATKL"], timing: "before_decision", match: "record", changed_by: "SAPUSER42", changed_tcode: "MM02", changed_at: "2026-12-03T10:00:00Z" });

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.history.replaceState(null, "", "/work/queues?fixture=1");
  m.list.mockResolvedValue({ items: [review("A1"), edit], next: null, total: 2 });
  m.summary.mockResolvedValue({ open: { input_changed: 1, source_edit: 1 }, mine: 1, shadow: 0, oldest_at: null });
  m.trail.mockResolvedValue({ items: [{ seq: 1, decision: "reject", origin: "steward", check_id: "MM-BUOM-001", note: "Checked with the plant.", decided_at: "2026-12-01T10:00:00Z" }] });
  m.resolve.mockResolvedValue({ updated: 1, skipped: [] });
});
afterEach(() => { undo(); vi.clearAllMocks(); });

const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><SheetHost sheets={SHEETS} closeLabel="Close"><DecisionReviews /></SheetHost></ToastHost></AletheiaProvider>);

describe("DecisionReviews", () => {
  it("shows a loading state first", () => {
    m.list.mockReturnValue(new Promise(() => undefined));
    mount();
    expect(screen.getByRole("status", { name: "Loading decisions to review" })).toBeTruthy();
  });

  it("says when nothing needs a second look, and names shadow mode", async () => {
    m.list.mockResolvedValue({ items: [], next: null, total: 0 });
    m.summary.mockResolvedValue({ open: { input_changed: 0, source_edit: 0 }, mine: 0, shadow: 3, oldest_at: null });
    mount();
    expect(await screen.findByText("No decision needs a second look")).toBeTruthy();
    expect(await screen.findByText(/Carry-forward is in shadow mode\. 3 decisions would have been reopened/)).toBeTruthy();
  });

  it("offers a retry after an error", async () => {
    m.list.mockRejectedValueOnce(new Error("down"));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("MATNR=A1")).toBeTruthy();
  });

  it("names the user and the transaction of an edit in SAP, and the timing line", async () => {
    mount();
    expect(await screen.findByText("MATNR=A1")).toBeTruthy();
    expect(screen.getByText(/Changed by SAPUSER42 with MM02 on/)).toBeTruthy();
    expect(screen.getByText("This record had already changed in SAP when the decision was made.")).toBeTruthy();
  });

  it("says so when an edit has no change document", async () => {
    m.list.mockResolvedValue({ items: [{ ...edit, changed_by: null, changed_tcode: null, changed_at: null }], next: null, total: 1 });
    mount();
    expect(await screen.findByText("Changed in SAP, no change document")).toBeTruthy();
  });

  it("filters by the chip and by Mine", async () => {
    mount();
    await screen.findByText("MATNR=A1");
    fireEvent.click(screen.getByRole("button", { name: /Edited in SAP/ }));
    await waitFor(() => expect(m.list).toHaveBeenLastCalledWith(expect.objectContaining({ kind: "source_edit" })));
    fireEvent.click(screen.getByRole("button", { name: /Mine/ }));
    await waitFor(() => expect(m.list).toHaveBeenLastCalledWith(expect.objectContaining({ mine: true })));
  });

  it("preselects the chip from the review parameter", async () => {
    window.history.replaceState(null, "", "/work/queues?fixture=1&review=input_changed");
    mount();
    await waitFor(() => expect(m.list).toHaveBeenCalledWith(expect.objectContaining({ kind: "input_changed" })));
  });

  it("keeps a decision only with a reason", async () => {
    mount();
    await screen.findByText("MATNR=A1");
    fireEvent.click(screen.getAllByRole("checkbox", { name: "Select row" })[0]);
    fireEvent.click(await screen.findByRole("button", { name: "Keep the decision" }));
    const dlg = await screen.findByRole("alertdialog");
    fireEvent.click(within(dlg).getByRole("button", { name: "Keep the decision" }));
    expect(await within(dlg).findByRole("alert")).toBeTruthy();
    expect(m.resolve).not.toHaveBeenCalled();
    fireEvent.change(within(dlg).getByRole("textbox"), { target: { value: "Still right" } });
    fireEvent.click(within(dlg).getByRole("button", { name: "Keep the decision" }));
    await waitFor(() => expect(m.resolve).toHaveBeenCalledWith(["A1"], "confirm", "Still right"));
  });

  it("opens the sheet with before and after values, the note and the three actions", async () => {
    mount();
    fireEvent.click(await screen.findByText("MATNR=E1"));
    expect(await screen.findByText("The values of an edit in SAP are not kept. Open the record to see what it holds now.")).toBeTruthy();
    expect(await screen.findByText("Checked with the plant.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Take the decision back" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Not relevant" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Keep the decision" }));
    expect(await screen.findByText("Give a reason to keep the decision.")).toBeTruthy();
  });

  it("shows changed fields side by side for a value change and takes the decision back", async () => {
    mount();
    fireEvent.click(await screen.findByText("MATNR=A1"));
    expect(await screen.findByText("KGM")).toBeTruthy();
    expect(screen.getByText("Changed")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Not relevant" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Take the decision back" }));
    await waitFor(() => expect(m.resolve).toHaveBeenCalledWith(["A1"], "revise", ""));
  });
});

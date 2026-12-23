import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, SheetHost, ToastHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import { DecisionTrail, ReviewBanner } from "./DecisionTrail";

const m = vi.hoisted(() => ({ trail: vi.fn(), list: vi.fn() }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));
vi.mock("@/lib/api/v2/ledger", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/ledger")>()), getLedgerTrail: m.trail, getDecisionReviews: m.list, getLedgerHead: vi.fn() }));

const row = (seq: number, extra: Record<string, unknown> = {}) => ({
  seq, decision: "reject", origin: "steward", reason: null, module: "material_master", check_id: "MM-BUOM-001", grain: "MARA", record_key: "MATNR=1", field_set: [], field: null,
  value_before: null, value_after: null, note: null, anchored: true, snapshot_version_id: "b0600000-0000-4000-8000-000000000006", rule_hash: null, actor_label: "Demo steward", approver_label: null,
  decided_at: "2026-12-01T10:00:00Z", row_hash: "x", ...extra,
});

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/?fixture=1"); });
afterEach(() => { undo(); vi.clearAllMocks(); });
const mount = (ui: React.ReactElement) => renderWithQuery(<AletheiaProvider><ToastHost><SheetHost sheets={SHEETS} closeLabel="Close">{ui}</SheetHost></ToastHost></AletheiaProvider>);

describe("DecisionTrail", () => {
  it("loads, then lists each decision in words with who, approver, note and the fix values", async () => {
    m.trail.mockResolvedValue({ items: [
      row(1, { decision: "fix_value", origin: "approval", field: "MARA.MEINS", value_before: "PCE", value_after: "EA", approver_label: "Aisha", anchored: false, note: "Per the item master" }),
      row(2, { decision: "waive" }), row(3, { decision: "withdraw" }), row(4, { decision: "reopen", origin: "input_changed", actor_label: "system" }), row(5, { origin: "carry" }),
    ] });
    mount(<DecisionTrail module="material_master" recordKey="MATNR=1" />);
    expect(screen.getByRole("status", { name: "Loading the decisions" })).toBeTruthy();
    expect(await screen.findByText("Fix value approved")).toBeTruthy();
    for (const w of ["Accepted the risk", "Taken back", "Reopened: values changed", "Carried into run b0600000"]) expect(screen.getByText(w)).toBeTruthy();
    expect(screen.getByText(/Demo steward, approved by Aisha\. MARA\.MEINS: PCE to EA\. Per the item master/)).toBeTruthy();
    expect(screen.getAllByText("Not tied to values")).toHaveLength(1);
  });

  it("says when there is no decision", async () => {
    m.trail.mockResolvedValue({ items: [] });
    mount(<DecisionTrail module="material_master" recordKey="MATNR=1" />);
    expect(await screen.findByText("No decision on this record yet")).toBeTruthy();
  });

  it("offers a retry after an error", async () => {
    m.trail.mockRejectedValueOnce(new Error("down")).mockResolvedValue({ items: [row(1)] });
    mount(<DecisionTrail module="material_master" recordKey="MATNR=1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Signed off as not an issue")).toBeTruthy();
  });
});

describe("ReviewBanner", () => {
  const edit = { id: "r1", kind: "source_edit", status: "open", module: "material_master", check_id: "C", rule_message: null, grain: "MARA", record_key: "MATNR=1", decision: "reject", decided_at: "2026-12-01T10:00:00Z", decided_by: "x",
    before_values: null, after_values: null, changed_fields: [], timing: "after_decision", match: "record", changed_by: "SAPUSER42", changed_tcode: "MM02", changed_at: "2026-12-03T10:00:00Z", change_count: 1, version_id: null, issue_id: null, created_at: "2026-12-03T10:00:00Z" };

  it("names the user and transaction and offers the review", async () => {
    m.list.mockResolvedValue({ items: [edit], next: null, total: 1 });
    m.trail.mockResolvedValue({ items: [] });
    mount(<ReviewBanner module="material_master" recordKey="MATNR=1" />);
    expect(await screen.findByText(/Changed by SAPUSER42 with MM02 on .*, after this was signed off\./)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Review" }));
    expect(await screen.findByRole("button", { name: "Keep the decision" })).toBeTruthy();
  });

  it("is silent when the record has no open review, and says when it could not check", async () => {
    m.list.mockResolvedValue({ items: [{ ...edit, record_key: "OTHER" }], next: null, total: 1 });
    const { container, unmount } = mount(<ReviewBanner module="material_master" recordKey="MATNR=1" />);
    await Promise.resolve();
    await new Promise((r) => setTimeout(r, 20));
    expect(container.querySelector(".mx-banner")).toBeNull();
    unmount();
    m.list.mockRejectedValue(new Error("down"));
    mount(<ReviewBanner module="material_master" recordKey="MATNR=1" />);
    expect(await screen.findByText("Open reviews could not be checked.")).toBeTruthy();
  });
});

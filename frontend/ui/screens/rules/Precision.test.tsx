import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, SheetHost, ToastHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import { Precision } from "./Precision";

const m = vi.hoisted(() => ({ list: vi.fn(), detail: vi.fn(), confirm: vi.fn(), restore: vi.fn(), dismiss: vi.fn(), policy: vi.fn(), put: vi.fn() }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));
vi.mock("@/lib/api/v2/rule-precision", async (orig) => ({
  ...(await orig<typeof import("@/lib/api/v2/rule-precision")>()),
  getRulePrecision: m.list, getRulePrecisionOf: m.detail, confirmDemotion: m.confirm, restoreDemotion: m.restore, dismissDemotion: m.dismiss, getPrecisionPolicy: m.policy, putPrecisionPolicy: m.put,
}));

const policy = (floor: number | null) => ({ floor, min_decisions: 30, confidence: 0.95, min_actors: 2, bulk_cap: 200, agreed_by_label: floor ? "Aisha Dlamini" : null, agreed_at: floor ? "2026-12-01T10:00:00Z" : null, suggested_floor: 0.8, target: 0.9 });
const rule = (id: string, o: Record<string, unknown> = {}) => ({
  check_id: id, module: "material_master", severity: "high", message: `Message of ${id}`, revision: 2, rule_hash: "abc", real: 9, reject: 31, queue_real: 0, n_eff: 40, actors: 3,
  precision: 0.225, wilson_low: 0.12, wilson_high: 0.38, rated: true, state: "proposed", open_undecided: 4, has_tuning_proposal: false, computed_at: null, ...o,
});
const demotion = (state: string) => ({ id: "dm-1", check_id: "MM-PRP-001", state, restore_reason: null, floor: 0.8, precision: 0.2, wilson_low: 0.1, wilson_high: 0.3, n_eff: 40, actors: 3, proposed_because: "x", decided_by_label: null, note: null, created_at: "2026-12-02T10:00:00Z", ended_at: null });

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.history.replaceState(null, "", "/rules?fixture=1");
  m.list.mockResolvedValue({ policy: policy(0.8), mode: "on", items: [rule("MM-PRP-001"), rule("MM-ADV-001", { state: "advisory" }), rule("MM-OKK-001", { state: "measured", precision: 0.95, wilson_low: 0.9, wilson_high: 0.99, reject: 1, real: 39, open_undecided: 0 })], next: null });
  m.detail.mockResolvedValue({ rule: rule("MM-PRP-001"), revisions: [], demotions: [demotion("proposed")] });
  m.policy.mockResolvedValue(policy(null));
  m.confirm.mockResolvedValue(demotion("advisory")); m.restore.mockResolvedValue(demotion("restored")); m.dismiss.mockResolvedValue(demotion("dismissed")); m.put.mockResolvedValue(policy(0.8));
});
afterEach(() => { undo(); vi.clearAllMocks(); });
const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><SheetHost sheets={SHEETS} closeLabel="Close"><Precision /></SheetHost></ToastHost></AletheiaProvider>);

describe("Precision", () => {
  it("shows a loading state first", () => {
    m.list.mockReturnValue(new Promise(() => undefined));
    mount();
    expect(screen.getAllByRole("status", { name: "Loading rule precision" }).length).toBeGreaterThan(0);
  });

  it("says when no rule has been judged", async () => {
    m.list.mockResolvedValue({ policy: policy(null), mode: "shadow", items: [], next: null });
    mount();
    expect(await screen.findByText("No rule has been judged yet")).toBeTruthy();
  });

  it("offers a retry after an error", async () => {
    m.list.mockRejectedValueOnce(new Error("down"));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("MM-PRP-001")).toBeTruthy();
  });

  it("with no floor agreed says nothing is demoted and shows no demotion state", async () => {
    m.list.mockResolvedValue({ policy: policy(null), mode: "shadow", items: [rule("MM-PRP-001"), rule("MM-ADV-001", { state: "advisory" })], next: null });
    mount();
    expect(await screen.findByText("No precision floor is agreed. Rules are measured and nothing is demoted.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Agree a floor" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Confirm as advisory" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Restore" })).toBeNull();
  });

  it("shows the agreed floor and, in shadow mode, that nothing was changed", async () => {
    m.list.mockResolvedValue({ policy: policy(0.8), mode: "shadow", items: [rule("MM-SHD-001", { state: "shadow" }), rule("MM-OKK-001", { state: "measured" })], next: null });
    mount();
    expect(await screen.findByText(/Floor 80%, agreed by Aisha Dlamini on/)).toBeTruthy();
    expect(screen.getByText("Shadow mode: 1 rules would be advisory. Nothing was changed.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Change" })).toBeTruthy();
  });

  it("marks a critical rule as a proposal that needs approval", async () => {
    m.list.mockResolvedValue({ policy: policy(0.8), mode: "on", items: [rule("MM-CRT-001", { severity: "critical" })], next: null });
    mount();
    expect(await screen.findByText("Proposal, needs approval")).toBeTruthy();
  });

  it("filters by state chip and confirms a proposal as advisory", async () => {
    mount();
    await screen.findByText("MM-PRP-001");
    fireEvent.click(screen.getByRole("button", { name: /Advisory/ }));
    await waitFor(() => expect(screen.queryByText("MM-PRP-001")).toBeNull());
    fireEvent.click(screen.getByRole("button", { name: /Advisory/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Confirm as advisory" }));
    await waitFor(() => expect(m.confirm).toHaveBeenCalledWith("dm-1"));
  });

  it("asks for a reason before restoring", async () => {
    m.detail.mockResolvedValue({ rule: rule("MM-ADV-001"), revisions: [], demotions: [{ ...demotion("advisory"), check_id: "MM-ADV-001" }] });
    mount();
    await screen.findByText("MM-ADV-001");
    fireEvent.click(screen.getByRole("button", { name: "Restore" }));
    const dlg = await screen.findByRole("alertdialog");
    fireEvent.click(within(dlg).getByRole("button", { name: "Restore" }));
    expect(await within(dlg).findByRole("alert")).toBeTruthy();
    expect(m.restore).not.toHaveBeenCalled();
    fireEvent.change(within(dlg).getByRole("textbox"), { target: { value: "Rule was fixed" } });
    fireEvent.click(within(dlg).getByRole("button", { name: "Restore" }));
    await waitFor(() => expect(m.restore).toHaveBeenCalledWith("dm-1", "Rule was fixed"));
  });

  it("opens the policy sheet with the suggested 80 percent, 30 decisions, 95 percent and two people, and saves only on Save", async () => {
    m.list.mockResolvedValue({ policy: policy(null), mode: "shadow", items: [rule("MM-OKK-001", { state: "measured" })], next: null });
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Agree a floor" }));
    const floor = (await screen.findByLabelText("Precision floor (%)")) as HTMLInputElement;
    expect(floor.value).toBe("80");
    expect((screen.getByLabelText("Decisions needed before a rule is rated") as HTMLInputElement).value).toBe("30");
    expect((screen.getByLabelText("Confidence (%)") as HTMLInputElement).value).toBe("95");
    expect((screen.getByLabelText("People who must have decided") as HTMLInputElement).value).toBe("2");
    expect(m.put).not.toHaveBeenCalled();
    fireEvent.change(floor, { target: { value: "30" } });
    expect(await screen.findByText("Between 50 and 90.")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Agree the floor" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(floor, { target: { value: "85" } });
    fireEvent.click(screen.getByRole("button", { name: "Agree the floor" }));
    await waitFor(() => expect(m.put).toHaveBeenCalledWith({ floor: 0.85, min_decisions: 30, confidence: 0.95, min_actors: 2, bulk_cap: 200 }));
  });
});

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, SheetHost, ToastHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import { TeachQueue } from "./TeachQueue";

const m = vi.hoisted(() => ({ list: vi.fn(), summary: vi.fn(), verdict: vi.fn(), decide: vi.fn() }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));
vi.mock("@/lib/api/v2/rule-precision", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/rule-precision")>()), getReviewQueue: m.list, getReviewQueueSummary: m.summary, postQueueVerdict: m.verdict }));
vi.mock("@/lib/api/v2/work", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/work")>()), postDecide: m.decide }));

const item = (id: string, reason: string, o: Record<string, unknown> = {}) => ({ id, issue_id: `i-${id}`, check_id: "SD-CRD-001", rule_message: "Credit limit is zero", module: "sd_customer_master", record_key: `KUNNR=${id}`, stratum: "ZAF", reason, field_values: { "KNKK.KLIMK": "0" }, assigned_to: null, created_at: "2026-12-01T10:00:00Z", ...o });

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.history.replaceState(null, "", "/work/queues?fixture=1");
  m.list.mockResolvedValue({ items: [item("A1", "unrated"), item("B2", "near_floor"), item("C3", "stratum"), item("D4", "recheck")], next: null, total: 4 });
  m.summary.mockResolvedValue({ pending: 4, mine: 1, rules: 1, by_reason: { unrated: 1, near_floor: 1, stratum: 1, recheck: 1 } });
  m.verdict.mockResolvedValue({ updated: 1, skipped: [] });
  m.decide.mockResolvedValue({ updated: 1, draft_batch_id: null });
});
afterEach(() => { undo(); vi.clearAllMocks(); });
const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><SheetHost sheets={SHEETS} closeLabel="Close"><TeachQueue /></SheetHost></ToastHost></AletheiaProvider>);

describe("TeachQueue", () => {
  it("shows a loading state first", () => {
    m.list.mockReturnValue(new Promise(() => undefined));
    mount();
    expect(screen.getByRole("status", { name: "Loading records to judge" })).toBeTruthy();
  });

  it("says when no record needs judging", async () => {
    m.list.mockResolvedValue({ items: [], next: null, total: 0 });
    mount();
    expect(await screen.findByText("No record needs judging")).toBeTruthy();
  });

  it("offers a retry after an error", async () => {
    m.list.mockRejectedValueOnce(new Error("down"));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("KUNNR=A1")).toBeTruthy();
  });

  it("names the header counts and why each record was chosen", async () => {
    mount();
    expect(await screen.findByText("4 records to judge across 1 rules")).toBeTruthy();
    expect(screen.getByText("Rule not rated yet")).toBeTruthy();
    expect(screen.getByText("Close to the floor")).toBeTruthy();
    expect(screen.getByText("Few reviews for ZAF")).toBeTruthy();
    expect(screen.getByText("Advisory rule being rechecked")).toBeTruthy();
  });

  it("preselects the rule from the teach parameter and the Mine chip", async () => {
    window.history.replaceState(null, "", "/work/queues?fixture=1&teach=SD-CRD-001");
    mount();
    await waitFor(() => expect(m.list).toHaveBeenCalledWith(expect.objectContaining({ check_id: "SD-CRD-001" })));
    fireEvent.click(await screen.findByRole("button", { name: /Mine/ }));
    await waitFor(() => expect(m.list).toHaveBeenLastCalledWith(expect.objectContaining({ mine: true })));
  });

  it("judges a record a real issue", async () => {
    mount();
    await screen.findByText("KUNNR=A1");
    fireEvent.click(screen.getAllByRole("checkbox", { name: "Select row" })[0]);
    fireEvent.click(await screen.findByRole("button", { name: "Real issue" }));
    await waitFor(() => expect(m.verdict).toHaveBeenCalledWith(["A1"], "real"));
  });

  it("asks for a reason for not an issue and for cannot judge", async () => {
    mount();
    await screen.findByText("KUNNR=A1");
    fireEvent.click(screen.getAllByRole("checkbox", { name: "Select row" })[0]);
    fireEvent.click(await screen.findByRole("button", { name: "Not an issue" }));
    let dlg = await screen.findByRole("alertdialog");
    fireEvent.click(within(dlg).getByRole("button", { name: "Not an issue" }));
    expect(await within(dlg).findByRole("alert")).toBeTruthy();
    expect(m.decide).not.toHaveBeenCalled();
    fireEvent.change(within(dlg).getByRole("textbox"), { target: { value: "Limit is intended" } });
    fireEvent.click(within(dlg).getByRole("button", { name: "Not an issue" }));
    await waitFor(() => expect(m.decide).toHaveBeenCalledWith([expect.objectContaining({ record_key: "KUNNR=A1", action: "not_an_issue", note: "Limit is intended" })]));
    fireEvent.click(screen.getAllByRole("checkbox", { name: "Select row" })[1]);
    fireEvent.click(await screen.findByRole("button", { name: "Cannot judge" }));
    dlg = await screen.findByRole("alertdialog");
    fireEvent.change(within(dlg).getByRole("textbox"), { target: { value: "No access" } });
    fireEvent.click(within(dlg).getByRole("button", { name: "Cannot judge" }));
    await waitFor(() => expect(m.verdict).toHaveBeenCalledWith(["B2"], "skip", "No access"));
  });
});

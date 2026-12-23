import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AdvisoryBanner, RulePrecisionCard } from "./RulePrecisionCard";

const m = vi.hoisted(() => ({ detail: vi.fn() }));
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));
vi.mock("@/lib/api/v2/rule-precision", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/rule-precision")>()), getRulePrecisionOf: m.detail }));

const rule = { check_id: "R1", module: "material_master", severity: "high", message: "m", revision: 2, rule_hash: "h", real: 9, reject: 31, queue_real: 0, n_eff: 40, actors: 3, precision: 0.225, wilson_low: 0.12, wilson_high: 0.38, rated: true, state: "advisory", open_undecided: 0, has_tuning_proposal: false, computed_at: null };
const dem = (state: string, o: Record<string, unknown> = {}) => ({ id: state, check_id: "R1", state, restore_reason: null, floor: 0.8, precision: 0.225, wilson_low: 0.12, wilson_high: 0.38, n_eff: 40, actors: 3, proposed_because: "x", decided_by_label: null, note: null, created_at: "2026-12-02T10:00:00Z", ended_at: "2026-12-10T10:00:00Z", ...o });

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/?fixture=1"); });
afterEach(() => { undo(); vi.clearAllMocks(); });

describe("RulePrecisionCard", () => {
  it("loads, then shows the interval in words, per-revision list and the demotion history in words", async () => {
    m.detail.mockResolvedValue({ rule, revisions: [{ revision: 2, rule_hash: "h", source: "shipped", tenant_version: null, first_seen_at: "2026-11-01T10:00:00Z", real: 9, reject: 31, precision: 0.225 }], demotions: [dem("advisory"), dem("restored", { restore_reason: "rule_changed" })] });
    renderWithQuery(<RulePrecisionCard checkId="R1" />);
    expect(screen.getByRole("status", { name: "Loading rule precision" })).toBeTruthy();
    expect(await screen.findAllByText(/Precision 23%, between 12% and 38%/)).toBeTruthy();
    expect(screen.getByText(/Made advisory on .*: 31 of 40 judged not an issue/)).toBeTruthy();
    expect(screen.getByText(/Restored on .*: the rule changed/)).toBeTruthy();
  });

  it("says Not judged yet for a rule that never ran (404) and for one with no decisions", async () => {
    m.detail.mockRejectedValueOnce(Object.assign(new Error("nf"), { response: { status: 404 } }));
    const a = renderWithQuery(<RulePrecisionCard checkId="R1" />);
    expect(await screen.findByText("Not judged yet")).toBeTruthy();
    a.unmount();
    m.detail.mockResolvedValue({ rule: { ...rule, real: 0, reject: 0, rated: false, precision: null }, revisions: [], demotions: [] });
    renderWithQuery(<RulePrecisionCard checkId="R2" />);
    expect(await screen.findByText("Not judged yet")).toBeTruthy();
  });

  it("offers a retry after an error", async () => {
    m.detail.mockRejectedValueOnce(new Error("down")).mockResolvedValue({ rule, revisions: [], demotions: [] });
    renderWithQuery(<RulePrecisionCard checkId="R1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("No demotion has happened to this rule.")).toBeTruthy();
  });
});

describe("AdvisoryBanner", () => {
  it("says since when the rule is advisory and that it still runs", async () => {
    m.detail.mockResolvedValue({ rule, revisions: [], demotions: [dem("advisory", { ended_at: null })] });
    renderWithQuery(<AdvisoryBanner checkId="R1" />);
    expect(await screen.findByText(/Advisory since .*\. It still runs\. It does not count in the score\./)).toBeTruthy();
  });
});

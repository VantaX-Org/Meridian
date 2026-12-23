import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Promotion } from "./Promotion";

vi.mock("./gateQueries", () => ({
  useGateReviews: () => ({ items: [], open: 0, available: false, find: () => null, q: {} }),
  useGate: () => ({ items: [], open: 0, available: false, find: () => null, mode: "enforce", blocks: () => false }),
  useGateMode: () => ({ data: undefined }),
  useGateReview: () => ({ data: undefined }),
}));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

const s = vi.hoisted(() => ({ mods: {} as Record<string, unknown>, refetch: vi.fn(), apply: vi.fn(), anyway: vi.fn() }));
const ok = (data: unknown) => ({ isLoading: false, isError: false, data, refetch: s.refetch });
const th = { min_populated_pct: 80, max_failure_rate: 0.05, min_records: 100, drift_delta: 0.1 };
const rule = (id: string, bucket: string) => ({ id, field: "MTART", field_text: "Material type", check_class: "null", severity: "high", message: `${id} message`, reference_key: null, bucket, reason: "ok", failing: 1, total: 100, rate: 0.01, promoted: false });

vi.mock("@/lib/api/v2/rule-promotion", () => ({ applyPromotion: s.apply, promoteAnyway: s.anyway, putPromotionThresholds: vi.fn(), revertPromotion: vi.fn() }));
vi.mock("./queries", () => ({
  usePromotionModules: () => s.mods,
  usePromotionPreview: () => ok({ module: "material_master", version_id: "r1", thresholds: th, counts: { promote: 1, review: 1, skip_unused: 0, needs_value_set: 0 }, promoted: 0, drift: [], rules: [rule("GEN1", "promote"), rule("GEN2", "review")], narrative: "One rule is ready." }),
  usePromotionThresholds: () => ok({ ...th, defaults: th }),
  useAct: (fn: (a: unknown) => unknown) => ({ mutate: (a: unknown) => fn(a), isPending: false }),
}));

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.history.replaceState(null, "", "/rules/promotion?fixture=1");
  s.apply.mockClear(); s.anyway.mockClear(); s.refetch.mockClear();
  s.mods = ok({ modules: [{ module: "material_master", generated: 2, promoted: 0, summary: null, evaluated_at: "2026-12-01T00:00:00Z" }] });
});
afterEach(() => undo());

const page = () => render(<QueryClientProvider client={new QueryClient()}><AletheiaProvider><Promotion /></AletheiaProvider></QueryClientProvider>);

describe("Promotion", () => {
  it("shows the evidence and switches on the ready rules", async () => {
    page();
    expect(screen.getByText("One rule is ready.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Switch on the ready rules" }));
    await waitFor(() => expect(s.apply).toHaveBeenCalledWith("material_master"));
  });

  it("switches review rules on by hand only with a reason", () => {
    page();
    const btn = screen.getByRole("button", { name: "Switch on 1 rules anyway" }) as HTMLButtonElement;
    expect(btn.title).toBe("Enter a reason first.");
    fireEvent.change(screen.getByLabelText("Reason for switching on by hand"), { target: { value: "Demo Approver checked it" } });
    fireEvent.click(btn);
    expect(s.anyway).toHaveBeenCalledWith("material_master", ["GEN2"], "Demo Approver checked it");
  });

  it("says when no object has generated rules", () => {
    s.mods = ok({ modules: [] });
    page();
    expect(screen.getByText("No object has generated rules")).toBeTruthy();
  });

  it("retries when promotion could not be loaded", () => {
    s.mods = { isLoading: false, isError: true, data: undefined, refetch: s.refetch };
    page();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(s.refetch).toHaveBeenCalled();
  });
});

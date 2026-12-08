import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { stubLayout } from "@/ui/testing/layout-stub";
import { PackEvidence } from "./PackEvidence";

const s = vi.hoisted(() => ({ q: {} as Record<string, unknown>, open: [] as boolean[] }));
vi.mock("@/lib/v2/step10-queries", () => ({ usePolicyEvidence: (_id: string, _run: string | null, open: boolean) => { s.open.push(open); return s.q; } }));
vi.mock("@/lib/v2/runs-queries", () => ({ useVersionsPage: () => ({ data: { versions: [] } }) }));

const rule = { check_id: "MM142", name: "Material type set", module: "material_master", severity: "high", measured: true, pass_rate: 0.9, failing_records: 10, total_records: 100 };

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); s.open = []; s.q = { isLoading: false, isError: false, data: undefined }; });
afterEach(() => undo());

const open = () => {
  render(<PackEvidence packId="p1" name="Demo pack" />);
  expect(s.open.at(-1)).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "Show evidence" }));
  expect(s.open.at(-1)).toBe(true);
};

describe("PackEvidence", () => {
  it("shows each class with its breach state and the rules that evidence it", () => {
    s.q = { isLoading: false, isError: false, data: { classes: [{ id: "C1", label: "Valid material type", authority: "Demo policy", breached: true, rules: [rule] }] } };
    open();
    expect(screen.getByText("Breached")).toBeTruthy();
    expect(screen.getByText("MM142")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Hide evidence" }));
    expect(screen.getByRole("button", { name: "Show evidence" })).toBeTruthy();
  });

  it("says when the pack has no classes", () => {
    s.q = { isLoading: false, isError: false, data: { classes: [] } };
    open();
    expect(screen.getByText("This pack has no classes.")).toBeTruthy();
  });

  it("says when a class has no evidence yet", () => {
    s.q = { isLoading: false, isError: false, data: { classes: [{ id: "C1", label: "Valid material type", authority: "Demo policy", breached: false, rules: [] }] } };
    open();
    expect(screen.getByText("Not breached")).toBeTruthy();
    expect(screen.getByText("No rule evidences this class yet.")).toBeTruthy();
  });

  it("says the evidence could not be read on a failed read", () => {
    s.q = { isLoading: false, isError: true, data: undefined };
    open();
    expect(screen.getByText("The evidence could not be read.")).toBeTruthy();
  });
});

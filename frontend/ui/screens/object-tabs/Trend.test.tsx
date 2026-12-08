import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { stubLayout } from "@/ui/testing/layout-stub";
import { MODULE, fakeRun, head, q, renderTab } from "./testkit";
import { Trend } from "./Trend";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const s = vi.hoisted(() => ({ tl: {} as Record<string, unknown>, ch: {} as Record<string, unknown> }));
vi.mock("@/lib/v2/object-queries", async (orig) => ({ ...(await orig<object>()), useTimeline: () => s.tl, useChangedChecks: () => s.ch }));

const run = (id: string, score: number) => ({ id, run_at: "2026-12-01T08:00:00Z", objects: { [MODULE]: { score } } });
const check = { check_id: "MAT_001", module: MODULE, severity: "high", message: "Material group blank", v1_affected: 2, v2_affected: 9 };

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); });
afterEach(() => undo());

describe("Trend tab", () => {
  it("shows the score now, the run before and the changed rules", () => {
    s.tl = q({ runs: [run("v1", 70), run("v2", 80)] });
    s.ch = q({ newly_failing: [check], fixed: [], worse: [], better: [] });
    renderTab(<Trend o={fakeRun({ run: head("v2", 80), previous: head("v1", 70) })} system="s1" module={MODULE} />);
    expect(screen.getByText("Score now")).toBeTruthy();
    expect(screen.getByText("Run before")).toBeTruthy();
    expect(screen.getAllByText("Newly failing").length).toBeGreaterThan(0);
  });

  it("says when no rule changed", () => {
    s.tl = q({ runs: [] });
    s.ch = q(undefined);
    renderTab(<Trend o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getByText("No rule changed between these two runs.")).toBeTruthy();
    expect(screen.getByText("This is the first run, so there is nothing to compare.")).toBeTruthy();
  });

  it("shows loading, and an error whose retry refetches", () => {
    s.ch = q(undefined);
    s.tl = q(undefined, { isLoading: true });
    const { unmount } = renderTab(<Trend o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getByLabelText("Loading the trend")).toBeTruthy();
    unmount();
    s.tl = q(undefined, { isError: true });
    renderTab(<Trend o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getByText("The trend could not be loaded.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(s.tl.refetch).toHaveBeenCalled();
  });
});

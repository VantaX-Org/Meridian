import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { stubLayout } from "@/ui/testing/layout-stub";
import type { ReadinessCell } from "@/lib/api/v2/object";
import { MODULE, fakeRun, q, renderTab } from "./testkit";
import { Readiness } from "./Readiness";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const s = vi.hoisted(() => ({ r: {} as Record<string, unknown> }));
vi.mock("@/lib/v2/object-queries", async (orig) => ({ ...(await orig<object>()), useReadiness: () => s.r }));
vi.mock("./TopFixes", () => ({ TopFixesCard: () => <p>top fixes</p> }));

const cell = (wave: string, verdict: ReadinessCell["verdict"], module = MODULE): ReadinessCell => ({ module, wave, verdict, blocker_count: verdict === "go" ? 0 : 3, dqs: 80, score: 80, records_blocked: 5, threshold: 85 });

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); });
afterEach(() => undo());

describe("Readiness tab", () => {
  it("shows the waves of this object only", () => {
    s.r = q({ cells: [cell("Wave 1", "go"), cell("Wave 2", "no_go"), cell("Wave 9", "go", "fi_gl")], configured: true });
    renderTab(<Readiness o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getByText("1 of 2 waves are ready for this object.")).toBeTruthy();
    expect(screen.getByText("top fixes")).toBeTruthy();
  });

  it("links to the load plan when the object is in no wave", () => {
    s.r = q({ cells: [], configured: true });
    renderTab(<Readiness o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getByText("This object is not planned into a wave yet.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Open the load plan" }).getAttribute("href")).toContain("/load/plan");
  });

  it("shows loading, and an error whose retry refetches", () => {
    s.r = q(undefined, { isLoading: true });
    const { unmount } = renderTab(<Readiness o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getByLabelText("Loading readiness")).toBeTruthy();
    unmount();
    s.r = q(undefined, { isError: true });
    renderTab(<Readiness o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getByText("Readiness could not be loaded.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(s.r.refetch).toHaveBeenCalled();
  });
});

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { stubLayout } from "@/ui/testing/layout-stub";
import { push } from "@/ui/testing/nav-store";
import { MODULE, fakeRun, head, renderTab } from "./testkit";
import { Runs } from "./Runs";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); push.mockClear(); window.history.replaceState(null, "", "/o/s1/material_master/runs"); });
afterEach(() => undo());

describe("Runs tab", () => {
  it("lists the runs and opens the one picked", () => {
    renderTab(<Runs o={fakeRun({ heads: [head("v1", 71.2), head("v2", 80.4, { run_number: 2 })] })} system="s1" module={MODULE} />);
    expect(screen.getByText("All runs")).toBeTruthy();
    fireEvent.click(screen.getAllByRole("row").find((r) => r.textContent?.includes("Run v2"))!);
    expect(push).toHaveBeenCalledWith("/o/s1/material-master/runs?run=v2");
  });

  it("says when the object has no runs", () => {
    renderTab(<Runs o={fakeRun({ heads: [head("v1", 70, { dqs_summary: null })] })} system="s1" module={MODULE} />);
    expect(screen.getByText("This object has no runs yet.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Go to Home" })).toBeTruthy();
  });

  it("shows loading, then an error whose retry refetches the runs", () => {
    const { unmount } = renderTab(<Runs o={fakeRun({ runsLoading: true })} system="s1" module={MODULE} />);
    expect(screen.getByLabelText("Loading runs")).toBeTruthy();
    unmount();
    const o = fakeRun({ runsError: true });
    renderTab(<Runs o={o} system="s1" module={MODULE} />);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(o.refetchRuns).toHaveBeenCalled();
  });
});

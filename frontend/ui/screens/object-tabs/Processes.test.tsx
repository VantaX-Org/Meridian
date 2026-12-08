import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { stubLayout } from "@/ui/testing/layout-stub";
import { MODULE, fakeRun, q, renderTab } from "./testkit";
import { Processes } from "./Processes";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const s = vi.hoisted(() => ({ p: {} as Record<string, unknown> }));
vi.mock("@/lib/v2/mdm-queries", async (orig) => ({ ...(await orig<object>()), useProcessDocument: () => s.p }));

const doc = [{ l1_id: "P2P", l1_name: "Procure to pay", l2_groups: [{ l2_name: "Purchasing", l3_processes: [{ l3_name: "Orders", l4_subprocesses: [
  { l4_id: "P2P-1", l4_name: "Create order", tcode: "ME21N", description: "", step_status: "red", activities: [] },
  { l4_id: "P2P-2", l4_name: "Release order", tcode: "ME29N", description: "", step_status: "green", activities: [] },
] }] }] }];

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); });
afterEach(() => undo());

describe("Processes tab", () => {
  it("lists the steps with the blocked count and links to the designer", () => {
    s.p = q({ processes: doc });
    renderTab(<Processes o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getByText("1 of 2 process steps are blocked.")).toBeTruthy();
    expect(screen.getAllByText("Create order").length).toBeGreaterThan(0);
    expect(screen.getByRole("link", { name: "Open the process designer" }).getAttribute("href")).toContain("/processes/design");
  });

  it("says when no step touches the object, and when no definition exists", () => {
    s.p = q({ processes: [] });
    const { unmount } = renderTab(<Processes o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getByText("No process step touches this object.")).toBeTruthy();
    unmount();
    s.p = q({ processes: [], reason: "none" });
    renderTab(<Processes o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getByText("No process definition exists for this object yet.")).toBeTruthy();
  });

  it("shows loading, and an error whose retry refetches", () => {
    s.p = q(undefined, { isLoading: true });
    const { unmount } = renderTab(<Processes o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getByLabelText("Loading processes")).toBeTruthy();
    unmount();
    s.p = q(undefined, { isError: true });
    renderTab(<Processes o={fakeRun()} system="s1" module={MODULE} />);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(s.p.refetch).toHaveBeenCalled();
  });
});

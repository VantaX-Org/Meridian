import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetRequestsFixture } from "@/lib/api/v2/fixtures/requests";
import type { TaskRow } from "@/lib/api/v2/requests";
import { WorkflowsScreen } from "./WorkflowsScreen";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const s = vi.hoisted(() => ({ mode: "real" as "real" | "empty" | "fail", calls: 0, can: true, decide: vi.fn(async () => ({})) }));
const task = { id: "T-1", object_kind: "change_request", object_id: "CR-1001", title: "Seal kit", requester_label: "Demo Steward", may_decide: true, on_behalf_of: null, step_name: "Owner check", due_at: null } as unknown as TaskRow;
vi.mock("@/lib/api/v2/requests", async (orig) => {
  const real = await orig<typeof import("@/lib/api/v2/requests")>();
  return {
    ...real,
    listDefinitions: vi.fn(async () => {
      s.calls += 1;
      if (s.mode === "fail") throw new Error("boom");
      if (s.mode === "empty") return { items: [] };
      return real.listDefinitions();
    }),
    listTasks: vi.fn(async () => ({ items: s.mode === "empty" ? [] : [task] })),
    decideTask: (...a: unknown[]) => s.decide(...(a as [])),
  };
});
vi.mock("@/lib/permissions", async (orig) => ({ ...(await orig<object>()), useCan: () => () => s.can }));

let undo: () => void = () => undefined;
const wrap = () => renderWithQuery(<AletheiaProvider><ToastHost><WorkflowsScreen /></ToastHost></AletheiaProvider>);
beforeEach(() => {
  undo = stubLayout();
  resetRequestsFixture();
  s.calls = 0;
  s.can = true;
  s.decide.mockClear();
  window.history.replaceState(null, "", "/requests/workflows?fixture=1");
});
afterEach(() => undo());

describe("WorkflowsScreen", () => {
  it("lists the workflow definitions", async () => {
    s.mode = "real";
    wrap();
    expect((await screen.findAllByRole("row", {}, { timeout: 4000 })).length).toBeGreaterThan(1);
    expect(screen.queryByText("No workflows defined")).toBeNull();
  });

  it("approves a waiting task and says the decision is saved", async () => {
    s.mode = "real";
    wrap();
    fireEvent.click(await screen.findByRole("tab", { name: "My tasks" }));
    fireEvent.click(await screen.findByRole("button", { name: "Approve" }));
    await waitFor(() => expect(s.decide).toHaveBeenCalledWith("T-1", "approve"));
    expect(await screen.findByText("Decision saved")).toBeTruthy();
  });

  it("disables Approve for a role that cannot approve, and says why", async () => {
    s.mode = "real";
    s.can = false;
    wrap();
    fireEvent.click(await screen.findByRole("tab", { name: "My tasks" }));
    const approve = await screen.findByRole("button", { name: "Approve" });
    expect(approve.hasAttribute("disabled")).toBe(true);
    expect(approve.getAttribute("title")).toBe("Your role cannot approve.");
  });

  it("keeps Open instance disabled with a reason until an id is typed", async () => {
    s.mode = "real";
    wrap();
    fireEvent.click(await screen.findByRole("tab", { name: "Instances" }));
    const open = await screen.findByRole("button", { name: "Open instance" });
    expect(open.hasAttribute("disabled")).toBe(true);
    expect(open.getAttribute("title")).toBe("Enter an instance id first.");
    fireEvent.change(screen.getByLabelText("Instance id"), { target: { value: "WI-1001" } });
    expect(open.hasAttribute("disabled")).toBe(false);
  });

  it("says when no workflows or tasks exist", async () => {
    s.mode = "empty";
    wrap();
    expect(await screen.findByText("No workflows defined")).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "My tasks" }));
    expect(await screen.findByText("No tasks waiting for you")).toBeTruthy();
  });

  it("shows an error whose retry reads again", async () => {
    s.mode = "fail";
    wrap();
    expect(await screen.findByText("This could not be loaded")).toBeTruthy();
    const before = s.calls;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(s.calls).toBeGreaterThan(before));
  });
});

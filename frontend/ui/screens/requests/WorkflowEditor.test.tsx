import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { WorkflowEditor } from "./WorkflowEditor";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const s = vi.hoisted(() => ({ mode: "real" as "real" | "fail", calls: 0 }));
vi.mock("@/lib/api/v2/requests", async (orig) => {
  const real = await orig<typeof import("@/lib/api/v2/requests")>();
  return {
    ...real,
    getFacts: vi.fn(async () => {
      s.calls += 1;
      if (s.mode === "fail") throw new Error("boom");
      return real.getFacts();
    }),
  };
});

let undo: () => void = () => undefined;
const done = vi.fn();
const wrap = () => renderWithQuery(<AletheiaProvider><ToastHost><WorkflowEditor onDone={done} /></ToastHost></AletheiaProvider>);
beforeEach(() => { undo = stubLayout(); s.calls = 0; done.mockClear(); window.history.replaceState(null, "", "/requests/workflows?fixture=1"); });
afterEach(() => undo());

describe("WorkflowEditor", () => {
  it("keeps Next disabled with a reason until a name is typed, then shows the steps", async () => {
    s.mode = "real";
    wrap();
    const next = await screen.findByRole("button", { name: "Next" }, { timeout: 4000 });
    expect(next.hasAttribute("disabled")).toBe(true);
    expect(next.getAttribute("title")).toBe("Enter a name and what it approves first.");
    fireEvent.change(screen.getByLabelText("Workflow name"), { target: { value: "Spare part approval" } });
    expect(next.hasAttribute("disabled")).toBe(false);
    fireEvent.click(next);
    const remove = await screen.findByRole("button", { name: "Remove step 1" });
    expect(remove.hasAttribute("disabled")).toBe(true);
    expect(remove.getAttribute("title")).toBe("A workflow needs at least one step.");
    expect(screen.getByLabelText("Step name 1")).toBeTruthy();
  });

  it("calls onDone on Cancel", async () => {
    s.mode = "real";
    wrap();
    fireEvent.click(await screen.findByRole("button", { name: "Cancel" }, { timeout: 4000 }));
    expect(done).toHaveBeenCalled();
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

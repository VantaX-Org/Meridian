import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, SheetHost, ToastHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import { formatModuleName } from "@/lib/format";
import { FixScreen } from "./FixScreen";

const m = vi.hoisted(() => ({ getWork: vi.fn(), real: {} as Record<string, (...a: never[]) => unknown> }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));
vi.mock("@/lib/api/v2/work", async (orig) => {
  const a = await orig<typeof import("@/lib/api/v2/work")>();
  m.real.getWork = a.getWork as never;
  return { ...a, getWork: m.getWork };
});

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); m.getWork.mockImplementation((...a: never[]) => m.real.getWork(...a)); });
afterEach(() => { undo(); vi.clearAllMocks(); });

const mount = (scope?: string) => {
  window.history.replaceState(null, "", "/work?fixture=1");
  return renderWithQuery(<AletheiaProvider><ToastHost><SheetHost sheets={SHEETS} closeLabel="Close"><FixScreen scope={scope} /></SheetHost></ToastHost></AletheiaProvider>);
};

describe("FixScreen", () => {
  it("renders the page title and the grid", async () => {
    mount();
    expect(screen.getByRole("heading", { level: 1, name: "Fix records" })).toBeTruthy();
    expect(await screen.findByTestId("fix-grid", {}, { timeout: 5000 })).toBeTruthy();
  });

  it("drops the page title inside an object and names the object on the run line", async () => {
    mount("material_master");
    expect(screen.queryByRole("heading", { level: 1, name: "Fix records" })).toBeNull();
    expect(screen.getByTestId("run-line").textContent).toContain(formatModuleName("material_master"));
  });

  it("shows the empty state", async () => {
    m.getWork.mockResolvedValue({ items: [], next_cursor: null, total: 0 });
    mount();
    expect(await screen.findByText("No record matches", {}, { timeout: 5000 })).toBeTruthy();
  });

  it("retries after an error", async () => {
    m.getWork.mockRejectedValue(new Error("down"));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }, { timeout: 8000 }));
    await waitFor(() => expect(m.getWork.mock.calls.length).toBeGreaterThan(1));
  });
});

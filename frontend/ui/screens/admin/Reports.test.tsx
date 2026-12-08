import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetAdminFixture } from "@/lib/api/v2/fixtures/admin";
import { Reports } from "./Reports";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const h = vi.hoisted(() => ({
  v: "fixture" as "fixture" | "empty" | "error",
  refetch: (() => Promise.resolve()) as () => Promise<unknown>,
  hist: { items: [], total: 0 }, sch: [] as unknown[],
}));
const ok = (data: unknown) => ({ isLoading: false, isError: false, data, refetch: h.refetch });
vi.mock("@/lib/v2/admin-queries", async (orig) => {
  const m = await orig<typeof import("@/lib/v2/admin-queries")>();
  return {
    ...m,
    useCatalogue: (p: Parameters<typeof m.useCatalogue>[0]) => (h.v === "error" ? { isLoading: false, isError: true, data: undefined, refetch: h.refetch } : m.useCatalogue(p)),
    useReportHistory: () => (h.v === "empty" ? ok(h.hist) : m.useReportHistory()),
    useSchedules: () => (h.v === "empty" ? ok(h.sch) : m.useSchedules()),
  };
});

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); h.v = "fixture"; window.history.replaceState(null, "", "/reports?fixture=1"); resetAdminFixture(); });
afterEach(() => { undo(); vi.restoreAllMocks(); });
const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><Reports /></ToastHost></AletheiaProvider>);

describe("Reports", () => {
  it("shows the build, files, schedules and export cards", async () => {
    mount();
    for (const title of ["Build a report", "Built files", "Schedules", "Export centre"]) {
      expect((await screen.findAllByText(title)).length).toBeGreaterThan(0);
    }
  });

  it("shows the empty states", async () => {
    h.v = "empty";
    mount();
    expect(await screen.findByText("No report has been built yet.")).toBeTruthy();
    expect(screen.getByText("No report schedules yet.")).toBeTruthy();
  });

  it("shows the error state and retries the reads", async () => {
    h.v = "error";
    const refetch = vi.fn(() => Promise.resolve());
    h.refetch = refetch;
    mount();
    expect(await screen.findByText("This could not be loaded")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(refetch).toHaveBeenCalled();
  });

  it("adds a schedule once it has a name", async () => {
    mount();
    await screen.findAllByText("Schedules");
    const add = screen.getByRole("button", { name: "Add schedule" }) as HTMLButtonElement;
    expect(add.disabled).toBe(true);
    expect(add.title).toBe("Enter a name first.");
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Demo weekly pack" } });
    expect(add.disabled).toBe(false);
    fireEvent.click(add);
    expect(await screen.findByText("Schedule added.")).toBeTruthy();
  });
});

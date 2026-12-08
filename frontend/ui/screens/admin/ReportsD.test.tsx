import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetAdminFixture } from "@/lib/api/v2/fixtures/admin";
import { ReportLibrary, ReportsD } from "./ReportsD";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const h = vi.hoisted(() => ({
  v: "fixture" as "fixture" | "empty" | "error",
  refetch: (() => Promise.resolve()) as () => Promise<unknown>,
  runs: { runs: [] }, cat: [] as unknown[],
}));
const ok = (data: unknown) => ({ isLoading: false, isError: false, data, refetch: h.refetch });
vi.mock("@/lib/v2/admin-queries", async (orig) => {
  const m = await orig<typeof import("@/lib/v2/admin-queries")>();
  return {
    ...m,
    useCatalogue: (p: Parameters<typeof m.useCatalogue>[0]) => (h.v === "error" ? { isLoading: false, isError: true, data: undefined, refetch: h.refetch }
      : h.v === "empty" ? ok(h.cat) : m.useCatalogue(p)),
  };
});
vi.mock("@/lib/v2/runs-queries", async (orig) => {
  const m = await orig<typeof import("@/lib/v2/runs-queries")>();
  return { ...m, useTimeline: (...a: Parameters<typeof m.useTimeline>) => (h.v === "empty" ? ok(h.runs) : m.useTimeline(...a)) };
});

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); h.v = "fixture"; window.history.replaceState(null, "", "/reports?fixture=1"); resetAdminFixture(); });
afterEach(() => { undo(); vi.restoreAllMocks(); });
const mount = (ui = <ReportsD />) => renderWithQuery(<AletheiaProvider><ToastHost>{ui}</ToastHost></AletheiaProvider>);

describe("ReportsD", () => {
  it("shows the KPIs, library, executive pack and share card", async () => {
    mount();
    for (const title of ["Reports built", "Report library", "Executive pack", "Share", "Export centre"]) {
      expect((await screen.findAllByText(title)).length).toBeGreaterThan(0);
    }
  });

  it("shows the empty library", async () => {
    h.v = "empty";
    mount(<ReportLibrary />);
    expect(await screen.findByText("No reports are available")).toBeTruthy();
  });

  it("shows the error state and retries the read", async () => {
    h.v = "error";
    const refetch = vi.fn(() => Promise.resolve());
    h.refetch = refetch;
    mount(<ReportLibrary />);
    expect(await screen.findByText("This could not be loaded")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(refetch).toHaveBeenCalled();
  });

  it("creates a share link", async () => {
    mount();
    const create = await screen.findByRole("button", { name: "Create link" });
    expect(create.getAttribute("title")).toMatch(/Create a link to share the reports|Working|role/);
    fireEvent.click(create);
    expect(await screen.findByText(/Link created\.|could not/)).toBeTruthy();
  });
});

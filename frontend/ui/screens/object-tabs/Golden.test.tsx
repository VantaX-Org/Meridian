import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { stubLayout } from "@/ui/testing/layout-stub";
import { MODULE, fakeRun, q, renderTab } from "./testkit";
import { Golden } from "./Golden";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const s = vi.hoisted(() => ({ g: {} as Record<string, unknown>, x: {} as Record<string, unknown>, page: 0 }));
vi.mock("@/lib/v2/mdm-queries", async (orig) => ({
  ...(await orig<object>()),
  useGoldenRecords: (_m: string, page: number) => { s.page = page; return s.g; },
  useAcrossSystems: () => s.x,
}));

const rec = (id: string, c: number) => ({ id, sap_object_key: `MAT-${id}`, status: "pending_review", overall_confidence: c, source_count: 2, pending_issues: 1 });

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); s.x = q({ pairs: 0, clusters: [] }); });
afterEach(() => undo());

describe("Golden tab", () => {
  it("lists golden records and pages forward", () => {
    s.g = q({ records: [rec("1", 0.95), rec("2", 0.5)], total: 60 });
    renderTab(<Golden o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getByText("Confidence of the 2 golden records on this page.")).toBeTruthy();
    expect(screen.getByText("No duplicates span two systems.")).toBeTruthy();
    const prev = screen.getByRole("button", { name: "Previous page" });
    expect(prev.hasAttribute("disabled")).toBe(true);
    expect(prev.getAttribute("title")).toBe("This is the first page.");
    fireEvent.click(screen.getByRole("button", { name: "Next page" }));
    expect(s.page).toBe(2);
  });

  it("says when no golden record exists", () => {
    s.g = q({ records: [], total: 0 });
    renderTab(<Golden o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getByText("No golden records exist for this object yet.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Next page" }).getAttribute("title")).toBe("This is the last page.");
  });

  it("shows loading, and an error whose retry refetches", () => {
    s.g = q(undefined, { isLoading: true });
    const { unmount } = renderTab(<Golden o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getByLabelText("Loading golden records")).toBeTruthy();
    unmount();
    s.g = q(undefined, { isError: true });
    renderTab(<Golden o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getByText("Golden records could not be loaded.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(s.g.refetch).toHaveBeenCalled();
  });
});

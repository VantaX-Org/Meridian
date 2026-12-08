import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { stubLayout } from "@/ui/testing/layout-stub";
import { push } from "@/ui/testing/nav-store";
import type { WorkRow } from "@/lib/api/v2/types";
import { MODULE, fakeRun, q, renderTab } from "./testkit";
import { Records } from "./Records";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const s = vi.hoisted(() => ({ rows: {} as Record<string, unknown>, back: {} as Record<string, unknown> }));
vi.mock("@/lib/v2/work-queries", async (orig) => ({ ...(await orig<object>()), useWorkRows: () => s.rows }));
vi.mock("@/lib/v2/sys-queries", async (orig) => ({ ...(await orig<object>()), useRuleList: () => ({ data: { rules: [] } }), useRuleText: () => (id: string) => id }));
vi.mock("./hooks", async (orig) => ({ ...(await orig<object>()), useBackAfterClean: () => s.back }));

const row = (key: string, name: string): WorkRow => ({ module: MODULE, record_key: key, name, issues: 2, severity: "high", checks: ["MAT_001"], proposed: 0, status: "open", top_message: "Material group blank", top_field: "MATKL", value_at_risk: 1200 } as unknown as WorkRow);
const pages = (items: WorkRow[], over: Record<string, unknown> = {}) => q({ pages: [{ items }] }, { hasNextPage: false, fetchNextPage: vi.fn(), isFetchingNextPage: false, ...over });

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); push.mockClear(); s.back = q(undefined); });
afterEach(() => undo());

describe("Records tab", () => {
  it("lists records and opens one", () => {
    s.rows = pages([row("MATNR=000000000000000042", "Pump housing")]);
    renderTab(<Records o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getByText("No post-clean reading yet. Once fixes are sent to SAP, records that return are counted here.")).toBeTruthy();
    fireEvent.click(screen.getAllByRole("row").find((r) => r.textContent?.includes("Pump housing"))!);
    expect(push).toHaveBeenCalledWith(expect.stringContaining("/o/s1/material-master/records/"));
  });

  it("explains why load more is disabled while loading", () => {
    s.rows = pages([row("MATNR=1", "Valve")], { hasNextPage: true, isFetchingNextPage: true });
    renderTab(<Records o={fakeRun()} system="s1" module={MODULE} />);
    const more = screen.getByRole("button", { name: "Load more records" });
    expect(more.hasAttribute("disabled")).toBe(true);
    expect(more.getAttribute("title")).toBe("More records are loading.");
  });

  it("says when no record matches", () => {
    s.rows = pages([]);
    renderTab(<Records o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getAllByText("No records match this filter.").length).toBeGreaterThan(0);
  });

  it("shows loading, and an error whose retry refetches", () => {
    s.rows = pages([], { isLoading: true });
    const { unmount } = renderTab(<Records o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getByLabelText("Loading records")).toBeTruthy();
    unmount();
    s.rows = pages([], { isError: true });
    renderTab(<Records o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getByText("The records could not be loaded")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(s.rows.refetch).toHaveBeenCalled();
  });
});

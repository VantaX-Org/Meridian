import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { stubLayout } from "@/ui/testing/layout-stub";
import { MODULE, fakeRun, q, renderTab } from "./testkit";
import { Profile } from "./Profile";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const s = vi.hoisted(() => ({ p: {} as Record<string, unknown> }));
vi.mock("./hooks", async (orig) => ({ ...(await orig<object>()), useProfile: () => s.p }));

const stats = (blank_pct: number) => ({ rows: 10, blank_pct, distinct: 4, ddic_type: "CHAR", description: null, masked: false, top_values: [{ value: "A", count: 5 }] });
const tables = [
  { table: "MARA", rows: 10, table_rows: 10, sampled: false, fields: [{ field: "MATKL", stats: stats(0) }, { field: "BISMT", stats: stats(100) }] },
  { table: "MARC", rows: 10, table_rows: 10, sampled: false, fields: [{ field: "WERKS", stats: stats(0) }] },
];

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); });
afterEach(() => undo());

describe("Profile tab", () => {
  it("profiles the first table and switches table", () => {
    s.p = q({ tables });
    renderTab(<Profile o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getByText("1 of 2 fields are filled on every row.")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Table"), { target: { value: "MARC" } });
    expect(screen.getByText("1 of 1 fields are filled on every row.")).toBeTruthy();
  });

  it("says when the run has no profile", () => {
    s.p = q({ tables: [] });
    renderTab(<Profile o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getByText("No profile exists for this run.")).toBeTruthy();
  });

  it("shows loading, and an error whose retry refetches", () => {
    s.p = q(undefined, { isLoading: true });
    const { unmount } = renderTab(<Profile o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getByLabelText("Loading the profile")).toBeTruthy();
    unmount();
    s.p = q(undefined, { isError: true });
    renderTab(<Profile o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getByText("The profile could not be loaded.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(s.p.refetch).toHaveBeenCalled();
  });
});

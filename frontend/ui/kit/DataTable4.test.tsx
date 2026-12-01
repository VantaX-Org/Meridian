import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { DataTable, type Column } from "./DataTable";
import type { GridApi } from "./useGridState";

interface R { id: string; name: string; kind: string; n: number }
const mk = (i: number): R => ({ id: `r${i}`, name: `Row ${String(i).padStart(6, "0")}`, kind: i % 2 ? "odd" : "even", n: i });
const rows = Array.from({ length: 6 }, (_, i) => mk(i));
const cols: Column<R>[] = [
  { key: "name", label: "Name", sort: (r) => r.name },
  { key: "kind", label: "Kind", value: (r) => r.kind },
  { key: "n", label: "Count", sort: (r) => r.n },
];
const filters = [{ column: "kind", label: "Kind", options: [{ value: "odd", label: "Odd" }, { value: "even", label: "Even" }] }];
const body = () => screen.getAllByRole("row").slice(1).map((r) => r.textContent ?? "");

beforeEach(() => { window.localStorage.clear(); window.history.replaceState({}, "", "/"); });
afterEach(cleanup);

describe("DataTable saved views", () => {
  it("a view keeps filters, sort and density and restores them from its URL", () => {
    const { unmount } = render(<DataTable id="v" columns={cols} rows={rows} rowKey={(r) => r.id} label="L" filters={filters} />);
    fireEvent.click(screen.getByRole("button", { name: "Odd" }));
    fireEvent.click(screen.getByRole("button", { name: "Count" }));
    fireEvent.click(screen.getByRole("button", { name: "Count" }));
    fireEvent.click(screen.getByRole("button", { name: "View" }));
    fireEvent.change(screen.getByLabelText("View name"), { target: { value: "Odd down" } });
    fireEvent.click(screen.getByRole("button", { name: "Save view" }));
    expect(window.location.search).toBe("?view=Odd+down");
    unmount();
    window.localStorage.removeItem("mx.table.v");
    render(<DataTable id="v" columns={cols} rows={rows} rowKey={(r) => r.id} label="L" filters={filters} />);
    expect(body().every((t) => t.includes("odd"))).toBe(true);
    expect(body()[0]).toContain("Row 000005");
    expect(screen.queryByText("Modified")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Even" }));
    expect(screen.getByText(/Modified/)).toBeTruthy();
  });

  it("renames a view and follows it in the URL", () => {
    render(<DataTable id="v" columns={cols} rows={rows} rowKey={(r) => r.id} label="L" />);
    fireEvent.click(screen.getByRole("button", { name: "View" }));
    fireEvent.change(screen.getByLabelText("View name"), { target: { value: "Mine" } });
    fireEvent.click(screen.getByRole("button", { name: "Save view" }));
    fireEvent.click(screen.getByRole("button", { name: /^View/ }));
    fireEvent.click(screen.getByRole("button", { name: "Rename view Mine" }));
    fireEvent.change(screen.getByLabelText("New name for Mine"), { target: { value: "Ours" } });
    fireEvent.click(screen.getByRole("button", { name: "Rename" }));
    expect(window.location.search).toBe("?view=Ours");
    expect(JSON.parse(window.localStorage.getItem("mx.table.v.views") ?? "[]")[0].name).toBe("Ours");
  });

  it("a URL-backed grid gets sort and filters in one write", () => {
    window.localStorage.setItem("mx.table.g.views", JSON.stringify([{ name: "Odd", prefs: { hidden: [], order: [], widths: {}, density: "compact", sort: { key: "n", dir: -1 } }, filters: { kind: ["odd"] } }]));
    window.history.replaceState({}, "", "/?view=Odd");
    const applyView = vi.fn();
    const g = { sort: null, filters: {}, groupBy: null, open: null, setSort: vi.fn(), setFilter: vi.fn(), clearFilters: vi.fn(), setGroupBy: vi.fn(), setOpen: vi.fn(), applyView } as GridApi;
    render(<DataTable id="g" columns={cols} rows={rows} rowKey={(r) => r.id} label="L" grid={g} filters={filters} />);
    expect(applyView).toHaveBeenCalledWith({ sort: { key: "n", dir: "desc" }, filters: { kind: ["odd"] } });
    expect(g.setFilter).not.toHaveBeenCalled();
  });
});

describe("DataTable at scale", () => {
  it("100,000 rows render only the rows in view and scroll to the end", () => {
    const big = Array.from({ length: 100_000 }, (_, i) => mk(i));
    const t0 = performance.now();
    render(<DataTable columns={cols} rows={big} rowKey={(r) => r.id} label="Big" height={320} rowHeight={32} />);
    expect(screen.getAllByRole("row").length).toBeLessThan(100);
    fireEvent.scroll(screen.getByRole("group", { name: "Big" }), { target: { scrollTop: 99_990 * 32 } });
    expect(body().some((t) => t.includes("Row 099999"))).toBe(true);
    expect(screen.getAllByRole("row").length).toBeLessThan(100);
    expect(performance.now() - t0).toBeLessThan(5000);
  });

  it("built-in views list first, open from the URL and cannot be deleted", () => {
    window.history.replaceState({}, "", "/?view=Biggest");
    render(<DataTable id="p" columns={cols} rows={rows} rowKey={(r) => r.id} label="L" presets={[{ name: "Biggest", sort: { key: "n", dir: -1 } }]} />);
    expect(body()[0]).toContain("Row 000005");
    fireEvent.click(screen.getByRole("button", { name: /^View/ }));
    expect(screen.getByRole("button", { name: "Biggest" }).getAttribute("aria-pressed")).toBe("true");
    expect(screen.queryByRole("button", { name: "Delete view Biggest" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Default" }));
    expect(body()[0]).toContain("Row 000000");
  });
});

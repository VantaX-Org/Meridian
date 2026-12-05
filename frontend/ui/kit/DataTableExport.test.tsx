import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { lastRolesExport } from "@/lib/api/v2/fixtures/roles";
import { DataTable, type Column } from "./DataTable";

interface R { id: string; name: string; kind: string; n: number }
const rows: R[] = Array.from({ length: 6 }, (_, i) => ({ id: `r${i}`, name: `Row ${i}`, kind: i % 2 ? "odd" : "even", n: i }));
const cols: Column<R>[] = [
  { key: "name", label: "Name", render: (r) => r.name },
  { key: "kind", label: "Kind", value: (r) => r.kind },
  { key: "n", label: "Count", sort: (r) => r.n },
  { key: "x", label: "", render: () => <button type="button">Go</button> },
];
const filters = [{ column: "kind", label: "Kind", options: [{ value: "odd", label: "Odd" }, { value: "even", label: "Even" }] }];

beforeEach(() => {
  window.localStorage.clear();
  window.history.replaceState({}, "", "/?fixture=1");
  window.URL.createObjectURL = () => "blob:x";
  window.URL.revokeObjectURL = () => undefined;
});
afterEach(cleanup);

describe("DataTable export view", () => {
  it("exports the visible columns and the filtered, sorted rows through /export/grid", async () => {
    render(<DataTable id="grid-t" columns={cols} rows={rows} rowKey={(r) => r.id} label="Test grid" filters={filters} />);
    fireEvent.click(screen.getByRole("button", { name: "Odd" }));
    fireEvent.click(screen.getByRole("button", { name: "Count" }));
    fireEvent.click(screen.getByRole("button", { name: "Count" }));
    fireEvent.click(screen.getByRole("button", { name: "Export view" }));
    fireEvent.click(screen.getByRole("button", { name: "Export 3 rows" }));
    await waitFor(() => expect(lastRolesExport()?.path).toBe("/export/grid"));
    expect(lastRolesExport()?.body).toEqual({
      title: "Test grid",
      route: "grid-t",
      columns: [{ key: "name", header: "Name" }, { key: "kind", header: "Kind" }, { key: "n", header: "Count" }],
      rows: [{ name: "Row 5", kind: "odd", n: 5 }, { name: "Row 3", kind: "odd", n: 3 }, { name: "Row 1", kind: "odd", n: 1 }],
      filters: { kind: "odd" },
      total: undefined,
    });
  });

  it("is absent without an id, with an own toolbar, or when turned off", () => {
    const { rerender } = render(<DataTable columns={cols} rows={rows} rowKey={(r) => r.id} label="T" footer />);
    expect(screen.queryByRole("button", { name: "Export view" })).toBeNull();
    rerender(<DataTable id="a" columns={cols} rows={rows} rowKey={(r) => r.id} label="T" toolbar={<span>own</span>} />);
    expect(screen.queryByRole("button", { name: "Export view" })).toBeNull();
    rerender(<DataTable id="a" columns={cols} rows={rows} rowKey={(r) => r.id} label="T" exportView={false} />);
    expect(screen.queryByRole("button", { name: "Export view" })).toBeNull();
  });
});

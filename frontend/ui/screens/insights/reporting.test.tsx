import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { InsightsScreen } from "./InsightsScreen";
import { Tbl } from "./shared";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const exportGrid = vi.fn<(b: unknown) => Promise<string>>(async () => "x.xlsx");
vi.mock("@/lib/api/v2/roles", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/roles")>()), exportGrid: (b: unknown) => exportGrid(b) }));

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); exportGrid.mockClear(); window.history.replaceState(null, "", "/insights?fixture=1"); });
afterEach(() => undo());

describe("Tbl export", () => {
  it("sends the cell text as shown, with the code and its description", async () => {
    renderWithQuery(<ToastHost><Tbl id="rule-list" label="Rule list" rows={[{ id: "a", n: 1 }, { id: "b", n: 2 }]} rowKey={(r) => r.id}
      cols={[{ key: "r", label: "Rule", render: (r) => <span>{`MM0${r.n} Base unit is mandatory`}</span> }]} /></ToastHost>);
    fireEvent.click(screen.getByRole("button", { name: "Export view" }));
    fireEvent.click(await screen.findByRole("button", { name: "Export 2 rows" }));
    await vi.waitFor(() => expect(exportGrid).toHaveBeenCalled());
    const body = exportGrid.mock.calls[0][0] as { rows: Record<string, string>[]; route: string; columns: { header: string }[] };
    expect(body.rows[0].r).toBe("MM01 Base unit is mandatory");
    expect(body.route).toBe("insights-rule-list");
    expect(body.columns[0].header).toBe("Rule");
  });
  it("names the export from the stable id even when the label is Japanese", async () => {
    renderWithQuery(<ToastHost><Tbl id="rule-list" label="ルール一覧" rows={[{ id: "a" }, { id: "b" }]} rowKey={(r) => r.id} cols={[{ key: "k", label: "K", render: () => "v" }]} /></ToastHost>);
    fireEvent.click(screen.getByRole("button", { name: /./, hidden: false }));
    fireEvent.click(await screen.findByRole("button", { name: /2/ }));
    await vi.waitFor(() => expect(exportGrid).toHaveBeenCalled());
    expect((exportGrid.mock.calls[0][0] as { route: string }).route).toBe("insights-rule-list");
  });
  it("offers no export for a single row", () => {
    renderWithQuery(<Tbl id="x" label="One" rows={[{ id: "a" }]} rowKey={(r) => r.id} cols={[{ key: "k", label: "K", render: () => "v" }]} />);
    expect(screen.queryByRole("button", { name: "Export view" })).toBeNull();
  });
});

describe("cost drill-down", () => {
  it("filters the cost table to the area picked in the bars and clears on a second pick", async () => {
    renderWithQuery(<AletheiaProvider><InsightsScreen set="money" /></AletheiaProvider>);
    fireEvent.click(await screen.findByRole("tab", { name: "Proven cost" }));
    const bars = await screen.findByRole("list", { name: "Cost by area" }, { timeout: 5000 });
    const buttons = within(bars).getAllByRole("button");
    const table = () => screen.getByRole("table", { name: "Proven cost" });
    const before = within(table()).getAllByRole("row").length;
    fireEvent.click(buttons[0]);
    expect(screen.getByText(/^Only /)).toBeTruthy();
    expect(within(bars).getAllByRole("button")[0].getAttribute("aria-pressed")).toBe("true");
    expect(within(table()).getAllByRole("row").length).toBeLessThanOrEqual(before);
    fireEvent.click(within(bars).getAllByRole("button")[0]);
    expect(screen.getByText("Select an area above to see the measures behind it.")).toBeTruthy();
    expect(within(table()).getAllByRole("row").length).toBe(before);
  });
});

describe("trend drill-down", () => {
  it("links each run row to its run and prompts for a chart pick", async () => {
    renderWithQuery(<AletheiaProvider><InsightsScreen /></AletheiaProvider>);
    fireEvent.click(await screen.findByRole("tab", { name: "Trends" }));
    expect(await screen.findByText("Select a point on the chart to see the run behind it.", {}, { timeout: 5000 })).toBeTruthy();
    const table = await screen.findByRole("table", { name: "Runs" });
    expect(within(table).getAllByRole("link")[0].getAttribute("href")).toMatch(/^\/run\//);
  });
});

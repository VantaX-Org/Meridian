import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { Forecast } from "./Forecast";
import { CostTiles, InsightsScreen } from "./InsightsScreen";
import { Monitor } from "./Monitor";
import { ScoreLens } from "./ScoreLens";
import { Value } from "./Value";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/insights?fixture=1");
});
afterEach(() => undo());

const wrap = (node: React.ReactNode) => <AletheiaProvider>{node}</AletheiaProvider>;
const screens: [string, React.ReactNode, string][] = [
  ["Insights", <InsightsScreen key="i" />, "Insights"],
  ["Score lens", <ScoreLens key="s" />, "Score lens"],
  ["Forecast", <Forecast key="f" />, "Forecast"],
  ["Value", <Value key="v" />, "Value"],
  ["Monitor", <Monitor key="m" />, "Monitor"],
  ["Cost and owners", <InsightsScreen key="c" set="money" />, "Cost and owners"],
  ["Controls", <Monitor key="k" set="controls" />, "Controls"],
];

describe("insight and monitor screens in fixture mode", () => {
  it.each(screens)("%s shows its title and no middle dot", async (_n, node, title) => {
    const { container } = renderWithQuery(wrap(node));
    expect(await screen.findByRole("heading", { level: 1, name: title })).toBeTruthy();
    expect(container.textContent ?? "").not.toContain(String.fromCharCode(0xb7));
  });
});

describe("forecast engine cards", () => {
  it("shows the foresight band, go-live line and the reason ranking with evidence", async () => {
    renderWithQuery(wrap(<Forecast />));
    const fore = await screen.findByTestId("foresight", {}, { timeout: 5000 });
    expect(fore).toBeTruthy();
    expect(await screen.findByTestId("foresight-evidence")).toBeTruthy();
    const reason = await screen.findByTestId("reason", {}, { timeout: 5000 });
    expect(reason).toBeTruthy();
    expect(await screen.findByTestId("reason-risk-evidence")).toBeTruthy();
  });

  it("names each object in the picker instead of showing its module id", async () => {
    renderWithQuery(wrap(<Forecast />));
    const pick = (await screen.findByRole("combobox", { name: "Object" }, { timeout: 5000 })) as HTMLSelectElement;
    const labels = Array.from(pick.options).map((o) => o.textContent ?? "");
    expect(labels.length).toBeGreaterThan(0);
    for (const l of labels) expect(l).not.toMatch(/_/);
  });
});

describe("monitor after a clean", () => {
  it("lists each system since its last clean with the rules that got worse", async () => {
    window.history.replaceState(null, "", "/insights/monitor?fixture=1&view=after-clean");
    renderWithQuery(wrap(<Monitor />));
    const box = await screen.findByTestId("since-clean", {}, { timeout: 5000 });
    expect(box.textContent).toContain("ECC production");
    expect(box.textContent).toContain("MM142");
    expect(box.textContent).toContain("B-236");
    expect(screen.getAllByRole("table", { name: "Rules that got worse" }).length).toBeGreaterThan(0);
  });
});

describe("monitor objects", () => {
  it("shows one object's monitor with its trend and the thresholds link", async () => {
    window.history.replaceState(null, "", "/insights/monitor?fixture=1&view=objects");
    renderWithQuery(wrap(<Monitor />));
    expect(await screen.findByText("One object", {}, { timeout: 5000 })).toBeTruthy();
    expect((await screen.findAllByText("Newly failing", {}, { timeout: 5000 })).length).toBeGreaterThan(1);
    expect(screen.getByRole("link", { name: "Set alert thresholds in admin" }).getAttribute("href")).toBe("/admin/settings");
  });
});

describe("no insight screen has more than five views", () => {
  it.each([
    ["Insights", <InsightsScreen key="i" />],
    ["Cost and owners", <InsightsScreen key="c" set="money" />],
    ["Monitor", <Monitor key="m" />],
    ["Controls", <Monitor key="k" set="controls" />],
  ])("%s keeps its tabs to five", async (_n, node) => {
    renderWithQuery(wrap(node));
    await screen.findByRole("tablist");
    const n = screen.getAllByRole("tab").length;
    expect(n).toBeGreaterThan(0);
    expect(n).toBeLessThanOrEqual(5);
  });
});

describe("old monitor links", () => {
  it("send a controls view on to the controls screen", async () => {
    const { replace } = await import("@/ui/testing/nav-store");
    window.history.replaceState(null, "", "/monitor?fixture=1&open=schedule");
    renderWithQuery(wrap(<Monitor />));
    await screen.findByRole("heading", { level: 1, name: "Monitor" });
    expect(replace).toHaveBeenCalledWith("/monitor/controls?view=schedule");
  });
});

describe("impact money", () => {
  it("shows every amount in the tenant currency and leads with the total at risk", async () => {
    renderWithQuery(wrap(<InsightsScreen set="money" />));
    const table = await screen.findByRole("table", { name: "Feature impact" }, { timeout: 5000 });
    expect(table.textContent).toContain("ZAR 1.2M");
    expect(table.textContent).toContain("ZAR 850");
    expect(await screen.findByText("Total value at risk")).toBeTruthy();
    expect(screen.getByText("Total value at risk").closest(".mx-stat")?.textContent).toContain("ZAR 2.6M");
    expect(screen.getByText("3 features affected, 1 blocked")).toBeTruthy();
  });
});

describe("cost summary tiles", () => {
  it("totals cost and risk in the tenant currency with a note on every tile", () => {
    render(<CostTiles p={{
      currency: "ZAR",
      rows: [
        { metric: "a", label: "Blocked invoices", amount: 1000, currency: "ZAR", by_currency: null, documents: 4, check_ids: ["MM035", "MM036"], l1: "Procure to pay" },
        { metric: "b", label: "Rework", amount: 500, currency: "ZAR", by_currency: null, documents: 2, check_ids: ["MM035"], l1: "Order to cash" },
      ],
      cost_by_l1: [{ l1: "Procure to pay", amount: 1000 }, { l1: "Order to cash", amount: 500 }],
      value_at_risk_by_l1: [{ l1: "Procure to pay", value_at_risk: 2000 }],
    }} />);
    const tiles = screen.getByLabelText("Cost summary");
    expect(tiles.textContent).toContain("ZAR 1.5K");
    expect(tiles.textContent).toContain("Largest in Procure to pay");
    expect(tiles.textContent).toContain("ZAR 2K");
    const stats = [...tiles.querySelectorAll(".mx-stat")];
    expect(stats[2].querySelector(".mx-big")?.textContent).toBe("6");
    expect(stats[3].querySelector(".mx-big")?.textContent).toBe("2");
    for (const s of stats) expect(s.querySelector("dd.mx-muted")?.textContent).toBeTruthy();
  });
});

describe("rule codes carry their text", () => {
  it("names each causing rule from the rules library", async () => {
    renderWithQuery(wrap(<InsightsScreen set="money" />));
    const table = await screen.findByRole("table", { name: "Feature impact" }, { timeout: 5000 });
    await vi.waitFor(() => expect(table.textContent).toContain("Valuation class is mandatory for FI account determination"), { timeout: 5000 });
    expect(table.textContent).toContain("Material type is mandatory");
    expect(table.textContent).not.toMatch(/MM035Rule/);
  });
});

describe("insight feedback", () => {
  it("saves a vote once and thanks the user", async () => {
    renderWithQuery(<AletheiaProvider><ToastHost><InsightsScreen /></ToastHost></AletheiaProvider>);
    const yes = (await screen.findByRole("button", { name: "Yes" }, { timeout: 5000 })) as HTMLButtonElement;
    fireEvent.click(yes);
    expect(await screen.findByText("Thanks, your feedback is saved.")).toBeTruthy();
    expect(yes.disabled).toBe(true);
  });
});

describe("score tile change since the last run", () => {
  it("shows the arrowed delta and the previous score on the overview", async () => {
    renderWithQuery(wrap(<InsightsScreen />));
    const delta = await screen.findByText(/\+0\.5 since the last run/, {}, { timeout: 5000 });
    expect(delta.closest(".mx-kpi-d")?.getAttribute("data-tone")).toBe("good");
    expect(delta.closest(".mx-stat")?.textContent).toContain("Previous run scored 81.9");
  });
});

describe("impact waterfall and rule-to-fix links", () => {
  it("steps value at risk by area up to the total and links every causing rule to its fix", async () => {
    renderWithQuery(wrap(<InsightsScreen set="money" />));
    const fall = await screen.findByRole("list", { name: "Value at risk waterfall" }, { timeout: 5000 });
    const rows = [...fall.querySelectorAll("li")];
    expect(rows.length).toBeGreaterThan(1);
    expect(rows[rows.length - 1].textContent).toContain("Total");
    expect(rows[rows.length - 1].textContent).toContain("ZAR 2.6M");
    const bars = rows.slice(0, -1).map((r) => (r.querySelector(".mx-bar > span") as HTMLElement).style);
    expect(bars[0].marginInlineStart).toBe("0%");
    expect(parseFloat(bars[1].marginInlineStart)).toBeCloseTo(parseFloat(bars[0].inlineSize), 5);
    const links = await screen.findAllByTestId("rule-fix-link");
    expect(links.length).toBeGreaterThan(0);
    for (const a of links) {
      expect(a.getAttribute("href")).toMatch(/^\/work\?seg=proposed&rule=[A-Z0-9-]+/);
      expect(a.querySelector(".mx-code")).toBeTruthy();
    }
  });

  it("shows the score waterfall on the executive view with the points lost in total", async () => {
    renderWithQuery(wrap(<InsightsScreen set="money" />));
    fireEvent.click(await screen.findByRole("tab", { name: "Executive" }, { timeout: 5000 }));
    const fall = await screen.findByRole("list", { name: "Score waterfall" }, { timeout: 5000 });
    expect(fall.textContent).toContain("-9.1");
    expect(fall.textContent).toContain("Points lost in total");
    expect(fall.textContent).toContain("17.6");
  });
});

describe("insight finding links", () => {
  it("open the object on a real /o/{system}/{module-slug} route", async () => {
    renderWithQuery(wrap(<InsightsScreen />));
    const links = await screen.findAllByRole("link", { name: "Open the object" }, { timeout: 5000 });
    for (const a of links) expect(a.getAttribute("href")).toMatch(/^\/o\/_\/[a-z0-9-]+$/);
  });
});

describe("monitor gate: check one record", () => {
  it("stops a material with a blank base unit and names the rule and field", async () => {
    window.history.replaceState(null, "", "/insights/monitor?fixture=1&view=gate");
    renderWithQuery(wrap(<Monitor set="controls" />));
    const box = await screen.findByLabelText("Fields, one per line as TABLE.FIELD = value", {}, { timeout: 5000 });
    fireEvent.change(screen.getByLabelText("Object"), { target: { value: "material_master" } });
    fireEvent.change(box, { target: { value: "MARA.MATNR = 4711\nMARA.MTART = FERT\nMARA.MEINS =" } });
    fireEvent.click(screen.getByRole("button", { name: "Check" }));
    expect(await screen.findByText("The gate stops this record.", { exact: false }, { timeout: 5000 })).toBeTruthy();
    expect(screen.getAllByText("MM008").length).toBeGreaterThan(0);
    expect(screen.getAllByText("MARA.MEINS").length).toBeGreaterThan(0);
  });
});

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, SheetHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import { Runs } from "./Runs";
import { RunCompare } from "./RunCompare";
import { ByCountry } from "./RunsBoard";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

const id = (n: number) => `f0000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
let undo: () => void = () => undefined;
const at = (p: string) => window.history.replaceState(null, "", `${p}${p.includes("?") ? "&" : "?"}fixture=1`);
const wrap = (ui: React.ReactNode) => renderWithQuery(<AletheiaProvider><SheetHost sheets={SHEETS} closeLabel="Close">{ui}</SheetHost></AletheiaProvider>);

beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); });
afterEach(() => undo());

describe("runs board in fixture mode", () => {
  it("lists one object's runs on the ruler, with a compare link", async () => {
    at("/runs");
    wrap(<Runs />);
    const board = await screen.findByTestId("runs-board", undefined, { timeout: 5000 });
    expect(board).toBeTruthy();
    expect((await screen.findAllByTestId("runs-board-row", undefined, { timeout: 5000 })).length).toBeGreaterThan(1);
    expect((await screen.findAllByRole("img", { name: /shown .*measured/ })).length).toBeGreaterThan(0);
    expect(await screen.findByRole("link", { name: /^Compare Run \d+ to Run \d+$/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Run now" })).toBeTruthy();
  });
  it("keeps the old runs ledger below the board", async () => {
    at("/runs");
    wrap(<Runs />);
    expect(await screen.findByRole("heading", { level: 1, name: "Runs" })).toBeTruthy();
    expect(await screen.findByText("Keep the list tidy", undefined, { timeout: 5000 })).toBeTruthy();
  });
});

describe("score by country", () => {
  it("lists each country with its name, score and gate tone", () => {
    renderWithQuery(<ByCountry data={[
      { country: "ZAF", records: 10, failing_records: 2, score: 82.4 },
      { country: "BWA", records: 4, failing_records: 0, score: null },
      { country: "unknown", records: 3, failing_records: 3, score: 0 },
    ]} />);
    const box = screen.getByTestId("runs-by-country");
    expect(box.textContent).toContain("South Africa");
    expect(box.textContent).toContain("Botswana");
    expect(box.textContent).toContain("No country");
    const gates = screen.getAllByTestId("country-gate");
    expect(gates.map((g) => g.dataset.tone)).toEqual(["watch", "none", "stop"]);
    expect(gates[0].textContent).toContain("82.4");
    expect(gates[0].textContent).toContain("10 records, 2 failing");
  });
  it("ignores the old map shape", () => {
    const { container } = renderWithQuery(<ByCountry data={{ ZAF: { composite_score: 80 } } as never} />);
    expect(container.querySelector("[data-testid='runs-by-country']")).toBeNull();
  });
  it("renders nothing when the API sends no breakdown", () => {
    const { container } = renderWithQuery(<ByCountry data={undefined} />);
    expect(container.querySelector("[data-testid='runs-by-country']")).toBeNull();
  });
  it("shows the breakdown under the newest run in fixture mode", async () => {
    at("/runs");
    wrap(<Runs />);
    expect(await screen.findByTestId("runs-by-country", undefined, { timeout: 5000 })).toBeTruthy();
  });
});

describe("compare board in fixture mode", () => {
  it("shows the score tiles, six dimensions and the rules that moved", async () => {
    at(`/run/${id(498)}/vs/${id(499)}`);
    wrap(<RunCompare a={id(498)} b={id(499)} objects={["material_master"]} />);
    expect(await screen.findByTestId("compare-board", undefined, { timeout: 5000 })).toBeTruthy();
    expect(await screen.findByText("Shown score")).toBeTruthy();
    expect((await screen.findAllByTestId("compare-dim")).length).toBe(6);
    expect((await screen.findAllByTestId("compare-moved")).length).toBeGreaterThan(0);
    expect(screen.getByTestId("compare-net")).toBeTruthy();
    expect(screen.getByRole("heading", { level: 1, name: /records are fixed and .* are newly failing between the two runs/ })).toBeTruthy();
  });
});

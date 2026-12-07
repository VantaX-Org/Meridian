import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, SheetHost, ToastHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import { Runs } from "./Runs";
import { Run } from "./Run";
import { RunCompare } from "./RunCompare";
import { Agreement } from "./Agreement";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

const id = (n: number) => `f0000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
let undo: () => void = () => undefined;
const at = (p: string) => window.history.replaceState(null, "", `${p}${p.includes("?") ? "&" : "?"}fixture=1`);
const wrap = (ui: React.ReactNode) => renderWithQuery(<AletheiaProvider>{ui}</AletheiaProvider>);

beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); });
afterEach(() => undo());

describe("runs screens in fixture mode", () => {
  it("Runs lists runs", async () => {
    at("/runs");
    wrap(<Runs />);
    expect(await screen.findByRole("heading", { level: 1, name: "Runs" })).toBeTruthy();
    expect((await screen.findAllByRole("row")).length).toBeGreaterThan(1);
  });
  it("Runs timeline lists finished runs with each object's name beside its code", async () => {
    at("/runs?view=full");
    wrap(<Runs />);
    expect(await screen.findByRole("tab", { name: "Timeline", selected: true })).toBeTruthy();
    expect((await screen.findAllByRole("row")).length).toBeGreaterThan(1);
    expect(screen.getAllByText(/Material master/).length).toBeGreaterThan(0);
  });
  it("Run shows a heading", async () => {
    at(`/run/${id(499)}`);
    wrap(<Run id={id(499)} />);
    expect(await screen.findByRole("heading", { level: 1 })).toBeTruthy();
  });
  it("Run exports the configuration matches", async () => {
    at(`/run/${id(499)}?tab=config`);
    wrap(<ToastHost><Run id={id(499)} /></ToastHost>);
    fireEvent.click(await screen.findByRole("button", { name: "Export configuration matches" }, { timeout: 5000 }));
    fireEvent.click(await screen.findByRole("button", { name: "Export" }));
    expect(await screen.findByText(/^Saved config-.*\.xlsx\.$/, undefined, { timeout: 5000 })).toBeTruthy();
  });
  it("Run shows the pull mode, what changed and the downloads", async () => {
    at(`/run/${id(499)}`);
    wrap(<Run id={id(499)} />);
    expect(await screen.findByText("Changes only", undefined, { timeout: 5000 })).toBeTruthy();
    expect(screen.getAllByText("What changed").length).toBeGreaterThan(0);
    expect((await screen.findAllByText("MARA")).length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: "Download the run report" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Download the steps" })).toBeTruthy();
  });
  it("RunCompare shows its title", async () => {
    at(`/run/${id(499)}/vs/${id(498)}`);
    wrap(<RunCompare a={id(499)} b={id(498)} />);
    expect(await screen.findByRole("heading", { level: 1, name: /records are fixed and .* are newly failing between the two runs/ })).toBeTruthy();
  });
  it("RunCompare shows one object across three runs", async () => {
    at(`/run/${id(497)}/vs/${id(499)}`);
    wrap(<RunCompare a={id(497)} b={id(499)} runs={[id(497), id(498), id(499)]} />);
    expect(await screen.findByTestId("compare-object")).toBeTruthy();
    expect(await screen.findByTestId("compare-side")).toBeTruthy();
    expect(await screen.findByTestId("compare-rules")).toBeTruthy();
    expect(await screen.findByTestId("compare-step-1")).toBeTruthy();
  });
  it("RunCompare shows each step's score, dimension and finding changes across three runs", async () => {
    at(`/run/${id(497)}/vs/${id(499)}`);
    wrap(<RunCompare a={id(497)} b={id(499)} runs={[id(497), id(498), id(499)]} />);
    const table = await screen.findByTestId("compare-steps", undefined, { timeout: 5000 });
    await waitFor(() => expect(within(table).getAllByRole("row").length).toBe(3));
    expect(within(table).getByRole("columnheader", { name: "Newly failing" })).toBeTruthy();
  });
  it("Runs opens a compare view once two runs are picked", async () => {
    at("/runs");
    wrap(<Runs />);
    const boxes = await screen.findAllByRole("checkbox", { name: "Select row" }, { timeout: 5000 });
    fireEvent.click(boxes[0]);
    expect(await screen.findByText("Pick one more run to compare.")).toBeTruthy();
    fireEvent.click(boxes[1]);
    const go = within(await screen.findByTestId("runs-compare")).getByRole("link", { name: "Compare 2 runs" });
    expect(go.getAttribute("href")).toMatch(/\/run\/.+\/vs\/.+\?runs=.+,.+/);
  });
  it("Agreement shows its title", async () => {
    at(`/run/${id(499)}/agreement`);
    wrap(<Agreement id={id(499)} />);
    expect(await screen.findByRole("heading", { level: 1, name: "Agreement with the cleaned file" })).toBeTruthy();
  });
  it("registers the four sheets", () => {
    for (const k of ["cycle", "upload", "compare", "extract-target"]) expect(SHEETS[k]).toBeTruthy();
    expect(SheetHost).toBeTruthy();
  });
});

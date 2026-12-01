import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, SheetHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import { Load } from "./Load";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/load?fixture=1"); });
afterEach(() => undo());

describe("load board in fixture mode", () => {
  it("shows three scores on one ruler, why they differ and the reconciliation", async () => {
    renderWithQuery(<AletheiaProvider><SheetHost sheets={SHEETS} closeLabel="Close"><Load /></SheetHost></AletheiaProvider>);
    expect(await screen.findByTestId("load-board", undefined, { timeout: 5000 })).toBeTruthy();
    expect(await screen.findByRole("img", { name: /Source, projected target and actual target/ }, { timeout: 5000 })).toBeTruthy();
    expect(await screen.findByText("Lost in the load", undefined, { timeout: 5000 })).toBeTruthy();
    expect(await screen.findByText("MM-MARC-DISMM-004", undefined, { timeout: 5000 })).toBeTruthy();
    expect(await screen.findByRole("button", { name: "Export reconciliation" })).toBeTruthy();
  });
  it("keeps the load order and files below the board", async () => {
    renderWithQuery(<AletheiaProvider><Load /></AletheiaProvider>);
    const board = await screen.findByTestId("load-board", undefined, { timeout: 5000 });
    const dir = await screen.findByRole("group", { name: "Everything in Load" }, { timeout: 5000 });
    expect(board.compareDocumentPosition(dir) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
  it("reads the scores and the plan as two strips, with no stat tiles", async () => {
    renderWithQuery(<AletheiaProvider><Load /></AletheiaProvider>);
    const scores = await screen.findByLabelText("Load scores", undefined, { timeout: 5000 });
    for (const label of ["Source", "Projected target", "Actual target", "Lost in the load", "Rules fixed", "Rules broken"]) expect(scores.textContent).toContain(label);
    const plan = screen.getAllByLabelText("Load plan").find((el) => el.tagName === "DL") as HTMLElement;
    expect(plan.querySelector("a[href^='/load/plan']")).toBeTruthy();
    expect(plan.querySelector("a[href^='/load/runs']")).toBeTruthy();
    expect(document.querySelector("dl.mx-tiles")).toBeNull();
  });
});

describe("reasonText", () => {
  it("reads reconciliation reason codes as text", async () => {
    const { reasonText } = await import("./LoadBoard");
    expect(reasonText("target_extract_partial")).toBe("Target extract was partial");
    expect(reasonText("something_new")).toBe("Not comparable");
    expect(reasonText(null)).toBe("Not comparable");
  });
});

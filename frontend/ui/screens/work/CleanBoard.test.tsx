import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, SheetHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import { CleanBoard } from "./CleanBoard";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); });
afterEach(() => undo());

describe("CleanBoard", () => {
  it("shows the header and the four steps in fixture mode", async () => {
    window.history.replaceState(null, "", "/work?fixture=1");
    renderWithQuery(<AletheiaProvider><SheetHost sheets={SHEETS} closeLabel="Close"><CleanBoard /></SheetHost></AletheiaProvider>);
    expect(await screen.findByRole("heading", { level: 1, name: /Clean cycle/ }, { timeout: 5000 })).toBeTruthy();
    const steps = await screen.findByRole("list", { name: "State of each step" });
    expect(within(steps).getByText("Upload")).toBeTruthy();
  });
});

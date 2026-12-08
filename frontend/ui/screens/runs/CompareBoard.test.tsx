import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const id = (n: number) => `f0000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/runs?fixture=1"); });
afterEach(() => undo());
const wrap = (ui: React.ReactNode) => renderWithQuery(<AletheiaProvider><ToastHost>{ui}</ToastHost></AletheiaProvider>);

import { CompareBoard } from "./CompareBoard";

describe("CompareBoard", () => {
  it("shows the tiles and the rules that moved", async () => {
    wrap(<CompareBoard a={id(498)} b={id(499)} module="material_master" />);
    expect(await screen.findByTestId("compare-board", undefined, { timeout: 5000 })).toBeTruthy();
    expect(screen.getByText("Rules that moved")).toBeTruthy();
    expect(screen.getByText("Shown score")).toBeTruthy();
  });
  it("renders nothing without an object", () => {
    const { container } = wrap(<CompareBoard a={id(498)} b={id(499)} module={null} />);
    expect(container.querySelector("[data-testid=compare-board]")).toBeNull();
  });
});

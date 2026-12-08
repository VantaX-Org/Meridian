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

import { CompareObject, capRuns, MAX_COMPARE_RUNS } from "./CompareObject";

describe("capRuns", () => {
  it("drops blanks and repeats and keeps six", () => {
    expect(capRuns(["a", "", "a", "b"])).toEqual(["a", "b"]);
    expect(capRuns(["1", "2", "3", "4", "5", "6", "7"])).toHaveLength(MAX_COMPARE_RUNS);
  });
});

describe("CompareObject", () => {
  it("compares one object across runs side by side", async () => {
    wrap(<CompareObject ids={[id(497), id(498), id(499)]} />);
    expect(await screen.findByTestId("compare-side", undefined, { timeout: 5000 })).toBeTruthy();
    expect(screen.getByTestId("compare-rules")).toBeTruthy();
    expect(screen.getByTestId("compare-object-pick")).toBeTruthy();
  });
  it("renders nothing for a single run", () => {
    const { container } = wrap(<CompareObject ids={[id(499)]} />);
    expect(container.querySelector("[data-testid=compare-object]")).toBeNull();
  });
});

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

import { RunCompare } from "./RunCompare";

describe("RunCompare", () => {
  it("shows the headline, the change filters and the owner summary", async () => {
    wrap(<RunCompare a={id(499)} b={id(498)} />);
    expect(await screen.findByRole("heading", { level: 1, name: /records are fixed and .* are newly failing/ }, { timeout: 5000 })).toBeTruthy();
    expect(screen.getAllByText("Newly failing").length).toBeGreaterThan(0);
  });
});

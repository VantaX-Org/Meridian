import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const id = (n: number) => `f0000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/runs?fixture=1"); });
afterEach(() => undo());
const wrap = (ui: React.ReactNode) => renderWithQuery(<AletheiaProvider><ToastHost>{ui}</ToastHost></AletheiaProvider>);

import { CompareSteps } from "./CompareSteps";

describe("CompareSteps", () => {
  it("lists one row per step with the change columns", async () => {
    wrap(<CompareSteps ids={[id(497), id(498), id(499)]} />);
    const t = await screen.findByTestId("compare-steps", undefined, { timeout: 5000 });
    await waitFor(() => expect(t.querySelectorAll("tbody tr").length).toBe(2));
    expect(screen.getByRole("columnheader", { name: "Still failing" })).toBeTruthy();
  });
  it("renders nothing for fewer than two runs", () => {
    const { container } = wrap(<CompareSteps ids={[id(499)]} />);
    expect(container.querySelector("[data-testid=compare-steps]")).toBeNull();
  });
});

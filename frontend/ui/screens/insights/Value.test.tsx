import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/insights?fixture=1"); });
afterEach(() => { undo(); vi.restoreAllMocks(); });
const mount = (ui: React.ReactNode) => renderWithQuery(<AletheiaProvider>{ui}</AletheiaProvider>);

import { Value } from "./Value";

describe("Value", () => {
  it("shows the return tiles and how each figure is worked out", async () => {
    mount(<Value />);
    expect(await screen.findByRole("heading", { level: 1, name: "Value" })).toBeTruthy();
    expect(await screen.findByText("Risk mitigated", undefined, { timeout: 5000 })).toBeTruthy();
    expect(screen.getByText("Return multiple")).toBeTruthy();
    expect(screen.getByText("How each figure is worked out")).toBeTruthy();
    expect(screen.getByText("Impact portfolio")).toBeTruthy();
  });
});

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { ObjectFlowboard } from "./ObjectFlowboard";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }), useCurrentUser: () => null }));

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/o/ecc-production/material-master?fixture=1"); });
afterEach(() => undo());

describe("ObjectFlowboard", () => {
  it("shows the six-step stepper, gates, severity, failing fields, export and the Fix link", async () => {
    renderWithQuery(<AletheiaProvider><ToastHost><ObjectFlowboard system="ecc-production" module="material-master" /></ToastHost></AletheiaProvider>);
    expect(await screen.findByRole("heading", { level: 1 })).toBeTruthy();
    expect(await screen.findByText("Fields holding this object back", { selector: "h2, h3" })).toBeTruthy();
    for (const s of ["Pull", "Export to Excel", "Fix", "Import", "Re-score", "Load"]) expect(screen.getAllByText(s).length).toBeGreaterThan(0);
    expect(screen.getByText("DQS by country")).toBeTruthy();
    // Fixture runs carry by_country as the API sends it: a list, one bar per country with the gate tone.
    const gates = await screen.findAllByTestId("country-gate");
    expect(gates.map((g) => g.textContent?.slice(0, 3))).toEqual(["ZAF", "NAM", "BWA", "MOZ"]);
    expect(gates.every((g) => ["go", "watch", "stop"].includes(g.dataset.tone ?? ""))).toBe(true);
    expect(screen.queryByTestId("country-gap")).toBeNull();
    const fix = await screen.findByRole("link", { name: "Continue: Fix" });
    expect(fix.getAttribute("href")).toContain("/clean");
    expect(screen.getByRole("link", { name: "Full analysis" }).getAttribute("href")).toContain("/analysis");
  });
});

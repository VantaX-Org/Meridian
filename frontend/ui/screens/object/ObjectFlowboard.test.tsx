import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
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
    expect(screen.getByText("Score by country against the gates", { selector: "h2, h3" })).toBeTruthy();
    expect((await screen.findAllByTestId("country-gate")).length).toBeGreaterThan(0);
    expect(await screen.findByRole("radio", { name: "Manual" })).toBeTruthy();
    const fix = await screen.findByRole("link", { name: "Continue cleaning" });
    expect(fix.getAttribute("href")).toContain("/clean");
    expect(screen.getByRole("link", { name: "Full analysis" }).getAttribute("href")).toContain("/analysis");
  });

  it("asks before switching to Auto and saves it through the modes endpoint", async () => {
    renderWithQuery(<AletheiaProvider><ToastHost><ObjectFlowboard system="ecc-production" module="material-master" /></ToastHost></AletheiaProvider>);
    fireEvent.click(await screen.findByRole("radio", { name: "Auto" }));
    fireEvent.click(await screen.findByRole("button", { name: "Switch to Auto" }));
    expect((await screen.findByRole("radio", { name: "Auto" })).getAttribute("aria-checked")).toBe("true");
  });
});

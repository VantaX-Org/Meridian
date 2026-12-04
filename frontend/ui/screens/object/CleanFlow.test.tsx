import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { CleanFlow } from "./CleanFlow";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }), useCurrentUser: () => null }));

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/o/ecc-production/material-master/clean?fixture=1"); });
afterEach(() => undo());

describe("CleanFlow", () => {
  it("shows the stepper at Fix, the auto-clean split, owners, gaps, and back and next", async () => {
    renderWithQuery(<AletheiaProvider><ToastHost><CleanFlow system="ecc-production" module="material-master" /></ToastHost></AletheiaProvider>);
    expect(await screen.findByRole("heading", { level: 1 })).toBeTruthy();
    for (const s of ["Pull", "Export to Excel", "Fix", "Import", "Re-score", "Load"]) expect(screen.getAllByText(s).length).toBeGreaterThan(0);
    expect(screen.getByText("Fixed by Meridian", { selector: "h2" })).toBeTruthy();
    expect(screen.getByText("With the business in Excel", { selector: "h2" })).toBeTruthy();
    expect(screen.getByRole("tab", { name: /Auto-clean/ })).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: /Needs Excel/ }));
    expect(screen.getAllByRole("button", { name: "Apply auto-clean" }).length).toBeGreaterThan(0);
    expect(screen.getByTestId("owner-gap")).toBeTruthy();
    expect(screen.getByRole("link", { name: /^Back: / }).getAttribute("href")).toMatch(/\/o\/ecc-production\/material-master\?fixture=1$/);
    expect(screen.getByRole("link", { name: "Full fix screen" }).getAttribute("href")).toContain("/work?");
    expect(screen.getByRole("button", { name: "Next: Import workbooks" })).toBeTruthy();
  });
});

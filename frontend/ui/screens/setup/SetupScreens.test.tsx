import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { ProcessDesigner } from "./ProcessDesigner";
import { ScoringGates } from "./ScoringGates";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); });
afterEach(() => undo());

describe("Setup screens", () => {
  it("Process designer shows the Setup tab strip with the current tab marked", async () => {
    window.history.replaceState(null, "", "/setup/process?fixture=1");
    renderWithQuery(<AletheiaProvider><ProcessDesigner /></AletheiaProvider>);
    expect(await screen.findByRole("heading", { level: 1 })).toBeTruthy();
    const tab = screen.getAllByRole("link", { name: "Process designer" }).find((l) => l.getAttribute("aria-current") === "page");
    expect(tab?.getAttribute("href")).toContain("/setup/process");
    expect(screen.getByRole("link", { name: "Scoring and gates" }).getAttribute("href")).toContain("/setup/scoring");
  });

  it("Scoring and gates shows its head and tab strip", async () => {
    window.history.replaceState(null, "", "/setup/scoring?fixture=1");
    renderWithQuery(<AletheiaProvider><ScoringGates /></AletheiaProvider>);
    expect(await screen.findByRole("heading", { level: 1 })).toBeTruthy();
    expect(screen.getByRole("navigation", { name: "Setup" })).toBeTruthy();
  });
});

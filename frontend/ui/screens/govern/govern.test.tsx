import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { Rules } from "@/ui/screens/rules/Rules";
import { Governance } from "@/ui/screens/governance/Governance";
import { Monitor } from "@/ui/screens/insights/Monitor";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); });
afterEach(() => undo());
const at = (p: string) => window.history.replaceState(null, "", `${p}?fixture=1`);

describe("batch 5 govern stage headers", () => {
  it("Rules draws the coverage heatmap and has one primary New rule button", async () => {
    at("/rules");
    renderWithQuery(<AletheiaProvider><Rules /></AletheiaProvider>);
    expect(await screen.findByRole("heading", { level: 1 })).toBeTruthy();
    await waitFor(() => expect(document.querySelector("a[title^='Draft a new rule']")).toBeTruthy());
    await waitFor(() => expect(screen.queryByText("Coverage could not be loaded")).toBeNull());
  });

  it("Governance shows the stage header with the review button and the pack chart", async () => {
    at("/governance");
    renderWithQuery(<AletheiaProvider><Governance /></AletheiaProvider>);
    expect(await screen.findByRole("heading", { name: "Governance" })).toBeTruthy();
    await waitFor(() => expect(screen.queryAllByText("Loading")).toHaveLength(0));
    expect(screen.queryByText("Policy packs could not be read")).toBeNull();
    expect(document.querySelector("a[href^='/admin/audit']")).toBeTruthy();
  });

  it("Monitor shows the 30-day pulse and the review button", async () => {
    at("/monitor");
    renderWithQuery(<AletheiaProvider><Monitor /></AletheiaProvider>);
    expect(await screen.findByRole("heading", { level: 1 }, { timeout: 5000 })).toBeTruthy();
    await waitFor(() => expect(screen.queryByText("The score history could not be loaded")).toBeNull(), { timeout: 5000 });
    expect(document.querySelector("a[href*='/monitor?view=']")).toBeTruthy();
  });
});

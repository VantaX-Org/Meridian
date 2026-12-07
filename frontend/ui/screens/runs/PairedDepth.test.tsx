import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { PairedDepth } from "./PairedDepth";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/run/a/vs/b?fixture=1"); });
afterEach(() => undo());

describe("PairedDepth", () => {
  it("shows source and projected, says why the actual is missing, and builds the waterfall and plant heatmap", async () => {
    renderWithQuery(<PairedDepth module="material_master" runId="a" />);
    expect((await screen.findAllByText("61.4")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("78.2").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Not available").length).toBeGreaterThan(0);
    expect(screen.getByRole("list", { name: "Score waterfall" })).toBeTruthy();
    expect(await screen.findByRole("table", { name: "Failing records by plant and dimension" })).toBeTruthy();
    expect(screen.getByText("Cause clusters", { selector: "h2" })).toBeTruthy();
  });

  it("gives an honest empty state when there is no module to read", async () => {
    renderWithQuery(<PairedDepth module={null} runId="a" />);
    expect(await screen.findByText("No scores for this pair")).toBeTruthy();
    expect(screen.getByText("No plant split")).toBeTruthy();
  });
});

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { ConfigFindingsCard } from "./ConfigFindings";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/x?fixture=1"); });
afterEach(() => undo());

describe("config findings", () => {
  it("lists ghost configuration with each check beside its title", async () => {
    renderWithQuery(<ConfigFindingsCard kind="ghost" system="ECC-PRD" />);
    const grid = await screen.findByRole("group", { name: "Ghost configuration" }, { timeout: 5000 });
    expect(within(grid).getByText("GHOST-MM-plant")).toBeTruthy();
    expect(within(grid).getAllByText(/unused plant configurations/).length).toBeGreaterThan(0);
    expect(document.body.textContent).not.toContain(String.fromCharCode(0xb7));
  });
  it("lists shadow processes and alignment findings", async () => {
    renderWithQuery(<><ConfigFindingsCard kind="shadow" system="ECC-PRD" /><ConfigFindingsCard kind="alignment" system="ECC-PRD" /></>);
    const shadow = await screen.findByRole("group", { name: "Shadow configuration" }, { timeout: 5000 });
    expect(within(shadow).getByText("SHADOW-RTR")).toBeTruthy();
    const all = await screen.findByRole("group", { name: "Configuration alignment" });
    expect(within(all).getByText("NUMBER_RANGE-FI-KR: 5100000000-51000")).toBeTruthy();
  });
});

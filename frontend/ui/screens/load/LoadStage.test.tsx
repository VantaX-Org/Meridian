import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderScreen } from "./test-utils";
import { stubLayout } from "@/ui/testing/layout-stub";
import { LoadStage } from "./LoadStage";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/load?fixture=1"); });
afterEach(() => undo());

describe("LoadStage", () => {
  it("shows the three dials and the approve action", async () => {
    renderScreen(<LoadStage />);
    expect(await screen.findByText("Source, projected and actual")).toBeTruthy();
    expect(screen.getAllByText("Projected").length).toBeGreaterThan(0);
    const go = screen.getByRole("link", { name: "Approve the move" });
    expect(go.getAttribute("href")).toContain("/load/go-live");
  });
});

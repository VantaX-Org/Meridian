import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderScreen } from "./test-utils";
import { stubLayout } from "@/ui/testing/layout-stub";
import { Load } from "./Load";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/load?fixture=1");
});
afterEach(() => undo());

describe("Load", () => {
  it("renders its title and real rows in fixture mode", async () => {
    renderScreen(<Load />);
    expect(await screen.findByRole("heading", { level: 1, name: "Load" })).toBeTruthy();
    expect((await screen.findAllByRole("row")).length).toBeGreaterThan(0);
    expect(document.body.textContent ?? "").not.toContain(String.fromCharCode(0xb7));
  });

  it("shows the primary action and the five-stage move", async () => {
    renderScreen(<Load />);
    expect(await screen.findByRole("link", { name: "Approve the move" })).toBeTruthy();
    expect((await screen.findAllByText("Reconcile")).length).toBeGreaterThan(0);
  });
});

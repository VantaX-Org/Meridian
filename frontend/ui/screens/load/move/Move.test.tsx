import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderScreen } from "../test-utils";
import { stubLayout } from "@/ui/testing/layout-stub";
import { Move } from "./Move";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/load/move?fixture=1"); });
afterEach(() => undo());

describe("Move", () => {
  it("opens on the systems step of seven", async () => {
    renderScreen(<Move />);
    expect(await screen.findByRole("heading", { level: 1, name: "Move to new instance" })).toBeTruthy();
    for (const s of ["Systems", "Scope", "Plan", "Preflight", "Load", "Reconcile", "Delta"]) expect(screen.getAllByText(s).length).toBeGreaterThan(0);
  });
});

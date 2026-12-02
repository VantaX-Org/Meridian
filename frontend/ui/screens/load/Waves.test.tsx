import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderScreen } from "./test-utils";
import { stubLayout } from "@/ui/testing/layout-stub";
import { Waves } from "./Waves";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/load/waves?fixture=1");
});
afterEach(() => undo());

describe("Waves", () => {
  it("renders its title and real rows in fixture mode", async () => {
    renderScreen(<Waves />);
    expect(await screen.findByRole("heading", { level: 1, name: "Migration waves" })).toBeTruthy();
    expect((await screen.findAllByRole("row")).length).toBeGreaterThan(0);
    expect(document.body.textContent ?? "").not.toContain(String.fromCharCode(0xb7));
  });
  it("opens with a summary rail of waves by verdict and the next target date", async () => {
    renderScreen(<Waves />);
    expect(await screen.findByText("Next target date")).toBeTruthy();
    const rail = document.querySelector(".mx-tiles")!;
    expect(rail.textContent).toContain("No-go");
    expect(rail.textContent).toContain("signed off");
  });
});

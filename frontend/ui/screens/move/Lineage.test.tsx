import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderScreen } from "../load/test-utils";
import { stubLayout } from "@/ui/testing/layout-stub";
import { Lineage } from "./Lineage";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/map?fixture=1");
});
afterEach(() => undo());

describe("Lineage", () => {
  it("renders the title, the one primary action and no middle dot", async () => {
    renderScreen(<Lineage />);
    expect(await screen.findByRole("heading", { level: 1, name: "Lineage" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Fix at the source" })).toBeTruthy();
    expect(document.body.textContent ?? "").not.toContain(String.fromCharCode(0xb7));
  });
});

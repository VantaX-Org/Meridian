import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderScreen } from "./test-utils";
import { stubLayout } from "@/ui/testing/layout-stub";
import { LoadD } from "./LoadD";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/load?fixture=1"); });
afterEach(() => undo());

describe("LoadD", () => {
  it("shows the load order and the reconciliation of the last load", async () => {
    renderScreen(<LoadD scope="load" />);
    expect((await screen.findAllByText("Load order")).length).toBeGreaterThan(0);
    expect(screen.getByText("Reconciliation of the last load")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Open the load order" }).getAttribute("title")).toBe("Open the full load order");
  });
});

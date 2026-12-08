import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderScreen } from "./test-utils";
import { stubLayout } from "@/ui/testing/layout-stub";
import { LoadTabs } from "./LoadTabs";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/load?fixture=1"); });
afterEach(() => undo());

describe("LoadTabs", () => {
  it("shows the plan tab and switches to the simulation, with the batch button disabled and a reason", async () => {
    renderScreen(<LoadTabs />);
    expect((await screen.findAllByText("Move plans")).length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("tab", { name: "Simulation" }));
    const make = await screen.findByRole("button", { name: "Make the batch" });
    expect((make as HTMLButtonElement).disabled).toBe(true);
    expect(make.getAttribute("title")).toBeTruthy();
  });
  it("offers the workbook upload", async () => {
    renderScreen(<LoadTabs />);
    fireEvent.click(await screen.findByRole("tab", { name: "SF workbook" }));
    expect(screen.getByRole("button", { name: "Upload the workbook" }).getAttribute("title")).toBe("Upload the target workbook for this object");
  });
});

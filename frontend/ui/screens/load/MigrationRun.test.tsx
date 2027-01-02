import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, within } from "@testing-library/react";
import { renderScreen } from "./test-utils";
import { stubLayout } from "@/ui/testing/layout-stub";
import { MigrationRun } from "./MigrationRun";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/load/runs/mig-0002?fixture=1");
});
afterEach(() => undo());

describe("MigrationRun", () => {
  it("renders its title and real rows in fixture mode", async () => {
    renderScreen(<MigrationRun id="mig-0002" />);
    expect(await screen.findByRole("heading", { level: 1, name: "Run mig-0002" })).toBeTruthy();
    expect((await screen.findAllByRole("row")).length).toBeGreaterThan(0);
    expect(document.body.textContent ?? "").not.toContain(String.fromCharCode(0xb7));
  });

  it("offers the realignment report download with a tooltip", async () => {
    renderScreen(<MigrationRun id="mig-0002" />);
    const btn = await screen.findByRole("button", { name: /Realignment report/ }, { timeout: 5000 });
    expect(btn.getAttribute("title")).toMatch(/realignment/);
  });

  it("checks, test-runs and loads into the staging tables", async () => {
    window.history.replaceState(null, "", "/load/runs/mig-0002?fixture=1&role=admin");
    renderScreen(<MigrationRun id="mig-0002" />);
    fireEvent.click(await screen.findByRole("tab", { name: /Target load/ }));
    fireEvent.click(await screen.findByRole("radio", { name: /SQL into the SAP HANA staging schema/ }));
    expect((await screen.findAllByText("/MIGNOW/S_MARC")).length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: "Test run" }));
    expect((await screen.findAllByText("Checked")).length).toBe(2);
    fireEvent.click(screen.getByRole("button", { name: "Load into staging" }));
    fireEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Load into staging" }));
    expect((await screen.findAllByText("Written")).length).toBe(2);
    expect(screen.getByText("13,831")).toBeTruthy();
  });

  it("disables staging load with a reason for a read-only role", async () => {
    window.history.replaceState(null, "", "/load/runs/mig-0002?fixture=1&role=viewer");
    renderScreen(<MigrationRun id="mig-0002" />);
    fireEvent.click(await screen.findByRole("tab", { name: /Target load/ }));
    fireEvent.click(await screen.findByRole("radio", { name: /SQL into the SAP HANA staging schema/ }));
    const btn = await screen.findByRole("button", { name: "Load into staging" });
    expect(btn.hasAttribute("disabled")).toBe(true);
    expect(btn.parentElement?.getAttribute("title")).toMatch(/cannot load/);
    expect((await within(document.body).findAllByText("/MIGNOW/S_MARA")).length).toBeGreaterThan(0);
  });
});

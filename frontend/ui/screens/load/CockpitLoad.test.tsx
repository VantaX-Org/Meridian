import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderScreen } from "./test-utils";
import { stubLayout } from "@/ui/testing/layout-stub";
import { CockpitLoad } from "./CockpitLoad";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

const can = vi.hoisted(() => ({ allow: true }));
vi.mock("@/lib/permissions", async (orig) => ({ ...(await orig<Record<string, unknown>>()), useCan: () => () => can.allow }));
vi.mock("@/ui/screens/admin/common", async (orig) => ({ ...(await orig<Record<string, unknown>>()), useCan: () => () => can.allow }));

let undo: () => void = () => undefined;
beforeEach(() => {
  can.allow = true;
  undo = stubLayout();
  window.history.replaceState(null, "", "/load/runs/mig-0002?fixture=1");
});
afterEach(() => undo());

describe("CockpitLoad", () => {
  it("walks the target rules, the checks with the target's findings, the reconcile and a refused undo", async () => {
    renderScreen(<CockpitLoad id="mig-0002" />);
    expect(await screen.findByText("Not reconciled yet")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Draft an undo" }) as HTMLButtonElement).disabled).toBe(true);
    // the staging checks carry the target rules' findings and the rule that found them
    expect(await screen.findByText("DDT-FIX-MARA-MTART")).toBeTruthy();
    expect(screen.getByText("12 warnings")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Generate the target rules" }));
    expect(await screen.findByText(/2 staging tables read/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Reconcile the load" }));
    expect(await screen.findByText("MATNR=000000000000004711")).toBeTruthy();
    expect(screen.getByText("Found in staging")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Draft an undo" }));
    expect(await screen.findByText("Nothing of this load can be undone through SAP.")).toBeTruthy();
  });

  it("a filled workbook is checked in place of the run's tables", async () => {
    renderScreen(<CockpitLoad id="mig-0002" />);
    const input = screen.getByLabelText("The filled collection workbook") as HTMLInputElement;
    fireEvent.change(input, { target: { files: [new File(["x"], "filled.xlsx")] } });
    expect(await screen.findByText("Checks and loads the filled workbook")).toBeTruthy();
    await waitFor(() => expect(screen.getByRole("button", { name: "Load the run's cleaned tables instead" })).toBeTruthy());
  });

  it("shows the approver which workbook they approve and binds the decision to it", async () => {
    renderScreen(<CockpitLoad id="mig-0003" />);
    expect(await screen.findByText("No workbook checked yet")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("The filled collection workbook"), { target: { files: [new File(["x"], "plant_1000_filled.xlsx")] } });
    expect(await screen.findByText("3f9a1c0e7b2d")).toBeTruthy();
    expect(screen.getAllByText("plant_1000_filled.xlsx").length).toBe(2); // the drop zone and the approval panel
    expect(screen.getByRole("group", { name: "Rows per table in the workbook" })).toBeTruthy();
    expect(screen.getByText("0 tables fail; 0 blocking findings, 12 warnings")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Approve this workbook" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Approve this workbook" })).toBeNull());
    expect(screen.getByText("Alex Example")).toBeTruthy();
  });

  it("says why a role cannot generate, download or reconcile", async () => {
    can.allow = false;
    renderScreen(<CockpitLoad id="mig-0002" />);
    const gen = await screen.findByRole("button", { name: "Generate the target rules" }) as HTMLButtonElement;
    expect(gen.disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Download the template" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Reconcile the load" }) as HTMLButtonElement).title).toBe("Your role cannot change master data.");
  });
});

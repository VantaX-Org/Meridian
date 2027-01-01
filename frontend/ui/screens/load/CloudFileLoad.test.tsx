import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderScreen } from "./test-utils";
import { stubLayout } from "@/ui/testing/layout-stub";
import { CloudFileLoad } from "./CloudFileLoad";
import { MigrationRun } from "./MigrationRun";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

const can = vi.hoisted(() => ({ allow: true }));
vi.mock("@/lib/permissions", async (orig) => ({ ...(await orig<Record<string, unknown>>()), useCan: () => () => can.allow }));
vi.mock("@/ui/screens/admin/common", async (orig) => ({ ...(await orig<Record<string, unknown>>()), useCan: () => () => can.allow }));

const CNQ = "a1b2c3d4-0005-4000-8000-000000000005";
let undo: () => void = () => undefined;
beforeEach(() => {
  can.allow = true;
  undo = stubLayout();
  window.history.replaceState(null, "", "/load/runs/mig-0005?fixture=1");
});
afterEach(() => undo());

describe("CloudFileLoad", () => {
  it("walks rules, the filled template and a failing dry run that blocks the load and the files", async () => {
    renderScreen(<CloudFileLoad id="mig-0005" systemId={CNQ} kind="concur" />);
    expect(await screen.findByText("Nothing loaded yet")).toBeTruthy();
    expect(screen.getByText("Not checked yet")).toBeTruthy();
    expect(screen.getByText(/must not be mixed/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Generate the target rules" }));
    expect(await screen.findByText("248 rules generated.")).toBeTruthy();

    fireEvent.change(screen.getByLabelText("The filled template"), { target: { files: [new File(["x"], "filled-bad.xlsx")] } });
    expect(await screen.findByText("3 records read")).toBeTruthy();
    expect(screen.getByText(/#REF!/)).toBeTruthy();

    // a user without a family name fails the required rule: nothing can be loaded or written
    fireEvent.click(screen.getByRole("button", { name: "Run the dry run" }));
    expect(await screen.findByText("CNQ-REQ-Users-name.familyName")).toBeTruthy();
    expect(screen.getAllByText("Not ready").length).toBeGreaterThan(0);
    expect((screen.getByRole("button", { name: "Load the approved records" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Download the import files" }) as HTMLButtonElement).title).toBe("The dry run found errors.");
  });

  it("loads the approved records, shows each record's status with pending provisioning, and reconciles", async () => {
    renderScreen(<CloudFileLoad id="mig-0005" systemId={CNQ} kind="concur" />);
    fireEvent.change(await screen.findByLabelText("The filled template"), { target: { files: [new File(["x"], "filled.xlsx")] } });
    await screen.findByText("3 records read");
    fireEvent.click(screen.getByRole("button", { name: "Run the dry run" }));
    expect((await screen.findAllByText("Ready")).length).toBeGreaterThan(0);
    expect(await screen.findByText("concur records: Users 3")).toBeTruthy();

    // not approved yet: the server refuses the load and says why
    fireEvent.click(screen.getByRole("button", { name: "Load the approved records" }));
    expect(await screen.findByText(/No one has approved these records yet/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Approve these records" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Approve these records" })).toBeNull());
    fireEvent.click(screen.getByRole("button", { name: "Load the approved records" }));
    expect(await screen.findByText("userName=bo@b.example")).toBeTruthy();
    expect(screen.getAllByText("Still provisioning").length).toBeGreaterThan(0);

    const reconcile = screen.getByRole("button", { name: "Reconcile the load" }) as HTMLButtonElement;
    await waitFor(() => expect(reconcile.disabled).toBe(false));
    fireEvent.click(reconcile);
    expect(await screen.findByRole("group", { name: "Records missing or different" })).toBeTruthy();
  });

  it("says why a role cannot generate, download or load", async () => {
    can.allow = false;
    renderScreen(<CloudFileLoad id="mig-0005" systemId={CNQ} kind="ariba" />);
    const gen = await screen.findByRole("button", { name: "Generate the target rules" }) as HTMLButtonElement;
    expect(gen.disabled).toBe(true);
    expect(screen.getByText(/numbered in SAP's import order/)).toBeTruthy();
    expect((screen.getByRole("button", { name: "Download the template" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Load the approved records" }) as HTMLButtonElement).title).toBe("Your role cannot change master data.");
  });

  it("the run's target load tab shows this screen for a Concur target", async () => {
    window.history.replaceState(null, "", "/load/runs/mig-0005?fixture=1&role=admin");
    renderScreen(<MigrationRun id="mig-0005" />);
    fireEvent.click(await screen.findByRole("tab", { name: /Target load/ }));
    await waitFor(() => expect(screen.getByText(/must not be mixed/)).toBeTruthy());
  });
});

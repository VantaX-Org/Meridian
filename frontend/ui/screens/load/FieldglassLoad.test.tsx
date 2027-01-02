import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderScreen } from "./test-utils";
import { stubLayout } from "@/ui/testing/layout-stub";
import { FieldglassLoad } from "./FieldglassLoad";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

const can = vi.hoisted(() => ({ allow: true }));
vi.mock("@/lib/permissions", async (orig) => ({ ...(await orig<Record<string, unknown>>()), useCan: () => () => can.allow }));
vi.mock("@/ui/screens/admin/common", async (orig) => ({ ...(await orig<Record<string, unknown>>()), useCan: () => () => can.allow }));

const FG = "a1b2c3d4-0009-4000-8000-000000000009";
let undo: () => void = () => undefined;
beforeEach(() => {
  can.allow = true;
  undo = stubLayout();
  window.history.replaceState(null, "", "/load/runs/mig-0004?fixture=1");
});
afterEach(() => undo());

describe("FieldglassLoad", () => {
  it("walks the connector, rules, the filled file, the dry run, approval, upload and reconcile", async () => {
    renderScreen(<FieldglassLoad id="mig-0004" systemId={FG} />);
    expect(await screen.findByText("the upload connector name is not set")).toBeTruthy();
    expect(screen.getByText(/SAP Fieldglass documents no test-run mode/)).toBeTruthy();
    expect(screen.getByText("Nothing uploaded yet")).toBeTruthy();

    fireEvent.change(screen.getByLabelText("Connector", { selector: "select" }), { target: { value: "cost_center" } });
    fireEvent.change(screen.getByLabelText(/^Upload connector name/), { target: { value: "Upload Cost Centers API" } });
    fireEvent.change(screen.getByLabelText("Version", { selector: "select" }), { target: { value: "API-A-V1.0" } });
    fireEvent.click(screen.getByRole("button", { name: "Save the connector" }));
    await waitFor(() => expect(screen.queryByText("the upload connector name is not set")).toBeNull());

    fireEvent.click(screen.getByRole("button", { name: "Generate the target rules" }));
    expect(await screen.findByText("6 rules generated.")).toBeTruthy();

    fireEvent.change(screen.getByLabelText("The filled upload file"), { target: { files: [new File(["x"], "cc.csv")] } });
    expect(await screen.findByText("2 records read")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Run the dry run" }));
    expect(await screen.findByText("Fieldglass records: cost_center 2")).toBeTruthy();

    // not approved yet: the server refuses and says why
    fireEvent.click(screen.getByRole("button", { name: "Upload the approved records" }));
    expect(await screen.findByText(/No one has approved these records yet/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Approve these records" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Approve these records" })).toBeNull());
    fireEvent.click(screen.getByRole("button", { name: "Upload the approved records" }));
    expect(await screen.findByText("Received")).toBeTruthy();

    const reconcile = screen.getByRole("button", { name: "Reconcile the load" }) as HTMLButtonElement;
    await waitFor(() => expect(reconcile.disabled).toBe(false));
    fireEvent.click(reconcile);
    expect(await screen.findByText("Found in the target")).toBeTruthy();
  });

  it("keeps every write disabled for a user without the roles", async () => {
    can.allow = false;
    renderScreen(<FieldglassLoad id="mig-0004" systemId={FG} />);
    expect((await screen.findAllByText("Cost Center Upload")).length).toBeGreaterThan(0);
    for (const name of ["Save the connector", "Generate the target rules", "Run the dry run", "Upload the approved records"]) {
      expect((screen.getByRole("button", { name }) as HTMLButtonElement).disabled).toBe(true);
    }
  });
});

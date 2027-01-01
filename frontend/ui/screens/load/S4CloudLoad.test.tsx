import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderScreen } from "./test-utils";
import { stubLayout } from "@/ui/testing/layout-stub";
import { S4CloudLoad } from "./S4CloudLoad";
import { MigrationRun } from "./MigrationRun";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

const can = vi.hoisted(() => ({ allow: true }));
vi.mock("@/lib/permissions", async (orig) => ({ ...(await orig<Record<string, unknown>>()), useCan: () => () => can.allow }));
vi.mock("@/ui/screens/admin/common", async (orig) => ({ ...(await orig<Record<string, unknown>>()), useCan: () => () => can.allow }));

const S4C = "a1b2c3d4-0004-4000-8000-000000000004";
let undo: () => void = () => undefined;
beforeEach(() => {
  can.allow = true;
  undo = stubLayout();
  window.history.replaceState(null, "", "/load/runs/mig-0004?fixture=1");
});
afterEach(() => undo());

describe("S4CloudLoad", () => {
  it("walks documents, value lists, rules, the filled template, the dry run, approval, load and reconcile", async () => {
    renderScreen(<S4CloudLoad id="mig-0004" systemId={S4C} />);
    expect(await screen.findByText("ZAPI_TEST_ITEM")).toBeTruthy();
    expect(screen.getByText("Not reconciled yet")).toBeTruthy();
    expect(screen.getByText("No records checked yet")).toBeTruthy();
    expect(screen.getByText(/SAP documents no test-run mode/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Read the value lists" }));
    fireEvent.click(screen.getByRole("button", { name: "Generate the target rules" }));
    expect(await screen.findByText("14 rules generated.")).toBeTruthy();

    fireEvent.change(screen.getByLabelText("The filled template"), { target: { files: [new File(["x"], "filled.xlsx")] } });
    expect(await screen.findByText("3 records read")).toBeTruthy();
    expect(screen.getByText(/#REF!/)).toBeTruthy();

    expect((screen.getByRole("button", { name: "Load the approved records" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Run the dry run" }));
    expect(await screen.findByText("S4T-VL-Item-Category")).toBeTruthy();
    // the approver sees the records the dry run checked, by name and fingerprint
    expect(await screen.findByText("OData records: Item 3")).toBeTruthy();
    expect(screen.getByText("7d2e4b9a1c3f")).toBeTruthy();

    // not approved yet: the server refuses the load and says why
    fireEvent.click(screen.getByRole("button", { name: "Load the approved records" }));
    expect(await screen.findByText(/No one has approved these records yet/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Approve these records" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Approve these records" })).toBeNull());
    fireEvent.click(screen.getByRole("button", { name: "Load the approved records" }));
    expect(await screen.findByText("ItemID=I8")).toBeTruthy();
    expect(screen.getAllByText("Created").length).toBeGreaterThan(0);

    const reconcile = screen.getByRole("button", { name: "Reconcile the load" }) as HTMLButtonElement;
    await waitFor(() => expect(reconcile.disabled).toBe(false));
    fireEvent.click(reconcile);
    expect(await screen.findByRole("group", { name: "Records missing or different" })).toBeTruthy();
    expect(screen.getByText("Found in the target")).toBeTruthy();
  });

  it("says why a role cannot save, generate, download or load", async () => {
    can.allow = false;
    renderScreen(<S4CloudLoad id="mig-0004" systemId={S4C} />);
    const gen = await screen.findByRole("button", { name: "Generate the target rules" }) as HTMLButtonElement;
    expect(gen.disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Download the template" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Load the approved records" }) as HTMLButtonElement).title).toBe("Your role cannot change master data.");
  });

  it("the run's target load tab shows this screen for an S/4HANA Cloud target", async () => {
    window.history.replaceState(null, "", "/load/runs/mig-0004?fixture=1&role=admin");
    renderScreen(<MigrationRun id="mig-0004" />);
    fireEvent.click(await screen.findByRole("tab", { name: /Target load/ }));
    await waitFor(() => expect(screen.getByText("ZAPI_TEST_ITEM")).toBeTruthy());
  });
});

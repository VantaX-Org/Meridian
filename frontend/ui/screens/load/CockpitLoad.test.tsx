import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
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
/** The live SQL path: the dry run of the run's cleaned tables against the target's staging tables. */
const pickSql = async () => fireEvent.click(await screen.findByRole("radio", { name: /SQL into the SAP HANA staging schema/ }));

describe("CockpitLoad", () => {
  it("walks the target rules, the checks with the target's findings, the reconcile and a refused undo", async () => {
    renderScreen(<CockpitLoad id="mig-0002" />);
    await pickSql();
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
    await pickSql();
    const input = screen.getByLabelText("The filled collection workbook") as HTMLInputElement;
    fireEvent.change(input, { target: { files: [new File(["x"], "filled.xlsx")] } });
    expect(await screen.findByText("SQL into the SAP HANA staging schema: checks and loads the filled workbook")).toBeTruthy();
    await waitFor(() => expect(screen.getByRole("button", { name: "Load the run's cleaned tables instead" })).toBeTruthy());
  });

  it("shows the approver which workbook they approve and binds the decision to it", async () => {
    renderScreen(<CockpitLoad id="mig-0003" />);
    expect(await screen.findByText("No workbook checked yet")).toBeTruthy();
    await pickSql();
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
  it("a move pack groups by model, picks an object, shows its load order, gaps and blocking consistency, and reads the target back", async () => {
    renderScreen(<CockpitLoad id="mig-0002" />);
    await pickSql();
    const packSel = (await screen.findByLabelText("Mapping pack")) as HTMLSelectElement;
    await waitFor(() => expect(packSel.querySelector("optgroup[label='Finance master data and open items']")).toBeTruthy());
    expect((screen.getByLabelText("Object of the pack") as HTMLSelectElement).disabled).toBe(true);
    fireEvent.change(packSel, { target: { value: "sap_finance" } });
    fireEvent.change(screen.getByLabelText("Object of the pack"), { target: { value: "ar_open_item" } });
    // the load order warns: the open items come before the Customer object is in this target
    expect(await screen.findByText(/FI - Accounts receivable open item needs 1 object loaded first: Customer/)).toBeTruthy();
    expect(screen.getByRole("group", { name: "Load order of the pack's objects" })).toBeTruthy();
    expect(screen.getByText("What this pack does not move")).toBeTruthy();
    expect(screen.getByText("house_bank")).toBeTruthy();
    // the dry run carries the pack's consistency findings; an error blocks the load
    expect(await screen.findByText("not_balanced")).toBeTruthy();
    // ... as the finding card every finding takes: severity, reach over the rows checked, why, fix, source, keys
    const card = screen.getByRole("article", { name: /^not_balanced / });
    expect(within(card).getByText("Critical")).toBeTruthy();
    expect(within(card).getByText("Blocks the load")).toBeTruthy();
    expect(within(card).getByText("1 of 2 rows fail (50% pass)")).toBeTruthy();
    expect(within(card).getByText(/migration clearing accounts would not total zero after the load/)).toBeTruthy();
    expect(within(card).getByText(/name the migration clearing accounts in the pack parameters/)).toBeTruthy();
    expect(within(card).getByText(/MigrationObjects_OP_EN\.pdf, p\.180/)).toBeTruthy();
    expect(within(card).getByText("1000|EUR")).toBeTruthy();
    expect(within(screen.getByRole("article", { name: /^balance_from_items / })).getByText("Warning")).toBeTruthy();
    expect(screen.getByText(/4 failing records are kept as record issues of the source run/)).toBeTruthy();
    expect(screen.getByText(/1 prerequisite is not loaded into this target yet/)).toBeTruthy();
    await waitFor(() => expect((screen.getByRole("button", { name: "Load into staging" }) as HTMLButtonElement).disabled).toBe(true));
    // the reason the load is held is said on the screen, not only in a tooltip
    expect(screen.getByText(/The pack's consistency checks block the load: 1 record fails/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Reconcile the load" }));
    expect(await screen.findByText("The target's own tables differ from what the pack sent.")).toBeTruthy();
    // a reconcile does not mark the load done: nothing was written to staging
    expect(screen.getAllByText("Check and load")[0].closest("li")?.getAttribute("data-state")).not.toBe("done");
    expect(screen.getByText("BUKRS=1000|HKONT=0000140000|WAERS=EUR")).toBeTruthy();
  });

  it("a pack without Cockpit objects keeps the object picker off and shows no load order", async () => {
    renderScreen(<CockpitLoad id="mig-0002" />);
    const packSel = (await screen.findByLabelText("Mapping pack")) as HTMLSelectElement;
    await waitFor(() => expect(packSel.querySelector("option[value='sap_hcm_infotypes']")).toBeTruthy());
    fireEvent.change(packSel, { target: { value: "sap_hcm_infotypes" } });
    expect((screen.getByLabelText("Object of the pack") as HTMLSelectElement).disabled).toBe(true);
    expect(screen.queryByText("Load order")).toBeNull();
  });
});

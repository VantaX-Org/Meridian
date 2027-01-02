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

const radio = (name: RegExp) => screen.findByRole("radio", { name }) as Promise<HTMLInputElement>;

describe("staging paths", () => {
  it("defaults to the Cockpit's own file, marks the legacy module not certifiable and off, and says why", async () => {
    renderScreen(<CockpitLoad id="mig-0002" />);
    const file = await radio(/The Cockpit's own template file/);
    expect(file.checked).toBe(true);
    expect(file.closest("label")?.textContent).toMatch(/Recommended/);
    expect(file.closest("label")?.textContent).toMatch(/Nothing written to SAP/);
    const fm = await radio(/Customer function module \(legacy\)/);
    expect(fm.disabled).toBe(true);
    expect(fm.closest("label")?.textContent).toMatch(/Not certifiable/);
    expect(fm.closest("label")?.textContent).toMatch(/MERIDIAN_STAGING_LOAD_FUNCTION/);
    expect((await radio(/SQL into the SAP HANA staging schema/)).disabled).toBe(false);
    // the hand-off needs both files; nothing is read from SAP before then
    expect(screen.getByText("Drop the filled workbook and the Cockpit template")).toBeTruthy();
    expect(screen.getAllByText("Check and hand off").length).toBeGreaterThan(0);
  });

  it("checks the filled workbook against the template and hands off the Cockpit file", async () => {
    renderScreen(<CockpitLoad id="mig-0002" />);
    await radio(/The Cockpit's own template file/);
    fireEvent.change(screen.getByLabelText("The project's Cockpit template (optional)"), { target: { files: [new File(["<x/>"], "Product.xml")] } });
    fireEvent.change(screen.getByLabelText("The filled collection workbook"), { target: { files: [new File(["x"], "filled.xlsx")] } });
    const btn = await screen.findByRole("button", { name: "Download the Cockpit file" }) as HTMLButtonElement;
    await waitFor(() => expect(btn.disabled).toBe(false));
    expect(btn.parentElement?.getAttribute("title")).toMatch(/approval of this workbook for this target/);
    expect(screen.queryByRole("button", { name: "Load into staging" })).toBeNull();
    URL.createObjectURL = vi.fn(() => "blob:x");
    URL.revokeObjectURL = vi.fn();
    fireEvent.click(btn);
    // the hand-off completes the load step; the read-back stays optional on this path
    await waitFor(() => expect(URL.createObjectURL).toHaveBeenCalled());
  });

  it("the SQL path shows what the direct write fills in, the records fingerprint and the one-transaction load", async () => {
    renderScreen(<CockpitLoad id="mig-0002" />);
    fireEvent.click(await radio(/SQL into the SAP HANA staging schema/));
    expect(await screen.findByText("What the direct write fills in (KBA 3588725)")).toBeTruthy();
    expect(screen.getAllByText("212 blanks in ERSDA are written as its default").length).toBeGreaterThan(0);
    expect(screen.getByText("9c2e4a7f1b3d")).toBeTruthy();
    expect(screen.getByText("Records approval")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Load into staging" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog.textContent).toMatch(/one transaction/);
    fireEvent.click(within(dialog).getByRole("button", { name: "Load into staging" }));
    expect((await screen.findAllByText("Written")).length).toBe(2);
  });

  it("an S/4HANA Cloud target names SAP_COM_0678, lists what is unverified, and takes the staging schema over TLS only", async () => {
    window.history.replaceState(null, "", "/load/runs/mig-0004?fixture=1");
    renderScreen(<CockpitLoad id="mig-0004" />);
    const sql = await radio(/SQL into the SAP HANA staging schema/);
    expect(sql.disabled).toBe(true);
    expect(sql.closest("label")?.textContent).toMatch(/SAP_COM_0678/);
    fireEvent.click(within(sql.closest("label") as HTMLElement).getByText(/points not verified/));
    expect(screen.getByText(/its setup steps were not verified/)).toBeTruthy();
    expect(await screen.findByText("Staging database: not set")).toBeTruthy();
    expect((screen.getByRole("switch", { name: "Encrypted connection (TLS)" }) as HTMLInputElement).disabled).toBe(true);
    const save = screen.getByRole("button", { name: "Save the staging database" }) as HTMLButtonElement;
    expect(save.title).toBe("Fill in host, user, schema and password first.");
    fireEvent.change(screen.getByLabelText("Host"), { target: { value: "abc.hana.example" } });
    fireEvent.change(screen.getByLabelText("Schema"), { target: { value: "MIG" } });
    fireEvent.change(screen.getByLabelText("Database user"), { target: { value: "MIG_USER" } });
    fireEvent.change(screen.getByLabelText(/^Password/), { target: { value: "s3cret" } });
    fireEvent.click(save);
    expect(await screen.findByText("Staging database: MIG on abc.hana.example")).toBeTruthy();
    await waitFor(async () => expect((await radio(/SQL into the SAP HANA staging schema/)).disabled).toBe(false));
  });

  it("a role without system rights sees the staging database read-only with the reason", async () => {
    can.allow = false;
    renderScreen(<CockpitLoad id="mig-0002" />);
    const save = await screen.findByRole("button", { name: "Save the staging database" }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    expect(save.title).toMatch(/Your role/);
  });

  it("says so when the paths cannot be loaded", async () => {
    window.history.replaceState(null, "", "/load/runs/mig-9999?fixture=1");
    renderScreen(<CockpitLoad id="mig-9999" />);
    expect(await screen.findByText("The staging paths could not be loaded")).toBeTruthy();
  });
});

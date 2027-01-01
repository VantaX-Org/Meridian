import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { stubLayout } from "@/ui/testing/layout-stub";
import { ToastHost } from "@/ui/kit";
import { fixtureSniff, fixtureSourceDryRun } from "@/lib/api/v2/fixtures/migration";
import { renderScreen } from "./test-utils";
import { SourceProfile, packColumns } from "./SourceProfile";

const m = vi.hoisted(() => ({ systems: vi.fn(), packs: vi.fn(), pack: vi.fn(), sniff: vi.fn(), run: vi.fn() }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/lib/api/v2/runs", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/runs")>()), getSystemsExtended: m.systems }));
vi.mock("@/lib/api/v2/migration", async (orig) => ({
  ...(await orig<typeof import("@/lib/api/v2/migration")>()),
  getMappingPacks: m.packs, getMappingPack: m.pack, sniffSource: m.sniff, dryRunSource: m.run,
}));

const BODY = { pack: "generic_hr_csv", maps: [{ to: "job", from: "payroll", fields: { person_id: "employee_id", valid_from: "effective_date", seq: { value: "1" } } }] };
let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.history.replaceState(null, "", "/load/templates?fixture=1");
  m.systems.mockResolvedValue([{ id: "sf1", name: "SF test", system_type: "successfactors" }]);
  m.packs.mockResolvedValue({ packs: [{ pack: "generic_hr_csv", title: "Flat export", shipped: true, source_type: "file" }, { pack: "sf_to_sf", shipped: true, source_type: "sf" }], canonical: [] });
  m.pack.mockResolvedValue({ pack: "generic_hr_csv", version: null, body: BODY, sha256: "x", versions: [] });
  m.sniff.mockResolvedValue(fixtureSniff("payroll.csv"));
  m.run.mockResolvedValue(fixtureSourceDryRun("generic_hr_csv"));
});
afterEach(() => { undo(); vi.clearAllMocks(); });
const card = () => renderScreen(<ToastHost><SourceProfile /></ToastHost>);
const upload = () => fireEvent.change(screen.getByLabelText("Choose the export or database file"), { target: { files: [new File(["a;b"], "payroll.csv")] } });

describe("SourceProfile", () => {
  it("offers the plain columns a pack reads from one table", () => {
    expect(packColumns(BODY, "payroll")).toEqual(["effective_date", "employee_id"]);
    expect(packColumns(BODY, "other")).toEqual([]);
  });

  it("shows the sniffed profile, renames a column and sends the edited profile to the dry run", async () => {
    card();
    upload();
    expect(await screen.findByText("3 rows, 4 columns.")).toBeTruthy();
    expect((screen.getByLabelText("Delimiter") as HTMLInputElement).value).toBe(";");
    expect((screen.getByLabelText("Date format") as HTMLSelectElement).value).toBe("%d.%m.%Y");
    await waitFor(() => expect(screen.getAllByRole("option", { name: "employee_id" }).length).toBeGreaterThan(0));
    fireEvent.change(screen.getByLabelText("Pack column for Emp No"), { target: { value: "employee_id" } });
    fireEvent.click(screen.getByRole("button", { name: "Dry run" }));
    await waitFor(() => expect(m.run).toHaveBeenCalled());
    const spec = m.run.mock.calls[0][1];
    expect(spec).toMatchObject({ pack: "generic_hr_csv", target_system_id: "sf1" });
    expect(spec.profiles[0].columns).toEqual({ "Emp No": "employee_id" });
    expect(await screen.findByText("Not clean")).toBeTruthy();
    expect(screen.getByText("1 record(s) have no value for the required field position")).toBeTruthy();
  });

  it("shows why a file could not be read, with a retry", async () => {
    m.sniff.mockRejectedValue(new Error("This file is not a workbook or a load file this system can read."));
    card();
    upload();
    expect(await screen.findByText("The file could not be read")).toBeTruthy();
    expect(screen.getByText("This file is not a workbook or a load file this system can read.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
  });

  it("asks for a destination before the dry run when none is connected", async () => {
    m.systems.mockResolvedValue([]);
    card();
    upload();
    expect(await screen.findByText(/No SuccessFactors destination yet/)).toBeTruthy();
    expect((screen.getByRole("button", { name: "Dry run" }) as HTMLButtonElement).disabled).toBe(true);
  });
});

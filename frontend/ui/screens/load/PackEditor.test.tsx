import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { stubLayout } from "@/ui/testing/layout-stub";
import { ToastHost } from "@/ui/kit";
import { renderScreen } from "./test-utils";
import { PackEditor, parsePack } from "./PackEditor";

const m = vi.hoisted(() => ({ systems: vi.fn(), packs: vi.fn(), pack: vi.fn(), save: vi.fn(), check: vi.fn() }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/lib/api/v2/runs", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/runs")>()), getSystemsExtended: m.systems }));
vi.mock("@/lib/api/v2/migration", async (orig) => ({
  ...(await orig<typeof import("@/lib/api/v2/migration")>()),
  getMappingPacks: m.packs, getMappingPack: m.pack, saveMappingPack: m.save, validateMappingPack: m.check,
}));

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.history.replaceState(null, "", "/load/templates?fixture=1");
  m.systems.mockResolvedValue([{ id: "sf1", name: "SF test", system_type: "successfactors" }]);
  m.packs.mockResolvedValue({ packs: [{ pack: "generic_hr_csv", title: "Flat export", shipped: true, source_type: "file" }], canonical: [] });
  m.pack.mockResolvedValue({ pack: "generic_hr_csv", version: null, body: { pack: "generic_hr_csv", maps: [] }, sha256: "x", versions: [] });
  m.save.mockResolvedValue({ pack: "generic_hr_csv", version: 1, sha256: "y" });
  m.check.mockResolvedValue({ valid: false, errors: [{ level: "error", where: "target EmpJob", name: "EmpJob.nope", message: "the destination has no such property" }], warnings: [], checked: { source: false, target: true }, counts: {} });
});
afterEach(() => { undo(); vi.clearAllMocks(); });
const card = () => renderScreen(<ToastHost><PackEditor /></ToastHost>);

describe("PackEditor", () => {
  it("parses only a JSON object", () => {
    expect(parsePack('{"pack": "x"}')).toEqual({ pack: "x" });
    expect(parsePack("[1]")).toBeNull();
    expect(parsePack("pack: x")).toBeNull();
  });

  it("checks the saved pack against the destination and lists what is missing", async () => {
    card();
    await screen.findByDisplayValue(/"generic_hr_csv"/);
    fireEvent.click(screen.getByRole("button", { name: "Check the names" }));
    await waitFor(() => expect(m.check).toHaveBeenCalledWith("generic_hr_csv", { targetSystemId: "sf1" }));
    expect(await screen.findByText("Names missing")).toBeTruthy();
    expect(screen.getByText("the destination has no such property")).toBeTruthy();
  });

  it("refuses to save text that is not JSON and saves an edit with its note", async () => {
    card();
    const box = await screen.findByDisplayValue(/"generic_hr_csv"/);
    fireEvent.change(box, { target: { value: "{ not json" } });
    expect(screen.getByText("This is not valid JSON. Fix it before checking or saving.")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Save as a new version" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(box, { target: { value: '{"pack": "generic_hr_csv", "maps": [], "title": "Ours"}' } });
    fireEvent.change(screen.getByLabelText("Why it changed"), { target: { value: "our export" } });
    fireEvent.click(screen.getByRole("button", { name: "Save as a new version" }));
    await waitFor(() => expect(m.save).toHaveBeenCalledWith("generic_hr_csv", { pack: "generic_hr_csv", maps: [], title: "Ours" }, "our export"));
  });

  it("shows an error with a retry when the packs cannot be read", async () => {
    m.packs.mockRejectedValue(new Error("x"));
    card();
    expect(await screen.findByText("The mapping packs could not be loaded")).toBeTruthy();
  });
});

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { stubLayout } from "@/ui/testing/layout-stub";
import { ToastHost } from "@/ui/kit";
import { renderScreen } from "./test-utils";
import { CollectionTemplate } from "./CollectionTemplate";

const m = vi.hoisted(() => ({ systems: vi.fn(), packs: vi.fn(), dl: vi.fn() }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/lib/api/v2/runs", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/runs")>()), getSystemsExtended: m.systems }));
vi.mock("@/lib/api/v2/migration", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/migration")>()), getMappingPacks: m.packs, downloadCollectionTemplate: m.dl }));

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.history.replaceState(null, "", "/load/templates?fixture=1");
  m.packs.mockResolvedValue({ packs: [{ pack: "sf_to_sf", title: "SF to canonical", shipped: true }], canonical: [] });
  m.dl.mockResolvedValue("x.xlsx");
});
afterEach(() => { undo(); vi.clearAllMocks(); });
const card = () => renderScreen(<ToastHost><CollectionTemplate module="employee_central" kept={[]} /></ToastHost>);

describe("CollectionTemplate", () => {
  it("says so when no SuccessFactors destination is connected", async () => {
    m.systems.mockResolvedValue([{ id: "e1", name: "ECC", system_type: "ecc" }]);
    card();
    expect(await screen.findByText("No SuccessFactors destination yet")).toBeTruthy();
  });

  it("prefills only through a pack and downloads with the chosen destination", async () => {
    m.systems.mockResolvedValue([{ id: "sf1", name: "SF test", system_type: "successfactors" }]);
    card();
    const prefill = await screen.findByRole("switch", { name: "Write in the values of the latest run" });
    expect((prefill as HTMLInputElement).disabled).toBe(true);
    await waitFor(() => expect(screen.getByRole("option", { name: "SF to canonical" })).toBeTruthy());
    fireEvent.change(screen.getByLabelText("Prefill through"), { target: { value: "sf_to_sf" } });
    fireEvent.click(prefill);
    fireEvent.click(screen.getByRole("button", { name: "Download the template" }));
    await waitFor(() => expect(m.dl).toHaveBeenCalledWith("employee_central", expect.objectContaining({ destinationSystemId: "sf1", pack: "sf_to_sf", prefillLatest: true })));
  });

  it("shows an error with a retry when the systems cannot be read", async () => {
    m.systems.mockRejectedValue(new Error("x"));
    card();
    expect(await screen.findByText("The systems could not be loaded")).toBeTruthy();
  });
});

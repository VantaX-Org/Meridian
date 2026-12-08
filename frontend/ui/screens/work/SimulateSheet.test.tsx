import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import type { WorkRow } from "@/lib/api/v2/types";
import { SimulateSheet } from "./SimulateSheet";

const m = vi.hoisted(() => ({ simulateFix: vi.fn(), real: {} as Record<string, (...a: never[]) => unknown> }));
vi.mock("@/lib/api/v2/step9", async (orig) => {
  const a = await orig<typeof import("@/lib/api/v2/step9")>();
  m.real.simulateFix = a.simulateFix as never;
  return { ...a, simulateFix: m.simulateFix };
});

beforeEach(() => { window.history.replaceState(null, "", "/work?fixture=1"); m.simulateFix.mockImplementation((...a: never[]) => m.real.simulateFix(...a)); });
afterEach(() => vi.clearAllMocks());

const rows = [{ module: "material_master", record_key: "MATNR=000000000000000100" }, { module: "material_master", record_key: "MATNR=000000000000000101" }] as unknown as WorkRow[];

describe("SimulateSheet", () => {
  it("rescores the object as if the loaded records were fixed", async () => {
    renderWithQuery(<SimulateSheet rows={rows} open onClose={() => undefined} />);
    expect(screen.getByText("Simulation: nothing is changed in SAP or in Meridian.")).toBeTruthy();
    expect(await screen.findByTestId("sim-result")).toBeTruthy();
    expect(screen.getByText("Score before")).toBeTruthy();
    expect(m.simulateFix).toHaveBeenCalledWith(expect.objectContaining({ module: "material_master" }));
  });

  it("asks nothing when no record is loaded", () => {
    renderWithQuery(<SimulateSheet rows={[]} open onClose={() => undefined} />);
    expect(screen.queryByTestId("sim-result")).toBeNull();
    expect(m.simulateFix).not.toHaveBeenCalled();
  });

  it("shows the failure and retries", async () => {
    m.simulateFix.mockRejectedValue(new Error("down"));
    renderWithQuery(<SimulateSheet rows={rows} open onClose={() => undefined} />);
    expect(await screen.findByText("The simulation failed")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(m.simulateFix).toHaveBeenCalledTimes(2));
  });
});

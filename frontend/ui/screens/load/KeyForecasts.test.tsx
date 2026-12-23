import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, SheetHost, ToastHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import { KeyForecasts } from "./KeyForecasts";
import { scenario, SRC, TGT } from "./keyTestData";

const m = vi.hoisted(() => ({ list: vi.fn(), create: vi.fn(), systems: vi.fn(), push: vi.fn() }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));
vi.mock("@/lib/api/v2/key-forecast", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/key-forecast")>()), getScenarios: m.list, createScenario: m.create }));
vi.mock("@/lib/api/v2/runs", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/runs")>()), getSystemsExtended: m.systems }));

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.history.replaceState(null, "", "/load/keys?fixture=1");
  m.list.mockResolvedValue({ items: [scenario(), scenario({ id: "ks-2", name: "Second", status: "draft", latest_run: null })] });
  m.systems.mockResolvedValue([{ id: SRC, name: "Plant system", system_type: "sap" }, { id: TGT, name: "Group system", system_type: "sap" }]);
  m.create.mockResolvedValue(scenario({ id: "ks-9" }));
});
afterEach(() => { undo(); vi.clearAllMocks(); });
const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><SheetHost sheets={SHEETS} closeLabel="Close"><KeyForecasts /></SheetHost></ToastHost></AletheiaProvider>);

describe("KeyForecasts", () => {
  it("loads, then lists name, systems, status and what still needs a decision", async () => {
    m.list.mockReturnValueOnce(new Promise(() => undefined));
    const a = mount();
    expect(screen.getByRole("status", { name: "Loading forecasts" })).toBeTruthy();
    a.unmount();
    mount();
    expect(await screen.findByText("Plant merge wave 1")).toBeTruthy();
    expect(screen.getAllByText("Plant system to Group system").length).toBe(2);
    expect(screen.getByText("4")).toBeTruthy();
  });

  it("says when no merge has been forecast", async () => {
    m.list.mockResolvedValue({ items: [] });
    mount();
    expect(await screen.findByText("No merge has been forecast")).toBeTruthy();
  });

  it("offers a retry after an error", async () => {
    m.list.mockRejectedValueOnce(new Error("down"));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Plant merge wave 1")).toBeTruthy();
  });

  it("opens the new forecast sheet with all four objects ticked and creates one", async () => {
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "New forecast" }));
    const name = await screen.findByLabelText("Name");
    for (const o of ["Material", "Customer", "Vendor", "Business partner"]) expect((screen.getByRole("switch", { name: o }) as HTMLInputElement).checked).toBe(true);
    expect((screen.getByRole("button", { name: "Create the forecast" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(name, { target: { value: "Merge A" } });
    fireEvent.change(screen.getByLabelText("Target system"), { target: { value: TGT } });
    fireEvent.click(await screen.findByRole("switch", { name: "Plant system" }));
    fireEvent.click(screen.getByRole("button", { name: "Create the forecast" }));
    await waitFor(() => expect(m.create).toHaveBeenCalledWith(expect.objectContaining({ name: "Merge A", kind: "system", target: { system_id: TGT }, sources: [{ system_id: SRC }], objects: ["material", "customer", "vendor", "business_partner"] })));
  });
});

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import * as cfg from "@/lib/api/v2/config";
import { ConfigHealthCard } from "./ConfigHealth";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, role: "viewer", can: () => false, logout: () => undefined }) }));
vi.mock("@/lib/api/v2/config", async (orig) => ({ ...(await orig<typeof cfg>()), getConfigHealth: vi.fn(), getConfigLicence: vi.fn(), getConfigInventory: vi.fn() }));

let undo: () => void = () => undefined;
beforeEach(async () => {
  undo = stubLayout(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/x?fixture=1");
  const real = await vi.importActual<typeof cfg>("@/lib/api/v2/config");
  vi.mocked(cfg.getConfigHealth).mockReset().mockImplementation(real.getConfigHealth);
  vi.mocked(cfg.getConfigLicence).mockReset().mockImplementation(real.getConfigLicence);
  vi.mocked(cfg.getConfigInventory).mockReset().mockImplementation(real.getConfigInventory);
});
afterEach(() => undo());

describe("config health", () => {
  it("shows health, use and elements, and filters by module", async () => {
    renderWithQuery(<ConfigHealthCard system="sys-1" />);
    expect(await screen.findByRole("list", { name: "Configuration health by module" }, { timeout: 5000 })).toBeTruthy();
    const show = (await screen.findAllByRole("button", { name: "Show elements" }, { timeout: 5000 }))[0];
    expect(show.getAttribute("title")).toBeTruthy();
    fireEvent.click(show);
    expect(await screen.findByRole("button", { name: "All elements" })).toBeTruthy();
    expect(vi.mocked(cfg.getConfigHealth)).toHaveBeenCalledWith("sys-1");
  });

  it("empty read says so", async () => {
    vi.mocked(cfg.getConfigHealth).mockResolvedValue({ run_id: "r", scores: [] });
    vi.mocked(cfg.getConfigLicence).mockResolvedValue({ run_id: "r", modules: [] });
    vi.mocked(cfg.getConfigInventory).mockResolvedValue({ run_id: "r", total: 0, elements: [] });
    renderWithQuery(<ConfigHealthCard system="sys-1" />);
    expect(await screen.findByText("No health scores yet", undefined, { timeout: 5000 })).toBeTruthy();
    expect(await screen.findByText("No usage figures yet")).toBeTruthy();
    expect(await screen.findByText("No configuration elements")).toBeTruthy();
  });

  it("error offers retry", async () => {
    vi.mocked(cfg.getConfigHealth).mockRejectedValue(new Error("boom"));
    renderWithQuery(<ConfigHealthCard system="sys-1" />);
    expect((await screen.findAllByRole("button", { name: /Try again/ }, { timeout: 5000 })).length).toBeGreaterThan(0);
  });
});

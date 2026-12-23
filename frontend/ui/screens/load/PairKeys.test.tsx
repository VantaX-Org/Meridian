import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, SheetHost, ToastHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import { PairKeys } from "./PairKeys";
import { scenario, SRC, TGT } from "./keyTestData";

const m = vi.hoisted(() => ({ list: vi.fn() }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));
vi.mock("@/lib/api/v2/key-forecast", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/key-forecast")>()), getScenarios: m.list }));

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/?fixture=1"); m.list.mockResolvedValue({ items: [scenario()] }); });
afterEach(() => { undo(); vi.clearAllMocks(); });
const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><SheetHost sheets={SHEETS} closeLabel="Close"><PairKeys sourceId={SRC} targetId={TGT} /></SheetHost></ToastHost></AletheiaProvider>);

describe("PairKeys", () => {
  it("loads, then shows four counts and a link to the forecast", async () => {
    m.list.mockReturnValueOnce(new Promise(() => undefined));
    const a = mount();
    expect(screen.getByRole("status", { name: "Loading forecasts" })).toBeTruthy();
    a.unmount();
    mount();
    expect(await screen.findByText("Keys compared")).toBeTruthy();
    expect(screen.getByText("100")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Plant merge wave 1" }).getAttribute("href")).toContain("/load/keys/ks-1");
  });
  it("says no forecast and offers to start one", async () => {
    m.list.mockResolvedValue({ items: [] });
    mount();
    expect(await screen.findByText("No key forecast for these two systems")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Forecast keys" })).toBeTruthy();
  });
  it("offers a retry after an error", async () => {
    m.list.mockRejectedValueOnce(new Error("down"));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Keys compared")).toBeTruthy();
  });
});

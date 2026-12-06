import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { ToastHost } from "@/ui/kit";
import { ExtractionsTab } from "./ExtractionsTab";
import { ConfigSnapshotCard } from "./ConfigSnapshot";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/systems/sys-1?fixture=1"); });
afterEach(() => undo());

describe("configuration snapshot", () => {
  it("opens from the module table and lists each table with its description", async () => {
    renderWithQuery(<ToastHost><ExtractionsTab id="sys-1" source /></ToastHost>);
    const mods = await screen.findByRole("group", { name: "Modules" }, { timeout: 5000 });
    fireEvent.click(within(mods).getAllByRole("row").find((r) => r.textContent?.startsWith("Material master")) as HTMLElement);
    const tb = await screen.findByRole("group", { name: "Configuration table T134" }, { timeout: 5000 });
    expect(within(tb).getByText("Finished product")).toBeTruthy();
    expect(screen.getByRole("group", { name: "Configuration table T023" })).toBeTruthy();
  });

  it("says when a module holds no configuration", async () => {
    renderWithQuery(<ConfigSnapshotCard system="sys-1" module="fi_gl" label="General ledger" />);
    expect(await screen.findByText("No configuration is stored", undefined, { timeout: 5000 })).toBeTruthy();
  });
});

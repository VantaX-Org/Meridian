import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { putMaintenance } from "@/lib/api/v2/maintenance";
import { resetMaintenanceFixture } from "@/lib/api/v2/fixtures/maintenance";
import { resetEnterpriseFixture } from "@/lib/api/v2/fixtures/enterprise";
import { Enterprise } from "./Enterprise";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/admin?fixture=1"); resetMaintenanceFixture(); resetEnterpriseFixture(); });
afterEach(() => undo());

describe("enterprise maintenance", () => {
  it("edits the stored maintenance windows, not the status page copy", async () => {
    const at = (h: number) => new Date(Date.now() + h * 3_600_000).toISOString();
    await putMaintenance([{ title: "Ledger cutover", starts_at: at(10), ends_at: at(12), detail: null }]);
    renderWithQuery(<AletheiaProvider><ToastHost><Enterprise /></ToastHost></AletheiaProvider>);
    const list = await screen.findByRole("group", { name: "Maintenance windows" });
    expect(await within(list).findByText("Ledger cutover")).toBeTruthy();
    expect(within(list).queryByText("Database upgrade")).toBeNull();
  });
});

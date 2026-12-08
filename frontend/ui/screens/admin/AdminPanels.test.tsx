import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetAdminFixture } from "@/lib/api/v2/fixtures/admin";
import { ApiKeysPanel, CustomObjectsPanel, DiagnosticsPanel, LicencePanel, SigninsPanel } from "./AdminPanels";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const h = vi.hoisted(() => ({
  v: "fixture" as "fixture" | "empty" | "error",
  refetch: (() => Promise.resolve()) as () => Promise<unknown>,
  empty: { adoption: { users: [], window_days: 30 }, z: { entries: [], total: 0 }, diag: {}, keys: [] as unknown[] },
}));
const state = (data: unknown, real: () => unknown) =>
  h.v === "error" ? { isLoading: false, isError: true, data: undefined, refetch: h.refetch }
    : h.v === "empty" ? { isLoading: false, isError: false, data, refetch: h.refetch } : real();
vi.mock("@/lib/v2/admin-queries", async (orig) => {
  const m = await orig<typeof import("@/lib/v2/admin-queries")>();
  return {
    ...m,
    useUserAdoption: () => state(h.empty.adoption, () => m.useUserAdoption()),
    useApiKeys: () => state(h.empty.keys, () => m.useApiKeys()),
    useLicence: () => state(null, () => m.useLicence()),
  };
});
vi.mock("@/lib/v2/enterprise-queries", async (orig) => {
  const m = await orig<typeof import("@/lib/v2/enterprise-queries")>();
  return { ...m, useDiagnostics: () => state(h.empty.diag, () => m.useDiagnostics()) };
});
vi.mock("@/lib/v2/sys-queries", async (orig) => {
  const m = await orig<typeof import("@/lib/v2/sys-queries")>();
  return { ...m, useZRegistry: () => state(h.empty.z, () => m.useZRegistry()) };
});

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); h.v = "fixture"; window.history.replaceState(null, "", "/admin?fixture=1"); resetAdminFixture(); });
afterEach(() => { undo(); vi.restoreAllMocks(); });
const mount = () => renderWithQuery(<AletheiaProvider><ToastHost>
  <SigninsPanel /><CustomObjectsPanel /><DiagnosticsPanel /><ApiKeysPanel /><LicencePanel />
</ToastHost></AletheiaProvider>);

describe("AdminPanels", () => {
  it("renders every panel", async () => {
    mount();
    for (const title of ["Sign-ins", "Custom objects", "Diagnostics", "API keys", "Licence"]) {
      expect((await screen.findAllByText(title)).length).toBeGreaterThan(0);
    }
    expect((await screen.findByRole("link", { name: "Manage keys" })).getAttribute("title")).toBe("Create or revoke API keys");
  });

  it("shows each empty state", async () => {
    h.v = "empty";
    mount();
    for (const heading of ["No one has signed in yet", "No custom objects registered", "The server sent no summary", "No API keys yet", "No licence information"]) {
      expect(await screen.findByText(heading)).toBeTruthy();
    }
  });

  it("shows the error state and retries the read", async () => {
    h.v = "error";
    const refetch = vi.fn(() => Promise.resolve());
    h.refetch = refetch;
    mount();
    expect((await screen.findAllByText("This could not be loaded")).length).toBe(5);
    fireEvent.click(screen.getAllByRole("button", { name: "Try again" })[0]);
    expect(refetch).toHaveBeenCalled();
  });

  it("starts a custom object search", async () => {
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Look for new" }));
    expect(await screen.findByText(/Looking for custom objects|The search could not start/)).toBeTruthy();
  });
});

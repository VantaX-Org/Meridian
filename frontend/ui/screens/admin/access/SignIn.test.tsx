import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { QueryClient } from "@tanstack/react-query";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetAdminFixture } from "@/lib/api/v2/fixtures/admin";
import { resetRolesFixture } from "@/lib/api/v2/fixtures/roles";
import { SignIn } from "./SignIn";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const mode = vi.hoisted(() => ({ v: "fixture" as "fixture" | "empty" | "error", none: { mappings: [] as { group: string; role: string }[] } }));
vi.mock("@/lib/v2/admin-queries", async (orig) => {
  const m = await orig<typeof import("@/lib/v2/admin-queries")>();
  const refetch = () => Promise.resolve();
  return { ...m, useSso: () => (mode.v === "error" ? { isLoading: false, isError: true, data: undefined, refetch } : m.useSso()) };
});
vi.mock("@/lib/v2/enterprise-queries", async (orig) => {
  const m = await orig<typeof import("@/lib/v2/enterprise-queries")>();
  const refetch = () => Promise.resolve();
  return {
    ...m,
    useScimToken: () => (mode.v === "empty" ? { isLoading: false, isError: false, data: null, refetch } : m.useScimToken()),
    useScimGroupRoles: () => (mode.v === "empty" ? { isLoading: false, isError: false, data: mode.none, refetch } : m.useScimGroupRoles()),
  };
});

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); mode.v = "fixture"; window.history.replaceState(null, "", "/admin?fixture=1"); resetAdminFixture(); resetRolesFixture(); });
afterEach(() => { undo(); vi.restoreAllMocks(); });
const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><SignIn /></ToastHost></AletheiaProvider>);

describe("SignIn", () => {
  it("shows single sign-on and SCIM provisioning", async () => {
    mount();
    expect((await screen.findAllByText("Single sign-on")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("SCIM provisioning").length).toBeGreaterThan(0);
  });

  it("shows the empty SCIM state", async () => {
    mode.v = "empty";
    mount();
    expect(await screen.findByText("No SCIM status is available")).toBeTruthy();
  });

  it("shows the error state with a retry", async () => {
    mode.v = "error";
    const spy = vi.spyOn(QueryClient.prototype, "invalidateQueries");
    mount();
    expect(await screen.findByText("Sign in and provisioning could not be loaded")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(spy).toHaveBeenCalledWith({ queryKey: ["v2", "admin"] });
  });

  it("rotates the SCIM token after confirming", async () => {
    mount();
    fireEvent.click(await screen.findByRole("button", { name: /Rotate the token|Create a token/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Create" }));
    expect(await screen.findByText("A new SCIM token is ready.")).toBeTruthy();
  });
});

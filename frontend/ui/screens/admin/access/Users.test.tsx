import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { QueryClient } from "@tanstack/react-query";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetAdminFixture } from "@/lib/api/v2/fixtures/admin";
import { resetRolesFixture } from "@/lib/api/v2/fixtures/roles";
import { Users } from "./Users";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const mode = vi.hoisted(() => ({ v: "fixture" as "fixture" | "empty" | "error" }));
vi.mock("@/lib/v2/admin-queries", async (orig) => {
  const m = await orig<typeof import("@/lib/v2/admin-queries")>();
  const refetch = () => Promise.resolve();
  return {
    ...m,
    useUsers: (f: Parameters<typeof m.useUsers>[0]) => (mode.v === "error" ? { isLoading: false, isError: true, data: undefined, refetch }
      : mode.v === "empty" ? { isLoading: false, isError: false, data: { users: [] }, refetch } : m.useUsers(f)),
  };
});

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); mode.v = "fixture"; window.history.replaceState(null, "", "/admin?fixture=1"); resetAdminFixture(); resetRolesFixture(); });
afterEach(() => { undo(); vi.restoreAllMocks(); });
const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><Users /></ToastHost></AletheiaProvider>);

describe("Users", () => {
  it("lists people and waiting access requests", async () => {
    mount();
    expect((await screen.findAllByText(/@demo-corp\.example/)).length).toBeGreaterThan(0);
    expect(screen.getAllByText("Access requests").length).toBeGreaterThan(0);
  });

  it("shows the empty state", async () => {
    mode.v = "empty";
    mount();
    expect(await screen.findByText("No one matches")).toBeTruthy();
  });

  it("shows the error state with a retry", async () => {
    mode.v = "error";
    const spy = vi.spyOn(QueryClient.prototype, "invalidateQueries");
    mount();
    expect(await screen.findByText("Users could not be loaded")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(spy).toHaveBeenCalledWith({ queryKey: ["v2", "admin"] });
  });

  it("grants an access request", async () => {
    mount();
    const grant = (await screen.findAllByRole("button", { name: "Grant" }))[0];
    expect(grant.title).toBe("Grant this access request");
    fireEvent.click(grant);
    expect(await screen.findByText("Request granted.")).toBeTruthy();
  });
});

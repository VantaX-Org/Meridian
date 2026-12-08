import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { QueryClient } from "@tanstack/react-query";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetAdminFixture } from "@/lib/api/v2/fixtures/admin";
import { resetRolesFixture } from "@/lib/api/v2/fixtures/roles";
import { Roles } from "./Roles";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const mode = vi.hoisted(() => ({ v: "fixture" as "fixture" | "empty" | "error" }));
vi.mock("@/lib/v2/admin-queries", async (orig) => {
  const m = await orig<typeof import("@/lib/v2/admin-queries")>();
  const refetch = () => Promise.resolve();
  return {
    ...m,
    useRoles: (on?: boolean) => (mode.v === "error" ? { isLoading: false, isError: true, data: undefined, refetch }
      : mode.v === "empty" ? { isLoading: false, isError: false, data: [], refetch } : m.useRoles(on)),
  };
});

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); mode.v = "fixture"; window.history.replaceState(null, "", "/admin?fixture=1"); resetAdminFixture(); resetRolesFixture(); });
afterEach(() => { undo(); vi.restoreAllMocks(); });
const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><Roles /></ToastHost></AletheiaProvider>);

describe("Roles", () => {
  it("lists built-in and custom roles", async () => {
    mount();
    expect((await screen.findAllByText("Platform admin")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("Finance reviewer").length).toBeGreaterThan(0);
  });

  it("shows the empty state", async () => {
    mode.v = "empty";
    mount();
    expect(await screen.findByText("No roles")).toBeTruthy();
  });

  it("shows the error state with a retry", async () => {
    mode.v = "error";
    const spy = vi.spyOn(QueryClient.prototype, "invalidateQueries");
    mount();
    expect(await screen.findByText("Roles could not be loaded")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(spy).toHaveBeenCalledWith({ queryKey: ["v2", "admin"] });
  });

  it("creates a role as a copy", async () => {
    mount();
    await screen.findAllByText("Platform admin");
    const create = screen.getByRole("button", { name: "Create role" }) as HTMLButtonElement;
    expect(create.disabled).toBe(true);
    expect(create.title).not.toBe("");
    fireEvent.change(screen.getAllByLabelText("Name")[0], { target: { value: "Demo reviewer" } });
    fireEvent.change(screen.getByLabelText("Copy from"), { target: { value: "analyst" } });
    expect(create.disabled).toBe(false);
    fireEvent.click(create);
    expect(await screen.findByText("Role created.")).toBeTruthy();
  });
});

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { QueryClient } from "@tanstack/react-query";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetAdminFixture } from "@/lib/api/v2/fixtures/admin";
import { resetRolesFixture } from "@/lib/api/v2/fixtures/roles";
import { Notify } from "./Notify";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const mode = vi.hoisted(() => ({ v: "fixture" as "fixture" | "empty" | "error" }));
vi.mock("@/lib/v2/admin-queries", async (orig) => {
  const m = await orig<typeof import("@/lib/v2/admin-queries")>();
  const refetch = () => Promise.resolve();
  return {
    ...m,
    useMyPreferences: () => (mode.v === "error" ? { isLoading: false, isError: true, data: undefined, refetch } : m.useMyPreferences()),
    useChannels: (on?: boolean) => (mode.v === "empty" ? { isLoading: false, isError: false, data: [], refetch } : m.useChannels(on)),
  };
});

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); mode.v = "fixture"; window.history.replaceState(null, "", "/admin?fixture=1"); resetAdminFixture(); resetRolesFixture(); });
afterEach(() => { undo(); vi.restoreAllMocks(); });
const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><Notify /></ToastHost></AletheiaProvider>);

describe("Notify", () => {
  it("shows your preferences and the alert channels", async () => {
    mount();
    expect(await screen.findByText("Your preferences")).toBeTruthy();
    expect((await screen.findAllByText(/dq-team@demo-corp\.example/)).length).toBeGreaterThan(0);
  });

  it("shows the empty state for channels", async () => {
    mode.v = "empty";
    mount();
    expect(await screen.findByText("No alert channels yet")).toBeTruthy();
  });

  it("shows the error state with a retry", async () => {
    mode.v = "error";
    const spy = vi.spyOn(QueryClient.prototype, "invalidateQueries");
    mount();
    expect(await screen.findByText("Notifications could not be loaded")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(spy).toHaveBeenCalledWith({ queryKey: ["v2", "admin"] });
  });

  it("sends a test notification", async () => {
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Send me a test" }));
    expect(await screen.findByText("Test notification sent.")).toBeTruthy();
  });
});

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetAdminFixture } from "@/lib/api/v2/fixtures/admin";
import { resetRolesFixture } from "@/lib/api/v2/fixtures/roles";
import { Me } from "./Me";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const h = vi.hoisted(() => ({ v: "fixture" as "fixture" | "empty" | "error", subs: { events: [] }, get: (): Promise<never> => Promise.reject(new Error("down")) }));
vi.mock("@/lib/api/v2/admin", async (orig) => {
  const m = await orig<typeof import("@/lib/api/v2/admin")>();
  return {
    ...m,
    getMyDeliveries: (n: number) => (h.v === "error" ? h.get()
      : h.v === "empty" ? Promise.resolve({ items: [] }) : m.getMyDeliveries(n)),
  };
});
vi.mock("@/lib/v2/roles-queries", async (orig) => {
  const m = await orig<typeof import("@/lib/v2/roles-queries")>();
  return { ...m, useSubscriptions: () => (h.v === "empty" ? { isLoading: false, isError: false, data: h.subs, refetch: () => Promise.resolve() } : m.useSubscriptions()) };
});

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); h.v = "fixture"; window.history.replaceState(null, "", "/me?fixture=1"); resetAdminFixture(); resetRolesFixture(); });
afterEach(() => { undo(); vi.restoreAllMocks(); });
const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><Me /></ToastHost></AletheiaProvider>);

describe("Me", () => {
  it("shows preferences, subscriptions and the notification log", async () => {
    mount();
    expect((await screen.findAllByText("Preferences")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("What you are told about").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Notification log").length).toBeGreaterThan(0);
  });

  it("shows the empty states", async () => {
    h.v = "empty";
    mount();
    expect(await screen.findByText("Nothing has been sent to you yet.")).toBeTruthy();
    expect(screen.getByText("No events to choose from.")).toBeTruthy();
  });

  it("shows the error state with a retry", async () => {
    h.v = "error";
    let calls = 0;
    const get = h.get;
    h.get = () => { calls += 1; return get(); };
    mount();
    expect((await screen.findAllByText("This could not be loaded", undefined, { timeout: 4000 })).length).toBeGreaterThan(0);
    const before = calls;
    fireEvent.click(screen.getAllByRole("button", { name: "Try again" })[0]);
    await waitFor(() => expect(calls).toBeGreaterThan(before));
    h.get = get;
  });

  it("sends a test notification", async () => {
    mount();
    await screen.findAllByText("Notification log");
    const send = screen.getByRole("button", { name: "Send a test" });
    expect(send.getAttribute("title")).toBe("Send yourself a test notification");
    fireEvent.click(send);
    expect(await screen.findByText("Test notification sent.")).toBeTruthy();
  });
});

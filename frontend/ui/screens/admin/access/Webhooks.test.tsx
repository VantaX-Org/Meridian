import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { QueryClient } from "@tanstack/react-query";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetAdminFixture } from "@/lib/api/v2/fixtures/admin";
import { resetRolesFixture } from "@/lib/api/v2/fixtures/roles";
import { Webhooks } from "./Webhooks";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const mode = vi.hoisted(() => ({ v: "fixture" as "fixture" | "empty" | "error" }));
vi.mock("@/lib/v2/step9-queries", async (orig) => {
  const m = await orig<typeof import("@/lib/v2/step9-queries")>();
  const refetch = () => Promise.resolve();
  return {
    ...m,
    useWebhooks: () => (mode.v === "error" ? { isLoading: false, isError: true, data: undefined, refetch }
      : mode.v === "empty" ? { isLoading: false, isError: false, data: { webhooks: [] }, refetch } : m.useWebhooks()),
  };
});

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); mode.v = "fixture"; window.history.replaceState(null, "", "/admin?fixture=1"); resetAdminFixture(); resetRolesFixture(); });
afterEach(() => { undo(); vi.restoreAllMocks(); });
const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><Webhooks /></ToastHost></AletheiaProvider>);

describe("Webhooks", () => {
  it("lists the webhooks", async () => {
    mount();
    expect((await screen.findAllByText(/hooks\.slack\.com/)).length).toBeGreaterThan(0);
  });

  it("shows the empty state", async () => {
    mode.v = "empty";
    mount();
    expect(await screen.findByText("No webhooks yet")).toBeTruthy();
  });

  it("shows the error state with a retry", async () => {
    mode.v = "error";
    const spy = vi.spyOn(QueryClient.prototype, "invalidateQueries");
    mount();
    expect(await screen.findByText("Webhooks could not be loaded")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(spy).toHaveBeenCalledWith({ queryKey: ["v2", "admin"] });
  });

  it("creates a webhook once an https address is given", async () => {
    mount();
    await screen.findAllByText(/hooks\.slack\.com/);
    const create = screen.getByRole("button", { name: "Create webhook" }) as HTMLButtonElement;
    expect(create.disabled).toBe(true);
    expect(create.title).toBe("Enter a web address that starts with https first.");
    fireEvent.change(screen.getAllByLabelText(/^Address/)[0] as HTMLElement, { target: { value: "https://demo.example/hook" } });
    expect(create.disabled).toBe(false);
    fireEvent.click(create);
    expect(await screen.findByText("Webhook created.")).toBeTruthy();
  });
});

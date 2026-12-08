import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetAdminFixture } from "@/lib/api/v2/fixtures/admin";
import { Access } from "./Access";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const over = vi.hoisted(() => ({} as Record<string, unknown>));
vi.mock("@/lib/v2/admin-queries", async (orig) => {
  const m = await orig<Record<string, unknown>>();
  const w = (n: string) => (...a: unknown[]) => { const r = (m[n] as (...x: unknown[]) => unknown)(...a); return over[n] ?? r; };
  return { ...m, useAccessRequests: w("useAccessRequests") };
});

let undo: () => void = () => undefined;
beforeEach(() => { for (const k of Object.keys(over)) delete over[k]; undo = stubLayout(); window.history.replaceState(null, "", "/admin?fixture=1"); resetAdminFixture(); });
afterEach(() => undo());
const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><Access /></ToastHost></AletheiaProvider>);

describe("Access", () => {
  it("lists open requests with grant and decline", async () => {
    mount();
    expect(await screen.findByText("Open requests")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Grant" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Decline" })).toBeTruthy();
  });

  it("says so when nothing is open", async () => {
    over.useAccessRequests = { isLoading: false, isError: false, data: [], refetch: vi.fn() };
    mount();
    expect(await screen.findByText("No open access requests.")).toBeTruthy();
  });

  it("shows the error and retries", async () => {
    const refetch = vi.fn();
    over.useAccessRequests = { isLoading: false, isError: true, error: new Error("boom"), data: undefined, refetch };
    mount();
    expect(await screen.findByText("This could not be loaded")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(refetch).toHaveBeenCalled();
  });

  it("grants a request", async () => {
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Grant" }));
    expect(await screen.findByText("Access granted.")).toBeTruthy();
  });
});

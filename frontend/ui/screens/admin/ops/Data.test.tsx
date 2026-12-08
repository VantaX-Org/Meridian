import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetAdminFixture } from "@/lib/api/v2/fixtures/admin";
import { Data } from "./Data";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const over = vi.hoisted(() => ({} as Record<string, unknown>));
vi.mock("@/lib/v2/admin-queries", async (orig) => {
  const m = await orig<Record<string, unknown>>();
  const w = (n: string) => (...a: unknown[]) => { const r = (m[n] as (...x: unknown[]) => unknown)(...a); return over[n] ?? r; };
  return { ...m, useRetention: w("useRetention"), usePurgeLog: w("usePurgeLog") };
});

let undo: () => void = () => undefined;
beforeEach(() => { for (const k of Object.keys(over)) delete over[k]; undo = stubLayout(); window.history.replaceState(null, "", "/admin?fixture=1"); resetAdminFixture(); });
afterEach(() => undo());
const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><Data /></ToastHost></AletheiaProvider>);

describe("Data", () => {
  it("shows the policy, the purge log and the tenant purge", async () => {
    mount();
    expect(await screen.findByText("Retention policy")).toBeTruthy();
    expect(screen.getByText("Purge log")).toBeTruthy();
    expect(screen.getByText("Delete all tenant data")).toBeTruthy();
  });

  it("says so when nothing has been purged", async () => {
    over.usePurgeLog = { isLoading: false, isError: false, data: [], refetch: vi.fn() };
    mount();
    expect(await screen.findByText("Nothing has been purged.")).toBeTruthy();
  });

  it("shows the error and retries", async () => {
    const refetch = vi.fn();
    over.useRetention = { isLoading: false, isError: true, error: new Error("boom"), data: undefined, refetch };
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(refetch).toHaveBeenCalled();
  });

  it("saves the policy", async () => {
    mount();
    fireEvent.change(await screen.findByLabelText(/^Keep reports, days/), { target: { value: "120" } });
    fireEvent.click(screen.getByRole("button", { name: "Save policy" }));
    expect(await screen.findByText("Retention saved.")).toBeTruthy();
  });
});

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetAdminFixture } from "@/lib/api/v2/fixtures/admin";
import { System } from "./System";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const over = vi.hoisted(() => ({} as Record<string, unknown>));
vi.mock("@/lib/v2/admin-queries", async (orig) => {
  const m = await orig<Record<string, unknown>>();
  const w = (n: string) => (...a: unknown[]) => { const r = (m[n] as (...x: unknown[]) => unknown)(...a); return over[n] ?? r; };
  return { ...m, useDoctor: w("useDoctor") };
});
const sheet = vi.hoisted(() => ({ open: vi.fn() }));
vi.mock("@/ui/kit", async (orig) => ({ ...(await orig<Record<string, unknown>>()), useSheet: () => sheet }));

let undo: () => void = () => undefined;
beforeEach(() => { for (const k of Object.keys(over)) delete over[k]; sheet.open.mockReset(); undo = stubLayout(); window.history.replaceState(null, "", "/admin?fixture=1"); resetAdminFixture(); });
afterEach(() => undo());
const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><System /></ToastHost></AletheiaProvider>);

describe("System", () => {
  it("shows the version and the health checks", async () => {
    mount();
    expect(await screen.findByText("0.1.2")).toBeTruthy();
    expect(screen.getByText("Up to date")).toBeTruthy();
    expect(screen.getByText("of 6 checks")).toBeTruthy();
    expect(screen.getByText("Warning")).toBeTruthy();
  });

  it("shows an empty state when no check is recorded", async () => {
    over.useDoctor = { isLoading: false, isError: false, data: { items: [], last_checked: null }, refetch: vi.fn() };
    mount();
    expect(await screen.findByText("No checks recorded yet.")).toBeTruthy();
  });

  it("shows the error and retries", async () => {
    const refetch = vi.fn();
    over.useDoctor = { isLoading: false, isError: true, error: new Error("boom"), data: undefined, refetch };
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(refetch).toHaveBeenCalled();
  });

  it("opens the version details", async () => {
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Version details" }));
    expect(sheet.open).toHaveBeenCalledWith("update");
  });
});

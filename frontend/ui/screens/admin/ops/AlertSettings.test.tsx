import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetAdminFixture } from "@/lib/api/v2/fixtures/admin";
import { AlertSettings } from "./AlertSettings";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const over = vi.hoisted(() => ({} as Record<string, unknown>));
vi.mock("@/lib/v2/step9-queries", async (orig) => {
  const m = await orig<Record<string, unknown>>();
  const w = (n: string) => (...a: unknown[]) => {
    const r = (m[n] as (...x: unknown[]) => unknown)(...a); const v = over[n];
    return typeof v === "function" ? (v as (x: unknown) => unknown)(r) : v ?? r;
  };
  return { ...m, useAutomation: w("useAutomation"), useChatAlerts: w("useChatAlerts") };
});

let undo: () => void = () => undefined;
beforeEach(() => { for (const k of Object.keys(over)) delete over[k]; undo = stubLayout(); window.history.replaceState(null, "", "/admin?fixture=1"); resetAdminFixture(); });
afterEach(() => undo());
const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><AlertSettings /></ToastHost></AletheiaProvider>);

describe("AlertSettings", () => {
  it("shows automation and chat alert settings", async () => {
    mount();
    expect(await screen.findByRole("button", { name: "Save automation" })).toBeTruthy();
    expect(await screen.findByText("dqs_drop")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Save chat alerts" })).toBeTruthy();
  });

  it("says so when the server offers no chat events", async () => {
    over.useChatAlerts = (r: { data?: Record<string, unknown> }) => ({ ...r, data: r.data && { ...r.data, available: [] } });
    mount();
    expect(await screen.findByText("No chat events")).toBeTruthy();
  });

  it("shows the error and retries", async () => {
    const refetch = vi.fn();
    over.useAutomation = { isLoading: false, isError: true, error: new Error("boom"), data: undefined, refetch };
    mount();
    fireEvent.click((await screen.findAllByRole("button", { name: "Try again" }))[0]);
    expect(refetch).toHaveBeenCalled();
  });

  it("saves automation", async () => {
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Save automation" }));
    expect(await screen.findByText("Automation saved")).toBeTruthy();
  });
});

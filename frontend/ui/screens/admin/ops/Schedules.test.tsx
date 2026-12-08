import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetAdminFixture } from "@/lib/api/v2/fixtures/admin";
import { Schedules } from "./Schedules";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const over = vi.hoisted(() => ({} as Record<string, unknown>));
vi.mock("@/lib/v2/admin-queries", async (orig) => {
  const m = await orig<Record<string, unknown>>();
  const w = (n: string) => (...a: unknown[]) => { const r = (m[n] as (...x: unknown[]) => unknown)(...a); return over[n] ?? r; };
  return { ...m, useRunSchedules: w("useRunSchedules"), useAutomationChain: w("useAutomationChain") };
});

let undo: () => void = () => undefined;
beforeEach(() => { for (const k of Object.keys(over)) delete over[k]; undo = stubLayout(); window.history.replaceState(null, "", "/admin?fixture=1"); resetAdminFixture(); });
afterEach(() => undo());
const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><Schedules /></ToastHost></AletheiaProvider>);

describe("Schedules", () => {
  it("lists the schedules", async () => {
    mount();
    expect((await screen.findAllByText("Weekly material master")).length).toBeGreaterThan(0);
  });

  it("says so when nothing is scheduled", async () => {
    over.useRunSchedules = { isLoading: false, isError: false, data: { schedules: [] }, refetch: vi.fn() };
    over.useAutomationChain = { isLoading: false, isError: false, data: { stages: [] }, refetch: vi.fn() };
    mount();
    expect(await screen.findByText("No extraction schedules yet.")).toBeTruthy();
    expect(screen.getByText("No automation stages reported.")).toBeTruthy();
  });

  it("shows the error and retries", async () => {
    const refetch = vi.fn();
    over.useRunSchedules = { isLoading: false, isError: true, error: new Error("boom"), data: undefined, refetch };
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(refetch).toHaveBeenCalled();
  });

  it("pauses a schedule", async () => {
    mount();
    fireEvent.click((await screen.findAllByRole("button", { name: "Pause" }))[0]);
    expect(await screen.findByText("Schedule paused.")).toBeTruthy();
  });
});

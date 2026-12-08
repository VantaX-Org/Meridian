import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetAdminFixture } from "@/lib/api/v2/fixtures/admin";
import { Audit } from "./Audit";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const over = vi.hoisted(() => ({} as Record<string, unknown>));
vi.mock("@/lib/v2/admin-queries", async (orig) => {
  const m = await orig<Record<string, unknown>>();
  const w = (n: string) => (...a: unknown[]) => {
    const r = (m[n] as (...x: unknown[]) => unknown)(...a); const v = over[n];
    return typeof v === "function" ? (v as (x: unknown) => unknown)(r) : v ?? r;
  };
  return { ...m, useAudit: w("useAudit"), useAuditVerify: w("useAuditVerify") };
});

let undo: () => void = () => undefined;
beforeEach(() => { for (const k of Object.keys(over)) delete over[k]; undo = stubLayout(); window.history.replaceState(null, "", "/admin?fixture=1"); resetAdminFixture(); });
afterEach(() => undo());
const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><Audit /></ToastHost></AletheiaProvider>);

describe("Audit", () => {
  it("shows the trail and the tamper check", async () => {
    mount();
    expect(await screen.findByText("Chain intact")).toBeTruthy();
    expect(screen.getAllByText("36 entries").length).toBeGreaterThan(0);
    expect(screen.getAllByText("POST /api/v1/users/invite").length).toBeGreaterThan(0);
  });

  it("says so when no entry matches", async () => {
    over.useAudit = { isLoading: false, isError: false, data: { entries: [], total: 0 }, refetch: vi.fn() };
    mount();
    expect(await screen.findByText("No audit entries match.")).toBeTruthy();
  });

  it("shows the error and retries", async () => {
    const refetch = vi.fn();
    over.useAudit = { isLoading: false, isError: true, error: new Error("boom"), data: undefined, refetch };
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(refetch).toHaveBeenCalled();
  });

  it("checks the chain again", async () => {
    const refetch = vi.fn();
    over.useAuditVerify = (r: Record<string, unknown>) => ({ ...r, refetch });
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Check again" }));
    expect(refetch).toHaveBeenCalled();
  });
});

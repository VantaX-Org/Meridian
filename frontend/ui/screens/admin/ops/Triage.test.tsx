import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetAdminFixture } from "@/lib/api/v2/fixtures/admin";
import { Triage } from "./Triage";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const over = vi.hoisted(() => ({} as Record<string, unknown>));
vi.mock("@/lib/v2/approvals-queries", async (orig) => {
  const m = await orig<Record<string, unknown>>();
  const w = (n: string) => (...a: unknown[]) => { const r = (m[n] as (...x: unknown[]) => unknown)(...a); return over[n] ?? r; };
  return { ...m, useSlaPolicies: w("useSlaPolicies") };
});
vi.mock("@/lib/api/v2/triage", async (orig) => {
  const m = await orig<Record<string, unknown>>();
  return { ...m, getAssignRules: (...a: unknown[]) => (over.noRules ? Promise.resolve([]) : (m.getAssignRules as (...x: unknown[]) => unknown)(...a)) };
});

let undo: () => void = () => undefined;
beforeEach(() => { for (const k of Object.keys(over)) delete over[k]; undo = stubLayout(); window.history.replaceState(null, "", "/admin?fixture=1"); resetAdminFixture(); });
afterEach(() => undo());
const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><Triage /></ToastHost></AletheiaProvider>);

describe("Triage", () => {
  it("shows the rules and the teams", async () => {
    mount();
    expect(await screen.findByText("3 rules, 2 teams")).toBeTruthy();
    expect(screen.getAllByText("Master data stewards").length).toBeGreaterThan(0);
  });

  it("says so when no assignment rule is set", async () => {
    over.noRules = true;
    mount();
    expect(await screen.findByText("No assignment rules yet.")).toBeTruthy();
  });

  it("shows the error and retries", async () => {
    const refetch = vi.fn();
    over.useSlaPolicies = { isLoading: false, isError: true, error: new Error("boom"), data: undefined, refetch };
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(refetch).toHaveBeenCalled();
  });

  it("adds a team", async () => {
    mount();
    fireEvent.change(await screen.findByLabelText(/^New team/), { target: { value: "Demo Steward team" } });
    fireEvent.click(screen.getByRole("button", { name: "Add team" }));
    expect(await screen.findByText("Team added.")).toBeTruthy();
  });
});

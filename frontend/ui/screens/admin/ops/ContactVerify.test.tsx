import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetAdminFixture } from "@/lib/api/v2/fixtures/admin";
import { ContactVerify } from "./ContactVerify";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const over = vi.hoisted(() => ({} as Record<string, unknown>));
vi.mock("@/lib/v2/step9-queries", async (orig) => {
  const m = await orig<Record<string, unknown>>();
  const w = (n: string) => (...a: unknown[]) => {
    const r = (m[n] as (...x: unknown[]) => unknown)(...a); const v = over[n];
    return typeof v === "function" ? (v as (x: unknown) => unknown)(r) : v ?? r;
  };
  return { ...m, useContactVerification: w("useContactVerification") };
});

let undo: () => void = () => undefined;
beforeEach(() => { for (const k of Object.keys(over)) delete over[k]; undo = stubLayout(); window.history.replaceState(null, "", "/admin?fixture=1"); resetAdminFixture(); });
afterEach(() => undo());
const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><ContactVerify /></ToastHost></AletheiaProvider>);

describe("ContactVerify", () => {
  it("lists the contact rules", async () => {
    mount();
    expect(await screen.findByText("SDCM939")).toBeTruthy();
    expect(screen.getAllByText("3 rules").length).toBeGreaterThan(0);
  });

  it("says so when no rule applies", async () => {
    over.useContactVerification = (r: { data?: Record<string, unknown> }) => ({ ...r, data: r.data && { ...r.data, rules: [] } });
    mount();
    expect(await screen.findByText("No contact rules apply.")).toBeTruthy();
  });

  it("shows the error and retries", async () => {
    const refetch = vi.fn();
    over.useContactVerification = { isLoading: false, isError: true, error: new Error("boom"), data: undefined, refetch };
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(refetch).toHaveBeenCalled();
  });

  it("switches the mail server lookup", async () => {
    mount();
    fireEvent.click(await screen.findByRole("switch", { name: "Check the mail server of each email domain" }));
    expect(await screen.findByText("Setting saved.")).toBeTruthy();
  });
});

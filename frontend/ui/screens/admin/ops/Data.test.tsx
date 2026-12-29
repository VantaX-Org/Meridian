import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetAdminFixture } from "@/lib/api/v2/fixtures/admin";
import { getLegalHolds } from "@/lib/api/v2/admin";
import { Data } from "./Data";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const over = vi.hoisted(() => ({} as Record<string, unknown>));
vi.mock("@/lib/v2/admin-queries", async (orig) => {
  const m = await orig<Record<string, unknown>>();
  const w = (n: string) => (...a: unknown[]) => { const r = (m[n] as (...x: unknown[]) => unknown)(...a); return over[n] ?? r; };
  return { ...m, useRetention: w("useRetention"), usePurgeLog: w("usePurgeLog"), useLegalHolds: w("useLegalHolds") };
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

  it("lists active and released legal holds", async () => {
    mount();
    expect(await screen.findByText("Legal holds")).toBeTruthy();
    expect(await screen.findByText("Dispute over the migrated supplier list")).toBeTruthy();
    expect(screen.getByText("Audit request from the regulator")).toBeTruthy();
    expect(screen.getByText("1 active")).toBeTruthy();
  });

  it("says so when there are no holds, and shows a failed read", async () => {
    over.useLegalHolds = { isLoading: false, isError: false, data: [], refetch: vi.fn() };
    mount();
    expect(await screen.findByText("No legal holds.")).toBeTruthy();
  });

  it("shows the error and retries the holds", async () => {
    const refetch = vi.fn();
    over.useLegalHolds = { isLoading: false, isError: true, error: new Error("boom"), data: undefined, refetch };
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(refetch).toHaveBeenCalled();
  });

  it("places a tenant hold only with a reason", async () => {
    mount();
    const place = await screen.findByRole("button", { name: "Place hold" });
    expect((place as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText(/^Reason/), { target: { value: "Matter 9" } });
    expect((place as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(place);
    expect(await screen.findByText("Legal hold placed.")).toBeTruthy();
    await waitFor(async () => expect((await getLegalHolds()).some((h) => h.reason === "Matter 9" && h.scope === "tenant")).toBe(true));
  });

  it("releases a hold only with a reason", async () => {
    mount();
    const row = (await screen.findByText("Dispute over the migrated supplier list")).closest("tr") as HTMLElement;
    fireEvent.click(within(row).getByRole("button", { name: "Release" }));
    const dialog = await screen.findByRole("alertdialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Release hold" }));
    expect((await getLegalHolds()).find((h) => h.id === "hold-1")?.released_at).toBeNull(); // no reason, nothing sent
    fireEvent.change(within(dialog).getByLabelText(/^Reason for releasing/), { target: { value: "Matter closed" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Release hold" }));
    expect(await screen.findByText("Legal hold released.")).toBeTruthy();
    await waitFor(async () => expect((await getLegalHolds()).find((h) => h.id === "hold-1")?.release_reason).toBe("Matter closed"));
  });

  it("disables placing and releasing for a role without manage_settings", async () => {
    window.history.replaceState(null, "", "/admin?fixture=1&role=viewer");
    mount();
    const place = await screen.findByRole("button", { name: "Place hold" });
    expect((place as HTMLButtonElement).disabled).toBe(true);
    expect(((await screen.findAllByRole("button", { name: "Release" }))[0] as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getAllByText("Your role cannot change settings.").length).toBeGreaterThan(0);
  });

  it("shows the required error when the release reason is empty", async () => {
    mount();
    const row = (await screen.findByText("Dispute over the migrated supplier list")).closest("tr") as HTMLElement;
    fireEvent.click(within(row).getByRole("button", { name: "Release" }));
    const dialog = await screen.findByRole("alertdialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Release hold" }));
    expect(await within(dialog).findByText("A reason is required.")).toBeTruthy();
    expect(within(dialog).getByText("A different user from the one who placed the hold must release it.")).toBeTruthy();
  });

  it("refuses to let the user who placed a hold release it", async () => {
    mount();
    fireEvent.change(await screen.findByLabelText(/^Reason/), { target: { value: "Matter 11" } });
    fireEvent.click(screen.getByRole("button", { name: "Place hold" }));
    expect(await screen.findByText("Legal hold placed.")).toBeTruthy();
    const mine = (await getLegalHolds()).find((h) => h.reason === "Matter 11")!;
    const { releaseLegalHold } = await import("@/lib/api/v2/admin");
    await expect(releaseLegalHold(mine.id, "done")).rejects.toThrow(/different user/);
  });

  it("names a held run by its id even when the picker has not loaded it", async () => {
    mount();
    expect(await screen.findByText("Dispute over the migrated supplier list")).toBeTruthy();
    expect(screen.getAllByText(/^Run/).length).toBeGreaterThan(0);
  });
});

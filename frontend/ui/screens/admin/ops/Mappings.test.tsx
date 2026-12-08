import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetAdminFixture } from "@/lib/api/v2/fixtures/admin";
import { Mappings } from "./Mappings";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const over = vi.hoisted(() => ({} as Record<string, unknown>));
vi.mock("@/lib/v2/admin-queries", async (orig) => {
  const m = await orig<Record<string, unknown>>();
  const w = (n: string) => (...a: unknown[]) => { const r = (m[n] as (...x: unknown[]) => unknown)(...a); return over[n] ?? r; };
  return { ...m, useMappings: w("useMappings") };
});

let undo: () => void = () => undefined;
beforeEach(() => { for (const k of Object.keys(over)) delete over[k]; undo = stubLayout(); window.history.replaceState(null, "", "/admin?fixture=1"); resetAdminFixture(); });
afterEach(() => undo());
const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><Mappings /></ToastHost></AletheiaProvider>);

describe("Mappings", () => {
  it("lists the field mappings", async () => {
    mount();
    expect(await screen.findByText("12 fields")).toBeTruthy();
  });

  it("says so when no mapping exists", async () => {
    over.useMappings = { isLoading: false, isError: false, data: { mappings: [], total: 0, self_service_enabled: false }, refetch: vi.fn() };
    mount();
    expect(await screen.findByText("No field mappings yet.")).toBeTruthy();
  });

  it("shows the error and retries", async () => {
    const refetch = vi.fn();
    over.useMappings = { isLoading: false, isError: true, error: new Error("boom"), data: undefined, refetch };
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(refetch).toHaveBeenCalled();
  });

  it("saves an edited field", async () => {
    mount();
    const box = (await screen.findAllByLabelText(/^Your field for /))[0];
    fireEvent.change(box, { target: { value: "ZZ_DEMO" } });
    const save = screen.getAllByRole("button", { name: "Save" }).find((b) => !(b as HTMLButtonElement).disabled)!;
    fireEvent.click(save);
    expect(await screen.findByText("Mapping saved.")).toBeTruthy();
  });
});

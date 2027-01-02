import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetAdminFixture } from "@/lib/api/v2/fixtures/admin";
import { Engine, FactGraphCards } from "./Engine";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const over = vi.hoisted(() => ({} as Record<string, unknown>));
vi.mock("@/lib/v2/admin-queries", async (orig) => {
  const m = await orig<Record<string, unknown>>();
  const w = (n: string) => (...a: unknown[]) => { const r = (m[n] as (...x: unknown[]) => unknown)(...a); return over[n] ?? r; };
  return { ...m, useEngineStatus: w("useEngineStatus") };
});

let undo: () => void = () => undefined;
beforeEach(() => { for (const k of Object.keys(over)) delete over[k]; undo = stubLayout(); window.history.replaceState(null, "", "/admin?fixture=1"); resetAdminFixture(); });
afterEach(() => undo());
const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><Engine /></ToastHost></AletheiaProvider>);

describe("Engine", () => {
  it("shows the engine version and connection", async () => {
    mount();
    expect(await screen.findByText(/Version 1\.8\.0/)).toBeTruthy();
    expect(screen.getAllByText("Connected").length).toBeGreaterThan(0);
  });

  it("lists the features a newer engine would light up", async () => {
    mount();
    expect(await screen.findByText("The engine runs 1.8.0. The features marked below light up once a newer engine is installed.")).toBeTruthy();
    expect(screen.getAllByText("Needs a newer engine").length).toBe(7);
    expect(screen.getByText("Confidence backed by the engine's track record")).toBeTruthy();
  });

  it("says every feature is offered on the newer engine", async () => {
    const features = { standing: true, foresight: true, to_learn: true, teach: true, record: true, calibration: true, model_proposals: true };
    over.useEngineStatus = { isLoading: false, isError: false, refetch: vi.fn(),
      data: { configured: true, live: true, token_set: true, tenant: "meridian", version: "1.8.1", build: "c5e8b0c", contract: "next", features, licence: null, usage: null } };
    mount();
    expect(await screen.findByText("The engine offers every feature Meridian uses.")).toBeTruthy();
    expect(screen.getAllByText("Offered").length).toBe(7);
  });

  it("shows not set up when the engine reports nothing", async () => {
    over.useEngineStatus = { isLoading: false, isError: false, data: {}, refetch: vi.fn() };
    mount();
    expect((await screen.findAllByText("Not set up")).length).toBeGreaterThan(0);
    expect(screen.queryByText("Usage")).toBeNull();
  });

  it("shows the error and retries", async () => {
    const refetch = vi.fn();
    over.useEngineStatus = { isLoading: false, isError: true, error: new Error("boom"), data: undefined, refetch };
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(refetch).toHaveBeenCalled();
  });

  it("teaches a term", async () => {
    renderWithQuery(<AletheiaProvider><ToastHost><FactGraphCards /></ToastHost></AletheiaProvider>);
    fireEvent.change(await screen.findByLabelText("Term"), { target: { value: "vendor" } });
    fireEvent.change(screen.getByLabelText(/^Attribute it means/), { target: { value: "LIFNR" } });
    fireEvent.click(screen.getByRole("button", { name: "Teach" }));
    expect(await screen.findByText("Term taught to the engine.")).toBeTruthy();
  });
});

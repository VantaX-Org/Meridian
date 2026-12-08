import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetAdminFixture } from "@/lib/api/v2/fixtures/admin";
import { ExternalDb } from "./ExternalDb";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const over = vi.hoisted(() => ({} as Record<string, unknown>));
vi.mock("@/lib/v2/external-db-queries", async (orig) => {
  const m = await orig<Record<string, unknown>>();
  const w = (n: string) => (...a: unknown[]) => { const r = (m[n] as (...x: unknown[]) => unknown)(...a); return over[n] ?? r; };
  return { ...m, useDbConnections: w("useDbConnections") };
});

let undo: () => void = () => undefined;
beforeEach(() => { for (const k of Object.keys(over)) delete over[k]; undo = stubLayout(); window.history.replaceState(null, "", "/admin?fixture=1"); resetAdminFixture(); });
afterEach(() => undo());
const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><ExternalDb /></ToastHost></AletheiaProvider>);

describe("ExternalDb", () => {
  it("lists the connections", async () => {
    mount();
    expect((await screen.findAllByText("Inventory replica")).length).toBeGreaterThan(0);
  });

  it("says so when no connection is set up", async () => {
    over.useDbConnections = { isLoading: false, isError: false, data: { connections: [] }, refetch: vi.fn() };
    mount();
    expect(await screen.findByText("No database connections yet.")).toBeTruthy();
  });

  it("shows the error and retries", async () => {
    const refetch = vi.fn();
    over.useDbConnections = { isLoading: false, isError: true, error: new Error("boom"), data: undefined, refetch };
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(refetch).toHaveBeenCalled();
  });

  it("adds a connection once the required fields are filled", async () => {
    mount();
    const add = await screen.findByRole("button", { name: "Add" });
    expect(add.getAttribute("title")).toBe("Fill in the required fields first.");
    for (const [label, value] of [["Name", "Demo warehouse"], ["Host", "db.example.test"], ["Database", "demo"], ["User", "demo_reader"], ["Password", "secret"]]) {
      fireEvent.change(screen.getByLabelText(label), { target: { value } });
    }
    fireEvent.click(add);
    expect(await screen.findByText("Connection added.")).toBeTruthy();
  });
});

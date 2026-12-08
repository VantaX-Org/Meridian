import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetAdminFixture } from "@/lib/api/v2/fixtures/admin";
import { SubjectRequests } from "./SubjectRequests";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const over = vi.hoisted(() => ({} as Record<string, unknown>));
vi.mock("@/lib/v2/admin-queries", async (orig) => {
  const m = await orig<Record<string, unknown>>();
  const w = (n: string) => (...a: unknown[]) => { const r = (m[n] as (...x: unknown[]) => unknown)(...a); return over[n] ?? r; };
  return { ...m, useSubjectRequests: w("useSubjectRequests") };
});

let undo: () => void = () => undefined;
beforeEach(() => { for (const k of Object.keys(over)) delete over[k]; undo = stubLayout(); window.history.replaceState(null, "", "/admin?fixture=1"); resetAdminFixture(); });
afterEach(() => undo());
const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><SubjectRequests /></ToastHost></AletheiaProvider>);

describe("SubjectRequests", () => {
  it("shows the search, the ledger and the suppressions", async () => {
    mount();
    expect(await screen.findByLabelText(/^Name, email or key/)).toBeTruthy();
  });

  it("says so when no request or suppression exists", async () => {
    mount();
    expect(await screen.findByText("No requests yet.")).toBeTruthy();
    expect(screen.getByText("No keys are suppressed.")).toBeTruthy();
  });

  it("shows the error and retries", async () => {
    const refetch = vi.fn();
    over.useSubjectRequests = { isLoading: false, isError: true, error: new Error("boom"), data: undefined, refetch };
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(refetch).toHaveBeenCalled();
  });

  it("searches for a data subject", async () => {
    mount();
    const search = await screen.findByRole("button", { name: "Search" });
    expect(search.getAttribute("title")).toBe("Type a value first");
    fireEvent.change(screen.getByLabelText(/^Name, email or key/), { target: { value: "demo.steward@example.com" } });
    fireEvent.click(search);
    expect(await screen.findByText("Matched rows")).toBeTruthy();
  });
});

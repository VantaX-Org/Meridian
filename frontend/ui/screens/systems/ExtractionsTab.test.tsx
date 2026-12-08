import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import * as runs from "@/lib/api/v2/runs";
import { resetSys6b } from "@/lib/api/v2/fixtures/sys6b";
import { ExtractionsTab } from "./ExtractionsTab";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));

const ID = "a1b2c3d4-0001-4000-8000-000000000001";
let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); resetSys6b(); window.history.replaceState(null, "", "/s?fixture=1"); });
afterEach(() => { undo(); vi.restoreAllMocks(); });

const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><ExtractionsTab id={ID} source /></ToastHost></AletheiaProvider>);

describe("ExtractionsTab", () => {
  it("shows the runs and tests the connection", async () => {
    const test = vi.spyOn(runs, "testSystemConnection");
    mount();
    expect(await screen.findByText("Runs")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Test connection" }));
    await waitFor(() => expect(test).toHaveBeenCalledWith(ID));
  });

  it("says when there is no extraction yet", async () => {
    vi.spyOn(runs, "getSystemExtractions").mockResolvedValue({ versions: [], download: null });
    mount();
    expect(await screen.findByText("No extraction yet")).toBeTruthy();
  });

  it("shows the error and retries", async () => {
    const spy = vi.spyOn(runs, "getSystemExtractions").mockRejectedValue(new Error("down"));
    mount();
    expect(await screen.findByText("Extractions could not be loaded")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(spy.mock.calls.length).toBeGreaterThan(1));
  });

  it("explains why run actions are off without the permission", async () => {
    window.history.replaceState(null, "", "/s?fixture=1&role=viewer");
    mount();
    const btn = (await screen.findByRole("button", { name: "Check health" })) as HTMLButtonElement;
    expect(btn.disabled).toBe(true);
    expect(btn.title).toBe("You need the trigger sync or manage systems permission.");
  });
});

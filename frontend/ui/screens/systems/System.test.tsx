import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import * as runs from "@/lib/api/v2/runs";
import { resetSys6b } from "@/lib/api/v2/fixtures/sys6b";
import { System } from "./System";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));

const ID = "a1b2c3d4-0001-4000-8000-000000000001";
let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); resetSys6b(); window.history.replaceState(null, "", "/s?fixture=1"); });
afterEach(() => { undo(); vi.restoreAllMocks(); });

const mount = (id = ID) => renderWithQuery(<AletheiaProvider><ToastHost><System id={id} /></ToastHost></AletheiaProvider>);

describe("System", () => {
  it("shows the system and tests its connection", async () => {
    const test = vi.spyOn(runs, "testSystemConnection");
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Test connection" }));
    await waitFor(() => expect(test).toHaveBeenCalledWith(ID));
  });

  it("says when the system does not exist", async () => {
    mount("no-such-system");
    expect(await screen.findByText("System not found")).toBeTruthy();
  });

  it("shows the error and retries", async () => {
    const spy = vi.spyOn(runs, "getSystemsExtended").mockRejectedValue(new Error("down"));
    mount();
    expect(await screen.findByText("This system could not be loaded")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(spy.mock.calls.length).toBeGreaterThan(1));
  });
});

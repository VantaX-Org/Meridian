import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import * as runs from "@/lib/api/v2/runs";
import * as sys from "@/lib/api/v2/sys";
import { resetSys6b } from "@/lib/api/v2/fixtures/sys6b";
import { ConfigTab } from "./ConfigTab";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));

const ID = "a1b2c3d4-0001-4000-8000-000000000001";
let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); resetSys6b(); window.history.replaceState(null, "", "/s?fixture=1"); });
afterEach(() => { undo(); vi.restoreAllMocks(); });

const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><ConfigTab id={ID} /></ToastHost></AletheiaProvider>);

describe("ConfigTab", () => {
  it("shows the configuration and starts a read", async () => {
    const read = vi.spyOn(runs, "loadSystemConfig");
    mount();
    expect(await screen.findByText("Configuration intelligence")).toBeTruthy();
    fireEvent.click(await screen.findByRole("button", { name: "Read configuration" }));
    await waitFor(() => expect(read).toHaveBeenCalledWith(ID));
  });

  it("says when the configuration has not been read", async () => {
    vi.spyOn(runs, "getSystemConfigLoad").mockResolvedValue(null);
    mount();
    expect(await screen.findByText("The configuration has not been read yet.")).toBeTruthy();
  });

  it("falls back to the empty state when the comparison fails", async () => {
    vi.spyOn(sys, "getConfigCompare").mockRejectedValue(new Error("down"));
    mount();
    expect(await screen.findByText("No comparison yet")).toBeTruthy();
  });
});

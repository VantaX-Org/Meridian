import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { resetSys6b } from "@/lib/api/v2/fixtures/sys6b";
import { SystemNew } from "./SystemNew";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); resetSys6b(); window.history.replaceState(null, "", "/s/new?fixture=1"); });
afterEach(() => { undo(); vi.restoreAllMocks(); });

const mount = () => renderWithQuery(<AletheiaProvider><ToastHost><SystemNew /></ToastHost></AletheiaProvider>);

describe("SystemNew", () => {
  it("opens on the connect step", async () => {
    mount();
    expect(await screen.findByText("Connect SAP")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Connect system" })).toBeTruthy();
  });

  it("refuses people without the manage systems permission", async () => {
    window.history.replaceState(null, "", "/s/new?fixture=1&role=viewer");
    mount();
    expect(await screen.findByText("You cannot connect systems")).toBeTruthy();
  });
});

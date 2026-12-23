import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import * as sys from "@/lib/api/v2/sys";
import { BehaviourPairs } from "./BehaviourPairs";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, role: "admin", can: () => true, logout: () => undefined }), useCurrentUser: () => null }));

const ECC = "a1b2c3d4-0001-4000-8000-000000000001";
let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/x?fixture=1"); });
afterEach(() => { undo(); vi.restoreAllMocks(); });
const mount = () => renderWithQuery(<AletheiaProvider><BehaviourPairs systemId={ECC} /></AletheiaProvider>);

describe("BehaviourPairs", () => {
  it("shows a loading state", () => {
    vi.spyOn(sys, "getConfigCompare").mockReturnValue(new Promise(() => undefined));
    mount();
    expect(screen.getByRole("status", { name: "Loading the pairing" })).toBeTruthy();
  });
  it("shows a behaviour match and a same-name conflict, and says it is by configuration only", async () => {
    mount();
    expect(await screen.findByText("Behaves the same")).toBeTruthy();
    expect(screen.getByText("Same name, different behaviour")).toBeTruthy();
    expect(screen.getByText("Compared by configuration only: the target has no transactions yet.")).toBeTruthy();
  });
  it("opens the attributes that agree and differ", async () => {
    mount();
    fireEvent.click(await screen.findByText("Behaves the same"));
    expect(await screen.findByText("Attributes that agree")).toBeTruthy();
    expect(screen.getByText("Pricing procedure")).toBeTruthy();
  });
  it("says so when nothing matches by behaviour", async () => {
    vi.spyOn(sys, "getConfigCompare").mockResolvedValue({ source_load_id: null, target: { system_id: null, label: "x", baseline: true }, objects: [], rows: [] } as never);
    mount();
    expect(await screen.findByText("No behaviour match found")).toBeTruthy();
  });
  it("offers a retry after an error", async () => {
    vi.spyOn(sys, "getConfigCompare").mockRejectedValueOnce(new Error("down"));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Behaves the same")).toBeTruthy();
  });
});

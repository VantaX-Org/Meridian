import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { ObjectScreen } from "./ObjectScreen";

// The pairs call never answers, so the source and target card stays in its loading state.
vi.mock("@/lib/api/v2/compare", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/compare")>()), getPairs: () => new Promise(() => undefined) }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }), useCurrentUser: () => null }));

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/o/ecc-production/material-master?fixture=1"); });
afterEach(() => undo());

describe("object cards while their data loads", () => {
  it("the source and target card shows a skeleton, not the not-paired message", async () => {
    renderWithQuery(<AletheiaProvider><ObjectScreen system="ecc-production" module="material-master" /></AletheiaProvider>);
    expect(await screen.findByRole("status", { name: "Loading the source and target" })).toBeTruthy();
    expect(screen.queryByText("No target system is paired with this object yet.")).toBeNull();
  });
});

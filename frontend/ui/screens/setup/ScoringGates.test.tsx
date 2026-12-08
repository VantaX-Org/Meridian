import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { ScoringGates } from "./ScoringGates";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));
let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/setup/scoring?fixture=1"); });
afterEach(() => undo());

describe("ScoringGates", () => {
  it("states the gates in its headline and links to the rules", async () => {
    renderWithQuery(<AletheiaProvider><ScoringGates /></AletheiaProvider>);
    expect(await screen.findByText(/is on target/)).toBeTruthy();
    expect(screen.getByText(/dimension weights add up to/)).toBeTruthy();
    const open = screen.getByRole("link", { name: "Open the rules" });
    expect(open.getAttribute("title")).toBe("Open the rule library");
  });
});

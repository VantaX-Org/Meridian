import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { SetupHead } from "./SetupHead";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/setup/scoring?fixture=1"); });
afterEach(() => undo());

describe("SetupHead", () => {
  it("shows the trail, headline, lead and actions", () => {
    renderWithQuery(<AletheiaProvider><SetupHead at="scoring" crumb="Scoring and gates" headline="Three gates" lead="Lead line" actions={<button>Act</button>} /></AletheiaProvider>);
    expect(screen.getByRole("heading", { level: 1, name: "Three gates" })).toBeTruthy();
    expect(screen.getByText("Lead line")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Act" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Home" }).getAttribute("href")).toContain("fixture=1");
  });
});

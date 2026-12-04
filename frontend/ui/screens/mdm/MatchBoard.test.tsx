import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { Match } from "./Match";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/mdm/match?fixture=1");
});
afterEach(() => undo());

describe("MatchBoard", () => {
  it("lists clusters and opens a pair to compare", async () => {
    renderWithQuery(<AletheiaProvider><Match /></AletheiaProvider>);
    fireEvent.click(await screen.findByRole("tab", { name: /Clusters/ }));
    expect(await screen.findByText("Score distribution", {}, { timeout: 4000 })).toBeTruthy();
    await waitFor(() => expect(screen.getAllByRole("row").length).toBeGreaterThan(1), { timeout: 4000 });
    fireEvent.click(screen.getAllByRole("row")[1]);
    expect(await screen.findByRole("button", { name: "Merge this pair" }, { timeout: 4000 })).toBeTruthy();
  });
});

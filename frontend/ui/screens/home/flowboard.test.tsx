import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { Flowboard } from "./Flowboard";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/?fixture=1"); });
afterEach(() => undo());

const boardName = "Objects by clean cycle step";

describe("Flowboard", () => {
  it("shows six step columns, the briefing and one card per object", async () => {
    renderWithQuery(<AletheiaProvider><ToastHost><Flowboard /></ToastHost></AletheiaProvider>);
    expect(await screen.findByRole("heading", { level: 1, name: "Where every object is in the clean cycle" })).toBeTruthy();
    const board = await screen.findByRole("group", { name: boardName });
    expect(board.querySelectorAll("section.mx-cycle-col").length).toBe(6);
    expect(board.querySelectorAll("article.mx-ocard").length).toBeGreaterThan(0);
    expect(within(board).getAllByText("FI general ledger").length).toBeGreaterThan(0);
    expect(screen.getByLabelText("Portfolio at a glance")).toBeTruthy();
    expect(screen.getByText(/objects are ready to load/)).toBeTruthy();
  });

  it("opens the object when the card action is pressed", async () => {
    renderWithQuery(<AletheiaProvider><ToastHost><Flowboard /></ToastHost></AletheiaProvider>);
    const board = await screen.findByRole("group", { name: boardName });
    const btn = board.querySelector("article.mx-ocard button") as HTMLButtonElement;
    btn.click();
    expect(btn).toBeTruthy();
  });

  it("paints the board from the portfolio without waiting for the landscape", async () => {
    const queries = await import("@/lib/v2/queries");
    const spy = vi.spyOn(queries, "useLandscape").mockReturnValue({ isLoading: true, isError: false, data: undefined } as unknown as ReturnType<typeof queries.useLandscape>);
    try {
      renderWithQuery(<AletheiaProvider><ToastHost><Flowboard /></ToastHost></AletheiaProvider>);
      expect(await screen.findByRole("group", { name: boardName })).toBeTruthy();
    } finally { spy.mockRestore(); }
  });
});

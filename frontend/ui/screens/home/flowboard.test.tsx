import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { Flowboard } from "./Flowboard";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/?fixture=1"); });
afterEach(() => undo());

const boardName = "The clean cycle";
const wrap = () => renderWithQuery(<AletheiaProvider><ToastHost><Flowboard /></ToastHost></AletheiaProvider>);

describe("Flowboard", () => {
  it("shows the briefing, KPI strip, gates, Aletheia panel and six step columns", async () => {
    wrap();
    const h1 = await screen.findByRole("heading", { level: 1 });
    expect(h1.textContent).toMatch(/objects are ready to load/);
    const board = await screen.findByRole("region", { name: boardName });
    expect(board.querySelectorAll(".mx-hf-col").length).toBe(6);
    expect(board.querySelectorAll("article.mx-hf-oc").length).toBeGreaterThan(0);
    expect(within(board).getAllByRole("heading", { level: 3 }).length).toBeGreaterThan(0);
    expect(document.querySelector(".mx-hf-kpis[role=group]")).toBeTruthy();
    expect(document.querySelector(".mx-hf-gates")).toBeTruthy();
    expect(document.querySelector(".mx-hf-ai")).toBeTruthy();
  });

  it("shows three next actions and opens the rest with Show all", async () => {
    wrap();
    const more = await screen.findByRole("button", { name: /Show all/ });
    const list = () => document.querySelectorAll(".mx-hf-next li").length;
    expect(list()).toBe(3);
    expect(more.getAttribute("title")).toBeTruthy();
    fireEvent.click(more);
    expect(list()).toBeGreaterThan(3);
    expect(more.getAttribute("aria-expanded")).toBe("true");
  });

  it("every card carries a linked action with a tooltip", async () => {
    wrap();
    const board = await screen.findByRole("region", { name: boardName });
    const links = board.querySelectorAll("article.mx-hf-oc a.mx-hf-oc-a");
    expect(links.length).toBeGreaterThan(0);
    links.forEach((a) => { expect(a.getAttribute("href")).toBeTruthy(); expect(a.getAttribute("title")).toBeTruthy(); });
  });

  it("paints the board from the portfolio without waiting for the landscape", async () => {
    const queries = await import("@/lib/v2/queries");
    const spy = vi.spyOn(queries, "useLandscape").mockReturnValue({ isLoading: true, isError: false, data: undefined } as unknown as ReturnType<typeof queries.useLandscape>);
    try {
      wrap();
      expect(await screen.findByRole("region", { name: boardName })).toBeTruthy();
    } finally { spy.mockRestore(); }
  });
});

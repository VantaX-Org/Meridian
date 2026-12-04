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

describe("Flowboard", () => {
  it("shows six step columns, the header strip and a card per object linking to its object", async () => {
    renderWithQuery(<AletheiaProvider><ToastHost><Flowboard /></ToastHost></AletheiaProvider>);
    expect(await screen.findByRole("heading", { level: 1, name: "Where every object is in the clean cycle" })).toBeTruthy();
    const board = await screen.findByRole("list", { name: "Objects by clean cycle step" });
    expect(within(board).getAllByRole("listitem").length).toBe(6);
    expect(screen.getByLabelText("Portfolio at a glance")).toBeTruthy();
    const links = board.querySelectorAll("article h3 a[href^='/o/']");
    expect(links.length).toBeGreaterThan(0);
    expect(board.querySelectorAll("article").length).toBe(links.length);
  });
});

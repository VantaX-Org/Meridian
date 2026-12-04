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
    expect([...links].map((a) => a.textContent)).toContain("FI general ledger");
  });

  it("leaves scores uncoloured while the API sends no band", async () => {
    renderWithQuery(<AletheiaProvider><ToastHost><Flowboard /></ToastHost></AletheiaProvider>);
    const board = await screen.findByRole("list", { name: "Objects by clean cycle step" });
    expect(board.querySelectorAll(".mx-num[data-band]").length).toBe(0);
  });

  it("colours each score by its band when the API sends one", async () => {
    const pf = await import("@/lib/api/next/portfolio");
    const real = pf.usePortfolio;
    const spy = vi.spyOn(pf, "usePortfolio").mockImplementation((q, all) => {
      const r = real(q, all);
      return { ...r, data: r.data && { ...r.data, objects: r.data.objects.map((o) => ({ ...o, band: "critical" as const })) } } as typeof r;
    });
    try {
      renderWithQuery(<AletheiaProvider><ToastHost><Flowboard /></ToastHost></AletheiaProvider>);
      const board = await screen.findByRole("list", { name: "Objects by clean cycle step" });
      expect(board.querySelectorAll(".mx-num[data-band='critical']").length).toBeGreaterThan(0);
    } finally { spy.mockRestore(); }
  });

  it("paints the board from the portfolio without waiting for the landscape", async () => {
    const queries = await import("@/lib/v2/queries");
    const spy = vi.spyOn(queries, "useLandscape").mockReturnValue({ isLoading: true, isError: false, data: undefined } as unknown as ReturnType<typeof queries.useLandscape>);
    try {
      renderWithQuery(<AletheiaProvider><ToastHost><Flowboard /></ToastHost></AletheiaProvider>);
      expect(await screen.findByRole("list", { name: "Objects by clean cycle step" })).toBeTruthy();
    } finally { spy.mockRestore(); }
  });
});

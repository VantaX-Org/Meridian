import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { People } from "./people/People";
import { Match } from "./mdm/Match";
import { FindingsBoard } from "./work/FindingsBoard";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.sessionStorage.clear();
});
afterEach(() => undo());

const wrap = (el: React.ReactElement) => <AletheiaProvider>{el}</AletheiaProvider>;
const bigNumber = /\b\d{4,}\b/;

describe("design depth batch 2", () => {
  it("People shows owned objects as chips", async () => {
    window.history.replaceState(null, "", "/people?fixture=1");
    renderWithQuery(wrap(<People />));
    await waitFor(() => expect(document.querySelectorAll(".mx-chips .mx-fieldchip").length).toBeGreaterThan(0), { timeout: 4000 });
  });

  it("Match has one primary button per card", async () => {
    window.history.replaceState(null, "", "/mdm/match?fixture=1");
    renderWithQuery(wrap(<Match />));
    await waitFor(() => expect(screen.getAllByRole("row").length).toBeGreaterThan(1), { timeout: 4000 });
    expect(document.querySelectorAll(".mx-btn[data-variant='primary']").length).toBe(2);
  });

  it("Findings renders no unseparated count of 1,000 or more", async () => {
    window.history.replaceState(null, "", "/work/findings?fixture=1");
    renderWithQuery(wrap(<FindingsBoard />));
    await waitFor(() => expect(screen.getAllByRole("row").length).toBeGreaterThan(1), { timeout: 4000 });
    for (const el of Array.from(document.querySelectorAll(".mx-kpis *, td.mx-num"))) {
      if (el.children.length === 0) expect(el.textContent ?? "").not.toMatch(bigNumber);
    }
  });
});
